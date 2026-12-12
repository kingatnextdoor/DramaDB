/* 短剧库前端：读取 /api/* 与 /covers/* 静态封面。
   筛选状态全部保留在 URL 上（参考 hgdb state.js）：复制链接即分享同一份
   筛选结果；刷新/前进后退不丢状态。writeUrl 只写与默认值不同的项。 */
"use strict";

const DEFAULTS = { page: 1, pageSize: 48, site: "", q: "", sort: "views", order: "desc", only: [], tags: [] };
const ONLY_KEYS = ["fav", "ed2k", "new", "cover", "detail"];
const SORT_KEYS = ["views", "publish", "episode", "fav", "title"];
const PAGE_SIZES = [24, 48, 96];

const state = { ...DEFAULTS, only: [...DEFAULTS.only], tags: [...DEFAULTS.tags] };

const $ = (sel) => document.querySelector(sel);
const grid = $("#grid");
const emptyBox = $("#empty");
const pager = $("#pager");

/* ---------- 工具 ---------- */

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

const SITE_NAMES = {
  huangguoai: "黄果", banana: "香蕉", yeguo: "野果", jiuyi:'91', wugua: "51pa", hub51: "51hub",
  huangdou: "黄豆", xduanju: "X短剧",
};

function coverSrc(drama) {
  // cover_local 形如 covers/huangguoai/10854.jpg，与 /covers 静态挂载对应；
  // 没有本地文件时退回源站 URL
  return drama.cover_local ? "/" + drama.cover_local : drama.cover_url || "";
}

function coverImg(drama) {
  const src = coverSrc(drama);
  if (!src) return `<div class="no-cover">🎞</div>`;
  const fallback = drama.cover_url || "";
  return `<img src="${src}" alt="${escapeHtml(drama.title || "")}" loading="lazy"
    data-fallback="${escapeHtml(fallback)}"
    onerror="if (this.dataset.fallback && this.src !== this.dataset.fallback) { this.onerror = null; this.src = this.dataset.fallback; } else { this.classList.add('err'); }">`;
}

