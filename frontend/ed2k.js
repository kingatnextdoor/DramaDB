/* ED2K 链接库管理：导入（粘贴/文件）、搜索列表、人工绑定/忽略、删除、重跑匹配。
   依赖 app.js 的全局工具（escapeHtml / fetchJson）；弹层骨架只建一次。 */
"use strict";

const ed2kState = { page: 1, size: 50, q: "", status: "", rendered: false };

const ED2K_STATUS = {
  matched:   { label: "已匹配", cls: "st-ok" },
  auto:      { label: "自动匹配", cls: "st-warn" },  // 汇总键：绑最佳猜测的组数
  ambiguous: { label: "待确认", cls: "st-warn" },    // 旧状态，兼容历史数据
  unmatched: { label: "未入库", cls: "st-bad" },
  ignored:   { label: "已忽略", cls: "st-mute" },
  pending:   { label: "待匹配", cls: "st-mute" },
};

function ed2kFmtBytes(n) {
  if (!n) return "0";
  if (n >= 1e9) return (n / 1e9).toFixed(2) + " GB";
  if (n >= 1e6) return (n / 1e6).toFixed(1) + " MB";
  if (n >= 1e3) return (n / 1e3).toFixed(0) + " KB";
  return n + " B";
}

async function ed2kApi(method, url, body) {
  const resp = await fetch(url, {
    method,
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!resp.ok) {
    let msg = String(resp.status);
    try { msg = (await resp.json()).detail || msg; } catch { /* 保留状态码 */ }
    throw new Error(msg);
  }
  return resp.json();
}

function ed2kCopy(text, btn) {
  navigator.clipboard.writeText(text).then(() => {
    if (!btn) return;
    const old = btn.textContent;
    btn.textContent = "已复制";
    setTimeout(() => { btn.textContent = old; }, 1200);
  });
}

/* ---------- 行渲染（链接库列表 / 详情区块共用） ---------- */

function ed2kStatusOf(it) {
  // 反向匹配的纯本地条目（链接库里没这条链接）：灰色「本地」徽章区分来源
  if (it.source === "local") {
    return { label: "本地", cls: "st-dim" };
  }
  // 自动匹配（绑最佳猜测、分数不够严格门槛）单独标注，区别于严格自动匹配
  if (it.match_status === "matched" && it.match_method === "auto") {
    return { label: "自动匹配", cls: "st-warn" };
  }
  return ED2K_STATUS[it.match_status] || ED2K_STATUS.pending;
}

/* 本地文件不可播的原因文案（后端 reason -> 前端显示） */
const ED2K_LOCAL_TEXT = {
  no_config: "未配目录", no_match: "未下载", missing: "文件不在了",
  unsafe: "路径不安全", unsupported: "格式不支持",
};

/* opts.actions=true 渲染管理按钮（绑定/忽略/删除，链接库列表用）；
   opts.play=true 渲染播放按钮（详情区块，按 it.local 决定能不能播）。
   opts.bound 控制是否显示「→ 绑定剧名」（详情页是单剧上下文，省掉省宽度）。 */
function ed2kRowHtml(it, { actions = false, bound = true, play = false } = {}) {
  const st = ed2kStatusOf(it);
  const isLocal = it.source === "local";
  const note = it.note ? ` title="${escapeHtml(it.note)}"` : "";
  let boundTitle = "";
  if (bound && it.candidates) {
    try { boundTitle = (JSON.parse(it.candidates)[0] || {}).title || ""; } catch { /* 保持空 */ }
  }
  const boundHtml = bound && it.matched_uid
    ? `<span class="ed2k-bound" title="${escapeHtml(it.matched_uid)}">→ ${escapeHtml(boundTitle || it.matched_uid)}</span>`
    : "";
  let playHtml = "";
  if (play && it.local) {
    const loc = it.local;
    if (loc.playable) {
      playHtml = `<button class="ed2k-play" data-play="${escapeHtml(loc.play_url)}" data-name="${escapeHtml(it.name)}">▶ 播放</button>`;
    } else {
      const text = ED2K_LOCAL_TEXT[loc.reason] || "不可播";
      // 不支持的格式（mkv/rmvb 等）给下载链接（方案 A：不转码）
      const dl = loc.download_url
        ? `<a class="ed2k-dl" href="${escapeHtml(loc.download_url)}" title="下载到本地用播放器打开">下载</a>` : "";
      playHtml = `<span class="ed2k-local-off" title="${escapeHtml(loc.name || "")}">${text}</span>${dl}`;
    }
  }
  let acts = "";
  if (actions) {
    acts = `<span class="ed2k-acts">
        <button class="ed2k-copy" data-copy="${escapeHtml(it.url)}">复制</button>
        <button class="ed2k-mini ed2k-bind">绑定</button>
        <button class="ed2k-mini ed2k-ignore">忽略</button>
        <button class="ed2k-mini ed2k-del">删除</button>
      </span>`;
  } else {
    // 纯本地条目没有 ed2k 链接：不渲染复制按钮；反向匹配猜错时给「忽略」就地摘掉
    const copyBtn = isLocal ? "" : `<button class="ed2k-copy" data-copy="${escapeHtml(it.url)}">复制</button>`;
    const ignoreBtn = isLocal
      ? `<button class="ed2k-mini ed2k-local-ignore" data-fid="${it.local ? it.local.file_id : ""}">忽略</button>` : "";
    acts = `<span class="ed2k-acts">${playHtml}${copyBtn}${ignoreBtn}</span>`;
  }
  return `<div class="ed2k-row" data-hash="${escapeHtml(it.hash)}">
      <span class="no">${it.episode ? "第 " + it.episode + " 集" : escapeHtml(it.episode_label || "—")}</span>
      <span class="ed2k-name" title="${escapeHtml(it.name)}">${escapeHtml(it.name)}</span>
      <span class="ed2k-size">${ed2kFmtBytes(it.size)}</span>
      <span class="ed2k-st ${st.cls}"${note}>${st.label}</span>
      ${boundHtml}
      ${it.stale ? `<span class="ed2k-st st-bad">失效</span>` : ""}
      ${acts}
    </div>`;
}

/* ---------- 详情弹层里的「ED2K 资源」区块（app.js openDetail 调用） ---------- */

async function loadDramaEd2k(uid) {
  const section = document.getElementById("ed2k-detail");
  const box = document.getElementById("ed2k-detail-box");
  const count = document.getElementById("ed2k-detail-count");
  if (!section || !box) return;
  let r;
  try {
    r = await fetchJson(`/api/dramas/${encodeURIComponent(uid)}/ed2k`);
  } catch { section.hidden = true; return; }
  if (!r.available || !r.items.length) { section.hidden = true; return; }
  // 详情页只读展示（方案 A）：人工忽略的不出现，其余带状态徽章原样展示
  const items = r.items.filter((it) => it.match_status !== "ignored");
  if (!items.length) { section.hidden = true; return; }
  section.hidden = false;

  const bytes = items.reduce((s, it) => s + (it.size || 0), 0);
  count.textContent = `${items.length} 条 · ${ed2kFmtBytes(bytes)}` +
    (r.matched_by ? `（${escapeHtml(r.matched_by)}${r.keyword ? "：" + escapeHtml(r.keyword) : ""}）` : "");

  box.innerHTML = `
    <div class="ed2k-player" id="ed2k-player" hidden>
      <video id="ed2k-player-video" controls preload="metadata" playsinline></video>
      <div class="ed2k-player-bar">
        <span id="ed2k-player-now"></span>
        <button class="ed2k-mini" id="ed2k-player-stop">收起播放器</button>
      </div>
    </div>
    <div class="ed2k-list ed2k-list--flat">` +
    items.map((it) => ed2kRowHtml(it, { actions: false, bound: false, play: true })).join("") +
    `</div>
    <div class="ed2k-copyall-row"><button class="ed2k-mini" id="ed2k-copyall">复制全部</button>
       <button class="ed2k-mini" id="ed2k-goto-lib">在链接库中查看</button></div>`;

  const player = document.getElementById("ed2k-player-video");
  const playerBox = document.getElementById("ed2k-player");
  const now = document.getElementById("ed2k-player-now");
  const stop = () => {
    // 必须 removeAttribute + load() 才真正释放解码器/连接，否则关弹层还在响
    player.pause();
    player.removeAttribute("src");
    player.load();
    player.dataset.url = "";
    playerBox.hidden = true;
    now.textContent = "";
    box.querySelectorAll(".ed2k-row.is-playing").forEach((el) => el.classList.remove("is-playing"));
  };
  // 关弹层/切剧时由 app.js 调（见 window.stopEd2kPlayback）
  window.stopEd2kPlayback = stop;

  // 注意不能加 { once: true }：详情弹层每次 openDetail 都整体重建 #ed2k-detail-box
  // （modal-body innerHTML 全量重渲染），监听器随元素一起换新，不会叠加；
  // 而 once 会在第一次点击（哪怕只是点了「复制」）后把监听器整个移除，
  // 导致「在链接库中查看」「复制全部」第二次点击失效
  box.addEventListener("click", async (e) => {
    const copy = e.target.closest("[data-copy]");
    if (copy) return ed2kCopy(copy.dataset.copy, copy);

    const playBtn = e.target.closest("[data-play]");
    if (playBtn) {
      const url = playBtn.dataset.play;
      if (player.dataset.url === url) {  // 再点同一集 = 暂停 / 继续
        if (player.paused) player.play().catch(() => {});
        else player.pause();
        return;
      }
      player.dataset.url = url;
      player.src = url;
      playerBox.hidden = false;
      now.textContent = playBtn.dataset.name;
      box.querySelectorAll(".ed2k-row.is-playing").forEach((el) => el.classList.remove("is-playing"));
      playBtn.closest(".ed2k-row").classList.add("is-playing");
      player.play().catch(() => {});  // 有声音的自动播放可能被浏览器拦，播放器里再点一次
      playerBox.scrollIntoView({ block: "nearest", behavior: "smooth" });
      return;
    }
    if (e.target.closest("#ed2k-player-stop")) return stop();
    if (e.target.closest("#ed2k-copyall")) {
      // 纯本地条目没有 ed2k 链接，复制全部时跳过
      return ed2kCopy(r.items.filter((i) => i.url).map((i) => i.url).join("\n"), e.target);
    }
    if (e.target.closest("#ed2k-goto-lib")) {
      const kw = r.keyword || (items[0] ? items[0].title : "");
      openEd2kManager(kw);
    }
    // 反向匹配猜错的本地条目：点忽略就摘掉（后端标 ignored，重扫也不回来）
    const ig = e.target.closest(".ed2k-local-ignore");
    if (ig && ig.dataset.fid) {
      ig.disabled = true;
      ig.textContent = "已忽略";
      try {
        await fetchJson("/api/local-media/drama-ignore", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ file_id: Number(ig.dataset.fid) }),
        });
        loadDramaEd2k(uid);  // 就地刷新，该行消失
      } catch { ig.disabled = false; ig.textContent = "忽略"; }
    }
  });
}

