#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从真实剧库抽样，生成一份「脱敏演示包」（demo_package/）。

为什么要有这个工具
------------------
真实剧库不能直接拿去演示：里面有真实剧名、真实站点地址、真实封面图、
真实播放源。这个工具从真实库里挑一批「黄金样本」——结构最完整、字段最齐全
的那些——然后**只保留结构与统计特征**，把所有可识别内容整份重写：

    保留（结构性）              重写（内容性）
    ----------------------      ------------------------------
    站点数量与各站占比          站点名（真实站名 → 虚构站名）
    每部剧的集数、分集时长      剧名、简介、标签、作者、角标
    播放量、评分、发布时间      来源 URL、封面图（改为生成的 SVG）
    是否有推荐位、推荐图结构    ED2K 链接（文件名/hash/标题全部重造）
    表结构与行数关系            每集标题、video_id、播放地址（清空）

也就是说：演示包看起来和真实站一模一样（同样的版式、同样的筛选手感、
同样的数据密度），但**没有任何一条内容来自真实库**。

用法
----
    # 默认从本站快照与 ED2K 库抽，输出到项目根 demo_package/
    .venv/Scripts/python.exe tools/export_demo_package.py

    # 指定源与输出
    .venv/Scripts/python.exe tools/export_demo_package.py \\
        --db data/catalog/active/dramas.db --out demo_package

    # 导入并启动
    .venv/Scripts/python.exe import_site_data.py --source demo_package --media-mode copy

输出包是**可以直接提交到仓库**的：不含真实数据，也不含密钥。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parent.parent

# 真实站 → (虚构站名, 抽样条数, URL 里用的 ASCII 代号)
# 抽样条数按真实库各站占比缩放，让演示包的"站点分布"看起来和真的一样不均衡。
SITE_MAP = {
    "hub51":      ("星河短剧", 9, "xinghe"),
    "banana":     ("橘子短剧", 7, "juzi"),
    "wugua":      ("青山短剧", 6, "qingshan"),
    "xduanju":    ("长风短剧", 5, "changfeng"),
    "huangguoai": ("云朵短剧", 5, "yunduo"),
    "yeguo":      ("灯花短剧", 4, "denghua"),
    "huangdou":   ("南枝短剧", 4, "nanzhi"),
}

