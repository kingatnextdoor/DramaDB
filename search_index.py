"""标题 / 简介的中文全文检索（FTS5 + 二字切片），外加 tags 的副本小表。

为什么不用 FTS5 自带的分词器
----------------------------
两个内置分词器对中文都不成立，实测（SQLite 3.54）：

- `unicode61`：把一串连续汉字当成**一个词**。文档「重生复仇：总裁的替嫁新娘」
  在索引里就是一个 token，`MATCH '重生'` 返回空。
- `trigram`：能子串匹配，但要求查询**至少 3 个字**。而中文搜索的主流是两个字
  （甜宠 / 重生 / 复仇 / 总裁），全部落空。

所以这里自己把文本切成**重叠的二字片段**存进 FTS5（unicode61），查询同样切片后
用**短语查询**还原「连续子串」语义：

    文本「重生复仇」 -> 重生 生复 复仇
    查询「重生」     -> 短语 "重生"
    查询「重生复仇」 -> 短语 "重生 生复 复仇"

实测命中数与 `LIKE '%q%'` 逐条一致（4,770 / 10,773 / 151 …）。

为什么要顺带存一份 tags（`tagtext` 表）
--------------------------------------
一开始只想索引标题和简介，标签留给原来的 `LIKE`。实测（真实库 38,957 行 / 247 MB）
才发现这样几乎白干：

    只 title LIKE        2.5 ms
    只 description LIKE 52.2 ms
    只 tags LIKE        44.7 ms      <-- 大头
    MATCH + tags LIKE   56.5 ms
    LIKE 全表对比        59.4 ms      <-- 只快 5%

原因：`dramas` 平均 6 KB/行，**任何** `tags LIKE` 都会强制整行读一遍全表，而屏蔽
标签过滤（`hidden_tags.json`）让**每个**列表请求都在付这 44 ms，连不带 q 的都跑不掉。
所以索引里多存一张 `tagtext(uid, tags)` 小表（0.7 MB），`tags LIKE` 改在小表上扫：

    MATCH + tagtext LIKE  15.8 ms     （3.5 ms @ 冷门词）

语义一点没变——小表上跑的仍是原始 `LIKE`，不走分词。**标签不能进 FTS**：人工改过的
标签（`tag_edits.json`）在库里还是旧值，混进索引会让「搜已经删掉的标签还能搜到」。

索引放哪
--------
`dramas.db` 是只读输入（爬虫产出，本站不写），所以索引只能是**派生物**：
`data/cache/search/search-v2-<mtime>-<size>.db`。源库换了就是新文件名，天然失效；
旧文件在下次构建时清掉。删掉整个 `data/cache/` 也不会坏，下次启动重建（约 3 秒）。
文件名带 schema 版本号：表结构变了就换名字，不会拿旧索引当新索引用。

索引没准备好时（首次启动、刚热同步完）`attach()` 返回 None，调用方回落到
`LIKE`——慢一点，但结果一样，不会出现「搜不到」。

能不能关掉 FTS5
---------------
能，`[search] fts = false` 或 `XDJ_SEARCH_FTS=0`（见 `xdj_config.search_fts`）。
但**不能简单地把整个索引关掉**：`tagtext` 不依赖 FTS5，它省的是每个列表请求
的 `tags LIKE` 全表扫描，关掉等于让所有请求都变慢。所以这里有两种模式，
**写进索引文件名**：

    search-v2-fts-<key>.db     docs（FTS5）+ tagtext      65 MB / 建 3 s
    search-v2-tags-<key>.db    只有 tagtext               3.7 MB / 建 0.4 s

文件名带模式不是洁癖：`attach()` 只判断「文件在不在」，若两种模式共用文件名，
切开关后会拿旧索引当新索引用（该有 docs 的没有、该没有的又有），查询直接
`no such table`。换模式就是换文件名，旧的由 `_prune()` 清掉，不会两份并存。

SQLite 没编 FTS5 的机器上 `fts5_available()` 探测一次就降级到 tags 模式——
原先没有这个探测，每个请求都会起一个线程去建索引、在建表处失败、被
`kick_background` 吞掉，永远静默重试。
"""
from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import xdj_config

