#!/usr/bin/env python3
"""BTC 合约仓位 / 止损止盈 / 强平价计算器（命令行）。

示例：
    python3 scripts/calc_position.py --side long --entry 46000 --margin 1000 \
        --leverage 10 --sl 45000 --tp 48000

    # 用现货最新价当开仓价（仅作参考，合约价格会有偏离）
    python3 scripts/calc_position.py --side short --entry-live --margin 500 \
        --leverage 20 --sl 48000 --tp 44000 --max-loss-pct 0.3

    # 输出 JSON 供程序消费
    python3 scripts/calc_position.py --side long --entry 46000 --margin 1000 \
        --leverage 10 --sl 45000 --json
"""
import argparse
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from riskcalc import (  # noqa: E402
    DEFAULT_MAKER_FEE,
    DEFAULT_MMR,
    DEFAULT_QTY_STEP,
    DEFAULT_TAKER_FEE,
    InputError,
    Position,
    evaluate,
)

def fetch_spot_last_price(symbol="BTCUSDT"):
    url = f"https://data-api.binance.vision/api/v3/ticker/price?symbol={symbol}"
    req = urllib.request.Request(url, headers={"User-Agent": "calc-position/1.0"})
    with urllib.request.urlopen(req, timeout=15) as resp:
        return float(json.loads(resp.read().decode())["price"])


def fmt(v, nd=2):
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:,.{nd}f}"
    return str(v)


def resolve_level(side, entry, price, pct, kind):
    """把「绝对价格」或「相对幅度」统一成绝对价格。

    多单：止损在开仓价下方、止盈在上方；空单相反。
    """
    if price is not None and pct is not None:
        sys.exit(f"--{kind} 与 --{kind}-pct 只能给一个")
    if price is not None:
        return price
    if pct is None:
        return None
    if not 0 < pct < 1:
        sys.exit(f"--{kind}-pct 必须在 (0, 1) 内，收到 {pct}")
    favorable = (side == "long") == (kind == "tp")
    factor = 1.0 + pct if favorable else 1.0 - pct
    return round(entry * factor, 2)


def print_report(r):
    side_cn = "多单" if r["side"] == "long" else "空单"
    print("=" * 62)
    print(f"{side_cn}  开仓价 {fmt(r['entry_price'])}  保证金 {fmt(r['margin'])} USDT  "
          f"杠杆 {fmt(r['leverage'], 1)}x")
    print("-" * 62)
    print(f"名义价值        {fmt(r['notional'])} USDT")
    print(f"持仓数量        {r['quantity']:.6f} BTC（可下单 {r['tradable_quantity']} BTC，"
          f"对应 {fmt(r['tradable_notional'])} USDT）")
    print(f"强平价（估算）  {fmt(r['liquidation_price'])}  "
          f"（距开仓 {r['liquidation_distance_pct']:+.2%}）")
    print(f"开仓维持保证金  {fmt(r['maintenance_margin_at_entry'])} USDT")
    print(f"保本价          {fmt(r['breakeven_price'])}（扣手续费后净盈亏为 0）")

    for key, label in (("stop_loss", "止损"), ("take_profit", "止盈")):
        if key not in r:
            print(f"{label}            未设置")
            continue
        p = r[key]
        print("-" * 62)
        print(f"{label} @ {fmt(p['exit_price'])}   价格变动 {p['price_move_pct']:+.2%}")
        print(f"  毛盈亏 {fmt(p['gross_pnl'])}  手续费 {fmt(p['total_fee'])}  "
              f"净盈亏 {fmt(p['net_pnl'])} USDT")
        print(f"  占保证金收益率 {p['roi_on_margin']:+.2%}")

    if r.get("risk_reward_net") is not None:
        print("-" * 62)
        print(f"盈亏比（净）    {r['risk_reward_net']:.2f} : 1    "
              f"（毛 {r['risk_reward_gross']:.2f} : 1）")
    if r.get("stop_loss_loss_ratio") is not None:
        print(f"止损亏损占保证金 {r['stop_loss_loss_ratio']:.2%}")

    print("-" * 62)
    if r["warnings"]:
        print("风险提示：")
        for w in r["warnings"]:
            print(f"  ! {w}")
    else:
        print("风险提示：无")
    print("=" * 62)
    print("注：强平价为估算，未计资金费率、标记价格偏离、强平手续费与滑点。")


def main():
    ap = argparse.ArgumentParser(description="BTC 合约止损止盈与强平价计算器")
    ap.add_argument("--side", choices=["long", "short"], required=True)
    ap.add_argument("--entry", type=float, help="开仓价")
    ap.add_argument("--entry-live", action="store_true",
                    help="用 BTCUSDT 现货最新价作为开仓价（仅供参考）")
    ap.add_argument("--margin", type=float, required=True, help="保证金 USDT")
    ap.add_argument("--leverage", type=float, required=True)
    ap.add_argument("--sl", type=float, help="止损价（绝对价格）")
    ap.add_argument("--tp", type=float, help="止盈价（绝对价格）")
    ap.add_argument("--sl-pct", type=float,
                    help="止损幅度，如 0.02 表示价格反向走 2%%；与 --sl 二选一")
    ap.add_argument("--tp-pct", type=float,
                    help="止盈幅度，如 0.04 表示价格正向走 4%%；与 --tp 二选一")
    ap.add_argument("--entry-fee", type=float, default=DEFAULT_TAKER_FEE)
    ap.add_argument("--exit-fee", type=float, default=DEFAULT_TAKER_FEE)
    ap.add_argument("--maker-entry", action="store_true", help="开仓按挂单费率计")
    ap.add_argument("--maker-exit", action="store_true", help="平仓按挂单费率计")
    ap.add_argument("--mmr", type=float, default=DEFAULT_MMR, help="维持保证金率")
    ap.add_argument("--maint-amount", type=float, default=0.0, help="固定维持金额 USDT")
    ap.add_argument("--qty-step", type=float, default=DEFAULT_QTY_STEP)
    ap.add_argument("--max-loss-pct", type=float, default=None,
                    help="可承受的止损亏损占保证金比例，如 0.2 表示 20%")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args()

    if args.entry_live:
        try:
            entry = fetch_spot_last_price()
        except Exception as e:  # noqa: BLE001
            sys.exit(f"拉取实时价格失败：{e}")
        sys.stderr.write(f"参考开仓价（现货最新成交）：{entry}\n")
    elif args.entry is not None:
        entry = args.entry
    else:
        sys.exit("必须提供 --entry 或 --entry-live")

    sl = resolve_level(args.side, entry, args.sl, args.sl_pct, "sl")
    tp = resolve_level(args.side, entry, args.tp, args.tp_pct, "tp")

    try:
        pos = Position(
            side=args.side,
            entry_price=entry,
            margin=args.margin,
            leverage=args.leverage,
            stop_loss=sl,
            take_profit=tp,
            entry_fee_rate=DEFAULT_MAKER_FEE if args.maker_entry else args.entry_fee,
            exit_fee_rate=DEFAULT_MAKER_FEE if args.maker_exit else args.exit_fee,
            maintenance_margin_rate=args.mmr,
            maintenance_amount=args.maint_amount,
            qty_step=args.qty_step,
        )
        result = evaluate(pos, max_loss_pct=args.max_loss_pct)
    except InputError as e:
        sys.exit(f"输入错误：{e}")

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print_report(result)


if __name__ == "__main__":
    main()