# 题材包：标题 / 标签 / 简介模板三者配套，保证「剧名像这个题材、标签也对得上」
# extras 只放与该题材不冲突的补充标签（否则会拼出「玄幻 + 美食」这种怪组合）
THEMES = [
    {
        "tags": ["都市", "甜宠"],
        "extras": ["治愈", "豪门", "成长"],
        "titles": ["闪婚老公是首富", "总裁的替嫁新娘", "隔壁先生有点甜", "先婚后爱", "我的老板是前男友", "婚后热恋"],
        "desc": [
            "一纸婚约把两个陌生人绑在同一屋檐下。她只想安稳过日子，他却步步紧逼。",
            "相亲当天认错人，她稀里糊涂领了证。婚后才发现，这位「普通人」名下有一整条街。",
            "公司新来的总监，正是三年前不告而别的那个人。这一次，他不再放手。",
        ],
    },
    {
        "tags": ["逆袭", "热血"],
        "extras": ["复仇", "成长", "豪门"],
        "titles": ["三年之期已到", "归来仍是少年", "从工地到巅峰", "我不当赘婿了", "逆风翻盘", "九位数的卡"],
        "desc": [
            "被逐出家门的第七年，他带着一纸合约回来了。当年看不起他的人，如今都要仰头说话。",
            "所有人都以为他是个没用的上门女婿。直到那通电话打进来，整个家族都安静了。",
            "从工地小工到行业顶端，他只用了一句话：我不认命。",
        ],
    },
    {
        "tags": ["古装", "宫斗"],
        "extras": ["复仇", "成长", "豪门"],
        "titles": ["长安小厨娘", "凤归朝", "冷宫皇后", "将军在上", "医妃惊华", "折枝记"],
        "desc": [
            "一道菜入了贵人的眼，小厨娘从此被卷进深宫。她不想争，可每一步都退无可退。",
            "冷宫三年，她学会了不动声色。再出来时，朝堂上已无人敢小看她。",
            "她是将军，也是棋子。这一局，她决定自己下。",
        ],
    },
    {
        "tags": ["悬疑", "推理"],
        "extras": ["复仇", "成长"],
        "titles": ["雾城迷案", "第七个证人", "午夜来电", "消失的邻居", "无声的证词", "第十三层"],
        "desc": [
            "连续七天，同一个号码在午夜零点打来。接起来，只有呼吸声。",
            "六个人证词一致，第七个人却什么都没说。真相往往藏在沉默里。",
            "整栋楼都说那个邻居从未存在过，可监控里明明有他的影子。",
        ],
    },
    {
        "tags": ["家庭", "亲情"],
        "extras": ["治愈", "年代", "乡村", "成长"],
        "titles": ["妈妈的旧毛衣", "归乡", "父亲的账本", "一碗阳春面", "老屋的灯", "灶台上的年"],
        "desc": [
            "整理遗物时，她翻出一件洗得发白的旧毛衣。袖口里缝着一张十年前的纸条。",
            "北漂十年，他终于回了趟老家。推开门，桌上还温着一碗面。",
            "父亲的账本记了三十年，最后一页写着：给女儿攒的。",
        ],
    },
    {
        "tags": ["玄幻", "奇幻"],
        "extras": ["成长", "治愈"],
        "titles": ["我在人间当判官", "九幽灯", "山海小妖", "借命人", "长安异闻录", "山神的新娘"],
        "desc": [
            "白天他是巷口修表的，夜里他是给亡魂断是非的判官。今夜来的这位，有点眼熟。",
            "灯灭之前，他能借你十年阳寿。代价是，你得替他做一件事。",
            "山海之间的小妖修行三百年，只为等一个人转世。",
        ],
    },
    {
        "tags": ["职场", "都市"],
        "extras": ["成长", "治愈", "豪门"],
        "titles": ["实习生的逆袭", "会议室里的春天", "加班到凌晨三点", "我的甲方是前任", "升职记", "三十岁的第一份工作"],
        "desc": [
            "入职第一天，她发现直属上司是昨天在电梯里被她怼过的人。",
            "所有人都在等这个项目黄掉，只有她一个人还在改第十七版方案。",
            "公司最年轻的合伙人，三年前还只是个被退过稿的实习生。",
        ],
    },
]

BADGES = ["热播", "高分", "推荐"]

# 演示用的"被屏蔽标签"：选一个只在少数几部剧上出现的，屏蔽效果看得见但不至于清空列表
HIDDEN_TAG = "复仇"

