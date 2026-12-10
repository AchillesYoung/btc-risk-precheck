#!/usr/bin/env python3
"""从 Binance 公开行情镜像分页拉取 K 线并落成 CSV。

只依赖标准库。用法:
    python3 scripts/fetch_klines.py --symbol BTCUSDT --interval 1h --out data/btcusdt_1h.csv
    python3 scripts/fetch_klines.py --symbol BTCUSDT --interval 1h --start 2024-01-01 --out data/x.csv

说明:
  * 默认从该交易对最早一根 K 线拉到现在, 按 open_time 递增分页, 每次最多 1000 根。
  * 未收盘的当前 K 线不会写进 CSV (风控/回测只应该用已收盘的 bar), 但会在摘要里报告。
  * 遇到 429/418 会按 Retry-After 或指数退避重试, 不会把被限流当成历史结束。
"""
import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

BASE = os.environ.get("BINANCE_DATA_API", "https://data-api.binance.vision")
FIELDS = [
    "open_time", "open", "high", "low", "close", "volume",
    "close_time", "quote_volume", "trades",
    "taker_buy_base_volume", "taker_buy_quote_volume",
]
MAX_LIMIT = 1000


def http_get_json(url, timeout=20, retries=6):
    """GET + JSON, 对限流和瞬时网络错误做退避重试。"""
    delay = 1.0
    last_err = None
    for attempt in range(retries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "kline-fetch/1.0"})
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            last_err = e
            if e.code in (429, 418):
                wait = float(e.headers.get("Retry-After") or delay)
                sys.stderr.write(f"  rate limited ({e.code}), sleep {wait:.1f}s\n")
                time.sleep(min(wait, 60))
                delay = min(delay * 2, 60)
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            last_err = e
            sys.stderr.write(f"  network error ({e}), retry in {delay:.1f}s\n")
            time.sleep(delay)
            delay = min(delay * 2, 60)
    raise RuntimeError(f"giving up after {retries} attempts: {last_err}")


def server_time_ms():
    return int(http_get_json(f"{BASE}/api/v3/time")["serverTime"])


def fetch_klines(symbol, interval, start_ms, end_ms):
    """按 open_time 递增分页, 返回 (已收盘 bar 列表, 未收盘 bar 列表)。"""
    bars, pending = [], []
    cursor = start_ms
    seen = set()
    while cursor < end_ms:
        url = (f"{BASE}/api/v3/klines?symbol={symbol}&interval={interval}"
               f"&startTime={cursor}&endTime={end_ms}&limit={MAX_LIMIT}")
        batch = http_get_json(url)
        if not batch:
            break  # 真正的历史末尾
        new = 0
        for k in batch:
            ot = int(k[0])
            if ot in seen:
                continue
            seen.add(ot)
            new += 1
            row = {
                "open_time": ot,
                "open": k[1], "high": k[2], "low": k[3], "close": k[4], "volume": k[5],
                "close_time": int(k[6]), "quote_volume": k[7], "trades": int(k[8]),
                "taker_buy_base_volume": k[9], "taker_buy_quote_volume": k[10],
            }
            (pending if row["close_time"] > end_ms else bars).append(row)
        if new == 0:
            break
        cursor = int(batch[-1][0]) + 1
        sys.stderr.write(f"  fetched {len(bars):>7} closed bars, cursor "
                         f"{datetime.fromtimestamp(cursor/1000, timezone.utc):%Y-%m-%d %H:%M}\n")
        if len(batch) < MAX_LIMIT:
            break
        time.sleep(0.05)
    bars.sort(key=lambda r: r["open_time"])
    return bars, pending


def to_ms(text):
    dt = datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="BTCUSDT")
    ap.add_argument("--interval", default="1h")
    ap.add_argument("--start", default=None, help="UTC 日期, 如 2024-01-01; 默认从最早一根开始")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    now_ms = server_time_ms()
    start_ms = to_ms(args.start) if args.start else 0

    sys.stderr.write(f"source={BASE} symbol={args.symbol} interval={args.interval}\n")
    bars, pending = fetch_klines(args.symbol, args.interval, start_ms, now_ms)

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    tmp = args.out + ".tmp"
    with open(tmp, "w", newline="") as f:
        wr = csv.DictWriter(f, fieldnames=FIELDS)
        wr.writeheader()
        wr.writerows(bars)
    os.replace(tmp, args.out)

    print(json.dumps({
        "out": args.out,
        "closed_bars": len(bars),
        "pending_unclosed_bars": len(pending),
        "first_open_utc": datetime.fromtimestamp(bars[0]["open_time"]/1000, timezone.utc).isoformat() if bars else None,
        "last_open_utc": datetime.fromtimestamp(bars[-1]["open_time"]/1000, timezone.utc).isoformat() if bars else None,
        "server_time_utc": datetime.fromtimestamp(now_ms/1000, timezone.utc).isoformat(),
    }, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