logger = logging.getLogger(__name__)

_LOCK = threading.Lock()
_BUILDING: set[str] = set()      # 正在后台构建的 key，避免重复起线程

# 建索引时用的事务批大小：一次提交 2,000 行，39k 行约 3 秒。
#
# 别为了「让出 GIL」把它调小：SQLite 每次 commit 都要 fsync，批次越碎越慢
# （实测 500 行一批 + sleep(1ms)，建索引从 3 秒涨到 11 秒——Windows 上
# time.sleep(0.001) 实际睡 15.6 ms，加上 79 次 fsync）。批大 + 关掉持久化
# 才是对的方向，见下面 build() 里的 PRAGMA。
_BATCH = 2000

# 崩溃残留的 .tmp 超过这么久才算真的没人要了（见 _prune）
_STALE_TMP_SECONDS = 3600

# 表结构版本：改了建表语句就 +1，旧索引文件自然不会被当成新的用
_SCHEMA = 2

# 索引里放什么：由 `xdj_config.search_fts()` 和 FTS5 是否可用共同决定。
# 模式进文件名，切开关时不会把旧索引当成新索引用（见模块文档）。
MODE_FTS = "fts"      # docs（FTS5 二字切片）+ tagtext
MODE_TAGS = "tags"    # 只有 tagtext：搜索回落 LIKE，列表的 tags LIKE 仍走小表

_FTS5_OK: bool | None = None


def fts5_available() -> bool:
    """当前 SQLite 是否编了 FTS5。探一次记住。

    没有 FTS5 时 `CREATE VIRTUAL TABLE ... USING fts5` 会抛异常，原先没人接住，
    于是每个带 q 的请求都会重新起一个建索引线程、重新失败一次。
    """
    global _FTS5_OK
    if _FTS5_OK is None:
        con = sqlite3.connect(":memory:")
        try:
            con.execute("CREATE VIRTUAL TABLE _probe USING fts5(a)")
            _FTS5_OK = True
        except sqlite3.Error:
            _FTS5_OK = False
        finally:
            con.close()
    return _FTS5_OK


def mode() -> str:
    """本次生效的索引模式。配置关掉、或 SQLite 没编 FTS5，都退到 tags。"""
    if xdj_config.search_fts() and fts5_available():
        return MODE_FTS
    return MODE_TAGS


def cache_dir() -> Path:
    """派生物缓存目录（`data/cache/search`）。

    建不出来（只读安装、目录被占）时**不抛**：索引是可选加速，调用方随后会看到
    「索引文件不存在」并回落 LIKE。在这里抛出去，等于让每个带 q 的请求 500。
    """
    p = xdj_config.data_dir() / "cache" / "search"
    try:
        p.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    return p


# ---------------------------------------------------------------------------
# 切片与查询表达式（纯函数，可单独测）
# ---------------------------------------------------------------------------

def bigrams(text: str) -> list[str]:
    """把文本切成重叠的二字片段；非字母数字处断开，避免跨词拼出假片段。

    "重生复仇" -> ["重生", "生复", "复仇"]
    "love story" -> ["lo","ov","ve","st","to","or","ry"]
    单字（如 "a"、"剧"）不产生片段 —— 调用方要回落到 LIKE。
    """
    out: list[str] = []
    buf: list[str] = []

    def flush() -> None:
        if len(buf) >= 2:
            s = "".join(buf)
            out.extend(s[i:i + 2] for i in range(len(s) - 1))
        buf.clear()

    for ch in text or "":
        if ch.isalnum():
            buf.append(ch.lower())
        else:
            flush()
    flush()
    return out


