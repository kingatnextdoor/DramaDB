/* 屏蔽标签管理：屏蔽清单的增删 + 全量标签选择器（按剧数排序）。
   屏蔽后 /api/dramas 列表立即不返回带这些标签的剧（服务端全局生效，
   与收藏同性质，不进 URL 状态）。依赖 app.js 的全局工具
   escapeHtml / fetchJson；弹层骨架只建一次。 */
"use strict";

const tagsState = { rendered: false };

/* ---------- 弹层骨架（只建一次） ---------- */

function tagsSkeleton() {
  document.getElementById("tags-body").innerHTML = `
    <button class="modal-close" id="tags-close" aria-label="关闭">×</button>
    <h2 class="ed2k-title">屏蔽标签 <span class="ed2k-title-stats" id="tags-title-stats"></span></h2>
    <p class="tags-hint">带这些标签的剧不再出现在列表里；详情页直链、猜你喜欢不受影响。</p>

    <div class="tags-blocked" id="tags-blocked"><div class="loading">加载中…</div></div>

    <div class="ed2k-bar">
      <input id="tags-q" type="search" placeholder="搜索标签（按剧数排序）" autocomplete="off">
    </div>
    <div id="tags-list" class="tags-pool"><div class="loading">加载中…</div></div>`;

  document.getElementById("tags-close").onclick = closeTagManager;

  // 搜索（防抖）
  let timer;
  document.getElementById("tags-q").addEventListener("input", (e) => {
    clearTimeout(timer);
    timer = setTimeout(() => tagsLoadPool(e.target.value.trim()), 300);
  });

  // 选择器列表：点「屏蔽 / 取消屏蔽」（事件委托，列表每次重渲染）
  document.getElementById("tags-list").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-tag]");
    if (!btn) return;
    const tag = btn.dataset.tag;
    const blocked = btn.classList.contains("is-on");
    btn.disabled = true;
    try {
      if (blocked) {
        await fetchJson(`/api/hidden-tags/${encodeURIComponent(tag)}`,
                        { method: "DELETE" });
      } else {
        await fetchJson("/api/hidden-tags", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ tag }),
        });
      }
      await Promise.all([tagsLoadBlocked(), tagsLoadPool(tagsQuery())]);
      if (window.tagWallReload) tagWallReload();   // 首页标签墙去掉/恢复该标签
      loadList();   // 列表结果跟着变（总数 / 翻页）
    } catch (err) {
      alert("操作失败：" + err.message);
    } finally {
      btn.disabled = false;
    }
  });

  // 已屏蔽区的移除按钮
  document.getElementById("tags-blocked").addEventListener("click", async (e) => {
    const btn = e.target.closest("[data-unblock]");
    if (!btn) return;
    btn.disabled = true;
    try {
      await fetchJson(`/api/hidden-tags/${encodeURIComponent(btn.dataset.unblock)}`,
                      { method: "DELETE" });
      await Promise.all([tagsLoadBlocked(), tagsLoadPool(tagsQuery())]);
      if (window.tagWallReload) tagWallReload();
      loadList();
    } catch (err) {
      alert("操作失败：" + err.message);
    }
  });

  tagsState.rendered = true;
}

function tagsQuery() {
  return document.getElementById("tags-q").value.trim();
}

/* ---------- 数据 ---------- */

async function tagsLoadBlocked() {
  const box = document.getElementById("tags-blocked");
  let data;
  try {
    data = await fetchJson("/api/hidden-tags");
  } catch {
    box.innerHTML = `<div class="ed2k-hint">屏蔽清单加载失败</div>`;
    return;
  }
  const n = data.items.length;
  document.getElementById("tags-title-stats").textContent = `已屏蔽 ${n} 个标签`;

  box.innerHTML = n
    ? `<div class="tags-blocked-label">已屏蔽（点 × 移出）</div><div class="chip-group">` +
      data.items.map((it) =>
        `<span class="tags-blocked-chip">${escapeHtml(it.tag)}` +
        `<button class="tag-x" data-unblock="${escapeHtml(it.tag)}"
           title="移出屏蔽">×</button></span>`).join("") +
      `</div>`
    : `<div class="tags-blocked-label">暂无屏蔽标签，在下面点选或搜索。</div>`;
}

async function tagsLoadPool(q = "") {
  const list = document.getElementById("tags-list");
  list.innerHTML = `<div class="loading">加载中…</div>`;

  let data;
  try {
    const p = new URLSearchParams();
    if (q) p.set("q", q);
    data = await fetchJson("/api/tags" + (p.toString() ? "?" + p : ""));
  } catch {
    list.innerHTML = `<div class="empty">加载失败，请确认后端已启动</div>`;
    return;
  }

  if (!data.items.length) {
    list.innerHTML = `<div class="empty">没有匹配的标签</div>`;
    return;
  }

  list.innerHTML = data.items.map((it) =>
    `<div class="tags-row${it.blocked ? " is-blocked" : ""}">
      <span class="tags-name">${escapeHtml(it.tag)}</span>
      <span class="tags-count">${it.count} 部</span>
      <button class="ed2k-mini${it.blocked ? " is-on" : ""}" data-tag="${escapeHtml(it.tag)}">
        ${it.blocked ? "已屏蔽" : "屏蔽"}
      </button>
    </div>`).join("");
}

/* ---------- 开关 ---------- */

function openTagManager() {
  const modal = document.getElementById("tags-modal");
  modal.hidden = false;
  document.body.style.overflow = "hidden";
  if (!tagsState.rendered) tagsSkeleton();
  tagsLoadBlocked();
  tagsLoadPool(tagsQuery());
}

function closeTagManager() {
  const modal = document.getElementById("tags-modal");
  if (modal.hidden) return false;
  modal.hidden = true;
  document.body.style.overflow = "";
  return true;
}

function bindTagManager() {
  document.getElementById("btn-tags").onclick = () => openTagManager();
  // #tags-close 由 tagsSkeleton() 动态创建，在骨架里绑定；
  // 这里只绑页面加载时就存在的遮罩层
  document.getElementById("tags-mask").onclick = closeTagManager;
}

bindTagManager();