DDL = """
CREATE TABLE drama_channels (
    uid     TEXT NOT NULL,
    channel TEXT NOT NULL,
    PRIMARY KEY (uid, channel)
);
CREATE TABLE dramas (
    uid                TEXT PRIMARY KEY,
    site               TEXT NOT NULL,
    site_drama_id      TEXT NOT NULL,
    title              TEXT,
    url                TEXT,
    description        TEXT,
    category           TEXT,
    tags               TEXT,
    cover_local        TEXT,
    cover_url          TEXT,
    views_text         TEXT,
    views_count        INTEGER,
    score_text         TEXT,
    badge              TEXT,
    episode_count      INTEGER,
    episode_count_text TEXT,
    author             TEXT,
    publish_time       TEXT,
    language           TEXT,
    update_status_text TEXT,
    channels           TEXT,
    has_detail         INTEGER NOT NULL DEFAULT 0,
    site_extras        TEXT,
    UNIQUE (site, site_drama_id)
);
CREATE TABLE episodes (
    uid              TEXT NOT NULL,
    site             TEXT NOT NULL,
    seq              INTEGER,
    label            TEXT,
    title            TEXT,
    src              TEXT,
    duration_text    TEXT,
    duration_seconds INTEGER,
    video_id         TEXT,
    PRIMARY KEY (uid, seq)
);
CREATE TABLE merge_log (
    run_at        TEXT PRIMARY KEY,
    sites         TEXT,
    total_dramas  INTEGER,
    total_episodes INTEGER,
    mode          TEXT
);
CREATE TABLE related (
    src_uid           TEXT NOT NULL,
    seq               INTEGER NOT NULL,
    dst_uid           TEXT,
    dst_site          TEXT NOT NULL,
    dst_site_drama_id TEXT NOT NULL,
    title             TEXT,
    url               TEXT,
    PRIMARY KEY (src_uid, seq)
);
CREATE INDEX idx_dramas_site ON dramas (site);
CREATE INDEX idx_dramas_title ON dramas (title);
CREATE INDEX idx_episodes_uid ON episodes (uid);
CREATE INDEX idx_related_dst ON related (dst_uid);
CREATE INDEX idx_related_src ON related (src_uid);
"""


def _seed(text: str) -> random.Random:
    """同一个 uid 永远得到同一套虚构内容：可重复生成，diff 稳定。"""
    return random.Random(int(hashlib.md5(text.encode("utf-8")).hexdigest()[:12], 16))


def _fmt_views(n: int) -> str:
    if n >= 100_000_000:
        return f"{n / 100_000_000:.1f}亿"
    if n >= 10_000:
        return f"{n / 10_000:.1f}W"
    return f"{n}次"


# ---------------------------------------------------------------- 抽样


def pick_samples(con: sqlite3.Connection) -> list[dict]:
    """按站分层抽样：每站内按集数分桶轮转，保证长短剧都有，不是清一色大长篇。"""
    buckets = [(1, 10), (11, 30), (31, 60), (61, 10_000)]
    picked: list[dict] = []

    for real_site, (name, quota, url_key) in SITE_MAP.items():
        rows = con.execute(
            "SELECT uid, site_drama_id, episode_count, views_count, publish_time"
            " FROM dramas"
            " WHERE site = ? AND has_detail = 1"
            "   AND IFNULL(cover_local, '') <> ''"
            "   AND episode_count BETWEEN 6 AND 120",
            (real_site,),
        ).fetchall()
        if not rows:
            continue
        # 确定性打乱：同一份源库每次抽到同一批
        rows = sorted(rows, key=lambda r: hashlib.md5(r[0].encode()).hexdigest())
        by_bucket = {i: [] for i in range(len(buckets))}
        for r in rows:
            n = r[2] or 0
            for i, (lo, hi) in enumerate(buckets):
                if lo <= n <= hi:
                    by_bucket[i].append(r)
                    break
        take: list = []
        idx = 0
        while len(take) < quota:
            progressed = False
            for i in range(len(buckets)):
                if len(take) >= quota:
                    break
                if idx < len(by_bucket[i]):
                    take.append(by_bucket[i][idx])
                    progressed = True
            idx += 1
            if not progressed:
                break
        for r in take:
            picked.append({
                "real_uid": r[0],
                "site": name,
                "url_key": url_key,
                "real_id": str(r[1]),
                "episode_count": int(r[2] or 0),
                "views_count": int(r[3] or 0),
                "publish_time": r[4],
            })
    return picked


# ---------------------------------------------------------------- 内容重写