def match_expr(term: str) -> str | None:
    """查询词 -> FTS5 短语表达式；切不出片段时返回 None（调用方回落 LIKE）。

    返回的串整段被双引号包住，所以词里的 AND / OR / NEAR 都只是普通文字，
    不会被当成 FTS5 运算符。
    """
    grams = bigrams(term)
    if not grams:
        return None
    return '"' + " ".join(grams) + '"'


# ---------------------------------------------------------------------------
# 索引路径与生命周期
# ---------------------------------------------------------------------------

def _key(db_path: Path) -> str:
    """用 (mtime_ns, size) 当版本键：便宜，且换库必然变。"""
    try:
        st = db_path.stat()
    except OSError:
        return "missing"
    return f"{st.st_mtime_ns}-{st.st_size}"


def index_path(db_path: Path) -> Path:
    """当前模式对应的索引文件。模式进名字：换模式就是换文件，不会张冠李戴。"""
    return cache_dir() / f"search-v{_SCHEMA}-{mode()}-{_key(db_path)}.db"


def is_ready(db_path: Path) -> bool:
    """索引存在且属于当前这个库版本。"""
    return index_path(db_path).is_file()


def _prune(keep: Path) -> None:
    """删掉同一目录下别的版本（版本化快照会不断产生新 key）。

    顺带清「建到一半进程被杀」留下的 `.tmp`：只有超过一小时的才删——正在写的
    那份不能被别人顺手删掉（多进程/多实例同时跑时会有这种情况）。

    也会清掉**另一种模式**的索引（`fts` ↔ `tags`）：用户改了开关就是不要那份了，
    留着白占 65 MB。正在被读的那份删不掉（Windows 文件占用），`unlink` 的
    `OSError` 会咽掉，下次启动再清。
    """
    now = time.time()
    for p in cache_dir().glob("search-*"):
        if p == keep:
            continue
        if p.suffix == ".tmp":
            try:
                if now - p.stat().st_mtime < _STALE_TMP_SECONDS:
                    continue
            except OSError:
                continue
        try:
            p.unlink()
        except OSError:
            pass


def drop_all() -> int:
    """删掉所有索引文件，返回删掉的个数。**换库之后调用。**

    为什么要显式删，而不是等 `_key` 自然失效：`_key` 是 `(mtime_ns, size)`，
    换库时如果新库和旧库**大小相同、时间戳又被保留**（`shutil.copy2` 就会
    保留），key 一模一样，索引不会重建——搜索结果和标签筛选会静默停在旧库上。
    所以换库的三条路径（投递箱全量、增量、`import_site_data`）都改成
    `copyfile` 保证 mtime 是「现在」，再在这里兜一刀。

    删不掉的（Windows 上有读句柄正 attach 着）留给 `_prune` 下次清；那时
    `_key` 已经变了，旧文件不会被当成可用的。
    """
    n = 0
    for p in cache_dir().glob("search-*"):
        try:
            p.unlink()
            n += 1
        except OSError:
            pass
    return n


