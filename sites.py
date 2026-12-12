"""站点注册表：全站唯一的「站点键 → 展示名 + 顺序」来源。

这个顺序同时决定两件事，所以必须只有一份：

1. 首页站点筛选条的排列顺序（前端 `SITE_ORDER`）；
2. 同一部剧跨站有多个 uid 时，谁的 uid 当评论主 uid（`comments.py`）——
   越靠前越优先，保证讨论地址不会因为别的站补全了集数就漂移。

历史上这两份顺序分别手抄在 `comments.py` 的 `SITE_PRIORITY` 和
`frontend/app.js` 的 `SITE_NAMES` 里，加站点时漏改一处不会报错，只会静默
错位。现在改这里就够了：

    python tools/gen_sites_js.py        # 重新生成 frontend/sites.js

忘记重跑不会漏掉：`tests/test_sites.py` 会拿生成结果和磁盘上的文件比对。

注意 `match_ed2k.SITE_PREF` 是**另一个**顺序（xduanju 优先），不要合并。
那个顺序回答的是「同一个视频文件，哪条剧集记录最适合当播放源」——X短剧的
直链最稳，所以它排第一；这里回答的是「哪条记录适合当讨论主键」。两者目标
不同，强行统一会同时弄坏 ED2K 匹配和评论归属。
"""
from __future__ import annotations

# (站点键, 展示名)，元组顺序 = 优先级。新增站点加在末尾即可（越靠后优先级越低）。
SITES: tuple[tuple[str, str], ...] = (
    ("huangguoai", "黄果"),
    ("banana", "香蕉"),
    ("yeguo", "野果"),
    ("jiuyi", "91"),
    ("wugua", "51pa"),
    ("hub51", "51hub"),
    ("huangdou", "黄豆"),
    ("xduanju", "X短剧"),
)

#: 站点键，按优先级从高到低。
SITE_PRIORITY: tuple[str, ...] = tuple(key for key, _ in SITES)

#: 站点键 → 展示名。
SITE_NAMES: dict[str, str] = dict(SITES)

_SITE_RANK: dict[str, int] = {key: i for i, (key, _) in enumerate(SITES)}


def site_rank(site: str) -> int:
    """排序权重，越小越优先；未注册的站点排在所有已注册站点之后。"""
    return _SITE_RANK.get(site, len(SITE_PRIORITY))


def site_name(site: str) -> str:
    """展示名；未注册的站点原样返回（新站点上线时不至于显示成空白）。"""
    return SITE_NAMES.get(site, site or "")
