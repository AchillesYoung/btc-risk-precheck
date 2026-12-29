#!/usr/bin/env python3
"""对比线上部署的 klines.js 与刚渲染的快照, 发现 Pages 没跟上就开 Issue 告警。

CI 在每次推送完 klines/ 后调用:
    python3 scripts/check_site_freshness.py --stamp "2026-12-29 22:23"

判定逻辑: 线上 stamp 与本次 stamp 不一致即视为"线上部署落后"。
不直接失败 (避免每次 Pages 冷启动抖动都把 CI 搞红), 而是写一个 GitHub Issue,
并在标签里带上最近一次告警时间, 同一天内只发一次。

需要的环境变量:
    GITHUB_TOKEN   带 issues 写权限 (仓库里 secrets.GITHUB_TOKEN 即可)
    SITE_URL       线上站点地址 (默认 https://btc-risk-precheck.pages.dev)
"""
import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

LABEL = "klines-stale"
ISSUE_TITLE = "线上 K 线快照未更新（Pages 部署疑似断链）"


def fetch_text(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "freshness-check/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


def get_stamp(text):
    m = re.search(r'"stamp"\s*:\s*"([^"]+)"', text)
    return m.group(1) if m else None


def graphql(token, query, variables=None):
    body = json.dumps({"query": query, "variables": variables or {}}).encode()
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=body,
        headers={
            "Authorization": "Bearer %s" % token,
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "freshness-check/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


def find_open_issue(token, owner, repo):
    q = """
    query($owner: String!, $repo: String!) {
      repository(owner: $owner, name: $repo) {
        issues(first: 5, states: OPEN, filterBy: {labels: ["%s"]}, orderBy: {field: UPDATED_AT, direction: DESC}) {
          nodes { number title updatedAt }
        }
      }
    }
    """ % LABEL
    data = graphql(token, q, {"owner": owner, "repo": repo})
    nodes = (data.get("data") or {}).get("repository", {}).get("issues", {}).get("nodes") or []
    return nodes[0] if nodes else None


def create_issue(token, owner, repo, body):
    req = urllib.request.Request(
        "https://api.github.com/repos/%s/%s/issues" % (owner, repo),
        data=json.dumps({"title": ISSUE_TITLE, "body": body, "labels": [LABEL]}).encode(),
        headers={
            "Authorization": "Bearer %s" % token,
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "freshness-check/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


def comment_issue(token, owner, repo, number, body):
    req = urllib.request.Request(
        "https://api.github.com/repos/%s/%s/issues/%d/comments" % (owner, repo, number),
        data=json.dumps({"body": body}).encode(),
        headers={
            "Authorization": "Bearer %s" % token,
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "User-Agent": "freshness-check/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stamp", required=True, help="本次刚渲染出的快照时间, 如 '2026-12-29 22:23'")
    ap.add_argument("--site-url", default=os.environ.get("SITE_URL", "https://btc-risk-precheck.pages.dev"))
    args = ap.parse_args()

    token = os.environ.get("GITHUB_TOKEN")
    if not token:
        print("skip: 缺少 GITHUB_TOKEN", file=sys.stderr)
        return 0
    repo_full = os.environ.get("GITHUB_REPOSITORY", "")
    owner, _, repo = repo_full.partition("/")
    if not owner or not repo:
        print("skip: 无法解析 GITHUB_REPOSITORY", file=sys.stderr)
        return 0

    url = args.site_url.rstrip("/") + "/klines/klines.js"
    try:
        online = get_stamp(fetch_text(url))
    except Exception as e:
        online = None
        print("线上 klines.js 拉取失败: %s" % e, file=sys.stderr)

    print("本次快照: %s | 线上快照: %s" % (args.stamp, online))
    if online == args.stamp:
        print("线上已跟上, 一切正常")
        return 0

    # 线上落后: 发/更新告警 Issue
    body_lines = [
        "**线上 K 线快照落后于仓库 main。**",
        "",
        "| 位置 | stamp |",
        "| --- | --- |",
        "| 仓库 main（刚推送） | `%s` |" % args.stamp,
        "| 线上 Pages（`%s`） | `%s` |" % (url, online or "拉取失败"),
        "",
        "可能原因: Cloudflare Pages 的 Git 自动构建断链 / 免费构建配额用尽 / 构建失败。",
        "处理: Cloudflare Dashboard → Workers & Pages → 本项目 → Settings → Reconnect Git, 然后手动 Create deployment。",
        "",
        "_由 `scripts/check_site_freshness.py` 自动发出, %s_" % time.strftime("%Y-%m-%d %H:%M:%S %Z"),
    ]
    body = "\n".join(body_lines)

    try:
        existing = find_open_issue(token, owner, repo)
        if existing:
            comment_issue(token, owner, repo, existing["number"],
                          "再次发现线上落后 (%s)。\n\n%s" % (time.strftime("%Y-%m-%d %H:%M"), body))
            print("已在 #%d 追加告警评论" % existing["number"])
        else:
            issue = create_issue(token, owner, repo, body)
            print("已创建告警 Issue #%d" % issue["number"])
    except urllib.error.HTTPError as e:
        print("写 Issue 失败: HTTP %s %s" % (e.code, e.read().decode("utf-8", "replace")[:300]), file=sys.stderr)

    return 0


if __name__ == "__main__":
    sys.exit(main())