/* ---------- 管理弹层 ---------- */

function ed2kSkeleton() {
  document.getElementById("ed2k-body").innerHTML = `
    <button class="modal-close" id="ed2k-close" aria-label="关闭">×</button>
    <h2 class="ed2k-title">ED2K 链接库 <span class="ed2k-title-stats" id="ed2k-title-stats"></span></h2>

    <div class="ed2k-import">
      <textarea id="ed2k-paste" placeholder="粘贴 ed2k:// 链接（一行一条，可整段连同标题注释一起粘）…"></textarea>
      <div class="ed2k-import-row">
        <input type="file" id="ed2k-file" accept=".txt,text/plain" hidden>
        <button class="ed2k-mini" id="ed2k-pick">选择 TXT…</button>
        <button class="ed2k-mini primary" id="ed2k-do-import" disabled>导入</button>
        <button class="ed2k-mini" id="ed2k-do-rematch" title="dramas.db 更新后重跑匹配">重跑匹配</button>
        <button class="ed2k-mini" id="ed2k-do-export">导出全部</button>
        <span class="ed2k-hint">支持 UTF-8 / GBK；库内已有链接自动跳过</span>
      </div>
      <div class="ed2k-notice" id="ed2k-notice" hidden></div>
    </div>

    <div class="ed2k-local" id="ed2k-local">
      <div class="ed2k-local-row">
        <label for="ed2k-local-dir">本地视频目录</label>
        <input id="ed2k-local-dir" type="text" placeholder="填 ED2K 文件下载到的目录，如 D:\\ED2K\\Downloads" autocomplete="off">
        <button class="ed2k-mini primary" id="ed2k-local-save">保存并重扫</button>
        <button class="ed2k-mini" id="ed2k-local-rescan">重新扫描</button>
      </div>
      <div class="ed2k-local-status" id="ed2k-local-status">未配置</div>
    </div>

    <div class="ed2k-bar">
      <input id="ed2k-q" type="search" placeholder="搜索剧名 / 文件名 / HASH" autocomplete="off">
      <div class="chip-group" id="ed2k-status-chips">
        <button class="chip active" data-status="">全部</button>
        <button class="chip" data-status="matched">已匹配</button>
        <button class="chip" data-status="auto">自动匹配</button>
        <button class="chip" data-status="unmatched">未入库</button>
        <button class="chip" data-status="ignored">已忽略</button>
      </div>
    </div>

    <div id="ed2k-list" class="ed2k-list"><div class="loading">加载中…</div></div>
    <nav class="pager" id="ed2k-pager" hidden>
      <button id="ed2k-prev" class="page-btn">‹ 上一页</button>
      <span id="ed2k-pageinfo" class="page-info"></span>
      <button id="ed2k-next" class="page-btn">下一页 ›</button>
    </nav>`;

  ed2kBindToolbar();
  ed2kBindList();
  // 关闭按钮是骨架的一部分：每次骨架创建后绑定（#ed2k-close 首次渲染前不存在，
  // 不能在 bindEd2kManager() 里提前绑定）
  document.getElementById("ed2k-close").onclick = closeEd2kManager;
  ed2kState.rendered = true;
}