function escapeHtml(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/* ---------- URL 状态同步（参考 hgdb state.js） ---------- */

function readUrl() {
  const p = new URLSearchParams(location.search);
  state.q = p.get("q") || "";
  state.site = p.get("site") || "";
  state.only = (p.get("only") || "").split(",").filter((k) => ONLY_KEYS.includes(k));
  // 标签用重复参数（?tag=a&tag=b）而不是 hgdb 的逗号分隔：标签是人工可编辑的，
  // 含 ASCII 逗号时逗号方案会被拆坏
  state.tags = [...new Set(p.getAll("tag").map((t) => t.trim()).filter(Boolean))].slice(0, 20);
  state.sort = SORT_KEYS.includes(p.get("sort")) ? p.get("sort") : DEFAULTS.sort;
  state.order = p.get("order") === "asc" ? "asc" : "desc";
  const size = Number(p.get("size"));
  state.pageSize = PAGE_SIZES.includes(size) ? size : DEFAULTS.pageSize;
  state.page = Math.max(1, Number(p.get("page")) || 1);
}

function writeUrl() {
  const p = new URLSearchParams();
  if (state.q) p.set("q", state.q);
  if (state.site) p.set("site", state.site);
  if (state.only.length) p.set("only", state.only.join(","));
  state.tags.forEach((t) => p.append("tag", t));
  if (state.sort !== DEFAULTS.sort) p.set("sort", state.sort);
  if (state.order !== DEFAULTS.order) p.set("order", state.order);
  if (state.pageSize !== DEFAULTS.pageSize) p.set("size", String(state.pageSize));
  if (state.page !== DEFAULTS.page) p.set("page", String(state.page));
  const qs = p.toString();
  history.replaceState(null, "", qs ? "?" + qs : location.pathname);
}

/** 控件选中态 ← state（从 URL 进页面、重置时调用）。 */
function syncControls() {
  $("#search").value = state.q;
  $("#search-clear").hidden = !state.q;
  $("#sort").value = state.sort;
  $("#order").value = state.order;
  $("#page-size").value = String(state.pageSize);
  syncOnlybar();
  renderTagWall();
  // 站点 chips 的 active 态
  document.querySelectorAll("#site-chips .chip").forEach((c) =>
    c.classList.toggle("active", (c.dataset.site || "") === state.site));
}

/** onlybar 开关按钮选中态 ← state.only（hgdb syncOnlyBar 同款）。
    「筛选」chip 与「全部站点」同款逻辑：默认亮，选中任一快捷筛选后灭掉，
    点它清空本行快捷筛选。 */
function syncOnlybar() {
  document.querySelectorAll("#onlybar [data-only]").forEach((btn) => {
    const on = state.only.includes(btn.dataset.only);
    btn.classList.toggle("active", on);
    btn.setAttribute("aria-pressed", on ? "true" : "false");
  });
  $("#filter-reset").classList.toggle("active", state.only.length === 0);
}

/** 所有筛选变更的统一出口：写 URL + 重载列表。 */
function reload() {
  writeUrl();
  loadList();
}

/** 回首页：清掉全部筛选（每页条数算显示偏好，保留），回第一页并滚回顶部。 */
function goHome() {
  state.q = "";
  state.site = "";
  state.only = [];
  state.tags = [];
  state.sort = DEFAULTS.sort;
  state.order = DEFAULTS.order;
  state.page = 1;
  syncControls();
  reload();
  loadTagWall();                   // 站点清空了，标签墙恢复全站
  window.scrollTo({ top: 0, behavior: "smooth" });
}

/* ---------- 数据 ---------- */

async function fetchJson(url, opts) {
  // opts 透传 fetch（method/headers/body），ed2k.js / tags.js 的写请求走这里；
  // 不传 opts 时行为与原来完全一致
  const resp = await fetch(url, opts);
  if (!resp.ok) throw new Error(`${resp.status}`);
  return resp.json();
}

async function loadStats() {
  try {
    const s = await fetchJson("/api/stats");
    const bySite = s.dramas_by_site || {};
    // 站点 chips 按库中实际站点生成（新增站点无需手改 HTML）；顺序按 SITE_NAMES 声明顺序
    const box = $("#site-chips");
    const active = state.site;
    const sites = [...Object.keys(SITE_NAMES).filter((k) => k in bySite),
                   ...Object.keys(bySite).filter((k) => !(k in SITE_NAMES))];
    box.innerHTML =
      `<button class="chip ${active ? "" : "active"}" data-site="">全部站点</button>` +
      sites.map((site) =>
        `<button class="chip ${active === site ? "active" : ""}" data-site="${escapeHtml(site)}">` +
        `${escapeHtml(SITE_NAMES[site] || site)}<span class="count">${bySite[site]}</span></button>`
      ).join("");
  } catch { /* 站点 chips 加载失败不阻塞主流程 */ }
}

/* ---------- 标签筛选（标签墙，参考 hgdb tagbar） ----------
   全部站点时库里 5,000+ 个标签、长尾极碎：只铺「剧数 ≥ 2」的，只出现 1 次的不显示。
   选中某个站后，标签已经按站收窄（/api/tags?site=），这时不再过滤剧数，
   该站的标签全部铺出来——站内本来就不多，再砍就只剩几个了。
   折叠态最多渲染 120 个，展开后铺达标的全量并开放标签搜索。
   已选标签永远置顶——即使它低于阈值也看得见（否则筛选状态会凭空消失）。
   被屏蔽的标签不进墙（选了必然空列表），已选中的被屏蔽后自动摘掉。 */
const TAG_WALL_MIN_COUNT = 2;    // 只在「全部站点」时生效
const TAG_WALL_LIMIT = 120;      // 折叠态最多渲染多少个，其余靠展开/搜索

let tagWallPool = [];            // [{tag, count, blocked}]，来自 /api/tags
let tagWallExpanded = false;
let tagWallQuery = "";
let tagWallToken = 0;            // 连点站点时丢弃过期响应

/** 标签池变了（屏蔽、编辑保存、切换站点）后重新拉取并重绘；被屏蔽的已选标签自动摘掉。 */
async function loadTagWall() {
  const token = ++tagWallToken;
  try {
    // 选中某个站时只取该站的标签计数，标签墙跟着收窄
    const qs = state.site ? "?site=" + encodeURIComponent(state.site) : "";
    const data = await fetchJson("/api/tags" + qs);
    if (token !== tagWallToken) return;      // 已经有更新的请求在路上了
    tagWallPool = data.items || [];
  } catch { return; }            // 拉失败保持现状，别把墙清空
  const blocked = new Set(tagWallPool.filter((it) => it.blocked).map((it) => it.tag));
  if (state.tags.some((t) => blocked.has(t))) {
    state.tags = state.tags.filter((t) => !blocked.has(t));
    writeUrl();
    loadList();
  }
  renderTagWall();
}

function renderTagWall() {
  const box = $("#tag-chips");
  if (!box) return;
  const counts = new Map(tagWallPool.map((it) => [it.tag, it.count]));
  const chosen = new Set(state.tags);
  const q = tagWallQuery.trim().toLowerCase();

  // 全部站点：只留剧数 ≥2 的标签，长尾不占地方；
  // 选中站点：标签已经是该站的子集，全部铺出来（含只出现 1 次的）
  const minCount = state.site ? 1 : TAG_WALL_MIN_COUNT;
  const pool = tagWallPool.filter((it) => !it.blocked && it.count >= minCount);
  const total = pool.length;

  // 已选置顶：池里没有的（被屏蔽 / 低于阈值 / 刚改名）也显示，避免"选中态凭空消失"
  const head = state.tags.map((tag) => ({ tag, count: counts.has(tag) ? counts.get(tag) : null }));
  let rest = pool.filter((it) => !chosen.has(it.tag)
    && (!q || it.tag.toLowerCase().includes(q)));
  const matched = rest.length;
  if (!tagWallExpanded) {
    rest = rest.slice(0, TAG_WALL_LIMIT);
  }

  const chip = (it) => {
    const on = chosen.has(it.tag);
    return `<button class="chip${on ? " active" : ""}" data-tag="${escapeHtml(it.tag)}"
      aria-pressed="${on}" title="${escapeHtml(it.tag)}">${escapeHtml(it.tag)}` +
      (it.count == null ? "" : `<span class="count">${it.count}</span>`) + `</button>`;
  };
  const all = [...head, ...rest];
  box.innerHTML = all.length
    ? all.map(chip).join("")
    : `<span class="tagbar-empty">${tagWallPool.length || q ? "没有匹配的标签" : "标签加载中…"}</span>`;

  const more = $("#tag-more");
  more.hidden = total === 0;
  more.textContent = tagWallExpanded ? "收起" : `展开全部 ${total}`;
  more.classList.toggle("active", tagWallExpanded);
  $("#tagbar").classList.toggle("expanded", tagWallExpanded);
  $("#tagbar").hidden = total === 0 && state.tags.length === 0;
  $("#tagbar-search").hidden = !tagWallExpanded;
  $("#tagbar-hint").textContent = !tagWallExpanded ? ""
    : (q ? `匹配 ${matched} 个标签` : `共 ${total} 个标签`);
  $("#tag-reset").classList.toggle("active", state.tags.length === 0);
}

/** 点标签 chip：多选取交集（AND），进 URL。 */
function toggleTag(tag) {
  const i = state.tags.indexOf(tag);
  if (i >= 0) state.tags.splice(i, 1); else state.tags.push(tag);
  state.page = 1;
  renderTagWall();
  reload();
}

window.tagWallReload = loadTagWall;   // tags.js（屏蔽管理）改完屏蔽后调用

async function loadList() {
  grid.innerHTML = `<div class="loading">加载中…</div>`;
  emptyBox.hidden = true;
  pager.hidden = true;

  const p = new URLSearchParams({ page: state.page, page_size: state.pageSize, sort: state.sort });
  if (state.site) p.set("site", state.site);
  if (state.q) p.set("q", state.q);
  if (state.order !== "desc") p.set("order", state.order);
  if (state.only.length) p.set("only", state.only.join(","));
  state.tags.forEach((t) => p.append("tag", t));   // 多标签由后端取交集

  let data;
  try {
    data = await fetchJson(`/api/dramas?${p}`);
  } catch {
    grid.innerHTML = `<div class="empty">加载失败，请确认后端已启动</div>`;
    return;
  }

  $("#result-count").textContent = `共 ${data.total} 部剧`;
  if (!data.items.length) {
    grid.innerHTML = "";
    emptyBox.hidden = false;
    return;
  }

  grid.innerHTML = data.items.map((d) => {
    const eps = d.episode_count_text || (d.episode_count ? `${d.episode_count}集` : "");
    const tags = (d.tags || []).slice(0, 3).map((t) => `<span class="tag">${escapeHtml(t)}</span>`).join("");
    return `
    <article class="card" data-uid="${escapeHtml(d.uid)}">
      <div class="poster">
        <span class="badge-site ${d.site}">${SITE_NAMES[d.site] || d.site}</span>
        ${d.score_text ? `<span class="badge-score">${escapeHtml(d.score_text)}</span>` : ""}
        ${d.favorite ? `<span class="badge-fav" title="已收藏">★</span>` : ""}
        ${coverImg(d)}
        ${eps ? `<span class="badge-eps">${escapeHtml(eps)}</span>` : ""}
      </div>
      <div class="meta">
        <div class="title">${escapeHtml(d.title)}</div>
        <div class="sub">
          ${d.views_count ? `<span class="views">▶ ${fmtViews(d.views_count)}</span>` : (d.views_text ? `<span class="views">${escapeHtml(d.views_text)}</span>` : "")}
          ${d.publish_time ? `<span>${escapeHtml(d.publish_time.slice(0, 10))}</span>` : ""}
        </div>
        ${tags ? `<div class="tags">${tags}</div>` : ""}
      </div>
    </article>`;
  }).join("");

  renderPager(data);
}

function renderPager(data) {
  const { page, pages } = data;
  pager.hidden = pages <= 1;
  $("#page-info").textContent = `第 ${page} / ${pages} 页`;
  $("#prev").disabled = page <= 1;
  $("#next").disabled = page >= pages;
}

/* ---------- 详情弹层 ---------- */

/* 标签编辑上限（与 tag_edits.py 一致；前端先拦一道，后端兜底 400） */
const TAG_MAX_TAGS = 100;
const TAG_MAX_LEN = 30;
/* 全量标签缓存：编辑器的输入联想用（/api/tags），保存后置空下次重拉 */
let tagPool = null;

async function fillTagSuggest() {
  if (!tagPool) {
    try {
      const data = await fetchJson("/api/tags");
      tagPool = (data.items || []).map((it) => it.tag);
    } catch { tagPool = []; }
  }
  const dl = $("#tag-suggest");
  if (!dl) return;    // 期间用户已退出编辑态
  dl.innerHTML = tagPool.slice(0, 800)
    .map((t) => `<option value="${escapeHtml(t)}"></option>`).join("");
}

async function openDetail(uid) {
  // 切换剧前先停掉上一部的 ED2K 播放和 giscus iframe（节点马上重建）
  if (window.stopEd2kPlayback) window.stopEd2kPlayback();
  if (window.unmountComments) window.unmountComments();
  if (window.rememberLoginReturn) window.rememberLoginReturn(uid);  // GitHub 登录整页跳转后靠它重开详情
  const modal = $("#modal");
  modal.hidden = false;
  $("#modal-body").innerHTML = `<div class="loading">加载中…</div>`;
  document.body.style.overflow = "hidden";

  let d;
  try {
    d = await fetchJson(`/api/dramas/${encodeURIComponent(uid)}`);
  } catch {
    $("#modal-body").innerHTML = `<div class="empty">详情加载失败</div>`;
    return;
  }

  const meta = [];
  if (d.views_count) meta.push(`<span>播放 <b>${fmtViews(d.views_count)}</b></span>`);
  if (d.likes_count) meta.push(`<span>点赞 <b>${fmtViews(d.likes_count)}</b></span>`);
  if (d.publish_time) meta.push(`<span>发布 ${escapeHtml(String(d.publish_time).slice(0, 10))}</span>`);
  if (d.author) meta.push(`<span>作者 ${escapeHtml(d.author)}</span>`);
  if (d.category) meta.push(`<span>${escapeHtml(d.category)}</span>`);
  if (d.language) meta.push(`<span>${escapeHtml(d.language)}</span>`);

  /* ---- 标签区：浏览态（chip + 快捷屏蔽 × + 编辑入口）/ 编辑态（增删改 + 保存） ---- */
  let tagDraft = null;

  const renderTagsView = () => {
    const chips = (d.tags || []).map((t) =>
      `<span class="chip tag-chip">${escapeHtml(t)}<button class="tag-block"
        data-tag="${escapeHtml(t)}"
        title="屏蔽「${escapeHtml(t)}」：列表不再显示带此标签的剧">×</button></span>`).join("");
    const flag = d.tags_edited
      ? `<span class="tag-edited-flag" title="这部剧的标签被人工修改过，重灌数据不会覆盖">已人工编辑</span>`
      : "";
    $("#detail-badges").innerHTML = chips
      + `<button class="chip tag-edit-btn" id="tag-edit-btn" title="编辑这部剧的标签">✎ 编辑</button>`
      + flag;
    $("#tag-edit-btn").onclick = renderTagsEdit;
    window.__cancelTagEdit = null;   // 浏览态没有待取消的编辑
  };

  const paintDraft = (msg = "") => {
    const box = $("#tag-editor-chips");
    if (!box) return;
    box.innerHTML = tagDraft.length
      ? tagDraft.map((t, i) =>
        `<span class="chip tag-chip editing">
          <span class="tag-rename" data-i="${i}" title="点击改名（只影响本剧）">${escapeHtml(t)}</span>
          <button class="tag-unpick" data-i="${i}" title="从本剧移除">×</button>
        </span>`).join("")
      : `<span class="tag-editor-empty">还没有标签</span>`;
    $("#tag-hint").textContent = msg || `${tagDraft.length}/${TAG_MAX_TAGS} 个`;
  };

  const addDraftTag = () => {
    const inp = $("#tag-input");
    if (!inp) return;
    const v = (inp.value || "").trim();
    if (!v) return;
    if (v.length > TAG_MAX_LEN) { paintDraft(`单个标签最多 ${TAG_MAX_LEN} 字`); return; }
    if (tagDraft.includes(v)) { paintDraft("这个标签已在列表里"); inp.select(); return; }
    if (tagDraft.length >= TAG_MAX_TAGS) { paintDraft(`最多 ${TAG_MAX_TAGS} 个标签`); return; }
    tagDraft.push(v);
    inp.value = "";
    paintDraft();
    inp.focus();
  };

  // 改名不联动其他剧：只改 tagDraft 里的这一项；本剧已有同名标签时合并
  const startTagRename = (i, el) => {
    const old = tagDraft[i];
    const inp = document.createElement("input");
    inp.className = "tag-rename-input";
    inp.value = old;
    inp.maxLength = TAG_MAX_LEN;
    el.replaceWith(inp);
    inp.focus();
    inp.select();
    let done = false;
    const commit = (cancel) => {
      if (done) return;
      done = true;
      const v = (inp.value || "").trim();
      if (!cancel && v && v !== old) {
        if (tagDraft.some((t, idx) => t === v && idx !== i)) {
          tagDraft.splice(i, 1);
          paintDraft("本剧已有这个标签，已合并");
          return;
        }
        tagDraft[i] = v;
        paintDraft("改名只影响本剧");
        return;
      }
      paintDraft();
    };
    inp.addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); commit(false); }
      else if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); commit(true); }
    });
    inp.addEventListener("blur", () => commit(false));
  };

  const saveTags = async () => {
    const btn = $("#tag-save");
    if (btn) btn.disabled = true;
    try {
      const r = await fetchJson(`/api/dramas/${encodeURIComponent(d.uid)}/tags`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tags: tagDraft }),
      });
      d.tags = r.tags || [];
      d.tags_edited = true;
      delete d.tags_original;
      renderTagsView();
      tagPool = null;                 // 标签集合可能变了，下次编辑重新拉建议
      loadTagWall();                  // 标签墙的计数/集合跟着变
      state.page = 1;                 // 标签会影响筛选结果，回第 1 页避免停在空页
      loadList();
    } catch (err) {
      paintDraft("保存失败：" + err.message);
      if (btn) btn.disabled = false;
    }
  };

  const restoreTags = async () => {
    if (!confirm("恢复原始标签？这部剧的人工修改会丢弃。")) return;
    try {
      const r = await fetchJson(`/api/dramas/${encodeURIComponent(d.uid)}/tags`,
                                { method: "DELETE" });
      d.tags = r.tags || [];
      d.tags_edited = false;
      delete d.tags_original;
      renderTagsView();
      tagPool = null;
      loadTagWall();
      state.page = 1;
      loadList();
    } catch (err) { alert("恢复失败：" + err.message); }
  };

  const renderTagsEdit = () => {
    tagDraft = [...(d.tags || [])];
    $("#detail-badges").innerHTML = `
      <div class="tag-editor">
        <div class="tag-editor-chips" id="tag-editor-chips"></div>
        <div class="tag-editor-add">
          <input id="tag-input" list="tag-suggest" maxlength="${TAG_MAX_LEN}"
            placeholder="输入标签后回车添加（每个 ≤${TAG_MAX_LEN} 字）" autocomplete="off">
          <datalist id="tag-suggest"></datalist>
          <button class="ed2k-mini" id="tag-add">添加</button>
          <span class="tag-editor-hint" id="tag-hint"></span>
        </div>
        <div class="tag-editor-actions">
          <button class="ed2k-mini is-on" id="tag-save">保存</button>
          <button class="ed2k-mini" id="tag-cancel">取消</button>
          <button class="ed2k-mini" id="tag-restore"${d.tags_edited ? "" : " hidden"}
            title="删掉人工修改，回到爬来的原始标签">恢复原始</button>
        </div>
      </div>`;
    paintDraft();
    fillTagSuggest();
    $("#tag-add").onclick = addDraftTag;
    $("#tag-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter") { e.preventDefault(); addDraftTag(); }
      else if (e.key === "Escape") e.stopPropagation();   // Esc 只退出输入，不关弹层
    });
    $("#tag-editor-chips").addEventListener("click", (e) => {
      const un = e.target.closest(".tag-unpick");
      if (un) { tagDraft.splice(Number(un.dataset.i), 1); paintDraft(); return; }
      const rn = e.target.closest(".tag-rename");
      if (rn) startTagRename(Number(rn.dataset.i), rn);
    });
    $("#tag-cancel").onclick = () => { tagDraft = null; renderTagsView(); };
    $("#tag-save").onclick = saveTags;
    $("#tag-restore").onclick = restoreTags;
    // 编辑态下按 Esc：先退出编辑（别把整个详情弹层关掉，草稿白丢）
    window.__cancelTagEdit = () => { tagDraft = null; renderTagsView(); };
  };

  const episodes = d.episodes.map((ep) => {
    const dur = fmtDuration(ep);
    // wugua 全部可点：本地有视频走本地 MP4，没有走 HLS 在线流（边下边播）
    if (ep.local || d.uid.startsWith("wugua:")) {
      const tip = ep.local ? "本地视频，点击播放" : "在线播放（首次加载需数秒缓冲）";
      const cls = ep.local ? "play" : "play cloud";
      return `<div class="ep-item ${cls}" data-seq="${ep.seq}" title="${tip}">` +
        `<span class="no">▶ 第 ${ep.seq} 集</span><span class="dur">${dur}</span></div>`;
    }
    return `<div class="ep-item"><span class="no">第 ${ep.seq} 集</span><span class="dur">${dur}</span></div>`;
  }).join("");

  // 源站详情页“相关推荐/猜你喜欢”区；目标剧已入库的做成可点击卡片，
  // 未入库的只显示标题（点击打开源站页面）
  const relatedCards = (d.related || []).map((r) => {
    const inner = `<div class="poster">${coverImg(r)}</div>
      <span class="badge-site ${r.site || ""}">${SITE_NAMES[r.site] || r.site || "站外"}</span>
      <div class="related-title">${escapeHtml(r.title || "")}</div>`;
    if (r.in_library && r.uid) {
      return `<article class="related-card" data-uid="${escapeHtml(r.uid)}">${inner}</article>`;
    }
    return `<a class="related-card ext" href="${escapeHtml(r.url || "")}" target="_blank" rel="noopener">${inner}</a>`;
  }).join("");
  const relatedSection = relatedCards
    ? `<div class="detail-section"><h3>猜你喜欢</h3><div class="related-grid">${relatedCards}</div></div>`
    : "";

  $("#modal-body").innerHTML = `
    <div class="detail-head">
      <div class="detail-poster" id="detail-poster">${coverImg(d)}</div>
      <div class="detail-info">
        <div class="detail-title">${escapeHtml(d.title)}</div>
        <div class="detail-link">来源：<a href="${escapeHtml(d.url)}" target="_blank" rel="noopener">${escapeHtml(d.url)}</a></div>
        <div class="detail-meta">${meta.join("")}</div>
        <div class="detail-badges" id="detail-badges"></div>
        <button class="fav-btn${d.favorite ? " is-on" : ""}" id="fav-btn"
          title="${d.favorite ? "取消收藏" : "加入收藏"}">${d.favorite ? "★ 已收藏" : "☆ 收藏"}</button>
        ${d.description ? `<div class="detail-desc" id="desc">${escapeHtml(d.description)}</div>
        <button class="extras-toggle" id="desc-toggle" style="margin-top:8px">展开简介</button>` : ""}
      </div>
    </div>
    ${episodes ? `<div class="detail-section"><h3>分集（${d.episodes.length}）</h3><div class="episode-list">${episodes}</div></div>` : ""}
    <div class="detail-section" id="player-section" hidden>
      <h3>播放</h3>
      <video id="player" controls preload="metadata" playsinline
        style="width:100%;max-height:70vh;background:#000;border-radius:8px"></video>
    </div>
    <div class="detail-section" id="ed2k-detail" hidden>
      <h3>ED2K 资源 <span class="ed2k-title-stats" id="ed2k-detail-count"></span></h3>
      <div id="ed2k-detail-box"><div class="loading">查询中…</div></div>
    </div>
    ${relatedSection}
    <div class="detail-section">
      <h3>原始数据（site_extras）</h3>
      <button class="extras-toggle" id="extras-toggle">展开查看</button>
      <div class="extras-box" id="extras-box" hidden>${escapeHtml(JSON.stringify(d.extras, null, 2))}</div>
    </div>
    ${commentsSectionHtml()}
  `;

  renderTagsView();   // 标签区（浏览态）单独渲染，便于编辑/保存后原地刷新

  const bind = (id, fn) => { const el = $(id); if (el) el.onclick = fn; };
  // 分集点击播放：本地有 MP4 直接播；wugua 未下载的分集走 HLS 在线流（边下边播）
  const playerSection = $("#player-section");
  let hlsPlayer = null;
  const destroyHls = () => { if (hlsPlayer) { hlsPlayer.destroy(); hlsPlayer = null; } };
  const playSeq = async (uid, seq) => {
    const v = $("#player");
    playerSection.hidden = false;
    playerSection.scrollIntoView({ behavior: "smooth", block: "center" });
    destroyHls();
    let info;
    try {
      const res = await fetch(`/api/dramas/${encodeURIComponent(uid)}/stream/${seq}`);
      info = await res.json();
      if (!res.ok) { alert(info.detail || "获取播放地址失败"); return; }
    } catch { alert("获取播放地址失败"); return; }
    if (info.type === "local") {
      v.src = info.url;
      v.play().catch(() => {});
      return;
    }
    // HLS 在线流
    if (window.Hls && Hls.isSupported()) {
      hlsPlayer = new Hls({ maxBufferLength: 30 });
      hlsPlayer.loadSource(info.url);
      hlsPlayer.attachMedia(v);
      hlsPlayer.on(Hls.Events.MANIFEST_PARSED, () => v.play().catch(() => {}));
      hlsPlayer.on(Hls.Events.ERROR, (_evt, data) => {
        if (data.fatal) {
          destroyHls();
          alert("在线播放失败（该集可能不可访问）");
        }
      });
    } else if (v.canPlayType("application/vnd.apple.mpegurl")) {
      v.src = info.url;                       // Safari 原生 HLS
      v.play().catch(() => {});
    } else {
      alert("当前浏览器不支持 HLS 播放");
    }
  };
  if (playerSection) {
    $("#modal-body").querySelectorAll(".ep-item.play").forEach((el) => {
      el.onclick = () => playSeq(d.uid, el.dataset.seq);
    });
  }
  // 封面点击看高清大图：有 img 才响应（🎞 无封面占位不响应）
  const poster = $("#detail-poster");
  if (poster && poster.querySelector("img")) {
    poster.classList.add("zoomable");
    poster.title = "点击查看高清大图";
    poster.onclick = () => openLightbox(coverSrc(d), d.title);
  }
  // 收藏按钮：乐观更新（点一下先变样子），请求失败原地回滚（参考 hgdb）
  bind("#fav-btn", () => {
    const btn = $("#fav-btn");
    let on = btn.classList.contains("is-on");
    const paint = (v) => {
      btn.textContent = v ? "★ 已收藏" : "☆ 收藏";
      btn.classList.toggle("is-on", v);
      btn.title = v ? "取消收藏" : "加入收藏";
    };
    const next = !on;
    btn.disabled = true;
    paint(next);
    const url = `/api/dramas/${encodeURIComponent(d.uid)}/favorite`;
    fetch(url, { method: next ? "POST" : "DELETE" }).then(async (resp) => {
      if (!resp.ok) throw new Error(String(resp.status));
      const r = await resp.json();
      paint(!!r.favorite);
      loadStats();   // 顶栏「收藏 N」跟着变
      loadList();    // 列表卡片的星标、「只看收藏」的结果跟着变
    }).catch(() => {
      paint(on);     // 失败回滚，别让界面和库里的数据不一致
      alert("收藏操作失败，请确认后端已启动");
    }).finally(() => { btn.disabled = false; });
  });
  // ED2K 资源区块异步加载（ed2k.js 提供 loadDramaEd2k）
  if (window.loadDramaEd2k) loadDramaEd2k(uid);
  // 评论区异步挂载（comments.js 提供；用后端选出的主 uid，跨站同剧共享）
  if (window.mountComments) mountComments(uid, d.title, d.comment_key);
  bind("#extras-toggle", () => {
    const box = $("#extras-box");
    box.hidden = !box.hidden;
    $("#extras-toggle").textContent = box.hidden ? "展开查看" : "收起";
  });
  bind("#desc-toggle", () => {
    const desc = $("#desc");
    const open = desc.classList.toggle("open");
    $("#desc-toggle").textContent = open ? "收起简介" : "展开简介";
  });
}

