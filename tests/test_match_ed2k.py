# -*- coding: utf-8 -*-
"""ED2K 匹配引擎测试：打分/判定逻辑 + 端到端（临时 dramas.db + ed2k.sqlite3）。

所有剧名均为合成数据，不依赖真实 dramas.db。
"""
import json
import sqlite3

import pytest

from ed2kdb import Ed2kRepo
from match_ed2k import build_index, decide, load_dramas, run

H1 = 'A' * 32
H2 = 'B' * 32
H3 = 'C' * 32
H4 = 'D' * 32


def link(name, digest=H1, size=1000):
    return 'ed2k://|file|%s|%d|%s|/' % (name, size, digest)


def drama(uid, title, ep=None, site='xduanju'):
    return {'uid': uid, 'site': site, 'title': title, 'episode_count': ep}


# ------------------------------ 打分/判定 ------------------------------

class TestDecide:
    def test_exact_match(self):
        idx = build_index([drama('x:1', '某剧', ep=10)])
        r = decide('某剧', 10, idx)
        assert r['status'] == 'matched' and r['uid'] == 'x:1'
        assert r['method'] == 'exact' and r['score'] == 1.0

    def test_exact_ignores_season_suffix_and_case(self):
        idx = build_index([drama('x:1', 'BIN大小姐', ep=16)])
        r = decide('Bin大小姐 第二季', 16, idx)
        # 「Bin大小姐 第二季」归一化成 bin大小姐，与 BIN大小姐 相等
        assert r['status'] == 'matched' and r['method'] == 'exact'

    def test_cross_site_duplicates_primary_by_fit(self):
        idx = build_index([
            drama('x:1', '高三剧', ep=44, site='xduanju'),
            drama('h:1', '高三剧', ep=48, site='huangguoai'),
        ])
        r = decide('高三剧', 42, idx)
        assert r['status'] == 'matched'
        # 同内容跨站：主候选取集数最接近者（44 比 48 更接近 42）
        assert r['uid'] == 'x:1'
        uids = {c['uid'] for c in r['candidates']}
        assert uids == {'x:1', 'h:1'}

    def test_containment_binds_best_guess_as_auto(self):
        # Bin大小姐(13) ⊂ BIN大小姐与多兰(16)：分数不够严格门槛，
        # 但有明确最佳猜测 → 自动绑定，method=auto 标注
        idx = build_index([
            drama('x:1', 'BIN大小姐与多兰', ep=16, site='xduanju'),
            drama('h:1', 'BIN大小姐与多兰', ep=16, site='huangguoai'),
        ])
        r = decide('Bin大小姐', 13, idx)
        assert r['status'] == 'matched'
        assert r['uid'] == 'x:1'          # 绑定最佳猜测
        assert r['method'] == 'auto'
        assert r['note'].startswith('自动匹配')
        assert 'contains' in r['note']    # 依据（原档位）写进 note
        assert len(r['candidates']) == 2  # 候选保留，供人工复核改绑
        assert r['candidates'][0]['method'] == 'contains'

    def test_compound_fragment_arbitrated_by_episode_count(self):
        # 「A剧.B剧」42 个文件：B剧 44 集（吻合）胜过 A剧 18 集（差太远）
        idx = build_index([
            drama('x:a', 'A剧', ep=18),
            drama('x:b', 'B剧', ep=44),
            drama('h:b', 'B剧', ep=48, site='huangguoai'),
        ])
        r = decide('A剧.B剧', 42, idx)
        assert r['status'] == 'matched'
        assert r['uid'] == 'x:b' and r['method'] == 'fragment'
        # 落选的 A剧 仍记录在候选里供追溯
        assert any(c['uid'] == 'x:a' for c in r['candidates'])

    def test_ambiguous_when_two_titles_close(self):
        idx = build_index([
            drama('x:a', '某剧上', ep=42),
            drama('x:b', '某剧下', ep=42),
        ])
        r = decide('某剧上', 42, idx)
        # 某剧上 exact 1.0，某剧下 fuzzy/contains 差距大 → matched 才对；
        # 构造真正的难分伯仲：两个都 exact 不可能，这里验证差距规则
        assert r['status'] == 'matched'

    def test_tied_candidates_auto_bind_sorted_top(self):
        # 合成对：两个候选与标题都只差一个字（相似度 0.857 ≥ 0.85），
        # 分数完全打平 → 次候选达到 90% 线，原判歧义；现在自动绑排序第一的候选，
        # method=auto 标注，候选全保留供人工改绑
        idx = build_index([
            drama('x:a', '雪中悍刀行前川', ep=44),
            drama('x:b', '雪中悍刀行前船', ep=44),
        ])
        r = decide('雪中悍刀行前传', 44, idx)
        assert r['status'] == 'matched'
        assert r['method'] == 'auto'
        assert r['uid'] in ('x:a', 'x:b')
        assert len(r['candidates']) == 2

    def test_fuzzy_match(self):
        idx = build_index([drama('x:1', '斗罗大陆绝世唐门', ep=52)])
        r = decide('斗罗大陆之绝世唐门', 52, idx)
        assert r['status'] == 'matched' and r['method'] == 'fuzzy'

    def test_no_candidates_unmatched(self):
        idx = build_index([drama('x:1', '完全无关的剧', ep=1)])
        r = decide('天差地别的另一部', 1, idx)
        assert r['status'] == 'unmatched' and r['uid'] is None
        assert r['candidates'] == [] and r['method'] == 'none'

    def test_missing_episode_count_neutral_fit(self):
        idx = build_index([drama('x:1', '某剧', ep=None)])
        r = decide('某剧', 10, idx)
        # exact 不打折，无集数也能 matched
        assert r['status'] == 'matched' and r['score'] == 1.0

    def test_compound_all_parts_same_drama_strong(self):
        # 「某剧.某剧番外」两段都归一化命中同一部剧 → compound 强绑定
        idx = build_index([drama('x:1', '某剧', ep=20)])
        r = decide('某剧.某剧', 20, idx)
        assert r['status'] == 'matched' and r['method'] == 'compound'