function ed2kNotice(kind, html) {
  const box = document.getElementById("ed2k-notice");
  box.hidden = false;
  box.className = "ed2k-notice is-" + kind;
  box.innerHTML = html;
}

function ed2kBindToolbar() {
  const paste = document.getElementById("ed2k-paste");
  const file = document.getElementById("ed2k-file");
  const doImport = document.getElementById("ed2k-do-import");
  const pending = { file: null, text: "" };

  const refresh = () => {
    pending.text = paste.value.trim();
    doImport.disabled = !pending.text && !pending.file;
  };
  paste.addEventListener("input", refresh);

  document.getElementById("ed2k-pick").onclick = () => file.click();
  file.addEventListener("change", () => {
    if (!file.files.length) return;
    pending.file = file.files[0];
    paste.value = `（已选择文件 ${pending.file.name}，可直接导入，或清空此处改为粘贴）`;
    refresh();
  });

  doImport.onclick = async () => {
    doImport.disabled = true;
    doImport.textContent = "导入中…";
    try {
      let text = pending.text, filename = "粘贴导入";
      if (pending.file) {
        text = await pending.file.text();
        filename = pending.file.name;
      }
      if (!text.trim()) throw new Error("内容为空");
      const r = await ed2kApi("POST", "/api/ed2k/import", { text, filename });
      const m = r.match ? Object.entries(r.match).map(([k, v]) => `${ED2K_STATUS[k].label} ${v} 组`).join("，") : "未重跑匹配";
      ed2kNotice("ok", `<b>${escapeHtml(r.filename)}</b>：解析 ${r.parsed} 条，新增 <b>${r.inserted}</b>，`
        + `重复 ${r.duplicated}，无效 ${r.invalid}，忽略 ${r.ignored}；匹配：${m}。库内共 ${r.total} 条。`);
      paste.value = ""; pending.file = null; file.value = "";
      ed2kState.page = 1;
      await Promise.all([ed2kLoadList(), ed2kLoadStats()]);
    } catch (err) {
      ed2kNotice("bad", "导入失败：" + escapeHtml(err.message));
    } finally {
      doImport.textContent = "导入";
      refresh();
    }
  };

  document.getElementById("ed2k-do-rematch").onclick = async () => {
    try {
      const r = await ed2kApi("POST", "/api/ed2k/rematch");
      const m = Object.entries(r.match).map(([k, v]) => `${ED2K_STATUS[k].label} ${v} 组`).join("，");
      ed2kNotice("ok", "匹配完成：" + m);
      ed2kLoadList();
    } catch (err) {
      ed2kNotice("bad", "匹配失败：" + escapeHtml(err.message));
    }
  };

  document.getElementById("ed2k-do-export").onclick = () => {
    const p = new URLSearchParams();
    if (ed2kState.q) p.set("q", ed2kState.q);
    if (ed2kState.status) p.set("status", ed2kState.status);
    window.open("/api/ed2k/export" + (p.toString() ? "?" + p : ""));
  };

  // 搜索（防抖）
  let timer;
  document.getElementById("ed2k-q").addEventListener("input", (e) => {
    clearTimeout(timer);
    timer = setTimeout(() => {
      ed2kState.q = e.target.value.trim();
      ed2kState.page = 1;
      ed2kLoadList();
    }, 300);
  });

  document.getElementById("ed2k-status-chips").addEventListener("click", (e) => {
    const chip = e.target.closest(".chip");
    if (!chip) return;
    ed2kState.status = chip.dataset.status;
    ed2kState.page = 1;
    document.querySelector("#ed2k-status-chips .active").classList.remove("active");
    chip.classList.add("active");
    ed2kLoadList();
  });

  // 本地视频目录：保存并重扫 / 重新扫描（后台线程，轮询进度）
  const localDir = document.getElementById("ed2k-local-dir");
  document.getElementById("ed2k-local-save").onclick = async () => {
    const root = localDir.value.trim();
    if (!root) { ed2kNotice("bad", "请先填写本地视频目录"); return; }
    try {
      await ed2kApi("POST", "/api/local-media/config", { root });
      ed2kLocalPoll();
    } catch (err) { ed2kNotice("bad", "保存失败：" + escapeHtml(err.message)); }
  };
  document.getElementById("ed2k-local-rescan").onclick = async () => {
    try {
      await ed2kApi("POST", "/api/local-media/rescan");
      ed2kLocalPoll();
    } catch (err) { ed2kNotice("bad", "重扫失败：" + escapeHtml(err.message)); }
  };
  ed2kLoadLocalStatus();
}

