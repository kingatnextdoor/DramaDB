/* 纯函数层：不碰 DOM、不读 location、不发请求。
   目的只有一个 —— 让筛选状态解析、URL 回写、标签墙挑选这些最容易出错又最
   难手测的逻辑能在 node 里直接跑用例（tests/js/pure.test.js）。

   浏览器里由 index.html 先加载 sites.js 再加载本文件，函数挂在全局；
   node 里 require() 拿到同名对象。两边是同一份代码。 */
(function (root, factory) {
  "use strict";
  const api = factory(root);
  if (typeof module === "object" && module.exports) {
    module.exports = api;
  } else {
    Object.assign(root, api);
  }
})(typeof globalThis !== "undefined" ? globalThis : this, function (root) {
  "use strict";

  const DEFAULTS = {
    page: 1, pageSize: 48, site: "", q: "",
    sort: "views", order: "desc", only: [], tags: [],
  };
  const ONLY_KEYS = ["fav", "ed2k", "new", "cover", "detail"];
  const SORT_KEYS = ["views", "publish", "episode", "fav", "title"];
  const PAGE_SIZES = [24, 48, 96];

  const TAG_WALL_MIN_COUNT = 2;   // 只在「全部站点」时生效
  const TAG_WALL_LIMIT = 120;     // 折叠态最多渲染多少个，其余靠展开/搜索
  const MAX_TAGS = 20;            // URL 里最多带几个标签，防止被超长链接打爆

  function escapeHtml(s) {
    return String(s ?? "").replace(/[&<>"']/g, (c) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  function fmtViews(n) {
    if (n == null) return "";
    if (n >= 100000000) return (n / 100000000).toFixed(1) + "亿";
    if (n >= 10000) return (n / 10000).toFixed(1) + "万";
    return String(n);
  }

  function fmtDuration(ep) {
    if (ep.duration_text) return ep.duration_text;
    if (ep.duration_seconds) {
      const m = Math.floor(ep.duration_seconds / 60);
      const s = ep.duration_seconds % 60;
      return `${m}:${String(s).padStart(2, "0")}`;
    }
    return "";
  }

  /** 站点展示名；未注册的站点原样返回，别显示成空白。 */
  function siteName(site) {
    const names = root.SITE_NAMES || {};
    return names[site] || site || "";
  }

  /** cover_local 形如 covers/huangguoai/10854.jpg，与 /covers 静态挂载对应；
      没有本地文件时退回源站 URL。 */
  function coverSrc(drama) {
    return drama.cover_local ? "/" + drama.cover_local : drama.cover_url || "";
  }

  /** URL 查询串 → 筛选状态。非法值一律回落到默认值，不抛错（用户会手改 URL）。 */
  function parseFilters(search) {
    const p = new URLSearchParams(search || "");
    const size = Number(p.get("size"));
    return {
      q: p.get("q") || "",
      site: p.get("site") || "",
      only: (p.get("only") || "").split(",").filter((k) => ONLY_KEYS.includes(k)),
      // 标签用重复参数（?tag=a&tag=b）而不是逗号分隔：标签是人工可编辑的，
      // 含 ASCII 逗号时逗号方案会被拆坏
      tags: [...new Set(p.getAll("tag").map((t) => t.trim()).filter(Boolean))].slice(0, MAX_TAGS),
      sort: SORT_KEYS.includes(p.get("sort")) ? p.get("sort") : DEFAULTS.sort,
      order: p.get("order") === "asc" ? "asc" : "desc",
      pageSize: PAGE_SIZES.includes(size) ? size : DEFAULTS.pageSize,
      page: Math.max(1, Number(p.get("page")) || 1),
    };
  }

  /** 筛选状态 → URL 查询串（不含 "?"）；只写与默认值不同的项，链接尽量短。 */
  function buildQuery(s) {
    const p = new URLSearchParams();
    if (s.q) p.set("q", s.q);
    if (s.site) p.set("site", s.site);
    if (s.only.length) p.set("only", s.only.join(","));
    s.tags.forEach((t) => p.append("tag", t));
    if (s.sort !== DEFAULTS.sort) p.set("sort", s.sort);
    if (s.order !== DEFAULTS.order) p.set("order", s.order);
    if (s.pageSize !== DEFAULTS.pageSize) p.set("size", String(s.pageSize));
    if (s.page !== DEFAULTS.page) p.set("page", String(s.page));
    return p.toString();
  }

  /** 标签墙挑选：哪些置顶（已选）、哪些平铺、总数多少。
      全部站点：只留剧数 ≥ minCount 的标签，长尾不占地方；
      选中站点：标签已经是该站的子集，全部铺出来（含只出现 1 次的）。 */
  function selectTagWall(items, opts) {
    const {
      site = "", chosen = [], query = "", expanded = false,
      minCount = TAG_WALL_MIN_COUNT, limit = TAG_WALL_LIMIT,
    } = opts || {};
    const counts = new Map(items.map((it) => [it.tag, it.count]));
    const picked = new Set(chosen);
    const q = String(query).trim().toLowerCase();

    const floor = site ? 1 : minCount;
    const pool = items.filter((it) => !it.blocked && it.count >= floor);
    // 已选置顶：池里没有的（被屏蔽 / 低于阈值 / 刚改名）也显示，
    // 避免「选中态凭空消失」
    const head = chosen.map((tag) => ({ tag, count: counts.has(tag) ? counts.get(tag) : null }));
    let rest = pool.filter((it) => !picked.has(it.tag)
      && (!q || it.tag.toLowerCase().includes(q)));
    const matched = rest.length;
    if (!expanded) rest = rest.slice(0, limit);
    return { head, rest, total: pool.length, matched };
  }

  return {
    DEFAULTS, ONLY_KEYS, SORT_KEYS, PAGE_SIZES, MAX_TAGS,
    TAG_WALL_MIN_COUNT, TAG_WALL_LIMIT,
    escapeHtml, fmtViews, fmtDuration, siteName, coverSrc,
    parseFilters, buildQuery, selectTagWall,
  };
});
