#!/usr/bin/env python3
"""抓 BTC K 线, 渲染叠加 EMA20 的透明底 PNG 截图, 供页面左侧截图列使用。

只依赖标准库 + 本机无头 Chrome。用法:
    python3 scripts/render_klines.py
    python3 scripts/render_klines.py --out klines --symbol BTCUSDT --width 356 --height 176

产物 (默认写到 klines/):
    btc_1h.png  btc_4h.png  btc_1d.png  btc_1w.png   四张透明底截图 (2x 像素密度)
    klines.js                                          window.__KL = {stamp, symbol, charts:[...]}

说明:
  * 四张图分别是 1H×24 / 4H×24 / 日线×12 / 周线×6 根 K 线, 每张叠加 EMA20。
  * EMA20 需要预热, 所以每张图实际多拉 WARMUP 根已收盘 K 线参与计算, 但只画最后 N 根。
  * 最后一根可能是尚未收盘的当前 K 线, 截图反映的是拉取瞬间的盘面。
  * 截图用透明底 + 中性色, 深色与浅色页面底都能直接叠加。
"""
import argparse
import json
import os
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = os.environ.get("BINANCE_DATA_API", "https://data-api.binance.vision")
# (key, 页面标签, 画出来的 K 线根数)
SPECS = [("1h", "1H", 24), ("4h", "4H", 24), ("1d", "日线", 12), ("1w", "周线", 6)]
WARMUP = 120
EMA_PERIOD = 20

CHROME_CANDIDATES = [
    os.environ.get("CHROME_BIN", ""),
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/usr/bin/google-chrome",
    "/usr/bin/google-chrome-stable",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/chromium-browser",
]

# 中性色: 深底浅底都够对比
C_UP = "#35b384"
C_DOWN = "#e8606a"
C_EMA = "#f2a65a"
C_TEXT = "#8a94a3"
C_GRID = "rgba(138,148,163,.20)"


def find_chrome():
    for p in CHROME_CANDIDATES:
        if p and os.path.exists(p):
            return p
    raise SystemExit(
        "找不到 Chrome/Chromium/Edge, 无法渲染截图"
        "（可用 CHROME_BIN 环境变量指定可执行文件路径）"
    )


def http_get_json(url, timeout=20, retries=5):
    delay = 1.0
    last = None
    for _ in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "kline-shot/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (429, 418):
                time.sleep(float(e.headers.get("Retry-After", delay)))
            else:
                time.sleep(delay)
        except Exception as e:  # noqa: BLE001 - 网络层什么都可能抛
            last = e
            time.sleep(delay)
        delay = min(delay * 2, 16)
    raise SystemExit("拉取 K 线失败: %s (%s)" % (url, last))


def fetch_klines(symbol, interval, limit):
    url = "%s/api/v3/klines?symbol=%s&interval=%s&limit=%d" % (BASE, symbol, interval, limit)
    rows = http_get_json(url)
    out = []
    for r in rows:
        out.append({
            "t": int(r[0]),
            "o": float(r[1]), "h": float(r[2]),
            "l": float(r[3]), "c": float(r[4]),
        })
    return out


def ema(values, period=EMA_PERIOD):
    """标准 EMA, 用前 period 个值的均值做种子。"""
    if len(values) < period:
        return [None] * len(values)
    k = 2.0 / (period + 1)
    out = [None] * (period - 1)
    prev = sum(values[:period]) / period
    out.append(prev)
    for v in values[period:]:
        prev = v * k + prev * (1 - k)
        out.append(prev)
    return out


def fmt_price(v):
    return "{:,.0f}".format(v)


def fmt_time(ms, interval):
    dt = datetime.fromtimestamp(ms / 1000, tz=timezone(timedelta(hours=8)))
    if interval in ("1h", "4h"):
        return dt.strftime("%m-%d %H:%M")
    return dt.strftime("%m-%d")


