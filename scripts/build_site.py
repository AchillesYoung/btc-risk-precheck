#!/usr/bin/env python3
"""把仓库根目录的页面组装成可直接托管的 site/ 目录。

Cloudflare Pages 与 GitHub Pages 都要求「发布目录根部有 index.html」。
仓库根目录同时放着 Python 源码与测试，不适合直接整目录发布，
所以由本脚本挑选需要上线的文件，汇总到 site/。

用法:
    python3 scripts/build_site.py           # 生成 site/（Cloudflare 风格，链接无后缀）
    python3 scripts/build_site.py --html-links  # 链接带 .html（GitHub Pages 风格）
    python3 scripts/build_site.py --serve   # 生成后起本地静态服务器预览
"""

from __future__ import annotations

import argparse
import http.server
import os
import shutil
import socketserver
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SITE = os.path.join(ROOT, "site")

# Cloudflare Pages 会把 /foo 重定向到 /foo.html，入口页链接写无后缀更顺；
# GitHub Pages 没有这层 pretty URL，链接必须带 .html。
CLEAN_LINKS = ("risk-precheck-designs", "risk-precheck", "freqtrade-deep-dive")

PAGES = (
    "index.html",
    "risk-precheck-designs.html",
    "risk-precheck.html",
    "freqtrade-deep-dive.html",
    "rsi-field-guide.html",
    "favicon.svg",
)
ASSET_DIRS = ("fonts", "klines")


def human(size: float) -> str:
    return f"{size / 1024:.1f} KB" if size < 1024 * 1024 else f"{size / 1024 / 1024:.1f} MB"


def build(html_links: bool = False) -> int:
    # 只清空目录内容，保留 site/ 本身：否则正在运行的预览服务器 cwd 会指向已删除的 inode
    if os.path.isdir(SITE):
        for entry in os.listdir(SITE):
            path = os.path.join(SITE, entry)
            if os.path.isdir(path):
                shutil.rmtree(path)
            else:
                os.remove(path)
    else:
        os.makedirs(SITE)

    missing = []
    for name in PAGES:
        src = os.path.join(ROOT, name)
        if not os.path.isfile(src):
            missing.append(name)
            continue
        dst = os.path.join(SITE, name)
        if html_links and name.endswith(".html"):
            with open(src, encoding="utf-8") as fh:
                data = fh.read()
            for link in CLEAN_LINKS:
                data = data.replace(f'href="{link}"', f'href="{link}.html"')
            with open(dst, "w", encoding="utf-8") as fh:
                fh.write(data)
        else:
            shutil.copy2(src, dst)

    for name in ASSET_DIRS:
        src = os.path.join(ROOT, name)
        if not os.path.isdir(src):
            missing.append(f"{name}/")
            continue
        shutil.copytree(src, os.path.join(SITE, name))

    if missing:
        print("缺少以下文件，未生成完整站点：", file=sys.stderr)
        for item in missing:
            print(f"  - {item}", file=sys.stderr)
        return 1

    total = 0
    count = 0
    for dirpath, _dirnames, filenames in os.walk(SITE):
        for filename in filenames:
            total += os.path.getsize(os.path.join(dirpath, filename))
            count += 1

    print(f"站点就绪：site/ 共 {count} 个文件 / {human(total)}")
    for name in PAGES:
        path = os.path.join(SITE, name)
        print(f"  {name:28s} {human(os.path.getsize(path))}")
    for name in ASSET_DIRS:
        sub = os.path.join(SITE, name)
        files = os.listdir(sub)
        size = sum(os.path.getsize(os.path.join(sub, f)) for f in files)
        print(f"  {name + '/':28s} {len(files)} 个文件 / {human(size)}")
    return 0


class PrettyHandler(http.server.SimpleHTTPRequestHandler):
    """把 /foo 解析到 /foo.html，与 Cloudflare Pages 的无后缀 URL 行为一致。"""

    def translate_path(self, path):
        clean = path.split("?", 1)[0].split("#", 1)[0]
        target = super().translate_path(clean)
        if os.path.isdir(target):
            return target
        if not os.path.splitext(target)[1] and os.path.isfile(target + ".html"):
            return target + ".html"
        return target

    def log_message(self, *args):  # 静音访问日志
        pass


def serve(port: int, host: str = "127.0.0.1") -> int:
    os.chdir(SITE)

    class Server(socketserver.TCPServer):
        allow_reuse_address = True

    shown = "127.0.0.1" if host in ("0.0.0.0", "") else host
    with Server((host, port), PrettyHandler) as httpd:
        print(f"本地预览：http://{shown}:{port}/  (Ctrl+C 结束)")
        if host in ("0.0.0.0", ""):
            print("已监听所有网卡，同一局域网内的手机也能访问")
        try:
            httpd.serve_forever()
        except KeyboardInterrupt:
            print("\n已停止")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", action="store_true", help="生成后启动本地预览服务器")
    parser.add_argument("--port", type=int, default=8765, help="预览端口")
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="监听地址；默认只允许本机，局域网设备访问用 0.0.0.0",
    )
    parser.add_argument(
        "--html-links",
        action="store_true",
        help="入口页链接带 .html 后缀（GitHub Pages 用；Cloudflare Pages 走无后缀）",
    )
    args = parser.parse_args()

    code = build(html_links=args.html_links)
    if code != 0:
        return code
    if args.serve:
        return serve(args.port, args.host)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