function closeDetail() {
  // 先停掉 ED2K 在线播放和 giscus（否则关弹层后声音还在响 / iframe 后台轮询）
  if (window.stopEd2kPlayback) window.stopEd2kPlayback();
  if (window.unmountComments) window.unmountComments();
  $("#modal").hidden = true;
  document.body.style.overflow = "";
  window.__cancelTagEdit = null;   // 弹层关了，别再留一个"退出编辑"的钩子
}

/* ---------- 封面高清大图（lightbox） ---------- */

/* 本地封面（output/covers/）本来就是原图，详情页只是缩小展示；
   点击即用同一 URL 全屏看原始分辨率（浏览器已缓存，秒开）。 */
function openLightbox(src, title = "") {
  const lb = $("#lightbox"), img = $("#lightbox-img"), meta = $("#lightbox-meta");
  img.alt = title;
  img.src = src;
  meta.textContent = "加载中…";
  img.onload = () => { meta.textContent = `${img.naturalWidth}×${img.naturalHeight}`; };
  img.onerror = () => { meta.textContent = "加载失败"; };
  lb.hidden = false;
  $("#lightbox-close").onclick = closeLightbox;
  // 点图片外空白关闭；点图片本身不关（方便右键另存/拖动）
  lb.onclick = (e) => { if (e.target === lb) closeLightbox(); };
}

