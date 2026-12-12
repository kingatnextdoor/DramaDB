# -*- coding: utf-8 -*-
"""本地视频库测试：扫描 -> 文件名匹配 -> 播放定位 -> 目录穿越/格式限制。

每个用例用临时目录建独立 sqlite，不碰真实 data/user/ed2k.sqlite3。
"""
import sqlite3

import pytest

from local_media import (
    LocalMediaRepo, R_MISSING, R_NO_CONFIG, R_NO_MATCH,
    R_UNSAFE, R_UNSUPPORTED, stem_of,
)

H1 = 'A' * 32
H2 = 'B' * 32
H3 = 'C' * 32


def make_repo(tmp_path):
    db = tmp_path / 'ed2k.sqlite3'
    con = sqlite3.connect(db)
    con.execute('CREATE TABLE ed2k_link(hash TEXT, name TEXT, size BIGINT, '
                'match_status TEXT, matched_uid TEXT)')
    con.commit()
    con.close()
    return LocalMediaRepo(db)


def add_link(repo, hash_, name, size=1000, status='matched'):
    with repo._connect() as con:
        con.execute('INSERT INTO ed2k_link(hash,name,size,match_status) VALUES(?,?,?,?)', (hash_, name, size, status))


class TestStem:
    def test_strip_site_prefix_and_ext(self):
        assert stem_of('www.98T.la@Bin大小姐-01.mp4') == 'bin大小姐-01'

    def test_plain_name(self):
        assert stem_of('某剧-02.mkv') == '某剧-02'


class TestScan:
    def test_scan_indexes_videos_only_and_skips_invalid(self, tmp_path):
        root = tmp_path / 'media'
        root.mkdir()
        (root / 'a.mp4').write_bytes(b'x' * 100)
        (root / 'b.txt').write_bytes(b'y' * 100)
        (root / 'empty.mp4').write_bytes(b'')
        (root / 'sub').mkdir()
        (root / 'sub' / 'c.mkv').write_bytes(b'z' * 100)
        repo = make_repo(tmp_path)
        r = repo.scan(str(root))
        assert r['files'] == 2
        assert r['added'] == 2
        assert repo.status()['files'] == 2

    def test_rescan_is_incremental(self, tmp_path):
        root = tmp_path / 'media'
        root.mkdir()
        f = root / 'a.mp4'
        f.write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        repo.scan(str(root))
        r = repo.scan(str(root))
        assert r['unchanged'] == 1 and r['added'] == 0 and r['updated'] == 0

    def test_missing_file_marked_not_deleted(self, tmp_path):
        root = tmp_path / 'media'
        root.mkdir()
        f = root / 'a.mp4'
        f.write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        repo.scan(str(root))
        f.unlink()
        r = repo.scan(str(root))
        assert r['missing'] == 1
        assert repo.status()['files'] == 0 and repo.status()['missing'] == 1


class TestMatch:
    def test_exact_and_stem_match(self, tmp_path):
        root = tmp_path / 'media'
        root.mkdir()
        (root / 'Bin大小姐-01.mp4').write_bytes(b'x' * 100)
        (root / 'test.mkv').write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        add_link(repo, H1, 'www.98T.la@Bin大小姐-01.mp4', size=100)  # 去水印后 stem 命中
        add_link(repo, H2, 'test.mkv', size=100)                       # 精确命中
        r = repo.scan(str(root))
        assert r['matched']['added'] == 2
        loc1, loc2 = repo.locate(H1), repo.locate(H2)
        # mp4 可播；mkv 浏览器不支持 -> unsupported + 下载链接（方案 A）
        assert loc1['playable'] and loc1['name'] == 'Bin大小姐-01.mp4'
        assert not loc2['playable'] and loc2['reason'] == R_UNSUPPORTED
        assert loc2['download_url'].startswith('/media/')

    def test_manual_match_not_overwritten(self, tmp_path):
        root = tmp_path / 'media'
        root.mkdir()
        (root / 'a.mp4').write_bytes(b'x' * 100)
        (root / 'b.mp4').write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        add_link(repo, H1, 'a.mp4', size=100)
        repo.scan(str(root))
        with repo._connect() as con:
            fid_b = con.execute("SELECT id FROM local_file WHERE name='b.mp4'").fetchone()['id']
        repo.set_manual(H1, fid_b)
        repo.scan(str(root))  # 再扫一次：manual 不能被文件名匹配覆盖
        assert repo.locate(H1)['name'] == 'b.mp4'

    def test_ignored_link_not_matched(self, tmp_path):
        root = tmp_path / 'media'
        root.mkdir()
        (root / 'a.mp4').write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        add_link(repo, H1, 'a.mp4', size=100, status='ignored')
        repo.scan(str(root))
        assert repo.locate(H1)['reason'] == R_NO_MATCH


