#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ED2K 链接库：一张表存链接，一张表存「谁在什么时候导的」。

移植自 hgdb 项目的 hgdb/ed2kdb.py，按本项目需求调整：

- 数据库独立为 data/user/ed2k.sqlite3 —— 链接是本站人工整理的数据，
  剧库重新导入也绝不触碰它；
- schema 自带匹配列（matched_uid / match_status / candidates 等），
  匹配引擎（后续步骤）直接 UPDATE 这些列，导入层永远不碰它们；
- 导入语义是 UPSERT 而不是「清空重灌」：新链接插入，已有链接只刷新
  last_seen_at 并清 stale 标记 —— 支持后期反复追加新的 ED2K 清单；
- 单个来源文件重导时，该来源里消失的链接标 stale=1（不删除，
  人工确认后才清理 —— 可能只是换了个清单文件）。

两张表
------
ed2k_batch  一次导入一行：文件名、行数、新增 / 重复 / 无效各多少，历史可追溯
ed2k_link   一条链接一行，`hash` 唯一 —— 重复导入同一链接不会产生重复记录

线程安全：后续 api.py 的写端点会在线程池里调用，用一把锁把「建表 / 写」串起来。
"""
import json
import threading
from datetime import datetime
from pathlib import Path

from ed2k import MAX_LINKS, parse_links, title_keywords
import xdj_config

DEFAULT_DB = xdj_config.ed2k_db()
PAGE_SIZE = 50
MAX_PAGE_SIZE = 500

# 列表接口返回的字段（不含自增 id：对前端来说 hash 才是主键）
LINK_FIELDS = ('hash', 'name', 'title', 'episode', 'episode_label',
               'size', 'url', 'batch_id', 'source_file', 'created_at',
               'last_seen_at', 'stale', 'matched_uid', 'match_status',
               'match_method', 'match_score', 'candidates', 'note')

BATCH_FIELDS = ('id', 'filename', 'size_bytes', 'lines', 'parsed', 'inserted',
                'duplicated', 'invalid', 'ignored', 'created_at')

SCHEMA = """
CREATE TABLE IF NOT EXISTS ed2k_batch (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    filename    TEXT    NOT NULL DEFAULT '',
    size_bytes  BIGINT  NOT NULL DEFAULT 0,
    lines       INTEGER NOT NULL DEFAULT 0,
    parsed      INTEGER NOT NULL DEFAULT 0,
    inserted    INTEGER NOT NULL DEFAULT 0,
    duplicated  INTEGER NOT NULL DEFAULT 0,
    invalid     INTEGER NOT NULL DEFAULT 0,
    ignored     INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL
);