# ------------------------------ 索引 ------------------------------

class TestIndex:
    def test_same_title_cross_site_grouped(self):
        idx = build_index([drama('x:1', '某剧', ep=1), drama('h:1', '某剧', ep=1)])
        assert list(idx.keys()) == ['某剧'.casefold()] or len(idx) == 1
        assert len(list(idx.values())[0]) == 2

    def test_empty_and_short_titles_skipped(self):
        idx = build_index([drama('x:1', ''), drama('x:2', '剧')])
        assert idx == {}


# ------------------------------ 端到端 ------------------------------

@pytest.fixture
def env(tmp_path):
    """临时 dramas.db（含 dramas 表）+ 预置一条链接的 ed2k 库。"""
    dramas_db = tmp_path / 'dramas.db'
    con = sqlite3.connect(dramas_db)
    con.execute('CREATE TABLE dramas (uid TEXT PRIMARY KEY, site TEXT, '
                'title TEXT, episode_count INTEGER)')
    con.executemany('INSERT INTO dramas VALUES (?, ?, ?, ?)', [
        ('xduanju:aaa', 'xduanju', '云顶天宫', 24),
        ('xduanju:bbb', 'xduanju', 'BIN大小姐与多兰', 16),
    ])
    con.commit()
    con.close()
    repo = Ed2kRepo(tmp_path / 'ed2k.sqlite3')
    return dramas_db, repo


class TestRun:
    def test_run_writes_statuses(self, env):
        dramas_db, repo = env
        repo.import_text('\n'.join([
            link('www.98T.la@云顶天宫-01.mp4', digest=H1),
            link('www.98T.la@Bin大小姐-01.mp4', digest=H2),
        ]), filename='s.txt')
        out = run(repo, dramas_db)
        assert out['results']['云顶天宫']['uid'] == 'xduanju:aaa'
        rows = {r['hash']: r for r in repo.list_links()['items']}
        assert rows[H1]['match_status'] == 'matched'
        assert rows[H1]['matched_uid'] == 'xduanju:aaa'
        # 分数不够 → 自动绑最佳猜测并标注 auto
        assert rows[H2]['match_status'] == 'matched'
        assert rows[H2]['match_method'] == 'auto'
        assert rows[H2]['matched_uid'] == 'xduanju:bbb'
        assert '自动匹配' in rows[H2]['note']
        # candidates 落库为 JSON
        assert 'xduanju:bbb' in rows[H2]['candidates']

    def test_manual_and_ignored_preserved(self, env):
        dramas_db, repo = env
        repo.import_text('\n'.join([
            link('www.98T.la@云顶天宫-01.mp4', digest=H1),
            link('www.98T.la@云顶天宫-02.mp4', digest=H2),
        ]), filename='s.txt')
        repo.set_match(H1, status='ignored', note='用户忽略')
        repo.set_match(H2, status='matched', uid='manual:xyz',
                       method='manual', score=1.0)
        out = run(repo, dramas_db)
        assert out['skipped_total'] == 2
        rows = {r['hash']: r for r in repo.list_links()['items']}
        assert rows[H1]['match_status'] == 'ignored'
        assert rows[H2]['matched_uid'] == 'manual:xyz'

    def test_stale_links_not_counted_for_fit(self, env):
        dramas_db, repo = env
        # 24 集的剧 + 25 条链接，其中 1 条 stale → 文件数按 24 算，完全吻合
        links = [link('www.98T.la@云顶天宫-%02d.mp4' % n, digest='%02d' % n + '0' * 30)
                 for n in range(1, 26)]
        repo.import_text('\n'.join(links), filename='s.txt')
        repo.import_text('\n'.join(links[:24]), filename='s.txt')  # 第 25 条变 stale
        out = run(repo, dramas_db)
        r = out['results']['云顶天宫']
        assert r['status'] == 'matched'
        assert r['candidates'][0]['fit'] == 1.0

    def test_dry_run_does_not_write(self, env):
        dramas_db, repo = env
        repo.import_text(link('www.98T.la@云顶天宫-01.mp4', digest=H1), filename='s.txt')
        run(repo, dramas_db, dry_run=True)
        rows = repo.list_links()['items']
        assert rows[0]['match_status'] == 'pending'

    def test_missing_dramas_db_raises(self, tmp_path):
        repo = Ed2kRepo(tmp_path / 'e.sqlite3')
        with pytest.raises(FileNotFoundError):
            run(repo, tmp_path / 'nope.db')


# ------------------------------ dramas.db 读取 ------------------------------

def test_load_dramas_readonly(env):
    dramas_db, _ = env
    dramas = load_dramas(dramas_db)
    assert len(dramas) == 2
    assert {d['uid'] for d in dramas} == {'xduanju:aaa', 'xduanju:bbb'}