function closeLightbox() {
  const lb = $("#lightbox");
  if (lb.hidden) return false;
  lb.hidden = true;
  $("#lightbox-img").src = "";
  return true;
}

/* ---------- 事件 ---------- */

function bindEvents() {
  // 点 logo 回首页：SPA 内重置筛选，不整页刷新。带修饰键/中键的点击照常交给
  // 浏览器（新标签打开），href="./" 也保证 JS 挂掉时仍能回首页。
  $(".logo-link").addEventListener("click", (e) => {
    if (e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    goHome();
  });

  // 搜索（输入防抖 400ms）
  let timer;
  $("#search").addEventListener("input", (e) => {
    clearTimeout(timer);
    const v = e.target.value.trim();
    $("#search-clear").hidden = !v;
    timer = setTimeout(() => {
      state.q = v;
      state.page = 1;
      reload();
    }, 400);
  });
  $("#search-clear").onclick = () => {
    $("#search").value = "";
    $("#search-clear").hidden = true;
    state.q = "";
    state.page = 1;
    reload();
  };

  // 只看收藏等快捷筛选：开关式多选，交集（参考 hgdb onlybar.js）
  $("#onlybar").addEventListener("click", (e) => {
    const btn = e.target.closest("[data-only]");
    if (!btn) return;
    const key = btn.dataset.only;
    const i = state.only.indexOf(key);
    if (i >= 0) state.only.splice(i, 1); else state.only.push(key);
    state.page = 1;
    syncOnlybar();
    reload();
  });

  // 站点筛选
  $("#site-chips").addEventListener("click", (e) => {
    const chip = e.target.closest(".chip");
    if (!chip) return;
    state.site = chip.dataset.site;
    state.page = 1;
    $("#site-chips .active").classList.remove("active");
    chip.classList.add("active");
    reload();
    loadTagWall();                 // 标签墙只显示这个站的标签
  });

  // 标签筛选（标签墙）
  $("#tag-chips").addEventListener("click", (e) => {
    const chip = e.target.closest("[data-tag]");
    if (chip) toggleTag(chip.dataset.tag);
  });
  // 「标签」chip：与「全部站点」同款——默认亮，选中标签后灭，点它清空标签筛选
  $("#tag-reset").onclick = () => {
    if (!state.tags.length) return;
    state.tags = [];
    state.page = 1;
    syncControls();
    reload();
  };
  // 展开全部 / 收起（收起时一并清掉标签搜索，避免"看不见却还在过滤"）
  $("#tag-more").onclick = () => {
    tagWallExpanded = !tagWallExpanded;
    if (!tagWallExpanded) { tagWallQuery = ""; $("#tag-search").value = ""; }
    renderTagWall();
  };
  $("#tag-search").addEventListener("input", (e) => {
    tagWallQuery = e.target.value;
    renderTagWall();
  });

  $("#sort").addEventListener("change", (e) => {
    state.sort = e.target.value;
    state.page = 1;
    reload();
  });

  $("#order").addEventListener("change", (e) => {
    state.order = e.target.value;
    state.page = 1;
    reload();
  });

  $("#page-size").addEventListener("change", (e) => {
    state.pageSize = Number(e.target.value);
    state.page = 1;
    reload();
  });

  // 卡片点击 → 详情
  grid.addEventListener("click", (e) => {
    const card = e.target.closest(".card");
    if (card) openDetail(card.dataset.uid);
  });

  // 分页
  $("#prev").onclick = () => { state.page--; reload(); scrollTo({ top: 0 }); };
  $("#next").onclick = () => { state.page++; reload(); scrollTo({ top: 0 }); };

  // 弹层关闭
  $("#modal-close").onclick = closeDetail;
  $("#modal-mask").onclick = closeDetail;
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      // 高清大图在最顶层，先关它
      if (closeLightbox()) return;
      // 详情里的标签编辑态：先退出编辑，别把弹层关掉
      if (window.__cancelTagEdit) { window.__cancelTagEdit(); return; }
      // 屏蔽标签弹层开着时先关它（closeTagManager 由 tags.js 提供）
      if (window.closeTagManager && closeTagManager()) return;
      // ED2K 管理弹层开着时先关它（closeEd2kManager 由 ed2k.js 提供）
      if (window.closeEd2kManager && closeEd2kManager()) return;
      closeDetail();
    }
  });

  // 弹层里的“猜你喜欢”卡片：点已入库的剧直接切到它的详情（事件委托，
  // 弹层内容每次重渲染，监听器只绑一次）
  $("#modal-body").addEventListener("click", (e) => {
    // 标签 chip 上的快捷屏蔽 ×：乐观置灰，成功后刷新列表
    const tb = e.target.closest(".tag-block");
    if (tb) {
      const tag = tb.dataset.tag;
      tb.disabled = true;
      tb.textContent = "…";
      fetch("/api/hidden-tags", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ tag }),
      }).then(async (resp) => {
        if (!resp.ok) throw new Error(String(resp.status));
        tb.textContent = "已屏蔽";
        // 选中的标签被屏蔽了就摘掉（否则列表永远空），标签墙同步去掉它
        if (state.tags.includes(tag)) {
          state.tags = state.tags.filter((t) => t !== tag);
          writeUrl();
        }
        loadTagWall();
        loadList();                    // 带此标签的剧从列表消失
      }).catch(() => {
        tb.disabled = false;
        tb.textContent = "×";
        alert("屏蔽操作失败，请确认后端已启动");
      });
      return;
    }
    const rc = e.target.closest(".related-card");
    if (rc && rc.dataset.uid) openDetail(rc.dataset.uid);
  });

  // 空态重置：全部回到默认
  $("#btn-reset").onclick = () => {
    Object.assign(state, DEFAULTS, { only: [], tags: [] });
    syncControls();
    reload();
    scrollTo({ top: 0 });
  };
  // onlybar 的「筛选」chip：点击只清空本行的快捷筛选（收藏/ED2K/新上架…），
  // 其他条件（搜索/站点/排序）不动
  $("#filter-reset").onclick = () => {
    state.only = [];
    state.page = 1;
    syncOnlybar();
    reload();
  };
}

