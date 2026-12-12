#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ED2K 匹配引擎：把链接库里的剧名关联到 dramas.db 的剧。

用法（项目根目录下）：

    .venv/Scripts/python.exe match_ed2k.py            # 匹配并写库
    .venv/Scripts/python.exe match_ed2k.py --dry-run  # 只看结果，不写库
    .venv/Scripts/python.exe match_ed2k.py --dramas-db other.db

设计（详见 .workbuddy 工作日志 2026-11-27）：

- 匹配单位是「标题组」：同一次导入里拆出同名的链接视为一部剧，
  组内文件数与 dramas.episode_count 的接近度是跨候选仲裁的关键信号；
- 逐档降级打分（可解释，参考 hgdb）：
    exact    归一化后完全相等                    1.0
    compound 复合标题的全部片段都命中同一部剧      0.95
    fragment 复合标题的某个片段与剧名完全相等      0.9
    contains 归一化后互为子串                     0.75
    fuzzy    difflib 相似度 >= 0.85              相似度
  最终分 = 剧名分 * (0.75 + 0.25 * 集数一致度)；exact 不打折；
- 状态判定：
    matched    最高分 >= 0.85 且次候选差距够大 → 正常自动匹配；
               分数不够但有最佳猜测 → 绑最佳猜测，method=auto 标注
               「自动匹配」（note 记录依据），候选留在 candidates 供人工复核改绑
    unmatched  连候选都没有
    （旧 ambiguous 状态已取消：一律自动绑最佳猜测，不再等人工确认）
- 跨站同名剧（xduanju/huangguoai/hub51 各一份）算同一内容：主候选取
  集数最接近者（平局按站点偏好），全部记入 candidates；
- 人工决策不被覆盖：match_status=ignored 或 match_method=manual 的链接跳过；
  method=auto 是自动决策，重跑匹配时会随最新库重新计算。
