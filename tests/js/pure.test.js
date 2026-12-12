/* 前端纯函数用例：node --test tests/js/
 *
 * 为什么要在 node 里测前端：筛选状态解析、URL 回写、标签墙挑选这三块是「改一行
 * 就悄悄坏一片」的地方，而浏览器手测覆盖不到边界（非法 sort、tag 里带逗号、
 * 折叠截断、已选标签不在池里……）。这些函数不碰 DOM，抽到 pure.js 后可以直测。
 *
 * 加载顺序刻意和 index.html 保持一致：sites.js → pure.js。
 */
"use strict";

const test = require("node:test");
const assert = require("node:assert/strict");
const path = require("node:path");

// sites.js 是给浏览器写的（挂 window.SITE_NAMES），这里补个 window 再加载，
// 顺带验证生成出来的文件在真实浏览器语义下也能跑
globalThis.window = globalThis;
require(path.join(__dirname, "..", "..", "frontend", "sites.js"));
const pure = require(path.join(__dirname, "..", "..", "frontend", "pure.js"));

const {
  DEFAULTS, escapeHtml, fmtViews, fmtDuration, siteName, coverSrc,
  parseFilters, buildQuery, selectTagWall,
} = pure;

/* ---------- 格式化 ---------- */

test("escapeHtml 覆盖全部 5 个敏感字符，null 不炸", () => {
  assert.equal(escapeHtml(`&<>"'`), "&amp;&lt;&gt;&quot;&#39;");
  assert.equal(escapeHtml(null), "");
  assert.equal(escapeHtml(undefined), "");
  assert.equal(escapeHtml(0), "0");
  assert.equal(escapeHtml("普通文本"), "普通文本");
});

test("fmtViews 按 万/亿 分档，null 返回空串", () => {
  assert.equal(fmtViews(null), "");
  assert.equal(fmtViews(0), "0");
  assert.equal(fmtViews(9999), "9999");
  assert.equal(fmtViews(10000), "1.0万");
  assert.equal(fmtViews(12345), "1.2万");
  assert.equal(fmtViews(99999999), "10000.0万");  // 未到亿，按万显示
  assert.equal(fmtViews(100000000), "1.0亿");
  assert.equal(fmtViews(123456789), "1.2亿");
});

test("fmtDuration 优先用源站文案，其次由秒数拼 m:ss", () => {
  assert.equal(fmtDuration({ duration_text: "02:30", duration_seconds: 150 }), "02:30");
  assert.equal(fmtDuration({ duration_seconds: 150 }), "2:30");
  assert.equal(fmtDuration({ duration_seconds: 5 }), "0:05");
  assert.equal(fmtDuration({ duration_seconds: 3600 }), "60:00");
  assert.equal(fmtDuration({}), "");
  assert.equal(fmtDuration({ duration_text: "", duration_seconds: 0 }), "");
});

test("coverSrc 优先本地封面，没有则退回源站 URL", () => {
  assert.equal(coverSrc({ cover_local: "covers/huangguoai/1.jpg" }), "/covers/huangguoai/1.jpg");
  assert.equal(coverSrc({ cover_local: "", cover_url: "https://x/1.jpg" }), "https://x/1.jpg");
  assert.equal(coverSrc({}), "");
});

test("siteName 认已注册站点，未知站点原样返回，空值不显示成 undefined", () => {
  assert.equal(siteName("huangguoai"), "黄果");
  assert.equal(siteName("xduanju"), "X短剧");
  assert.equal(siteName("brandnew"), "brandnew");
  assert.equal(siteName(""), "");
  assert.equal(siteName(undefined), "");
});

/* ---------- URL 状态 ---------- */

test("parseFilters 空串 / 无参数一律回落到默认值", () => {
  assert.deepEqual(parseFilters(""), { ...DEFAULTS });
  assert.deepEqual(parseFilters("?"), { ...DEFAULTS });
  assert.deepEqual(parseFilters(undefined), { ...DEFAULTS });
});

test("parseFilters 丢弃非法 sort / size / only，非法 page 夹到 1", () => {
  const f = parseFilters("?sort=乱写&size=7&only=fav,乱写,new&page=abc");
  assert.equal(f.sort, DEFAULTS.sort);
  assert.equal(f.pageSize, DEFAULTS.pageSize);
  assert.deepEqual(f.only, ["fav", "new"]);
  assert.equal(f.page, 1);

  assert.equal(parseFilters("?page=-5").page, 1);
  assert.equal(parseFilters("?page=3").page, 3);
  assert.equal(parseFilters("?size=24").pageSize, 24);
  assert.equal(parseFilters("?sort=publish").sort, "publish");
  assert.equal(parseFilters("?order=asc").order, "asc");
  assert.equal(parseFilters("?order=随便").order, "desc");
});