def assign_content(samples: list[dict]) -> None:
    """给每条样本配一套自洽的虚构内容（题材 → 剧名 → 标签 → 简介）。"""
    # 题材包按顺序轮流发，标题在包内确定性打乱，保证不重名
    queues: list[list[str]] = []
    for i, theme in enumerate(THEMES):
        titles = list(theme["titles"])
        random.Random(1000 + i).shuffle(titles)
        queues.append(titles)

    cursor = [0] * len(THEMES)
    for n, s in enumerate(samples):
        ti = n % len(THEMES)
        if cursor[ti] >= len(queues[ti]):
            ti = (ti + 1) % len(THEMES)
        title = queues[ti].pop()
        theme = THEMES[ti]
        rng = _seed(s["real_uid"])

        tags = list(theme["tags"])
        if rng.random() < 0.45:
            extras = theme["extras"]
            tags.append(extras[rng.randrange(len(extras))])

        # 播放量：真实库有几个站不提供（恒为 0），演示包里补一个合理值，
        # 否则卡片上会出现"0次"，排序也失去意义
        views = s["views_count"]
        if views < 10_000:
            views = rng.randint(30, 3200) * 1000
            s["views_count"] = views

        # 发布时间：真实库同样有几个站不给（NULL）。补一个近半年的日期，
        # 顺带让「新上架」（30 天内）这个筛选有东西可筛
        if not s["publish_time"]:
            days = rng.randint(3, 200)
            s["publish_time"] = (
                datetime.now() - timedelta(days=days)).strftime("%Y-%m-%d")

        seq = 10001 + n
        s.update({
            "uid": f"{s['site']}:{seq}",
            "site_drama_id": str(seq),
            "title": title,
            "tags": tags,
            "description": theme["desc"][n % len(theme["desc"])],
            "badge": BADGES[rng.randrange(len(BADGES))] if rng.random() < 0.5 else "",
            "score_text": f"{rng.uniform(7.8, 9.6):.1f}" if rng.random() < 0.6 else "",
            "author": "虚构工作室",
            "url": f"https://example.invalid/{s['url_key']}/{seq}",
            "cover_local": f"covers/sample/{seq}.svg",
        })


# ---------------------------------------------------------------- 写库


def build_db(path: Path, samples: list[dict]) -> dict:
    path.unlink(missing_ok=True)
    con = sqlite3.connect(path)
    stats = {"episodes": 0, "related": 0, "ed2k": 0}
    try:
        con.executescript(DDL)
        total_eps = 0

        for s in samples:
            rng = _seed(s["real_uid"] + ":meta")
            ep_n = s["episode_count"]
            total_eps += ep_n
            done = rng.random() < 0.55
            con.execute(
                "INSERT INTO dramas (uid, site, site_drama_id, title, url, description,"
                " category, tags, cover_local, cover_url, views_text, views_count,"
                " score_text, badge, episode_count, episode_count_text, author,"
                " publish_time, language, update_status_text, channels, has_detail,"
                " site_extras) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,1,'{}')",
                (
                    s["uid"], s["site"], s["site_drama_id"], s["title"], s["url"],
                    s["description"], "短剧",
                    json.dumps(s["tags"], ensure_ascii=False),
                    s["cover_local"], "",
                    _fmt_views(s["views_count"]), s["views_count"],
                    s["score_text"], s["badge"], ep_n, f"{ep_n}集",
                    s["author"], s["publish_time"], "普通话",
                    "完结" if done else f"更新至{ep_n}集",
                    "[]",
                ),
            )

            eps = []
            for k in range(1, ep_n + 1):
                dur = rng.randint(75, 165)
                eps.append((
                    s["uid"], s["site"], k, f"第{k}集", f"第{k}集",
                    None, f"{dur // 60}:{dur % 60:02d}", dur, None,
                ))
            con.executemany(
                "INSERT INTO episodes VALUES (?,?,?,?,?,?,?,?,?)", eps)
            stats["episodes"] += len(eps)

        # 推荐位：环形连边 + 确定性打乱，保证每部剧的「猜你喜欢」都不空
        order = list(samples)
        random.Random(7).shuffle(order)
        for i, s in enumerate(order):
            for k in range(1, 4):
                dst = order[(i + k * 3) % len(order)]
                if dst["uid"] == s["uid"]:
                    continue
                con.execute(
                    "INSERT OR REPLACE INTO related VALUES (?,?,?,?,?,?,?)",
                    (s["uid"], k - 1, dst["uid"], dst["site"],
                     dst["site_drama_id"], dst["title"], dst["url"]),
                )
                stats["related"] += 1

        # 频道表：黄果站那种"频道"结构的示意，留两条
        for s in samples[:4]:
            con.execute("INSERT INTO drama_channels VALUES (?, '推荐')", (s["uid"],))
            con.execute("INSERT INTO drama_channels VALUES (?, '精选')", (s["uid"],))

        con.execute(
            "INSERT INTO merge_log VALUES (?,?,?,?,?)",
            (datetime.now(timezone.utc).isoformat(timespec="seconds"),
             json.dumps({s["site"]: 1 for s in samples}, ensure_ascii=False),
             len(samples), total_eps, "full"),
        )
        con.commit()
    finally:
        con.close()
    return stats


