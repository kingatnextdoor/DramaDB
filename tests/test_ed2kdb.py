# -*- coding: utf-8 -*-
"""ED2K 链接库存储层测试：入库 -> UPSERT/stale -> 匹配列 -> 列表/删除/导出。

每个用例用临时目录建独立 sqlite，不碰真实 data/user/ed2k.sqlite3。
样本链接全部为合成数据（文件名与 hash 不对应真实文件）。
"""
import pytest

from ed2kdb import Ed2kRepo

H1 = 'A' * 32
H2 = 'B' * 32
H3 = 'C' * 32


def link(name, size=1000, digest=H1):
    return 'ed2k://|file|%s|%d|%s|/' % (name, size, digest)


@pytest.fixture
def repo(tmp_path):
    return Ed2kRepo(tmp_path / 'ed2k.sqlite3')


# ------------------------------ 基础入库 ------------------------------

class TestImport:
    def test_import_inserts_and_counts(self, repo):
        text = '\n'.join([
            '标题行不算',
            link('www.98T.la@甲剧-01.mp4', digest=H1),
            link('www.98T.la@甲剧-02.mp4', digest=H2),
            'ed2k://|file|坏行.mp4|1|ZZ|/',
        ])
        r = repo.import_text(text, filename='清单.txt', size_bytes=10)
        assert r['parsed'] == 2 and r['inserted'] == 2
        assert r['invalid'] == 1 and r['ignored'] == 1
        assert r['total'] == 2
        assert len(repo.batches()) == 1

    def test_empty_import_raises(self, repo):
        with pytest.raises(ValueError):
            repo.import_text('没有任何链接')

    def test_rows_are_normalized(self, repo):
        repo.import_text(link('www.98T.la@甲剧-010.mp4', digest=H1))
        row = repo.list_links()['items'][0]
        assert row['title'] == '甲剧'
        assert row['episode'] == 10
        assert row['episode_label'] == '010'
        assert row['match_status'] == 'pending'


# ------------------------------ UPSERT / stale ------------------------------

class TestUpsert:
    def test_reimport_is_idempotent(self, repo):
        text = link('www.98T.la@甲剧-01.mp4', digest=H1)
        first = repo.import_text(text, filename='a.txt')
        again = repo.import_text(text, filename='a.txt')
        assert again['inserted'] == 0
        assert again['duplicated'] == 1
        assert repo.stats()['total'] == 1
        # 首次来源信息不被覆盖
        row = repo.list_links()['items'][0]
        assert row['source_file'] == 'a.txt'
        assert row['batch_id'] == first['batch_id']

    def test_source_disappearance_marks_stale(self, repo):
        text = '\n'.join([link('www.98T.la@甲剧-01.mp4', digest=H1),
                          link('www.98T.la@甲剧-02.mp4', digest=H2)])
        repo.import_text(text, filename='a.txt')
        # 清单更新后只剩第 1 集 → 第 2 集标 stale，但不删除
        repo.import_text(link('www.98T.la@甲剧-01.mp4', digest=H1), filename='a.txt')
        rows = {r['hash']: r for r in repo.list_links()['items']}
        assert repo.stats()['total'] == 2
        assert rows[H2]['stale'] == 1
        assert rows[H1]['stale'] == 0
        # 清单恢复 → stale 清除
        repo.import_text(text, filename='a.txt')
        rows = {r['hash']: r for r in repo.list_links()['items']}
        assert rows[H2]['stale'] == 0

    def test_other_source_not_affected(self, repo):
        repo.import_text(link('www.98T.la@甲剧-01.mp4', digest=H1), filename='a.txt')
        # b.txt 只有一条不同的链接，不应把 a.txt 的来源标 stale
        repo.import_text(link('www.98T.la@乙剧-01.mp4', digest=H2), filename='b.txt')
        rows = {r['hash']: r for r in repo.list_links()['items']}
        assert rows[H1]['stale'] == 0


# ------------------------------ 匹配列 ------------------------------