function ed2kFmtLocal(s) {
  if (!s.configured) return "未配置（填目录后点「保存并重扫」，详情页即可播放本地文件）";
  const pct = s.scan && s.scan.running ? ` · 扫描中 ${s.scan.pct}%` : "";
  const err = s.scan && s.scan.error ? ` · <span style="color:var(--accent)">${escapeHtml(s.scan.error)}</span>` : "";
  let r = "";
  if (s.scan && s.scan.result && !s.scan.running) {
    const res = s.scan.result;
    r = ` · 本次新增 ${res.added} / 更新 ${res.updated} / 消失 ${res.missing}，匹配 ${res.matched.added + res.matched.updated} 条`;
    if (res.drama_matched) {
      r += `，仅本地匹配 ${res.drama_matched.bound} 条` +
        (res.drama_matched.pending ? `（待确认 ${res.drama_matched.pending}）` : "");
    }
  }
  return `目录：<code>${escapeHtml(s.root)}</code> · ${s.files} 个视频 · 已匹配 ${s.matched} 条`
    + (s.drama_ok ? ` · 仅本地 ${s.drama_ok}` : "")
    + (s.missing ? ` · 失效 ${s.missing}` : "") + pct + err + r;
}

async function ed2kLoadLocalStatus() {
  const el = document.getElementById("ed2k-local-status");
  const dir = document.getElementById("ed2k-local-dir");
  if (!el || !dir) return;
  try {
    const s = await fetchJson("/api/local-media/status");
    el.innerHTML = ed2kFmtLocal(s);
    if (s.configured && !dir.value) dir.value = s.root;
  } catch { el.textContent = "本地视频库状态读取失败"; }
}

