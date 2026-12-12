#!/usr/bin/env python3
"""把压了白底的方形图标重做成真透明的一套 favicon（纯标准库，无第三方依赖）。

为什么需要它：RealFaviconGenerator 之类工具导出的图标常常已经把"透明"压平成
白底（PNG 四角 alpha=255、RGB≈254，ICO 的 32bpp 位图 alpha 全 255），放进
浏览器标签页就是一个白方块。本脚本按"从边缘泛洪找背景 -> 边缘带按亮度估
alpha -> 反预乘去掉白边"的顺序恢复透明度，再降采样出各尺寸。

输出（默认写入 frontend/favicon/）：
    favicon-96x96.png / web-app-manifest-192x192.png / web-app-manifest-512x512.png
    apple-touch-icon.png（iOS 不吃 alpha，按主题深色 #0f1115 铺底）
    favicon.ico（16/32/48 三尺寸，32bpp BGRA + AND 掩码）

母版（RealFaviconGenerator 的原始白底下载）不入库，备份在 `_build/favicon-master/`；
`frontend/favicon/` 里只放成品，重跑脚本会走"已带透明通道"分支直接降采样。

用法：
    .venv\\Scripts\\python.exe tools\\make_favicon.py
    .venv\\Scripts\\python.exe tools\\make_favicon.py --source favicon/web-app-manifest-512x512.png
"""
from __future__ import annotations

import argparse
import struct
import sys
import zlib
from collections import deque
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
# 源图可以是压了白底的母版，也可以是已经透明的成品（重跑时会跳过去底步骤）
DEFAULT_SOURCE = PROJECT_ROOT / "frontend" / "favicon" / "web-app-manifest-512x512.png"
DEFAULT_OUT = PROJECT_ROOT / "frontend" / "favicon"

# 背景判定的"近白"阈值：背景噪声在 239~254，取 232 留点余量
NEAR_WHITE = 232
# 反预乘用的背景基准色（背景均值，不是纯 255）
BG_BASE = 245.0
# 边缘羽化带宽（源图像素）：只在这个带里估 alpha，避免误伤图标内部的浅色
BAND = 2
# iOS 主屏图标不吃 alpha，铺这个底色（与前端 --bg 一致）
APPLE_BG = (15, 17, 21)


# ---------------------------------------------------------------------------
# PNG 读写
# ---------------------------------------------------------------------------

def read_png(path: Path) -> tuple[int, int, bytearray]:
    """只支持 8bit RGBA 非隔行 PNG（本项目的图标都是这种）。"""
    data = path.read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError(f"不是 PNG: {path}")
    pos, idat, w, h, depth, ctype, interlace = 8, b"", 0, 0, 0, 0, 0
    while pos < len(data):
        length, tag = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + length]
        if tag == b"IHDR":
            w, h, depth, ctype, _comp, _filt, interlace = struct.unpack(">IIBBBBB", body)
        elif tag == b"IDAT":
            idat += body
        pos += 12 + length
    if depth != 8 or ctype != 6 or interlace:
        raise ValueError(f"仅支持 8bit RGBA 非隔行：depth={depth} ctype={ctype} interlace={interlace}")

    raw = zlib.decompress(idat)
    stride = w * 4
    out = bytearray(h * stride)
    prev = bytearray(stride)
    p = 0
    for y in range(h):
        ftype = raw[p]
        p += 1
        line = bytearray(raw[p:p + stride])
        p += stride
        if ftype == 1:
            for i in range(4, stride):
                line[i] = (line[i] + line[i - 4]) & 255
        elif ftype == 2:
            for i in range(stride):
                line[i] = (line[i] + prev[i]) & 255
        elif ftype == 3:
            for i in range(stride):
                left = line[i - 4] if i >= 4 else 0
                line[i] = (line[i] + ((left + prev[i]) >> 1)) & 255
        elif ftype == 4:
            for i in range(stride):
                left = line[i - 4] if i >= 4 else 0
                upleft = prev[i - 4] if i >= 4 else 0
                up = prev[i]
                est = left + up - upleft
                pa, pb, pc = abs(est - left), abs(est - up), abs(est - upleft)
                pred = left if (pa <= pb and pa <= pc) else (up if pb <= pc else upleft)
                line[i] = (line[i] + pred) & 255
        out[y * stride:(y + 1) * stride] = line
        prev = line
    return w, h, out


def write_png(path: Path, w: int, h: int, rgba: bytes) -> None:
    stride = w * 4
    raw = bytearray()
    for y in range(h):
        raw.append(0)                      # filter: None
        raw += rgba[y * stride:(y + 1) * stride]

    def chunk(tag: bytes, body: bytes) -> bytes:
        return (struct.pack(">I", len(body)) + tag + body
                + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", w, h, 8, 6, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n"
                     + chunk(b"IHDR", ihdr)
                     + chunk(b"IDAT", zlib.compress(bytes(raw), 9))
                     + chunk(b"IEND", b""))