def build_svg(bars, emas, interval, width, height):
    pad_l, pad_r, pad_t, pad_b = 2, 46, 6, 16
    pw = width - pad_l - pad_r
    ph = height - pad_t - pad_b
    n = len(bars)
    lo = min(min(b["l"] for b in bars), min(e for e in emas if e is not None))
    hi = max(max(b["h"] for b in bars), max(e for e in emas if e is not None))
    if hi - lo < 1e-9:
        hi, lo = lo + 1, lo - 1
    pad = (hi - lo) * 0.06
    lo -= pad
    hi += pad

    def y(v):
        return pad_t + ph * (1 - (v - lo) / (hi - lo))

    slot = pw / n
    cw = max(1.5, min(slot * 0.62, 12))
    p = []
    p.append('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">'
             % (width, height, width, height))
    p.append('<g font-family="Menlo,SF Mono,ui-monospace,monospace" font-size="9">')

    # 价格网格 + 右侧刻度 (离最新价标签太近的刻度数字不画, 避免叠字)
    last = bars[-1]
    ly = y(last["c"])
    for i in range(3):
        v = lo + (hi - lo) * (i + 0.5) / 3
        gy = y(v)
        p.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="1"/>'
                 % (pad_l, gy, pad_l + pw, gy, C_GRID))
        if abs(gy - ly) >= 10:
            p.append('<text x="%d" y="%.1f" fill="%s" text-anchor="end">%s</text>'
                     % (width - 2, gy + 3, C_TEXT, fmt_price(v)))

    # K 线
    for i, b in enumerate(bars):
        cx = pad_l + slot * (i + 0.5)
        up = b["c"] >= b["o"]
        col = C_UP if up else C_DOWN
        p.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="1"/>'
                 % (cx, y(b["h"]), cx, y(b["l"]), col))
        top, bot = y(max(b["o"], b["c"])), y(min(b["o"], b["c"]))
        hgt = max(1.0, bot - top)
        p.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" fill="%s"/>'
                 % (cx - cw / 2, top, cw, hgt, col))

    # EMA20
    pts = []
    for i, e in enumerate(emas):
        if e is None:
            continue
        pts.append("%.1f,%.1f" % (pad_l + slot * (i + 0.5), y(e)))
    if len(pts) > 1:
        p.append('<polyline points="%s" fill="none" stroke="%s" stroke-width="1.6" '
                 'stroke-linejoin="round" stroke-linecap="round"/>' % (" ".join(pts), C_EMA))

    # 最新收盘价标记
    p.append('<line x1="%.1f" y1="%.1f" x2="%.1f" y2="%.1f" stroke="%s" stroke-width="1" '
             'stroke-dasharray="2 3"/>' % (pad_l, ly, pad_l + pw, ly, C_EMA))
    p.append('<rect x="%d" y="%.1f" width="%d" height="12" fill="%s" rx="2"/>'
             % (width - 44, min(max(ly - 6, 0), height - 12), 42, C_EMA))
    p.append('<text x="%d" y="%.1f" fill="#1a1208" font-weight="700" text-anchor="end">%s</text>'
             % (width - 4, min(max(ly - 6, 0), height - 12) + 9, fmt_price(last["c"])))

    # 时间刻度
    p.append('<text x="%d" y="%d" fill="%s">%s</text>'
             % (pad_l, height - 3, C_TEXT, fmt_time(bars[0]["t"], interval)))
    p.append('<text x="%d" y="%d" fill="%s" text-anchor="end">%s</text>'
             % (pad_l + pw, height - 3, C_TEXT, fmt_time(bars[-1]["t"], interval)))
    p.append("</g></svg>")
    return "".join(p)


def shoot(chrome, svg, out_png, width, height, scale):
    html = ("<!doctype html><meta charset=utf-8>"
            "<style>html,body{margin:0;padding:0;background:transparent}"
            "svg{display:block}</style>" + svg)
    fd, tmp = tempfile.mkstemp(suffix=".html", dir=os.path.dirname(os.path.abspath(out_png)))
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(html)
    try:
        cmd = [
            chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars",
            "--default-background-color=00000000",
            "--force-device-scale-factor=%d" % scale,
            "--virtual-time-budget=2000",
            "--window-size=%d,%d" % (width, height),
            "--screenshot=%s" % os.path.abspath(out_png),
            "file://" + os.path.abspath(tmp),
        ]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
        if not os.path.exists(out_png):
            raise SystemExit("截图失败: %s\n%s" % (out_png, (r.stderr or "")[-800:]))
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="BTCUSDT")
    ap.add_argument("--out", default="klines")
    ap.add_argument("--width", type=int, default=356)
    ap.add_argument("--height", type=int, default=176)
    ap.add_argument("--scale", type=int, default=2)
    args = ap.parse_args()

    os.makedirs(args.out, exist_ok=True)
    chrome = find_chrome()
    charts = []
    for key, label, bars_n in SPECS:
        limit = min(1000, bars_n + WARMUP)
        rows = fetch_klines(args.symbol, key, limit)
        if len(rows) < bars_n:
            raise SystemExit("%s 只拿到 %d 根 K 线, 不足 %d 根" % (key, len(rows), bars_n))
        ema_all = ema([r["c"] for r in rows])
        bars = rows[-bars_n:]
        emas = ema_all[-bars_n:]
        svg = build_svg(bars, emas, key, args.width, args.height)
        png = os.path.join(args.out, "btc_%s.png" % key)
        shoot(chrome, svg, png, args.width, args.height, args.scale)
        charts.append({
            "key": key,
            "label": label,
            "bars": bars_n,
            "close": round(bars[-1]["c"], 2),
            "ema20": round(emas[-1], 2),
            "from": fmt_time(bars[0]["t"], key),
            "to": fmt_time(bars[-1]["t"], key),
            "file": "btc_%s.png" % key,
        })
        print("%-3s %2d 根  收 %s  EMA20 %s  -> %s"
              % (label, bars_n, fmt_price(bars[-1]["c"]), fmt_price(emas[-1]), png))

    now = datetime.now(timezone(timedelta(hours=8)))
    payload = {
        "stamp": now.strftime("%Y-%m-%d %H:%M"),
        "symbol": args.symbol,
        "ema": EMA_PERIOD,
        "charts": charts,
    }
    with open(os.path.join(args.out, "klines.js"), "w", encoding="utf-8") as f:
        f.write("window.__KL=" + json.dumps(payload, ensure_ascii=False) + ";\n")
    print("更新于 %s" % payload["stamp"])


if __name__ == "__main__":
    sys.exit(main())