class TestLocate:
    def test_no_config(self, tmp_path):
        repo = make_repo(tmp_path)
        assert repo.locate(H1)['reason'] == R_NO_CONFIG

    def test_no_match(self, tmp_path):
        root = tmp_path / 'media'
        root.mkdir()
        (root / 'a.mp4').write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        repo.scan(str(root))
        assert repo.locate(H3)['reason'] == R_NO_MATCH

    def test_missing_reason(self, tmp_path):
        root = tmp_path / 'media'
        root.mkdir()
        f = root / 'a.mp4'
        f.write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        add_link(repo, H1, 'a.mp4', size=100)
        repo.scan(str(root))
        f.unlink()
        assert repo.locate(H1)['reason'] == R_MISSING

    def test_unsupported_format_has_download_url(self, tmp_path):
        root = tmp_path / 'media'
        root.mkdir()
        (root / 'a.mkv').write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        add_link(repo, H1, 'a.mkv', size=100)
        repo.scan(str(root))
        loc = repo.locate(H1)
        assert not loc['playable'] and loc['reason'] == R_UNSUPPORTED
        assert loc['download_url'].startswith('/media/')

    def test_unsafe_path_rejected(self, tmp_path):
        """rel_path 指向根目录外（人工改库/异常数据）必须被挡住。

        Windows 建 symlink 需要特权，直接往索引表插一条越界记录来测防穿越。
        """
        repo = make_repo(tmp_path)
        repo.set_config('media_dir', str(tmp_path / 'media'))
        with repo._connect() as con:
            con.execute(
                "INSERT INTO local_file(root,rel_path,name,stem,ext,size,mtime) "
                "VALUES(?,?,?,?,?,?,0)",
                (str(tmp_path / 'media'), '../outside.mp4', 'outside.mp4',
                 'outside', '.mp4', 100))
            fid = con.execute("SELECT id FROM local_file WHERE name='outside.mp4'").fetchone()['id']
        (tmp_path / 'outside.mp4').write_bytes(b'x' * 100)  # 目标真实存在，仅路径越界
        with repo._connect() as con:
            con.execute("INSERT INTO local_match(hash,file_id,method,matched_at) VALUES(?,?,?,?)",
                        ('H1', fid, 'manual', '2026-01-01T00:00:00+08:00'))
        assert repo.locate('H1')['reason'] == R_UNSAFE  # 匹配存在，但路径越界
        assert repo.path_for(fid) is None               # 播放接口同样拒绝越界路径


class TestLocalUidFilter:
    def test_both_sources_and_exclusions(self, tmp_path):
        """「有文件」= 反向匹配或链接匹配到本地文件，且文件还在；ignored 不算。"""
        root = tmp_path / 'media'
        root.mkdir()
        for name in ('甲剧-01.mp4', '乙剧-01.mp4', '丙剧-01.mp4', '丁剧-01.mp4'):
            (root / name).write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        add_link(repo, H1, '甲剧-01.mp4', size=100)                     # 链接匹配
        add_link(repo, H2, '丙剧-01.mp4', size=100, status='ignored')   # 忽略链接不算
        repo.scan(str(root))
        with repo._connect() as con:
            ids = {r['name']: r['id'] for r in con.execute(
                "SELECT id,name FROM local_file")}
            con.execute("INSERT INTO local_drama(file_id,matched_uid,method,status,matched_at) "
                        "VALUES(?,?,'exact','ok',?)", (ids['乙剧-01.mp4'], D1, '2026-01-01'))
            con.execute("UPDATE ed2k_link SET matched_uid=? WHERE hash=?", ('L1', H1))
            con.execute("UPDATE ed2k_link SET matched_uid=? WHERE hash=?", ('L2', H2))
            con.execute("INSERT INTO local_drama(file_id,matched_uid,method,status,matched_at) "
                        "VALUES(?,?,'exact','ok',?)", (ids['丁剧-01.mp4'], D2, '2026-01-01'))
            con.execute("UPDATE local_file SET missing=1 WHERE id=?",
                        (ids['丁剧-01.mp4'],))
        uids = repo.local_uids()
        assert uids == {'L1', D1}  # L2 ignored、D2 missing 都排除

    def test_empty(self, tmp_path):
        assert make_repo(tmp_path).local_uids() == set()


class TestManual:
    def test_clear_match(self, tmp_path):
        root = tmp_path / 'media'
        root.mkdir()
        (root / 'a.mp4').write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        add_link(repo, H1, 'a.mp4', size=100)
        repo.scan(str(root))
        assert repo.locate(H1)['playable']
        repo.clear_match(H1)
        assert repo.locate(H1)['reason'] == R_NO_MATCH