def write_ico(path: Path, images: list[tuple[int, int, bytes]]) -> None:
    """images: [(w, h, rgba)]，写 32bpp BGRA + 全 0 的 AND 掩码（alpha 说了算）。"""
    blobs = []
    for w, h, rgba in images:
        rows = []
        for y in range(h - 1, -1, -1):     # DIB 自下而上
            row = bytearray()
            for x in range(w):
                i = (y * w + x) * 4
                row += bytes((rgba[i + 2], rgba[i + 1], rgba[i], rgba[i + 3]))
            rows.append(bytes(row))
        xor = b"".join(rows)
        and_mask = b"\x00" * (((w + 31) // 32) * 4 * h)
        header = struct.pack("<IiiHHIIiiII", 40, w, h * 2, 1, 32, 0,
                             len(xor) + len(and_mask), 0, 0, 0, 0)
        blobs.append(header + xor + and_mask)

    out = struct.pack("<HHH", 0, 1, len(images))
    offset = 6 + 16 * len(images)
    entries = b""
    for (w, h, _rgba), blob in zip(images, blobs):
        entries += struct.pack("<BBBBHHII", w % 256, h % 256, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    path.write_bytes(out + entries + b"".join(blobs))


# ---------------------------------------------------------------------------
# 去白底
# ---------------------------------------------------------------------------

def strip_white_background(w: int, h: int, px: bytearray) -> bytearray:
    """返回新的 alpha 通道（0=透明）。px 的 RGB 会被就地反预乘修掉白边。"""
    total = w * h
    outside = bytearray(total)
    queue: deque[int] = deque()

    def near_white(i: int) -> bool:
        o = i * 4
        r, g, b = px[o], px[o + 1], px[o + 2]
        return min(r, g, b) >= NEAR_WHITE and (max(r, g, b) - min(r, g, b)) <= 12

    def seed(i: int) -> None:
        if not outside[i] and near_white(i):
            outside[i] = 1
            queue.append(i)

    for x in range(w):
        seed(x)
        seed((h - 1) * w + x)
    for y in range(h):
        seed(y * w)
        seed(y * w + w - 1)

    while queue:                            # 只吃"连通到边框"的白，内部留白不动
        i = queue.popleft()
        x, y = i % w, i // w
        if x > 0:
            seed(i - 1)
        if x < w - 1:
            seed(i + 1)
        if y > 0:
            seed(i - w)
        if y < h - 1:
            seed(i + w)

    band = bytearray(total)                 # 边缘羽化带：泛洪区往外扩 BAND 像素
    frontier = [i for i in range(total) if outside[i]]
    for _ in range(BAND):
        nxt: list[int] = []
        for i in frontier:
            x, y = i % w, i // w
            for nx, ny in ((x - 1, y), (x + 1, y), (x, y - 1), (x, y + 1)):
                if 0 <= nx < w and 0 <= ny < h:
                    j = ny * w + nx
                    if not outside[j] and not band[j]:
                        band[j] = 1
                        nxt.append(j)
        frontier = nxt

    alpha = bytearray(total)
    for i in range(total):
        if outside[i]:
            continue                        # alpha 保持 0
        o = i * 4
        if band[i]:
            darkest = min(px[o], px[o + 1], px[o + 2])
            a = (NEAR_WHITE - darkest) / (NEAR_WHITE - 30.0)
            a = 0.0 if a < 0 else (1.0 if a > 1 else a)
            alpha[i] = int(round(a * 255))
            if 0 < a < 1:                   # 反预乘：C = (C - (1-a)*bg) / a
                for k in range(3):
                    c = (px[o + k] - (1 - a) * BG_BASE) / a
                    px[o + k] = 0 if c < 0 else (255 if c > 255 else int(round(c)))
        else:
            alpha[i] = 255
    return alpha


def composite_on(w: int, h: int, px: bytearray, alpha: bytearray,
                 bg: tuple[int, int, int]) -> bytearray:
    """把透明图标铺到实色底上（iOS 主屏图标用）。"""
    out = bytearray(w * h * 4)
    for i in range(w * h):
        a = alpha[i] / 255.0
        o = i * 4
        for k in range(3):
            out[o + k] = int(round(px[o + k] * a + bg[k] * (1 - a)))
        out[o + 3] = 255
    return out


# ---------------------------------------------------------------------------
# 降采样（面积平均 + 预乘 alpha）
# ---------------------------------------------------------------------------

def _axis_weights(src_n: int, dst_n: int) -> list[list[tuple[int, float]]]:
    scale = src_n / dst_n
    table = []
    for d in range(dst_n):
        start, end = d * scale, (d + 1) * scale
        weights = []
        i = int(start)
        while i < end:
            cov = min(end, i + 1) - max(start, i)
            if cov > 0:
                weights.append((i, cov / scale))
            i += 1
        table.append(weights)
    return table


def resize_rgba(sw: int, sh: int, rgba: bytearray, tw: int, th: int) -> bytearray:
    if (sw, sh) == (tw, th):
        return bytearray(rgba)
    # 预乘
    pre = [0.0] * (sw * sh * 4)
    for i in range(sw * sh):
        a = rgba[i * 4 + 3] / 255.0
        o = i * 4
        pre[o] = rgba[o] * a
        pre[o + 1] = rgba[o + 1] * a
        pre[o + 2] = rgba[o + 2] * a
        pre[o + 3] = rgba[o + 3]

    wx = _axis_weights(sw, tw)
    tmp = [0.0] * (tw * sh * 4)             # 横向
    for y in range(sh):
        row = y * sw * 4
        for dx, weights in enumerate(wx):
            acc0 = acc1 = acc2 = acc3 = 0.0
            for sx, wt in weights:
                o = row + sx * 4
                acc0 += pre[o] * wt
                acc1 += pre[o + 1] * wt
                acc2 += pre[o + 2] * wt
                acc3 += pre[o + 3] * wt
            o = (y * tw + dx) * 4
            tmp[o], tmp[o + 1], tmp[o + 2], tmp[o + 3] = acc0, acc1, acc2, acc3

    wy = _axis_weights(sh, th)
    out = bytearray(tw * th * 4)            # 纵向
    for dy, weights in enumerate(wy):
        for x in range(tw):
            acc0 = acc1 = acc2 = acc3 = 0.0
            for sy, wt in weights:
                o = (sy * tw + x) * 4
                acc0 += tmp[o] * wt
                acc1 += tmp[o + 1] * wt
                acc2 += tmp[o + 2] * wt
                acc3 += tmp[o + 3] * wt
            o = (dy * tw + x) * 4
            a = acc3
            if a <= 0:
                continue
            k = 255.0 / a if a < 255.0 else 1.0
            out[o] = min(255, int(round(acc0 * k)))
            out[o + 1] = min(255, int(round(acc1 * k)))
            out[o + 2] = min(255, int(round(acc2 * k)))
            out[o + 3] = min(255, int(round(a)))
    return out


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------

def main() -> int:
    ap = argparse.ArgumentParser(description="把白底图标重做成透明 favicon")
    ap.add_argument("--source", default=str(DEFAULT_SOURCE), help="源 PNG（白底、正方形）")
    ap.add_argument("--out", default=str(DEFAULT_OUT), help="输出目录（默认 frontend/favicon）")
    args = ap.parse_args()

    src = Path(args.source)
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    w, h, px = read_png(src)
    if w != h:
        print(f"!! 源图不是正方形: {w}x{h}", file=sys.stderr)
        return 1

    has_alpha = any(px[i] < 250 for i in range(3, len(px), 4))
    if has_alpha:
        print("源图已带透明通道，跳过去白底（直接降采样）")
        alpha = bytearray(px[i] for i in range(3, len(px), 4))
    else:
        alpha = strip_white_background(w, h, px)
    transparent = bytearray(w * h * 4)
    for i in range(w * h):
        o = i * 4
        transparent[o:o + 3] = px[o:o + 3]
        transparent[o + 3] = alpha[i]

    clear = sum(1 for a in alpha if a == 0)
    print(f"源图 {w}x{h}：全透明像素 {clear}/{w * h}（{clear * 100 // (w * h)}%）")

    for size in (512, 192, 96):
        name = {512: "web-app-manifest-512x512.png",
                192: "web-app-manifest-192x192.png",
                96: "favicon-96x96.png"}[size]
        write_png(out_dir / name, size, size, resize_rgba(w, h, transparent, size, size))
        print(f"  + {name}")

    apple = composite_on(w, h, px, alpha, APPLE_BG)
    write_png(out_dir / "apple-touch-icon.png", 180, 180,
              resize_rgba(w, h, apple, 180, 180))
    print("  + apple-touch-icon.png（铺 #0f1115 底）")

    ico_images = []
    for size in (48, 32, 16):
        ico_images.append((size, size, resize_rgba(w, h, transparent, size, size)))
    write_ico(out_dir / "favicon.ico", ico_images)
    print("  + favicon.ico（16/32/48，带 alpha）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