def build_ed2k(path: Path, samples: list[dict], sizes: dict[str, list[int]]) -> int:
    """演示链接库：十几条已绑定链接 + 未入库/已忽略各一条，把筛选按钮喂满。"""
    sys_path = str(ROOT)
    import sys
    if sys_path not in sys.path:
        sys.path.insert(0, sys_path)
    import ed2kdb

    path.unlink(missing_ok=True)
    now = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    source = "demo-ed2k.txt"
    rng = random.Random(2026)
    rows = []
    # 只给一部分剧配链接（真实库里也是少数剧有资源），每部 1-3 条
    for s in samples[:12]:
        real_sizes = sizes.get(s["real_uid"]) or []
        for k in range(1, rng.randint(2, 4)):
            size = real_sizes[k - 1] if k - 1 < len(real_sizes) else rng.randint(38, 95) * 1_048_576
            name = f"{s['title']} 第{k:02d}集.mp4"
            h = hashlib.md5(f"{s['uid']}-{k}".encode()).hexdigest().upper()
            rows.append({
                "hash": h, "name": name, "title": s["title"], "episode": k,
                "episode_label": f"{k:02d}", "size": size, "uid": s["uid"],
                "status": "matched", "method": "exact", "score": 100.0,
                "candidates": None,
            })
    # 未入库 / 已忽略：让 ED2K 弹层的状态筛选有东西可筛
    for label, status in (("未收录剧集 第01集.mp4", "unmatched"),
                          ("重复版本 第01集.mp4", "ignored")):
        h = hashlib.md5(label.encode()).hexdigest().upper()
        rows.append({
            "hash": h, "name": label, "title": "未收录剧集", "episode": 1,
            "episode_label": "01", "size": rng.randint(30, 80) * 1_048_576,
            "uid": None, "status": status, "method": "none" if status == "unmatched" else "manual",
            "score": None, "candidates": None,
        })

    con = sqlite3.connect(path)
    try:
        con.executescript(ed2kdb.SCHEMA)
        con.execute(
            "INSERT INTO ed2k_batch (filename, size_bytes, lines, parsed, inserted,"
            " duplicated, invalid, ignored, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (source, 0, len(rows), len(rows), len(rows), 0, 0, 0, now))
        batch_id = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        for r in rows:
            url = f"ed2k://|file|{r['name']}|{r['size']}|{r['hash']}|/"
            con.execute(
                "INSERT INTO ed2k_link (hash, name, title, episode, episode_label,"
                " size, url, batch_id, source_file, created_at, last_seen_at, stale,"
                " matched_uid, match_status, match_method, match_score, candidates)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?,0,?,?,?,?,?)",
                (r["hash"], r["name"], r["title"], r["episode"], r["episode_label"],
                 r["size"], url, batch_id, source, now, now, r["uid"], r["status"],
                 r["method"], r["score"], r["candidates"]),
            )
        con.commit()
    finally:
        con.close()
    return len(rows)


# ---------------------------------------------------------------- 封面

PALETTES = [
    ("#1b2a4a", "#2f4b7c", "#ffd479"),
    ("#2b1b33", "#5b2a53", "#ffb4a2"),
    ("#12302a", "#1f5748", "#a8e6cf"),
    ("#2a2318", "#5c4a22", "#ffe08a"),
    ("#221b3a", "#41306b", "#c7b9ff"),
    ("#301a1a", "#6b2f2f", "#ffb3b3"),
]


def _cover_svg(title: str, site: str, seed_text: str) -> str:
    """3:4 竖版占位封面（与 .poster 的 aspect-ratio 一致，object-fit: cover 不裁切）。

    卡片的剧名、集数已经由 HTML 渲染，封面里只放"海报感"的排版：
    大字标题 + 站名 + 一行极淡的虚构标记，避免和卡片文字重复得太刺眼。
    """
    rng = _seed(seed_text)
    bg, bg2, accent = PALETTES[rng.randrange(len(PALETTES))]
    # 中文按字宽折行：一行最多 6 字，最多 3 行
    lines, cur = [], ""
    for ch in title:
        cur += ch
        if len(cur) >= 6:
            lines.append(cur)
            cur = ""
    if cur:
        lines.append(cur)
    lines = lines[:2]
    y0 = 262 - (len(lines) - 1) * 16
    title_tspans = "".join(
        f'<tspan x="150" y="{y0 + i * 36}">{escape(t)}</tspan>'
        for i, t in enumerate(lines))
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400" viewBox="0 0 300 400">
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="{bg}"/><stop offset="1" stop-color="{bg2}"/>
    </linearGradient>
  </defs>
  <rect width="300" height="400" fill="url(#g)"/>
  <circle cx="{rng.randint(30, 270)}" cy="{rng.randint(40, 150)}" r="{rng.randint(70, 110)}"
          fill="{accent}" opacity="0.13"/>
  <circle cx="{rng.randint(30, 270)}" cy="{rng.randint(110, 230)}" r="{rng.randint(28, 50)}"
          fill="{accent}" opacity="0.08"/>
  <path d="M0 320 Q150 282 300 320 L300 400 L0 400 Z" fill="#000" opacity="0.20"/>
  <circle cx="150" cy="132" r="40" fill="#000" opacity="0.20"/>
  <circle cx="150" cy="132" r="40" fill="none" stroke="{accent}" stroke-opacity="0.55" stroke-width="2"/>
  <path d="M140 116 L168 132 L140 148 Z" fill="#ffffff" opacity="0.85"/>
  <text text-anchor="middle" fill="#ffffff" font-size="27" font-weight="700"
        font-family="Microsoft YaHei, PingFang SC, sans-serif">{title_tspans}</text>
  <text x="150" y="352" text-anchor="middle" fill="{accent}" font-size="13"
        font-family="Microsoft YaHei, PingFang SC, sans-serif">{escape(site)}</text>
  <text x="150" y="374" text-anchor="middle" fill="#ffffff" opacity="0.30" font-size="10"
        font-family="Microsoft YaHei, PingFang SC, sans-serif">虚构演示封面</text>
</svg>
"""


def main() -> int:
    p = argparse.ArgumentParser(description="从真实剧库抽样生成脱敏演示包")
    p.add_argument("--db", default=str(ROOT / "data/catalog/active/dramas.db"),
                   help="源剧库（默认本站快照）")
    p.add_argument("--ed2k", default=str(ROOT / "data/user/ed2k.sqlite3"),
                   help="源 ED2K 库（只取文件大小做参考，可选）")
    p.add_argument("--out", default=str(ROOT / "demo_package"),
                   help="输出目录（默认项目根 demo_package/）")
    args = p.parse_args()

    src_db = Path(args.db)
    if not src_db.is_file():
        print(f"[错误] 找不到源剧库：{src_db}")
        print("       仓库已提交 demo_package/，可直接使用；本工具用于从真实库重新生成。")
        return 2

    out = Path(args.out).expanduser().resolve()
    (out / "covers" / "sample").mkdir(parents=True, exist_ok=True)
    for old in (out / "covers" / "sample").glob("*.svg"):
        old.unlink()

    con = sqlite3.connect(f"file:{src_db.as_posix()}?mode=ro", uri=True)
    try:
        samples = pick_samples(con)
    finally:
        con.close()
    if not samples:
        print("[错误] 源库里没有满足条件的样本（需 has_detail=1 + 有封面 + 有分集）")
        return 3

    assign_content(samples)

    # ED2K 文件大小：只借用真实大小让"文件大小"看起来合理，其余全部重造
    sizes: dict[str, list[int]] = {}
    ed2k_src = Path(args.ed2k)
    if ed2k_src.is_file():
        ec = sqlite3.connect(f"file:{ed2k_src.as_posix()}?mode=ro", uri=True)
        try:
            for s in samples:
                rows = ec.execute(
                    "SELECT size FROM ed2k_link WHERE matched_uid = ? AND size > 0"
                    " ORDER BY episode LIMIT 3", (s["real_uid"],)).fetchall()
                if rows:
                    sizes[s["real_uid"]] = [r[0] for r in rows]
        except sqlite3.Error:
            pass
        finally:
            ec.close()

    stats = build_db(out / "dramas.db", samples)
    # 被屏蔽的标签会把剧从列表里摘掉，所以收藏/标签编辑/ED2K 都从"可见剧"里挑，
    # 否则演示时点了「★ 收藏」却发现少一部，看着像 bug
    hidden_tag = HIDDEN_TAG
    visible = [s for s in samples if hidden_tag not in s["tags"]]
    n_links = build_ed2k(out / "ed2k.sqlite3", visible[:12], sizes)

    for s in samples:
        (out / "covers" / "sample" / f"{s['site_drama_id']}.svg").write_text(
            _cover_svg(s["title"], s["site"], s["uid"]), encoding="utf-8")

    stamp = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    favs = {s["uid"]: stamp for s in visible[:3]}
    (out / "favorites.json").write_text(json.dumps(favs, ensure_ascii=False), encoding="utf-8")
    # 屏蔽一个只出现在少数几部剧上的标签：既演示功能，又不会把列表清空
    (out / "hidden_tags.json").write_text(
        json.dumps({hidden_tag: stamp}, ensure_ascii=False), encoding="utf-8")
    edited = visible[0]
    (out / "tag_edits.json").write_text(
        json.dumps({edited["uid"]: edited["tags"] + ["人工校对"]}, ensure_ascii=False),
        encoding="utf-8")

    write_readme(out, samples, visible, stats, n_links, edited)

    print(f"[完成] 演示包已生成: {out}")
    print(f"  剧 {len(samples)} 部 / 分集 {stats['episodes']} 集 / 推荐 {stats['related']} 条 / ED2K {n_links} 条")
    for name in {s["site"] for s in samples}:
        n = sum(1 for s in samples if s["site"] == name)
        print(f"    {name}: {n} 部")
    print("下一步：")
    print(f'  .venv\\Scripts\\python.exe import_site_data.py --source "{out}" --media-mode copy')
    print("  start_site.bat")
    return 0


def write_readme(out: Path, samples: list[dict], visible: list[dict],
                 stats: dict, n_links: int, edited: dict) -> None:
    lines = [
        "# 演示数据包（demo_package）",
        "",
        "这是一份**可以直接用来演示/开发**的剧库数据包：版式、筛选手感、数据密度都",
        "和真实站一致，但**没有任何一条内容来自真实库**。",
        "",
        "## 它从哪来",
        "",
        "由 `tools/export_demo_package.py` 从真实剧库抽样生成。抽样只看**结构完整度**",
        "（有详情、有封面、有分集），然后整份重写文案：",
        "",
        "| 保留（真实库的统计特征） | 重写（全部虚构） |",
        "|---|---|",
        "| 站点数量、各站占比 | 站点名（星河/橘子/青山/长风/云朵/灯花/南枝） |",
        "| 每部剧的集数、单集时长 | 剧名、简介、标签、作者、角标 |",
        "| 播放量、评分、发布时间 | 来源 URL、封面图（生成的 SVG） |",
        "| 推荐位数量与指向关系 | ED2K 文件名、hash、链接 |",
        "| 表结构与行数关系 | 每集标题、video_id、播放地址（已清空） |",
        "",
        f"## 包里有什么",
        "",
        f"- `dramas.db` — {len(samples)} 部剧 / {stats['episodes']} 集 / {stats['related']} 条推荐位",
        f"- `ed2k.sqlite3` — {n_links} 条链接（已绑定 12 部剧，另有未入库、已忽略各 1 条）",
        "- `covers/sample/*.svg` — 每部剧一张生成的占位封面（纯文本，可入库）",
        "- `favorites.json` / `hidden_tags.json` / `tag_edits.json` — 预置的收藏、屏蔽标签、标签修改各一份",
        "",
        "## 怎么用",
        "",
        "```powershell",
        "cd DramaDB",
        ".venv\\Scripts\\python.exe import_site_data.py --source demo_package --media-mode copy",
        "start_site.bat",
        "```",
        "",
        "导入到临时目录试玩（不碰现有数据）：",
        "",
        "```powershell",
        "$env:XDJ_SITE_DATA_DIR = \"D:\\tmp\\demo_data\"",
        ".venv\\Scripts\\python.exe import_site_data.py --source demo_package --media-mode copy",
        ".venv\\Scripts\\python.exe api.py --port 8099",
        "```",
        "",
        "## 演示时可以试这些",
        "",
        "| 想演示 | 怎么做 |",
        "|---|---|",
        f"| 站点筛选 | 顶栏 {len({s['site'] for s in samples})} 个虚构站，条数各不相同（最多 "
        f"{max(sum(1 for x in samples if x['site'] == s['site']) for s in samples)} 部） |",
        "| 标签交集 | 同时点「都市」「甜宠」，结果变少（多标签取交集） |",
        f"| 快捷筛选 | 「★ 收藏」{len(visible[:3])} 部；「ED2K」{len(visible[:12])} 部；"
        f"「新上架」看 30 天内；「有封面」「有详情」全都有 |",
        "| 排序 | 集数排序能看出长短剧差距（6 集到 90 多集） |",
        "| 详情页 | 每部剧都有简介、分集、猜你喜欢、ED2K 资源 |",
        f"| 标签编辑 | 《{edited['title']}》带「人工校对」标签，标着「已人工编辑」 |",
        f"| 屏蔽标签 | 「{HIDDEN_TAG}」已被屏蔽：列表从 {len(samples)} 部变成 {len(visible)} 部，"
        f"搜索也搜不到那 {len(samples) - len(visible)} 部 |",
        "",
        "## 注意",
        "",
        "- 演示包**不含**视频文件，分集点不动是正常的（`--media-mode copy` 只拷封面）",
        "- 不含 wugua 密钥，在线点播不可用，这是预期行为",
        "- 重新生成会覆盖 `dramas.db`、`covers/sample/`、`ed2k.sqlite3` 和三个 JSON",
        "",
        "## 许可",
        "",
        "本目录是**虚构的演示数据**，不含任何真实站点的内容、链接或图片，随项目以",
        "[MIT 许可证](../LICENSE)提供，可自由复制、修改、再分发。",
        "",
    ]
    (out / "README.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