-- hash 唯一：ed2k 的天然主键，重复导入幂等
CREATE TABLE IF NOT EXISTS ed2k_link (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    hash          TEXT   NOT NULL UNIQUE,      -- 32 位大写 MD4
    name          TEXT   NOT NULL,             -- 原始文件名
    title         TEXT   NOT NULL DEFAULT '',  -- 拆出来的剧名，按剧聚合的依据
    episode       INTEGER,                     -- 起始集号，拆不出来为 NULL
    episode_label TEXT   NOT NULL DEFAULT '',  -- 原始集数标记：01 / 010 / 01-10
    size          BIGINT NOT NULL DEFAULT 0,
    url           TEXT   NOT NULL,
    batch_id      BIGINT,                      -- 首次导入的批次
    source_file   TEXT   NOT NULL DEFAULT '',
    created_at    TEXT   NOT NULL,             -- 首次入库时间
    last_seen_at  TEXT   NOT NULL,             -- 最近一次在来源里出现的时间
    stale         INTEGER NOT NULL DEFAULT 0,  -- 来源文件里已消失（未删除，人工确认）
    -- ↓ 匹配引擎专用列，导入层不写。match_status：
    --   pending(未跑) / matched / ambiguous / unmatched / ignored
    matched_uid   TEXT,
    match_status  TEXT   NOT NULL DEFAULT 'pending',
    match_method  TEXT   NOT NULL DEFAULT '',  -- exact/contains/fuzzy/compound/manual/auto/none
    match_score   REAL,
    candidates    TEXT,                        -- JSON [{uid,title,score,ep}]
    note          TEXT   NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_ed2k_link_title ON ed2k_link(title);
CREATE INDEX IF NOT EXISTS idx_ed2k_link_batch ON ed2k_link(batch_id);
CREATE INDEX IF NOT EXISTS idx_ed2k_link_status ON ed2k_link(match_status);
"""


def _now():
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _like(text):
    """把用户输入包成 LIKE 模式，转义 % 和 _（否则输入一个 % 就命中全库）。"""
    escaped = text.replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')
    return '%' + escaped + '%'


class Ed2kRepo:
    """ED2K 链接库的唯一读写入口。"""

    def __init__(self, db_path=DEFAULT_DB):
        self.db_path = Path(db_path)
        self._lock = threading.Lock()
        self._schema_ready = False

    # ---------- 基础设施 ----------

    def _connect(self):
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        import sqlite3
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        if not self._schema_ready:
            conn.executescript(SCHEMA)
            conn.commit()
            self._schema_ready = True
        return conn

    def exists(self):
        return self.db_path.is_file()

    # ---------- 写 ----------

    def import_text(self, text, filename='', size_bytes=0):
        """解析并导入一段文本，返回本次导入的统计。

        UPSERT 语义：
        - 新链接：插入，记 batch_id / source_file / created_at；
        - 已有链接：只刷 last_seen_at、清 stale，不覆盖首次来源信息；
        - 本次来源文件里已消失的旧链接（source_file 相同）：标 stale=1。
        """
        parsed = parse_links(text)
        if not parsed['links']:
            raise ValueError('文件里没有找到合法的 ed2k 链接')
        if len(parsed['links']) > MAX_LINKS:
            raise ValueError('单次最多导入 %d 条链接，本次 %d 条'
                             % (MAX_LINKS, len(parsed['links'])))

        links = parsed['links']
        now = _now()
        filename = (filename or '')[:200]
        seen_hashes = {row['hash'] for row in links}

        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        'INSERT INTO ed2k_batch '
                        '(filename, size_bytes, lines, parsed, inserted, '
                        ' duplicated, invalid, ignored, created_at) '
                        'VALUES (?, ?, ?, ?, 0, 0, ?, ?, ?)',
                        (filename, int(size_bytes), parsed['lines'], len(links),
                         parsed['invalid'], parsed['ignored'], now))
                    batch_id = cur.lastrowid

                    inserted = 0
                    for row in links:
                        cur = conn.execute(
                            'INSERT OR IGNORE INTO ed2k_link '
                            '(hash, name, title, episode, episode_label, size, url, '
                            ' batch_id, source_file, created_at, last_seen_at) '
                            'VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                            (row['hash'], row['name'], row['title'], row['episode'],
                             row['episode_label'], row['size'], row['url'],
                             batch_id, filename, now, now))
                        if cur.rowcount:
                            inserted += 1
                        else:
                            # 已存在：刷新 last_seen_at、清 stale，保留首次来源
                            conn.execute(
                                'UPDATE ed2k_link SET last_seen_at = ?, stale = 0 '
                                'WHERE hash = ?', (now, row['hash']))

                    # 本次来源文件里消失的旧链接 → 标 stale（不删除）
                    conn.execute(
                        'UPDATE ed2k_link SET stale = 1 '
                        'WHERE source_file = ? AND hash NOT IN (%s)'
                        % ','.join('?' * len(seen_hashes)),
                        (filename, *seen_hashes))

                    duplicated = len(links) - inserted
                    conn.execute(
                        'UPDATE ed2k_batch SET inserted = ?, duplicated = ? WHERE id = ?',
                        (inserted, duplicated, batch_id))
            finally:
                conn.close()

        return {
            'ok': True,
            'batch_id': batch_id,
            'filename': filename,
            'lines': parsed['lines'],
            'parsed': len(links),
            'inserted': inserted,
            'duplicated': duplicated + parsed['repeated'],
            'invalid': parsed['invalid'],
            'ignored': parsed['ignored'],
            'stale_refreshed': True,
            'total': self.stats()['total'],
        }

    def delete_link(self, digest):
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute('DELETE FROM ed2k_link WHERE hash = ?',
                                       (digest.upper(),))
                    return cur.rowcount
            finally:
                conn.close()

    def delete_batch(self, batch_id):
        """整批撤销：返回删掉的链接条数（批次记录保留，免得历史凭空少一行）。"""
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute('DELETE FROM ed2k_link WHERE batch_id = ?',
                                       (int(batch_id),))
                    return cur.rowcount
            finally:
                conn.close()

    def clear(self):
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute('DELETE FROM ed2k_link')
                    conn.execute('DELETE FROM ed2k_batch')
                    return cur.rowcount
            finally:
                conn.close()

    # ---------- 匹配列（匹配引擎专用，导入层不碰）----------

    def links_for_match(self):
        """匹配引擎的输入：[(hash, title, match_status, match_method, stale)]。

        match_status=ignored 或 match_method=manual 的行由调用方跳过 —— 人工
        决策（忽略/手工关联）永远不被自动匹配覆盖。
        """
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    'SELECT hash, title, match_status, match_method, stale '
                    'FROM ed2k_link').fetchall()
            finally:
                conn.close()
        return [tuple(r) for r in rows]

    def search_for_drama(self, uid, drama_title, limit=300):
        """详情页「这部剧的 ED2K 资源」。两级查找：

        1) 绑定命中：matched_uid 指向该剧，或 candidates JSON 里含该剧
           （跨站同名剧靠 candidates 带上，两边详情页都能看到资源）；
        2) 绑定为空时按剧名关键词逐档降级 LIKE（ed2k.title_keywords，
           与 hgdb 的 search_by_title 同思路），命中最多的一档即返回。
        """
        fields = ", ".join(LINK_FIELDS)
        order = " ORDER BY title COLLATE NOCASE, COALESCE(episode, 0), name "
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    f"SELECT {fields} FROM ed2k_link "
                    "WHERE matched_uid = ? OR candidates LIKE ?"
                    + order + "LIMIT ?",
                    (uid, '%"uid":"' + uid + '"%', limit)).fetchall()
                items = [dict(r) for r in rows]
                keyword, matched_by = "", ("绑定匹配" if items else "")
                if not items:
                    for kw, label in title_keywords(drama_title):
                        pattern = _like(kw)
                        rows = conn.execute(
                            f"SELECT {fields} FROM ed2k_link "
                            "WHERE title LIKE ? ESCAPE '\\' "
                            "OR name LIKE ? ESCAPE '\\'"
                            + order + "LIMIT ?", (pattern, pattern, limit)).fetchall()
                        if rows:
                            items = [dict(r) for r in rows]
                            keyword, matched_by = kw, f"按{label}匹配"
                            break
                    if not items:
                        kws = title_keywords(drama_title)
                        keyword = kws[0][0] if kws else (drama_title or "")
                return {"keyword": keyword, "matched_by": matched_by,
                        "total": len(items),
                        "bytes": sum(i["size"] for i in items),
                        "items": items}
            finally:
                conn.close()

    def set_match(self, digest, *, status, uid=None, method='', score=None,
                  candidates=None, note=None):
        """写单条链接的匹配结果。candidates 传 list（自动转 JSON）。"""
        assert status in ('pending', 'matched', 'ambiguous', 'unmatched', 'ignored')
        payload = [status, uid, method, score,
                   # 紧凑序列化：search_for_drama 用 '%"uid":"..."' 的 LIKE 模式
                   # 回查跨站候选，带空格的默认分隔符会匹配不上
                   json.dumps(candidates, ensure_ascii=False,
                              separators=(",", ":")) if candidates else None,
                   note or '', digest.upper()]
        with self._lock:
            conn = self._connect()
            try:
                with conn:
                    cur = conn.execute(
                        'UPDATE ed2k_link SET match_status = ?, matched_uid = ?, '
                        'match_method = ?, match_score = ?, candidates = ?, note = ? '
                        'WHERE hash = ?', payload)
                    return cur.rowcount
            finally:
                conn.close()

    # ---------- 读 ----------

    def _where(self, q, status=None, stale=None):
        clauses, args = [], []
        text = (q or '').strip()
        if text:
            pattern = _like(text)
            clauses.append("(title LIKE ? ESCAPE '\\' OR name LIKE ? ESCAPE '\\' "
                           "OR hash LIKE ? ESCAPE '\\')")
            args.extend([pattern, pattern, pattern])
        if status:
            if status == 'auto':
                # 「自动匹配」筛选：绑定了最佳猜测但分数不够严格门槛的行
                clauses.append("match_status = 'matched' AND match_method = 'auto'")
            else:
                clauses.append('match_status = ?')
                args.append(status)
        if stale is not None:
            clauses.append('stale = ?')
            args.append(int(stale))
        where = ('WHERE ' + ' AND '.join(clauses)) if clauses else ''
        return where, args

    _ORDER = 'ORDER BY title COLLATE NOCASE, COALESCE(episode, 0), name'

    def list_links(self, q='', page=1, size=PAGE_SIZE, status=None, stale=None):
        """按剧名 / 集数排序的分页列表（管理表的默认视角）。"""
        size = min(size, MAX_PAGE_SIZE)
        where, args = self._where(q, status, stale)
        with self._lock:
            conn = self._connect()
            try:
                total = conn.execute(
                    'SELECT COUNT(*) AS c FROM ed2k_link ' + where, args).fetchone()['c']
                rows = conn.execute(
                    'SELECT ' + ', '.join(LINK_FIELDS) + ' FROM ed2k_link ' + where
                    + ' ' + self._ORDER + ' LIMIT ? OFFSET ?',
                    (*args, size, (page - 1) * size)).fetchall()
            finally:
                conn.close()
        return {
            'total': total,
            'page': page,
            'size': size,
            'pages': (total + size - 1) // size,
            'items': [dict(r) for r in rows],
        }

    def title_groups(self):
        """链接库按剧名分组的概览：组内条数、集号范围、总体积、匹配状态汇总。"""
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    'SELECT title, COUNT(*) AS files, MIN(episode) AS ep_min, '
                    'MAX(episode) AS ep_max, SUM(size) AS bytes, '
                    "SUM(match_status = 'matched') AS matched, "
                    "SUM(match_status = 'matched' AND match_method = 'auto') AS auto, "
                    "SUM(match_status = 'unmatched') AS unmatched, "
                    "SUM(match_status = 'ambiguous') AS ambiguous "
                    'FROM ed2k_link GROUP BY title '
                    'ORDER BY files DESC, title COLLATE NOCASE').fetchall()
            finally:
                conn.close()
        return [dict(r) for r in rows]

    def stats(self):
        """顶部统计：总条数、总体积、剧名数、匹配状态分布、最近导入时间。"""
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    'SELECT COUNT(*) AS total, COALESCE(SUM(size), 0) AS bytes, '
                    "COUNT(DISTINCT CASE WHEN title <> '' THEN title END) AS titles, "
                    'MAX(created_at) AS last_at, '
                    "SUM(match_status = 'pending') AS pending, "
                    "SUM(match_status = 'matched') AS matched, "
                    "SUM(match_status = 'matched' AND match_method = 'auto') AS auto, "
                    "SUM(match_status = 'ambiguous') AS ambiguous, "
                    "SUM(match_status = 'unmatched') AS unmatched, "
                    "SUM(match_status = 'ignored') AS ignored, "
                    'SUM(stale) AS stale '
                    'FROM ed2k_link').fetchone()
                batches = conn.execute(
                    'SELECT COUNT(*) AS c FROM ed2k_batch').fetchone()['c']
            finally:
                conn.close()
        return dict(row) | {'batches': batches}

    def batches(self, limit=10):
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    'SELECT ' + ', '.join(BATCH_FIELDS) + ' FROM ed2k_batch '
                    'ORDER BY id DESC LIMIT ?', (limit,)).fetchall()
            finally:
                conn.close()
        return [dict(r) for r in rows]

    def export_text(self, q='', status=None):
        """导出成可以直接喂给下载器的纯文本，一行一条。"""
        where, args = self._where(q, status)
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    'SELECT url FROM ed2k_link ' + where + ' ' + self._ORDER,
                    args).fetchall()
            finally:
                conn.close()
        return '\n'.join(r['url'] for r in rows)