"""
import argparse
import json
import re
import sqlite3
import sys
from difflib import SequenceMatcher
from pathlib import Path

from ed2k import normalize_title, title_compounds
from ed2kdb import DEFAULT_DB as ED2K_DB_DEFAULT, Ed2kRepo
import xdj_config

DRAMAS_DB_DEFAULT = xdj_config.db_path()

FUZZY_MIN = 0.85        # difflib 相似度准入线
AUTO_MATCH_MIN = 0.85   # 自动绑定的最终分门槛
AMBIG_MARGIN = 0.9      # 次候选（不同剧名）达到最高分的 90% → 判歧义
SITE_PREF = {'xduanju': 0, 'huangguoai': 1, 'hub51': 2}


def _fold(text):
    """比对用折叠：去空白 + casefold（中文不受影响，英文统一大小写）。"""
    return re.sub(r'\s+', '', text or '').casefold()


# ---------------------------------------------------------------------------
# dramas.db 读取（只读）
# ---------------------------------------------------------------------------

def load_dramas(db_path) -> list[dict]:
    path = Path(db_path)
    if not path.is_file():
        raise FileNotFoundError(f'短剧库不存在: {path}（先运行 import_site_data.py）')
    con = sqlite3.connect(f'file:{path.as_posix()}?mode=ro', uri=True)
    con.row_factory = sqlite3.Row
    try:
        rows = con.execute(
            'SELECT uid, site, title, episode_count FROM dramas').fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows]


def build_index(dramas: list[dict]) -> dict[str, list[dict]]:
    """归一化剧名 → 剧条目列表。跨站同名剧天然落到同一个键下。"""
    index: dict[str, list[dict]] = {}
    for d in dramas:
        title = (d.get('title') or '').strip()
        if not title:
            continue
        key = _fold(normalize_title(title))
        if len(key) < 2:          # 归一化后太短，撞库风险大于价值
            continue
        index.setdefault(key, []).append(d)
    return index


# ---------------------------------------------------------------------------
# 打分与判定
# ---------------------------------------------------------------------------

def _fit(files: int, ep_count) -> float:
    """集数一致度：1 = 完全吻合，0 = 完全不符；无集数信息给中性值 0.5。"""
    if not ep_count or not files:
        return 0.5
    return 1.0 - min(1.0, abs(files - ep_count) / max(files, ep_count))


def _score_title(key, part_keys, dkey):
    """剧名档位打分，返回 (title_score, method) 或 None。"""
    if key == dkey:
        return 1.0, 'exact'
    # 复合标题「A.B」的全部片段都指向同一部剧 → 强绑定
    if len(part_keys) > 1 and all(p == dkey for p in part_keys):
        return 0.95, 'compound'
    if any(p == dkey for p in part_keys):
        return 0.9, 'fragment'
    if len(key) >= 2 and len(dkey) >= 2 and (key in dkey or dkey in key):
        return 0.75, 'contains'
    ratio = SequenceMatcher(None, key, dkey).ratio()
    if ratio >= FUZZY_MIN:
        return ratio, 'fuzzy'
    return None


def decide(title: str, files: int, index: dict) -> dict:
    """对一个标题组做匹配决策，返回判定结果 dict（不落库）。"""
    key = _fold(normalize_title(title))
    part_keys = [_fold(normalize_title(p)) for p in title_compounds(title)[1]]

    cands = []
    for dkey, entries in index.items():
        hit = _score_title(key, part_keys, dkey)
        if not hit:
            continue
        ts, method = hit
        for d in entries:
            fit = _fit(files, d.get('episode_count'))
            final = ts if ts >= 1.0 else ts * (0.75 + 0.25 * fit)
            cands.append({
                'uid': d['uid'], 'site': d['site'], 'title': d['title'],
                'ep': d.get('episode_count'), 'fit': round(fit, 3),
                'score': round(final, 4), 'method': method, 'key': dkey,
            })

    if not cands:
        return {'status': 'unmatched', 'uid': None, 'method': 'none',
                'score': None, 'candidates': []}

    cands.sort(key=lambda c: -c['score'])
    top = cands[0]
    # 同键 = 同一内容跨站重复；主候选取集数最接近者（平局按站点偏好）
    same = [c for c in cands if c['key'] == top['key']]
    primary = max(same, key=lambda c: (c['fit'], -SITE_PREF.get(c['site'], 9)))
    others = [c for c in cands if c['key'] != top['key']]

    if top['score'] >= AUTO_MATCH_MIN and \
            (not others or others[0]['score'] < top['score'] * AMBIG_MARGIN):
        status, method, note = 'matched', primary['method'], ''
    else:
        # 分数不够但有明确最佳猜测 → 直接绑，method=auto 标注「自动匹配」；
        # 全部候选留在 candidates 里，管理视图随时可人工改绑（改后 method=manual，
        # 重跑不再覆盖）
        status = 'matched'
        method = 'auto'
        note = (f"自动匹配：{primary['method']} 分 {top['score']:.2f}，"
                f"候选 {len(cands)} 个")

    payload = [{k: c[k] for k in ('uid', 'site', 'title', 'ep', 'fit',
                                  'score', 'method')} for c in cands[:20]]
    return {'status': status, 'uid': primary['uid'], 'method': method,
            'score': top['score'], 'candidates': payload, 'note': note}


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def run(repo: Ed2kRepo, dramas_db, *, dry_run=False) -> dict:
    """匹配全部链接并写库（dry_run=True 只算不写）。返回统计。"""
    index = build_index(load_dramas(dramas_db))

    groups: dict[str, dict] = {}
    for digest, title, status, method, stale in repo.links_for_match():
        g = groups.setdefault(title, {'files': 0, 'links': [],
                                      'skipped': []})
        if status == 'ignored' or method == 'manual':
            g['skipped'].append(digest)
            continue
        if not stale:
            g['files'] += 1          # stale 链接参与匹配但不计入集数推断
        g['links'].append(digest)

    results = {t: decide(t, g['files'], index)
               for t, g in groups.items() if g['links']}

    if not dry_run:
        for title, g in groups.items():
            r = results.get(title)
            if not r:
                continue
            for digest in g['links']:
                repo.set_match(digest, status=r['status'], uid=r['uid'],
                               method=r['method'], score=r['score'],
                               candidates=r['candidates'], note=r.get('note'))

    return {'groups': groups, 'results': results,
            'skipped_total': sum(len(g['skipped']) for g in groups.values())}


def print_report(out: dict) -> None:
    groups = out['groups']
    rows = sorted(groups.items(),
                  key=lambda kv: (-len(kv[1]['links']), kv[0]))
    mark = {'matched': '✓', 'ambiguous': '?', 'unmatched': '✗'}
    for title, g in rows:
        r = out['results'].get(title)
        if not r:
            continue
        m = '≈' if r['method'] == 'auto' else mark.get(r['status'], ' ')
        # ≈ = 自动绑定最佳猜测（分数不够严格门槛），可人工改绑
        note = ''
        if r['uid']:
            top = next((c for c in r['candidates'] if c['uid'] == r['uid']),
                       r['candidates'][0] if r['candidates'] else None)
            if top:
                note = (f"→ [{top['title']}] {r['uid']} "
                        f"({top['method']}, 分 {r['score']:.2f}, "
                        f"文件 {g['files']} vs 库 {top['ep']} 集)")
        else:
            note = '→ 库里没有候选'
        extra = f"（候选 {len(r['candidates'])} 个）" if r['candidates'] else ''
        skipped = f"，跳过 {len(g['skipped'])} 条人工决策" if g['skipped'] else ''
        print(f"  {m} [{title}] {len(g['links'])} 条"
              f"{skipped}\n      {r['status']} {note}{extra}")


def main() -> int:
    parser = argparse.ArgumentParser(description="ED2K 链接 ↔ 短剧库匹配引擎")
    parser.add_argument('--dramas-db', default=str(DRAMAS_DB_DEFAULT),
                        help="dramas.db 路径（默认本站 data/catalog/active/dramas.db）")
    parser.add_argument('--ed2k-db', default=str(ED2K_DB_DEFAULT),
                        help="ed2k.sqlite3 路径")
    parser.add_argument('--dry-run', action='store_true', help="只看结果不写库")
    args = parser.parse_args()

    repo = Ed2kRepo(args.ed2k_db)
    out = run(repo, args.dramas_db, dry_run=args.dry_run)

    print(f"匹配 {len(out['results'])} 个标题组"
          f"{'（dry-run，不写库）' if args.dry_run else ''}，"
          f"跳过人工决策 {out['skipped_total']} 条：\n")
    print_report(out)

    counts = {}
    for r in out['results'].values():
        counts[r['status']] = counts.get(r['status'], 0) + 1
    print(f"\n汇总: " + '，'.join(f"{k} {v} 组" for k, v in sorted(counts.items()))
          + "（按标题组计）")
    return 0


if __name__ == '__main__':
    sys.exit(main())