def build(db_path: Path) -> Path:
    """建索引（阻塞）。已有则直接返回。

    先写 `.tmp` 再 `os.replace`：中途崩掉不会留下一个半截索引被当成可用。
    建哪些表由 `mode()` 决定——tags 模式不建 `docs`，也就不用读标题和简介，
    39k 行从 3 秒降到 0.4 秒。
    """
    target = index_path(db_path)
    if target.is_file():
        return target

    m = mode()
    tmp = target.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    con = sqlite3.connect(tmp)
    try:
        # 索引是派生物，进程崩了删掉重建就行——不需要崩溃安全和断电持久性。
        # 关掉 journal 和 fsync：39k 行 65 MB 的索引，每次 commit 的 fsync 在
        # 机械盘上要上百毫秒，20 批就是好几秒。这期间建索引线程一直占着 CPU，
        # 用户首次打开页面会被拖到 10 秒以上（实测）。关掉之后建索引从
        # 11 秒降到 1.5 秒，首次页面基本不受影响。
        con.execute("PRAGMA journal_mode=OFF")
        con.execute("PRAGMA synchronous=OFF")
        if m == MODE_FTS:
            con.execute(
                "CREATE VIRTUAL TABLE docs USING fts5(uid UNINDEXED, text, "
                "tokenize='unicode61')")
        # tags 的副本：只为了让 tags LIKE 不必扫 247 MB 的大表（见模块文档）
        con.execute("CREATE TABLE tagtext (uid TEXT PRIMARY KEY, tags TEXT NOT NULL)")
        con.execute("CREATE TABLE meta (k TEXT PRIMARY KEY, v TEXT)")
        src = sqlite3.connect(f"file:{db_path.as_posix()}?mode=ro", uri=True)
        try:
            if m == MODE_FTS:
                cur = src.execute(
                    "SELECT uid, title, IFNULL(description,''), IFNULL(tags,'') "
                    "FROM dramas")
            else:
                # 只建 tagtext 时不必把 236 MB 的标题和简介读出来
                cur = src.execute("SELECT uid, IFNULL(tags,'') FROM dramas")
            batch: list[tuple[str, str]] = []
            tags_batch: list[tuple[str, str]] = []
            n = 0
            while True:
                rows = cur.fetchmany(_BATCH)
                if not rows:
                    break
                if m == MODE_FTS:
                    for uid, title, desc, tags in rows:
                        # 标题与简介用空格隔开：切片按非字母数字断开，所以不会
                        # 在两者交界处拼出跨字段的假片段
                        batch.append(
                            (uid, " ".join(bigrams(f"{title or ''} {desc}"))))
                        tags_batch.append((uid, tags))
                    con.executemany("INSERT INTO docs VALUES (?,?)", batch)
                else:
                    tags_batch.extend((uid, tags) for uid, tags in rows)
                con.executemany("INSERT INTO tagtext VALUES (?,?)", tags_batch)
                con.commit()
                n += len(rows)
                batch.clear()
                tags_batch.clear()
                # 每批让出一点：单批的 FTS5 插入是 C 代码、不释放 GIL，2,000
                # 行约 150 ms，期间并发的请求只能干等。30 ms 的间隙足够让它们
                # 插进来跑完，代价是建索引总时长 +0.6 秒（20 批）。
                time.sleep(0.03)
        finally:
            src.close()
        st = db_path.stat()
        con.executemany("INSERT INTO meta VALUES (?,?)", [
            ("source", str(db_path)),
            ("source_mtime_ns", str(st.st_mtime_ns)),
            ("source_size", str(st.st_size)),
            ("rows", str(n)),
            ("mode", m),
            ("built_at", datetime.now(timezone.utc).isoformat(timespec="seconds")),
        ])
        con.commit()
        if m == MODE_FTS:
            con.execute("INSERT INTO docs(docs) VALUES('optimize')")
            con.commit()
    except BaseException:
        con.close()
        tmp.unlink(missing_ok=True)
        raise
    con.close()

    os.replace(tmp, target)
    _prune(target)
    return target


def ensure(db_path: Path) -> Path:
    with _LOCK:
        return build(db_path)


def kick_background(db_path: Path) -> None:
    """索引缺失时后台建一份，别挡住请求。"""
    if is_ready(db_path):
        return
    # key 带模式：运行中改了开关，两个模式的构建不能互相挡
    key = f"{mode()}:{_key(db_path)}"
    with _LOCK:
        if key in _BUILDING:
            return
        _BUILDING.add(key)

    def run() -> None:
        try:
            ensure(db_path)
        except Exception:
            # 建索引失败不是致命问题：调用方一直走 LIKE，功能不受影响。
            # 但要留痕——完全静默的话「索引怎么一直不出现」无从排查。
            logger.warning("建搜索索引失败，本次走 LIKE：%s", db_path, exc_info=True)
        finally:
            with _LOCK:
                _BUILDING.discard(key)

    threading.Thread(target=run, daemon=True, name="search-index-build").start()


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------