# ------------------------------ 反向匹配：本地文件 -> 剧 ------------------------------

D1 = 'uid-drama-1'
D2 = 'uid-drama-2'


def make_dramas_db(tmp_path, rows):
    """临时 dramas.db（load_dramas 只读打开，结构对齐真实库的查询字段）。"""
    db = tmp_path / 'dramas.db'
    con = sqlite3.connect(db)
    con.execute('CREATE TABLE dramas(uid TEXT, site TEXT, title TEXT, episode_count INTEGER)')
    con.executemany('INSERT INTO dramas VALUES(?,?,?,?)', rows)
    con.commit()
    con.close()
    return str(db)


def add_drama_file(repo, name):
    """绕过扫描直接插一条 local_file（用例只关心匹配逻辑，不关心磁盘）。"""
    with repo._connect() as con:
        con.execute(
            "INSERT INTO local_file(root,rel_path,name,stem,ext,size,mtime) "
            "VALUES(?,?,?,?,?,?,0)", ('r', name, name, name, '.mp4', 100))
        return con.execute("SELECT id FROM local_file WHERE name=?", (name,)).fetchone()['id']


class TestDramaMatch:
    def test_exact_binds_and_drama_items(self, tmp_path):
        db_path = make_dramas_db(tmp_path, [(D1, 'xduanju', '捉妖师', 40)])
        root = tmp_path / 'media'
        root.mkdir()
        (root / '捉妖师-01.mp4').write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        r = repo.scan(str(root), dramas_db=db_path)
        assert r['drama_matched']['bound'] == 1
        items = repo.drama_items(D1)
        assert len(items) == 1
        assert items[0]['name'] == '捉妖师-01.mp4'
        assert items[0]['episode'] == 1
        assert items[0]['match_status'] == 'local'
        loc = items[0]['local']
        assert loc['playable'] and loc['file_id'] > 0
        assert loc['play_url'].startswith('/media/')

    def test_contains_only_pending_not_shown(self, tmp_path):
        # contains(0.75) 远低于自动绑定门槛，只标 pending、详情页不展示
        db_path = make_dramas_db(tmp_path, [(D1, 'xduanju', '某剧全书合集版', 40)])
        repo = make_repo(tmp_path)
        add_drama_file(repo, '某剧-01.mp4')
        r = repo.match_dramas(db_path)
        assert r['bound'] == 0
        assert repo.drama_items(D1) == []
        with repo._connect() as con:
            st = con.execute("SELECT status FROM local_drama").fetchone()['status']
        assert st == 'pending'

    def test_no_title_no_match(self, tmp_path):
        db_path = make_dramas_db(tmp_path, [(D1, 'xduanju', '捉妖师', 40)])
        repo = make_repo(tmp_path)
        add_drama_file(repo, '12345.mp4')  # 纯数字拆不出剧名
        assert repo.match_dramas(db_path)['bound'] == 0
        assert repo.drama_items(D1) == []

    def test_missing_dramas_db_reports_error(self, tmp_path):
        repo = make_repo(tmp_path)
        add_drama_file(repo, '捉妖师-01.mp4')
        assert 'error' in repo.match_dramas(str(tmp_path / 'nope.db'))

    def test_manual_and_ignored_survive_rescan(self, tmp_path):
        db_path = make_dramas_db(tmp_path, [(D1, 'xduanju', '捉妖师', 40)])
        root = tmp_path / 'media'
        root.mkdir()
        (root / '捉妖师-01.mp4').write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        repo.scan(str(root), dramas_db=db_path)
        fid = repo.drama_items(D1)[0]['local']['file_id']
        repo.ignore_drama(fid)
        assert repo.drama_items(D1) == []
        repo.scan(str(root), dramas_db=db_path)  # 重扫：ignored 永不覆盖
        assert repo.drama_items(D1) == []

    def test_file_used_by_link_match_skipped(self, tmp_path):
        """同一文件已被 local_match（链接条目信息更全）占用时，反向匹配让位。"""
        db_path = make_dramas_db(tmp_path, [(D1, 'xduanju', '捉妖师', 40)])
        root = tmp_path / 'media'
        root.mkdir()
        (root / '捉妖师-01.mp4').write_bytes(b'x' * 100)
        repo = make_repo(tmp_path)
        add_link(repo, H1, 'www.98T.la@捉妖师-01.mp4', size=100)
        repo.scan(str(root), dramas_db=db_path)
        with repo._connect() as con:
            n = con.execute("SELECT COUNT(*) n FROM local_drama").fetchone()['n']
        assert n == 0  # 文件已归链接条目，不再生成虚拟条目
        assert repo.drama_items(D1) == []