test("parseFilters 的标签：重复参数、去空、去重、限 20 个", () => {
  assert.deepEqual(parseFilters("?tag=甜宠&tag=都市&tag=甜宠").tags, ["甜宠", "都市"]);
  assert.deepEqual(parseFilters("?tag=%20甜宠%20&tag=&tag=都市").tags, ["甜宠", "都市"]);

  const many = Array.from({ length: 30 }, (_, i) => `tag=t${i}`).join("&");
  assert.equal(parseFilters("?" + many).tags.length, 20);
});

test("buildQuery 默认状态下产出空串，不往链接里塞垃圾", () => {
  assert.equal(buildQuery({ ...DEFAULTS }), "");
});

test("buildQuery 只写非默认项", () => {
  const qs = buildQuery({ ...DEFAULTS, site: "banana", page: 2 });
  assert.equal(qs, "site=banana&page=2");
});

test("buildQuery → parseFilters 往返不丢信息（含空格与逗号标签）", () => {
  const state = {
    page: 3, pageSize: 96, site: "huangguoai", q: "重生 复仇",
    sort: "publish", order: "asc",
    only: ["fav", "ed2k"],
    tags: ["甜宠,逆袭", "都市"],
  };
  assert.deepEqual(parseFilters(buildQuery(state)), state);
});

test("标签用重复参数而不是逗号分隔：标签本身带逗号也不会被拆坏", () => {
  const qs = buildQuery({ ...DEFAULTS, tags: ["A,B"] });
  assert.deepEqual(parseFilters(qs).tags, ["A,B"]);
});

/* ---------- 标签墙挑选 ---------- */

const POOL = [
  { tag: "都市", count: 120, blocked: false },
  { tag: "甜宠", count: 1, blocked: false },
  { tag: "悬疑", count: 2, blocked: false },
  { tag: "屏蔽词", count: 50, blocked: true },
];

test("全部站点：低于阈值的标签不出现", () => {
  const { rest, total } = selectTagWall(POOL, {});
  assert.deepEqual(rest.map((it) => it.tag), ["都市", "悬疑"]);
  assert.equal(total, 2);
});

test("选中站点：阈值降到 1，只出现 1 次的也铺出来", () => {
  const { rest, total } = selectTagWall(POOL, { site: "banana" });
  assert.deepEqual(rest.map((it) => it.tag), ["都市", "甜宠", "悬疑"]);
  assert.equal(total, 3);
});

test("被屏蔽的标签永不进墙", () => {
  for (const opts of [{}, { site: "banana" }]) {
    assert.ok(!selectTagWall(POOL, opts).rest.some((it) => it.tag === "屏蔽词"));
  }
});

test("已选标签置顶；池里没有的也保留，count 为 null", () => {
  const { head, rest } = selectTagWall(POOL, { chosen: ["悬疑", "已删除的标签"] });
  assert.deepEqual(head, [{ tag: "悬疑", count: 2 }, { tag: "已删除的标签", count: null }]);
  assert.deepEqual(rest.map((it) => it.tag), ["都市"]);  // 置顶过的不重复出现在下面
});

test("搜索大小写不敏感，matched 是截断前的命中数", () => {
  const pool = [
    { tag: "都市", count: 10 },
    { tag: "City", count: 9 },
    { tag: "city夜景", count: 8 },
  ];
  const { rest, matched, total } = selectTagWall(pool, { query: "  CITY ", limit: 1 });
  assert.equal(matched, 2);
  assert.equal(total, 3);
  assert.deepEqual(rest.map((it) => it.tag), ["City"]);  // limit=1 截断
});

test("折叠态截断到 limit，展开后全量；total 不受截断影响", () => {
  const pool = Array.from({ length: 200 }, (_, i) => ({ tag: `t${i}`, count: 5 }));
  const folded = selectTagWall(pool, {});
  assert.equal(folded.rest.length, pure.TAG_WALL_LIMIT);
  assert.equal(folded.total, 200);

  const opened = selectTagWall(pool, { expanded: true });
  assert.equal(opened.rest.length, 200);
  assert.equal(opened.total, 200);
});

test("selectTagWall 不改动入参", () => {
  const pool = [{ tag: "都市", count: 10 }];
  const chosen = ["都市"];
  const snapshot = JSON.stringify([pool, chosen]);
  selectTagWall(pool, { chosen, query: "都" });
  assert.equal(JSON.stringify([pool, chosen]), snapshot);
});
