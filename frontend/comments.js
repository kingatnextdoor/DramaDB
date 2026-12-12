/* 评论区：giscus（评论实体在 GitHub Discussions，本站只嵌 iframe）。
   · 配置从 GET /api/config 取一次；没配全不加载 giscus.app 脚本
   · term = <prefix>:<comment_key>，comment_key 由后端按归一化剧名选的主 uid，
     同剧跨站副本共享一条讨论、同名不同剧互相独立
   · 登录回跳 ?giscus=<session> 是整页跳转：要在 readUrl 之前消费，
     否则参数污染筛选、登录态丢失；回来后用 sessionStorage 记录的 uid 重开详情
   · 加载超过 8 秒给「去 GitHub 讨论区」直链兜底（国内网络不稳）
   本文件是普通全局脚本（非 module），函数挂 window，app.js 直接调用。 */
(function () {
  "use strict";

  var GISCUS_SRC = "https://giscus.app/client.js";
  var SESSION_KEY = "giscus-session";           // giscus client.js 写死的键
  var RETURN_KEY = "giscus:return-to";
  var TIMEOUT_MS = 8000;
  var confPromise = null;
  var loadTimer = null;

  function el(id) { return document.getElementById(id); }

  function commentsSectionHtml() {
    return '<div class="detail-section" id="comment-section">' +
      '<h3>评论 <span class="comments-note">GitHub 账号登录后发言，内容存在讨论区</span></h3>' +
      '<div class="comments" id="comment-box"><div class="loading">加载评论…</div></div>' +
      '</div>';
  }

  function loadConfig() {
    if (!confPromise) {
      confPromise = fetchJson("/api/config").catch(function () { return { giscus: null }; });
    }
    return confPromise;
  }

  function rememberLoginReturn(uid) {
    try { sessionStorage.setItem(RETURN_KEY, String(uid)); } catch (_) { /* 隐私模式忽略 */ }
  }
  function forgetLoginReturn() {
    try { sessionStorage.removeItem(RETURN_KEY); } catch (_) { /* 同上 */ }
  }

  /* 收下 ?giscus=<session>，返回登录前正在看的剧 uid */
  function consumeLoginReturn() {
    var url;
    try { url = new URL(location.href); } catch (_) { return ""; }
    var session = url.searchParams.get("giscus");
    if (!session) return "";
    try {
      // 与 client.js 写法一致：存 JSON 字符串，否则它 JSON.parse 失败会清空
      localStorage.setItem(SESSION_KEY, JSON.stringify(session));
    } catch (_) { /* 存不了也继续把地址洗干净 */ }
    url.searchParams.delete("giscus");
    history.replaceState(null, document.title, url.pathname + url.search + url.hash);
    var back = "";
    try {
      back = sessionStorage.getItem(RETURN_KEY) || "";
      sessionStorage.removeItem(RETURN_KEY);
    } catch (_) { /* 忽略 */ }
    return back;
  }

  /* giscus 用 <meta og:description> 当讨论描述：写上剧名，
     GitHub 讨论列表才不会全是 drama:uid。关弹层时还原页面自带的值。 */
  function tagDiscussion(uid, title) {
    var name = String(title || "").trim();
    if (!name) return;
    var meta = document.querySelector('meta[property="og:description"]');
    if (!meta) {
      meta = document.createElement("meta");
      meta.setAttribute("property", "og:description");
      meta.dataset.giscusCreated = "1";
      document.head.appendChild(meta);
    } else if (meta.dataset.giscusSaved === undefined) {
      meta.dataset.giscusSaved = meta.getAttribute("content") || "";
    }
    meta.setAttribute("content", name + "（ID " + uid + "）");
  }
  function restoreMeta() {
    document.querySelectorAll('meta[property="og:description"][data-giscus-created]')
      .forEach(function (m) { m.remove(); });
    document.querySelectorAll('meta[property="og:description"][data-giscus-saved]')
      .forEach(function (m) {
        m.setAttribute("content", m.dataset.giscusSaved);
        delete m.dataset.giscusSaved;
      });
  }

  function discussionUrl(g, term) {
    return "https://github.com/" + g.repo + "/discussions?q=" + encodeURIComponent(term);
  }

  function showHint(box, html) {
    if (box && box.isConnected) box.innerHTML = '<div class="hint">' + html + "</div>";
  }

  /* 打开详情时调用：异步挂载，不拖慢首屏 */
  async function mountComments(uid, title, commentKey) {
    var box = el("comment-box");
    if (!box) return;
    var conf = await loadConfig();
    if (!box.isConnected) return;   // 等配置期间可能已经换剧/关弹层

    var g = (conf || {}).giscus;
    var key = commentKey || uid;
    var term = g ? g.term_prefix + ":" + key : "";
    var link = g ? '<a href="' + escapeHtml(discussionUrl(g, term)) +
      '" target="_blank" rel="noreferrer">去 GitHub 讨论区</a>' : "";

    if (!g) {
      showHint(box, "评论区已关闭。想打开：把 <code>data/config.toml</code> 里 " +
        "<code>[giscus]</code> 的 <code>enabled = false</code> 删掉或改成 true，重启服务即可，" +
        "各项含义见 <code>config.example.toml</code>。");
      return;
    }
    // 同一部剧重复渲染时别把已加载的 iframe 冲掉
    if (box.dataset.term === term && box.querySelector("iframe.giscus-frame")) return;

    tagDiscussion(key, title);
    box.dataset.term = term;
    box.innerHTML = "";

    // 8 秒还没挂上 iframe：给直链兜底，不阻塞用户看评论
    clearTimeout(loadTimer);
    loadTimer = setTimeout(function () {
      if (!box.isConnected || box.dataset.term !== term) return;
      if (!box.querySelector("iframe.giscus-frame")) {
        showHint(box, "评论加载较慢（giscus.app 在国内可能不通）。" + link +
          " 查看或发言。");
      }
    }, TIMEOUT_MS);

    var script = document.createElement("script");
    script.src = GISCUS_SRC;
    script.async = true;
    script.crossOrigin = "anonymous";
    var attrs = {
      "data-repo": g.repo,
      "data-repo-id": g.repo_id,
      "data-category": g.category || "",
      "data-category-id": g.category_id,
      "data-mapping": g.mapping,
      "data-strict": "0",
      "data-reactions-enabled": "1",
      "data-emit-metadata": "0",
      "data-input-position": "top",
      "data-theme": g.theme,
      "data-lang": g.lang,
      "data-loading": "lazy",
      "data-term": term
    };
    Object.keys(attrs).forEach(function (k) { script.setAttribute(k, attrs[k]); });
    script.addEventListener("error", function () {
      clearTimeout(loadTimer);
      showHint(box, "giscus 脚本加载失败（网络不通？）。" + link + " 查看或发言。");
    });
    box.appendChild(script);
  }

  /* 关弹层/切剧时调用：清 iframe，别让 giscus 在后台轮询 */
  function unmountComments() {
    clearTimeout(loadTimer);
    var box = el("comment-box");
    if (box) {
      box.innerHTML = "";
      delete box.dataset.term;
    }
    restoreMeta();
  }

  window.commentsSectionHtml = commentsSectionHtml;
  window.mountComments = mountComments;
  window.unmountComments = unmountComments;
  window.rememberLoginReturn = rememberLoginReturn;
  window.forgetLoginReturn = forgetLoginReturn;
  window.consumeLoginReturn = consumeLoginReturn;
})();