async function ed2kLocalPoll() {
  await ed2kLoadLocalStatus();
  const s = await fetchJson("/api/local-media/status").catch(() => null);
  if (s && s.scan && s.scan.running) setTimeout(ed2kLocalPoll, 400);
}

function ed2kBindList() {
  const list = document.getElementById("ed2k-list");

  list.addEventListener("click", async (e) => {
    const row = e.target.closest(".ed2k-row");
    if (!row) return;
    const hash = row.dataset.hash;

    const copy = e.target.closest(".ed2k-copy");
    if (copy) return ed2kCopy(copy.dataset.copy, copy);

    if (e.target.closest(".ed2k-del")) {
      if (!confirm("确定删除这条链接？")) return;
      try {
        await ed2kApi("DELETE", `/api/ed2k/${hash}`);
        row.remove();
        ed2kLoadStats();
      } catch (err) { ed2kNotice("bad", "删除失败：" + escapeHtml(err.message)); }
      return;
    }

    if (e.target.closest(".ed2k-ignore")) {
      try {
        await ed2kApi("POST", `/api/ed2k/${hash}/match`, { status: "ignored" });
        ed2kLoadList(); ed2kLoadStats();
      } catch (err) { ed2kNotice("bad", "操作失败：" + escapeHtml(err.message)); }
      return;
    }

    const bind = e.target.closest(".ed2k-bind");
    if (bind) {
      // 展开/收起行内绑定面板
      const existed = row.nextElementSibling;
      if (existed && existed.classList.contains("ed2k-bindpanel")) { existed.remove(); return; }
      document.querySelectorAll(".ed2k-bindpanel").forEach((el) => el.remove());
      const panel = document.createElement("div");
      panel.className = "ed2k-bindpanel";
      panel.innerHTML = `
        <div class="ed2k-bindbar">
          <input type="search" placeholder="搜索剧名绑定到…" autocomplete="off">
          <span class="ed2k-hint">点结果即绑定（method=manual，匹配引擎不覆盖）</span>
        </div>
        <div class="ed2k-bindresults"></div>`;
      row.after(panel);
      const input = panel.querySelector("input");
      const results = panel.querySelector(".ed2k-bindresults");
      input.focus();
      let timer;
      input.addEventListener("input", () => {
        clearTimeout(timer);
        timer = setTimeout(async () => {
          const qv = input.value.trim();
          if (!qv) { results.innerHTML = ""; return; }
          const data = await fetchJson(`/api/dramas?q=${encodeURIComponent(qv)}&page_size=8`);
          results.innerHTML = data.items.map((d) =>
            `<button class="ed2k-bindhit" data-uid="${escapeHtml(d.uid)}"
              data-title="${escapeHtml(d.title || "")}">${escapeHtml(d.title || d.uid)}
              <span class="ed2k-hint">${escapeHtml(d.uid)}${d.episode_count ? " · " + d.episode_count + "集" : ""}</span></button>`
          ).join("") || `<div class="ed2k-hint">没有找到剧</div>`;
        }, 250);
      });
      results.addEventListener("click", async (ev) => {
        const hit = ev.target.closest(".ed2k-bindhit");
        if (!hit) return;
        try {
          await ed2kApi("POST", `/api/ed2k/${hash}/match`, { uid: hit.dataset.uid });
          panel.remove();
          ed2kLoadList(); ed2kLoadStats();
        } catch (err) { ed2kNotice("bad", "绑定失败：" + escapeHtml(err.message)); }
      });
      return;
    }
  });

  document.getElementById("ed2k-prev").onclick = () => { ed2kState.page--; ed2kLoadList(); };
  document.getElementById("ed2k-next").onclick = () => { ed2kState.page++; ed2kLoadList(); };
}