class TestMatchColumn:
    def test_set_match_and_filter(self, repo):
        repo.import_text(link('www.98T.la@甲剧-01.mp4', digest=H1))
        repo.set_match(H1, status='matched', uid='xduanju:abc',
                       method='exact', score=1.0)
        repo.import_text(link('www.98T.la@乙剧-01.mp4', digest=H2), filename='a.txt')

        matched = repo.list_links(status='matched')['items']
        assert len(matched) == 1
        assert matched[0]['matched_uid'] == 'xduanju:abc'
        assert matched[0]['match_method'] == 'exact'

        pending = repo.list_links(status='pending')['items']
        assert len(pending) == 1 and pending[0]['hash'] == H2

    def test_candidates_json_roundtrip(self, repo):
        repo.import_text(link('www.98T.la@甲剧-01.mp4', digest=H1))
        cands = [{'uid': 'xduanju:a', 'title': '甲剧', 'score': 0.9}]
        repo.set_match(H1, status='ambiguous', candidates=cands, note='待人工确认')
        row = repo.list_links()['items'][0]
        assert row['candidates'] and 'xduanju:a' in row['candidates']

    def test_bad_status_rejected(self, repo):
        repo.import_text(link('www.98T.la@甲剧-01.mp4', digest=H1))
        with pytest.raises(AssertionError):
            repo.set_match(H1, status='bogus')


# ------------------------------ 读接口 ------------------------------

class TestRead:
    def _seed(self, repo):
        repo.import_text('\n'.join([
            link('www.98T.la@甲剧-01.mp4', size=100, digest=H1),
            link('www.98T.la@甲剧-010.mp4', size=200, digest=H2),
            link('www.98T.la@乙剧-01.mp4', size=300, digest=H3),
        ]), filename='s.txt')

    def test_list_sorted_by_title_then_episode(self, repo):
        self._seed(repo)
        items = repo.list_links()['items']
        assert [(i['title'], i['episode']) for i in items] == [
            ('乙剧', 1), ('甲剧', 1), ('甲剧', 10)]

    def test_search_escapes_like_wildcards(self, repo):
        self._seed(repo)
        # 输入 % 不应命中全库
        assert repo.list_links(q='%')['total'] == 0
        assert repo.list_links(q='甲剧')['total'] == 2
        assert repo.list_links(q=H3.lower())['total'] == 1  # hash 也能搜

    def test_pagination(self, repo):
        self._seed(repo)
        page = repo.list_links(page=2, size=2)
        assert page['total'] == 3 and page['pages'] == 2 and len(page['items']) == 1

    def test_title_groups_and_stats(self, repo):
        self._seed(repo)
        groups = {g['title']: g for g in repo.title_groups()}
        assert groups['甲剧']['files'] == 2
        assert groups['甲剧']['ep_min'] == 1 and groups['甲剧']['ep_max'] == 10
        assert groups['甲剧']['bytes'] == 300
        stats = repo.stats()
        assert stats['total'] == 3 and stats['titles'] == 2
        assert stats['pending'] == 3 and stats['matched'] == 0

    def test_export_text(self, repo):
        self._seed(repo)
        out = repo.export_text()
        assert out.count('ed2k://') == 3
        assert repo.export_text(q='乙剧').count('ed2k://') == 1


# ------------------------------ 删除 ------------------------------

class TestDelete:
    def test_delete_link_and_batch_undo(self, repo):
        r = repo.import_text('\n'.join([
            link('www.98T.la@甲剧-01.mp4', digest=H1),
            link('www.98T.la@甲剧-02.mp4', digest=H2),
        ]), filename='a.txt')
        assert repo.delete_link(H1) == 1
        assert repo.stats()['total'] == 1
        # 整批撤销：删掉剩余链接，批次记录保留
        assert repo.delete_batch(r['batch_id']) == 1
        assert repo.stats()['total'] == 0
        assert len(repo.batches()) == 1

    def test_clear(self, repo):
        repo.import_text(link('www.98T.la@甲剧-01.mp4', digest=H1))
        assert repo.clear() == 1
        assert repo.stats()['total'] == 0 and repo.stats()['batches'] == 0