/* ---------- 滚动收起筛选条（方案 A' + C） ----------
 * 向下滚动净位移超过阈值且离开页顶后收起 .toolbar（滑到顶栏背后），
 * 之后**不因向上滚动而自动放下**——只在滚回页顶或点右下角「☰ 筛选」
 * 浮动按钮时唤回（sticky 元素本来就在吸顶位，去掉 class 即可）。
 * 标签墙展开 / 搜索框聚焦 / 弹层打开时不收起。 */
/* 顶栏高度不能写死：窄屏是两行（logo 一行、站点条一行），高度随宽度变。
   量出来写进 --topbar-h，筛选条的 sticky 偏移与「回到顶部强制展开」阈值都读它 */
function syncTopbarHeight() {
  const topbar = document.querySelector(".topbar");
  if (!topbar) return;
  document.documentElement.style.setProperty(
    "--topbar-h", `${Math.round(topbar.getBoundingClientRect().height)}px`);
}
syncTopbarHeight();
addEventListener("resize", syncTopbarHeight);

function initSmartToolbar() {
  const bar = document.querySelector(".toolbar");
  const pill = $("#toolbar-pill");
  if (!bar || !pill) return;

  const DOWN_HIDE = 80;    // 向下净滚动多少 px 才收起（防手抖）
  const topbarHeight = () =>
    parseFloat(getComputedStyle(document.documentElement).getPropertyValue("--topbar-h")) || 59;

  let lastY = scrollY;
  let acc = 0;             // 向下净位移累计
  let hidden = false;

  const setHidden = (v) => {
    if (hidden === v) return;
    hidden = v;
    bar.classList.toggle("is-hidden", v);
    pill.hidden = !v;
  };
  // 这些状态下用户正在与筛选条/弹层交互，不收起
  const busy = () =>
    document.body.style.overflow === "hidden" ||   // 任意弹层开着
    tagWallExpanded ||                             // 标签墙展开挑选中
    document.activeElement?.id === "search";       // 搜索框聚焦

  addEventListener("scroll", () => {
    const y = Math.max(0, scrollY);   // 0 起点吸收 macOS 橡皮筋回弹的负值
    const dy = y - lastY;
    lastY = y;
    if (y < topbarHeight() || busy()) { setHidden(false); acc = 0; return; }
    acc += dy;
    if (acc >= DOWN_HIDE) { setHidden(true); acc = 0; }
  }, { passive: true });

  // 浮动按钮：唤回筛选条（无需滚动，sticky 条就在吸顶位）
  pill.onclick = () => setHidden(false);
}

/* ---------- 启动 ---------- */

// 页脚版权年份：写死在 HTML 里迟早过期，用当前年份覆盖（JS 被禁用时仍显示静态值）
const footerYear = $("#footer-year");
if (footerYear) footerYear.textContent = String(new Date().getFullYear());

// giscus 登录是整页跳转，回跳带 ?giscus=<session>：必须在 readUrl 之前收下并洗干净，
// 否则 token 被当成筛选参数、登录态也丢；有值就重开登录前那部剧的详情
const commentBackTo = window.consumeLoginReturn ? consumeLoginReturn() : "";
readUrl();          // URL 里的筛选条件优先（分享链接/刷新恢复）
bindEvents();
syncControls();
loadStats();
loadTagWall();
loadList();
initSmartToolbar();
if (commentBackTo) openDetail(commentBackTo);  // GitHub 登录回来自动重开详情
