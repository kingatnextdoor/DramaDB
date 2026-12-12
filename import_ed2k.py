#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把 ED2K 清单文件导入 data/user/ed2k.sqlite3（本站人工数据库）。

用法（项目根目录下）：

    .venv/Scripts/python.exe import_ed2k.py                    # 默认 data/user/ss.txt
    .venv/Scripts/python.exe import_ed2k.py -i 清单1.txt -i 清单2.txt
    .venv/Scripts/python.exe import_ed2k.py --db other.sqlite3

导入语义（UPSERT）：
- 新链接插入；已有链接只刷新 last_seen_at、清 stale，不覆盖首次来源；
- 同一来源文件重导时，该来源里已消失的链接标 stale=1（不删除）；
- 匹配列（matched_uid 等）本脚本不写 —— 匹配引擎是独立步骤。

匹配跑完前所有链接 match_status=pending；导入报告按「标题组」汇总，
让人一眼看清这份清单到底包含哪几部剧、哪些行解析失败。
"""
import argparse
import sys
from pathlib import Path

from ed2k import decode_bytes, parse_links
from ed2kdb import DEFAULT_DB, Ed2kRepo
import xdj_config


def import_file(repo: Ed2kRepo, path: Path) -> tuple[dict, list[dict]]:
    """读文件 -> 解码 -> 入库，返回 (导入统计, 解析出的链接列表)。"""
    raw = path.read_bytes()
    text, encoding = decode_bytes(raw)
    parsed = parse_links(text)
    result = repo.import_text(text, filename=path.name, size_bytes=len(raw))
    result['encoding'] = encoding
    return result, parsed['links']


def print_report(result: dict, links: list[dict]) -> None:
    print(f"  {result['filename']}（{result['encoding']}）: "
          f"行 {result['lines']}，解析 {result['parsed']}，"
          f"新增 {result['inserted']}，重复 {result['duplicated']}，"
          f"无效 {result['invalid']}，忽略 {result['ignored']}")
    if result['invalid']:
        print(f"    !! 有 {result['invalid']} 行含 ed2k:// 但格式不对"
              f"（常见原因：hash 复制缺角/混入非十六进制字符），已跳过不落库")
    # 按标题组汇总：一份清单通常就是几部剧
    groups = {}
    for link in links:
        groups.setdefault(link['title'], []).append(link)
    for title, group in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        eps = sorted({l['episode'] for l in group if l['episode'] is not None})
        span = f"第 {min(eps)}–{max(eps)} 集" if eps else "集号未识别"
        size_mb = sum(l['size'] for l in group) / 1e6
        print(f"    · [{title}] {len(group)} 个文件（{span}，约 {size_mb:.0f} MB）")


def main() -> int:
    parser = argparse.ArgumentParser(description="导入 ED2K 清单到独立链接库")
    parser.add_argument('-i', '--input', action='append', default=[],
                        help="清单文件路径（可多次传入；默认 data/user/ss.txt）")
    parser.add_argument('--db', default=str(DEFAULT_DB), help="链接库路径")
    args = parser.parse_args()

    inputs = [Path(p) for p in args.input] or [xdj_config.user_path("ss.txt")]
    missing = [p for p in inputs if not p.is_file()]
    if missing:
        print('找不到输入文件: ' + ', '.join(str(p) for p in missing))
        return 1

    repo = Ed2kRepo(args.db)
    print(f'链接库: {repo.db_path}')
    for path in inputs:
        result, links = import_file(repo, path)
        print_report(result, links)

    stats = repo.stats()
    print(f"\n库内累计: {stats['total']} 条链接，{stats['titles']} 个剧名，"
          f"共 {stats['bytes'] / 1e9:.2f} GB；"
          f"匹配状态 pending {stats['pending']}（匹配引擎尚未运行）")
    print('下一步: 运行匹配引擎把 match_status 从 pending 改写为 matched/ambiguous/unmatched')
    return 0


if __name__ == '__main__':
    sys.exit(main())