async function ed2kLoadStats() {
  try {
    const s = await fetchJson("/api/ed2k/stats");
    document.getElementById("ed2k-title-stats").textContent =
      `${s.total} 条 · ${ed2kFmtBytes(s.bytes)} · ${s.titles} 个剧名`
      + ` · 已匹配 ${(s.matched || 0) - (s.auto || 0)} / 自动匹配 ${s.auto || 0}`
      + ` / 未入库 ${s.unmatched || 0}`
      + (s.stale ? ` · 失效 ${s.stale}` : "");
  } catch { /* 顶部统计失败不阻塞 */ }
}

async function ed2kLoadList() {
  const list = document.getElementById("ed2k-list");
  const pager = document.getElementById("ed2k-pager");
  list.innerHTML = `<div class="loading">加载中…</div>`;
  pager.hidden = true;

  const p = new URLSearchParams({ page: ed2kState.page, size: ed2kState.size });
  if (ed2kState.q) p.set("q", ed2kState.q);
  if (ed2kState.status) p.set("status", ed2kState.status);

  let data;
  try {
    data = await fetchJson(`/api/ed2k?${p}`);
  } catch {
    list.innerHTML = `<div class="empty">加载失败，请确认后端已启动</div>`;
    return;
  }

  if (!data.items.length) {
    list.innerHTML = `<div class="empty">没有符合条件的链接</div>`;
    return;
  }

  let lastTitle = null;
  list.innerHTML = data.items.map((it) => {
    const groupHeader = it.title !== lastTitle
      ? `<div class="ed2k-group">${escapeHtml(it.title || "（未识别剧名）")}</div>`
      : "";
    lastTitle = it.title;
    return groupHeader + ed2kRowHtml(it, { actions: true });
  }).join("");

  pager.hidden = data.pages <= 1;
  document.getElementById("ed2k-pageinfo").textContent = `第 ${data.page} / ${data.pages} 页（共 ${data.total} 条）`;
  document.getElementById("ed2k-prev").disabled = data.page <= 1;
  document.getElementById("ed2k-next").disabled = data.page >= data.pages;
}

/* ---------- 开关 ---------- */

function openEd2kManager(q = "") {
  const modal = document.getElementById("ed2k-modal");
  modal.hidden = false;
  document.body.style.overflow = "hidden";
  if (!ed2kState.rendered) ed2kSkeleton();
  if (q) {
    document.getElementById("ed2k-q").value = q;
    ed2kState.q = q;
    ed2kState.page = 1;
  }
  ed2kLoadStats();
  ed2kLoadList();
  ed2kLoadLocalStatus();
}

function closeEd2kManager() {
  const modal = document.getElementById("ed2k-modal");
  if (modal.hidden) return false;
  modal.hidden = true;
  document.body.style.overflow = "";
  return true;
}

function bindEd2kManager() {
  document.getElementById("btn-ed2k").onclick = () => openEd2kManager();
  // #ed2k-close 由 ed2kSkeleton() 动态创建，在 ed2kSkeleton() 内绑定；
  // 这里只绑页面加载时就存在的遮罩层
  document.getElementById("ed2k-mask").onclick = closeEd2kManager;
}

bindEd2kManager();
