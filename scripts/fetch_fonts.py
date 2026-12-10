#!/usr/bin/env python3
"""下载并自托管 Google Fonts 字体，生成 fonts/fonts.css。

国内网络访问 fonts.googleapis.com 不稳定甚至超时，页面部署上线后必须自托管字体，
否则会退化成系统兜底字体，整套配色与排版都会走形。

只保留 latin 与 latin-ext 两个子集：页面正文是中文，走系统字体栈
（PingFang SC / Songti SC / Microsoft YaHei），西文与数字才用这三款。

@font-face 声明保持 Google 原始结构（一个字重一条），渲染结果与走 googleapis
时完全一致，只把字体文件搬到本地。

用法:
    python3 scripts/fetch_fonts.py            # 下载到 fonts/ 并生成 fonts/fonts.css
    python3 scripts/fetch_fonts.py --check    # 只检查本地字体是否齐全，不联网
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import urllib.request

CSS_URL = (
    "https://fonts.googleapis.com/css2"
    "?family=DM+Serif+Display:ital@0;1"
    "&family=JetBrains+Mono:wght@400;500;700"
    "&family=Outfit:wght@400;500;600;700"
    "&display=swap"
)
UA = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
KEEP_SUBSETS = ("latin", "latin-ext")
TIMEOUT = 25

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FONT_DIR = os.path.join(ROOT, "fonts")
CSS_OUT = os.path.join(FONT_DIR, "fonts.css")

BLOCK_RE = re.compile(r"/\*\s*([a-z0-9-]+)\s*\*/\s*(@font-face\s*\{.*?\})", re.S)
URL_RE = re.compile(r"url\((https://fonts\.gstatic\.com/[^)]+\.woff2)\)")
WEIGHT_RE = re.compile(r"font-weight:\s*([0-9]+)")
STYLE_RE = re.compile(r"font-style:\s*([a-z]+)")
FAMILY_RE = re.compile(r"font-family:\s*'([^']+)'")
RANGE_RE = re.compile(r"unicode-range:\s*([^;]+);")


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def fetch(url: str, timeout: int = TIMEOUT) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def parse(css: str) -> list[dict]:
    """把 CSS 切成 {subset, family, style, weight, url, urange} 列表。"""
    blocks = []
    for subset, body in BLOCK_RE.findall(css):
        if subset not in KEEP_SUBSETS:
            continue
        url_match = URL_RE.search(body)
        if not url_match:
            continue
        family_match = FAMILY_RE.search(body)
        weight_match = WEIGHT_RE.search(body)
        style_match = STYLE_RE.search(body)
        range_match = RANGE_RE.search(body)
        blocks.append(
            {
                "subset": subset,
                "family": family_match.group(1) if family_match else "Unknown",
                "weight": weight_match.group(1) if weight_match else "400",
                "style": style_match.group(1) if style_match else "normal",
                "url": url_match.group(1),
                "urange": range_match.group(1).strip() if range_match else "U+0000-00FF",
            }
        )
    return blocks


def assign_names(blocks: list[dict]) -> dict[str, str]:
    """给每个唯一字体文件 URL 分配一个稳定文件名（URL -> 文件名）。"""
    group_urls: dict[tuple, list[str]] = {}
    for block in blocks:
        key = (block["family"], block["style"], block["subset"])
        urls = group_urls.setdefault(key, [])
        if block["url"] not in urls:
            urls.append(block["url"])

    mapping: dict[str, str] = {}
    for (family, style, subset), urls in group_urls.items():
        stem = f"{slug(family)}-{style}-{subset}"
        for index, url in enumerate(urls):
            # 同一组只有一个文件时不用带序号；可变字体的多字重共享同一文件
            name = f"{stem}.woff2" if len(urls) == 1 else f"{stem}-{index + 1}.woff2"
            mapping[url] = name
    return mapping


def build_css(blocks: list[dict], mapping: dict[str, str]) -> str:
    lines = [
        "/* 自托管字体：由 scripts/fetch_fonts.py 生成，勿手工编辑。",
        " * 源: " + CSS_URL,
        " * 仅保留 latin / latin-ext 子集，中文走系统字体栈。 */",
        "",
    ]
    for block in blocks:
        lines.append("@font-face {")
        lines.append(f"  font-family: '{block['family']}';")
        lines.append(f"  font-style: {block['style']};")
        lines.append(f"  font-weight: {block['weight']};")
        lines.append("  font-display: swap;")
        lines.append(
            f"  src: url(\"{mapping[block['url']]}\") format('woff2');"
        )
        lines.append(f"  unicode-range: {block['urange']};")
        lines.append("}")
        lines.append("")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true", help="只做本地完整性检查")
    args = parser.parse_args()

    if args.check:
        if not os.path.isfile(CSS_OUT):
            print("缺少 fonts/fonts.css")
            return 1
        css = open(CSS_OUT, encoding="utf-8").read()
        refs = re.findall(r'url\("([^"]+)"\)', css)
        missing = [r for r in refs if not os.path.isfile(os.path.join(FONT_DIR, r))]
        for ref in missing:
            print(f"缺少字体文件: {ref}")
        if missing:
            return 1
        print(f"字体齐全：{len(refs)} 个引用")
        return 0

    os.makedirs(FONT_DIR, exist_ok=True)

    try:
        css = fetch(CSS_URL)
    except Exception as exc:  # noqa: BLE001
        print(f"拉取字体 CSS 失败: {exc}", file=sys.stderr)
        return 1

    blocks = parse(css.decode("utf-8"))
    if not blocks:
        print("CSS 解析结果为空，Google Fonts 结构可能已变化", file=sys.stderr)
        return 1

    mapping = assign_names(blocks)

    for url, name in mapping.items():
        path = os.path.join(FONT_DIR, name)
        if os.path.isfile(path) and os.path.getsize(path) > 0:
            continue
        try:
            data = fetch(url)
        except Exception as exc:  # noqa: BLE001
            print(f"下载失败 {name}: {exc}", file=sys.stderr)
            return 1
        with open(path, "wb") as fh:
            fh.write(data)

    # 清掉上一版命名规则留下的旧文件
    keep = set(mapping.values()) | {"fonts.css"}
    for entry in os.listdir(FONT_DIR):
        if entry.endswith(".woff2") and entry not in keep:
            os.remove(os.path.join(FONT_DIR, entry))

    with open(CSS_OUT, "w", encoding="utf-8") as fh:
        fh.write(build_css(blocks, mapping))

    total = sum(
        os.path.getsize(os.path.join(FONT_DIR, n)) for n in mapping.values()
    )
    print(f"字体就绪：{len(mapping)} 个文件 / {total / 1024:.1f} KB -> fonts/")
    print(f"样式表: fonts/fonts.css（{len(blocks)} 条 @font-face）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