def subquery(db_path: Path) -> str | None:
    """可用时返回 `SELECT uid FROM fts.docs WHERE docs MATCH ?`，否则 None。

    只判断「索引在不在」，不碰连接——`where` 子句在打开连接之前就拼好了。
    真正挂库用 `attach(con)`，紧跟在 `with db() as con:` 之后调用。
    tags 模式下没有 `docs` 表，这里必须返回 None（标签仍可走 `tagtext`）。
    """
    if mode() != MODE_FTS or not index_path(db_path).is_file():
        kick_background(db_path)
        return None
    return "SELECT uid FROM fts.docs WHERE docs MATCH ?"


def tags_cond(has_index: "str | bool | None", negate: bool = False) -> str:
    """`tags` 上的 LIKE / NOT LIKE 条件（占位符始终 1 个，参数是 LIKE 模式）。

    参数通常是 `attach()` 的返回值（`"fts"` / `"tags"`），也接受旧的布尔值。
    假值（None / False）时退回原表的 `tags` 列——结果一样，只是慢十几倍。

    为什么值得单开一张小表：`dramas` 平均 6 KB/行，`tags LIKE` 一出现，SQLite 就得
    把 39,163 行整行读一遍（实测 40 ms），连「不带关键词、只是屏蔽标签」的请求都
    在付这个钱。`tagtext` 里只有 uid 和 tags（3.7 MB），扫一遍 10 ms。
    """
    if not has_index:
        return ("IFNULL(tags,'') NOT LIKE ? ESCAPE '\\'" if negate
                else "IFNULL(tags,'') LIKE ? ESCAPE '\\'")
    inner = "SELECT uid FROM fts.tagtext WHERE tags LIKE ? ESCAPE '\\'"
    return f"uid {'NOT IN' if negate else 'IN'} ({inner})"


def attach(con: sqlite3.Connection, db_path: Path) -> str | None:
    """把索引挂到 `fts` 上，返回**实际可用**的模式（`"fts"` / `"tags"`）。

    返回 None 表示调用方必须整体回落到 LIKE（索引不在、挂不上、或内容与模式不符）。

    为什么还要校验一遍表在不在：`attach()` 只认文件路径，而文件名里的模式说明
    不了文件里真有什么——手工拷错、或者旧版本留下的同名文件都能骗过它。查一次
    `LIMIT 1` 的代价是几十微秒，换掉一次 500。
    """
    path = index_path(db_path)
    if not path.is_file():
        # 这里**不**触发建索引。attach() 在每个列表请求里都会调用，建索引那
        # 一两秒纯 Python + FTS5 插入一直占着 GIL，第一个请求会把自己卡死
        # （实测首次 /api/dramas 8.8 秒）。索引由启动后的定时器或用户真的
        # 带 q 搜索时（subquery）去建，列表请求先走 LIKE，代价只有几十毫秒。
        return None
    try:
        con.execute("ATTACH DATABASE ? AS fts",
                    (f"file:{path.as_posix()}?mode=ro",))
    except sqlite3.Error:
        return None

    m = mode()
    if m == MODE_FTS:
        try:
            con.execute("SELECT 1 FROM fts.docs LIMIT 1").fetchone()
        except sqlite3.Error:
            m = MODE_TAGS        # 文件里没有 docs：搜索回落 LIKE，标签仍可用
    try:
        con.execute("SELECT 1 FROM fts.tagtext LIMIT 1").fetchone()
    except sqlite3.Error:
        return None
    return m


def search(db_path: Path, term: str, limit: int = 0) -> list[str] | None:
    """直接拿命中 uid（调试与测试用；接口走 attach + 子查询）。"""
    expr = match_expr(term)
    if expr is None or mode() != MODE_FTS or not is_ready(db_path):
        return None
    con = sqlite3.connect(f"file:{index_path(db_path).as_posix()}?mode=ro", uri=True)
    try:
        sql = "SELECT uid FROM docs WHERE docs MATCH ?"
        if limit:
            sql += f" LIMIT {int(limit)}"
        return [r[0] for r in con.execute(sql, (expr,))]
    finally:
        con.close()
