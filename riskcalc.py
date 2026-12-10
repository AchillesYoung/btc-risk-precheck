"""BTC U 本位永续合约仓位 / 止损止盈 / 强平价计算核心。

纯函数、无第三方依赖，可直接被交易系统或回测框架 import。

约定（假设必须显式说明，改参数即可适配其他场景）：
  * 保证金单位 USDT，逐仓（isolated）模式，名义价值 = 保证金 × 杠杆。
  * 手续费 = 开仓名义价值 × 开仓费率 + 平仓名义价值 × 平仓费率。
  * 强平价由「权益 = 维持保证金」推导，支持分层维持保证金
    （维持保证金率 mmr + 固定维持金额 maintenance_amount）。
  * 未计入：资金费率、标记价格与最新成交价的偏离、强平手续费、
    滑点。这些都会让真实强平价更早到来，所以结果只能当估算用。

强平价推导（多单）：
    权益 M + q(P - P0) = mmr·q·P + A
    => P = (N - M + A) / (q·(1 - mmr))
空单：
    权益 M + q(P0 - P) = mmr·q·P + A
    => P = (M + N - A) / (q·(1 + mmr))
其中 N = q·P0 为开仓名义价值，M 为保证金，A 为固定维持金额。
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Dict, List, Optional

LONG = "long"
SHORT = "short"

# 默认费率：U 本位合约 VIP0 吃单 0.05%。请按自己账户实际费率覆盖。
DEFAULT_TAKER_FEE = 0.0005
DEFAULT_MAKER_FEE = 0.0002
# 默认维持保证金率：真实交易所按名义价值分层，取值随仓位变大而上升，
# 这里只是单层近似，务必按交易所最新规则核对后覆盖。
DEFAULT_MMR = 0.004
# BTC 数量最小变动单位（交易所下单精度）
DEFAULT_QTY_STEP = 0.001


class InputError(ValueError):
    """输入不合法。"""


@dataclass
class Position:
    side: str
    entry_price: float
    margin: float
    leverage: float
    stop_loss: Optional[float] = None
    take_profit: Optional[float] = None
    entry_fee_rate: float = DEFAULT_TAKER_FEE
    exit_fee_rate: float = DEFAULT_TAKER_FEE
    maintenance_margin_rate: float = DEFAULT_MMR
    maintenance_amount: float = 0.0
    qty_step: float = DEFAULT_QTY_STEP

    def __post_init__(self) -> None:
        if self.side not in (LONG, SHORT):
            raise InputError(f"side 必须是 {LONG!r} 或 {SHORT!r}，收到 {self.side!r}")
        for name in ("entry_price", "margin"):
            v = getattr(self, name)
            if not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
                raise InputError(f"{name} 必须是正的有限数值，收到 {v!r}")
        if not isinstance(self.leverage, (int, float)) or not math.isfinite(self.leverage) or self.leverage < 1:
            raise InputError(f"leverage 必须 >= 1，收到 {self.leverage!r}")
        for name in ("entry_fee_rate", "exit_fee_rate"):
            v = getattr(self, name)
            if not math.isfinite(v) or v < 0 or v >= 1:
                raise InputError(f"{name} 必须在 [0, 1) 内，收到 {v!r}")
        if not math.isfinite(self.maintenance_margin_rate) or not (0 <= self.maintenance_margin_rate < 1):
            raise InputError("maintenance_margin_rate 必须在 [0, 1) 内")
        if not math.isfinite(self.maintenance_amount) or self.maintenance_amount < 0:
            raise InputError("maintenance_amount 必须 >= 0")
        for name in ("stop_loss", "take_profit"):
            v = getattr(self, name)
            if v is not None and (not math.isfinite(v) or v <= 0):
                raise InputError(f"{name} 必须是正的有限数值或 None，收到 {v!r}")

    @property
    def notional(self) -> float:
        """开仓名义价值（USDT）。"""
        return self.margin * self.leverage

    @property
    def quantity(self) -> float:
        """持仓数量（BTC），未做下单精度取整。"""
        return self.notional / self.entry_price

    @property
    def tradable_quantity(self) -> float:
        """按 qty_step 向下取整后的可下单数量。"""
        if self.qty_step <= 0:
            return self.quantity
        return math.floor(self.quantity / self.qty_step + 1e-9) * self.qty_step


def liquidation_price(pos: Position) -> float:
    """逐仓强平价估算。"""
    q, n, m = pos.quantity, pos.notional, pos.margin
    mmr, a = pos.maintenance_margin_rate, pos.maintenance_amount
    if pos.side == LONG:
        return (n - m + a) / (q * (1.0 - mmr))
    return (m + n - a) / (q * (1.0 + mmr))


def maintenance_margin_at(pos: Position, price: float) -> float:
    """给定价格下的维持保证金要求（USDT）。"""
    return pos.maintenance_margin_rate * pos.quantity * price + pos.maintenance_amount


def pnl_at(pos: Position, exit_price: float) -> Dict[str, float]:
    """在指定价格平仓的盈亏明细（已扣手续费）。"""
    if not math.isfinite(exit_price) or exit_price <= 0:
        raise InputError(f"exit_price 必须是正的有限数值，收到 {exit_price!r}")
    q = pos.quantity
    if pos.side == LONG:
        gross = q * (exit_price - pos.entry_price)
    else:
        gross = q * (pos.entry_price - exit_price)
    entry_fee = pos.notional * pos.entry_fee_rate
    exit_fee = q * exit_price * pos.exit_fee_rate
    total_fee = entry_fee + exit_fee
    net = gross - total_fee
    return {
        "exit_price": exit_price,
        "gross_pnl": gross,
        "entry_fee": entry_fee,
        "exit_fee": exit_fee,
        "total_fee": total_fee,
        "net_pnl": net,
        "roi_on_margin": net / pos.margin,
        "price_move_pct": (exit_price - pos.entry_price) / pos.entry_price,
    }


def breakeven_price(pos: Position) -> float:
    """扣完手续费后净盈亏为 0 的价格。"""
    fe, fx = pos.entry_fee_rate, pos.exit_fee_rate
    if pos.side == LONG:
        return pos.entry_price * (1.0 + fe) / (1.0 - fx)
    return pos.entry_price * (1.0 - fe) / (1.0 + fx)


def evaluate(pos: Position, max_loss_pct: Optional[float] = None) -> Dict[str, object]:
    """一次性算出仓位规模、强平价、止损止盈结果与风险提示。

    max_loss_pct: 可承受的最大止损亏损占保证金比例（0~1），超出则告警。
    """
    liq = liquidation_price(pos)
    q = pos.quantity
    tq = pos.tradable_quantity
    warnings: List[str] = []

    out: Dict[str, object] = {
        "side": pos.side,
        "entry_price": pos.entry_price,
        "margin": pos.margin,
        "leverage": pos.leverage,
        "notional": pos.notional,
        "quantity": q,
        "tradable_quantity": tq,
        "tradable_notional": tq * pos.entry_price,
        "liquidation_price": liq,
        "liquidation_distance_pct": (liq - pos.entry_price) / pos.entry_price,
        "maintenance_margin_at_entry": maintenance_margin_at(pos, pos.entry_price),
        "breakeven_price": breakeven_price(pos),
        "entry_fee_rate": pos.entry_fee_rate,
        "exit_fee_rate": pos.exit_fee_rate,
        "maintenance_margin_rate": pos.maintenance_margin_rate,
        "maintenance_amount": pos.maintenance_amount,
    }

    if tq * pos.entry_price < pos.notional:
        warnings.append(
            f"按下单精度 {pos.qty_step} 向下取整后数量为 {tq} BTC，"
            f"实际名义价值 {tq * pos.entry_price:.2f} USDT，低于理论值 {pos.notional:.2f}"
        )

    sl = pos.stop_loss
    tp = pos.take_profit

    if sl is None:
        warnings.append("未设置止损：价格反向波动时只能靠强平或人工平仓收场")
    else:
        if pos.side == LONG and sl >= pos.entry_price:
            warnings.append(f"多单止损价 {sl} 应低于开仓价 {pos.entry_price}")
        if pos.side == SHORT and sl <= pos.entry_price:
            warnings.append(f"空单止损价 {sl} 应高于开仓价 {pos.entry_price}")
        if (pos.side == LONG and sl <= liq) or (pos.side == SHORT and sl >= liq):
            warnings.append(
                f"止损价 {sl} 在强平价 {liq:.2f} 的不利一侧：强平会先于止损触发，"
                f"这个止损等于没设"
            )
        out["stop_loss"] = pnl_at(pos, sl)

    if tp is None:
        warnings.append("未设置止盈：没有明确的退出计划")
    else:
        if pos.side == LONG and tp <= pos.entry_price:
            warnings.append(f"多单止盈价 {tp} 应高于开仓价 {pos.entry_price}")
        if pos.side == SHORT and tp >= pos.entry_price:
            warnings.append(f"空单止盈价 {tp} 应低于开仓价 {pos.entry_price}")
        out["take_profit"] = pnl_at(pos, tp)

    if sl is not None and tp is not None and "stop_loss" in out and "take_profit" in out:
        sl_net = out["stop_loss"]["net_pnl"]
        tp_net = out["take_profit"]["net_pnl"]
        sl_gross = out["stop_loss"]["gross_pnl"]
        tp_gross = out["take_profit"]["gross_pnl"]
        if sl_net < 0 and tp_net > 0:
            out["risk_reward_gross"] = tp_gross / abs(sl_gross) if sl_gross else None
            out["risk_reward_net"] = tp_net / abs(sl_net)
        else:
            warnings.append("止损/止盈的净盈亏方向异常，无法计算盈亏比")
            out["risk_reward_gross"] = None
            out["risk_reward_net"] = None

    if max_loss_pct is not None:
        if not math.isfinite(max_loss_pct) or not (0 < max_loss_pct <= 1):
            raise InputError("max_loss_pct 必须在 (0, 1] 内")
        if sl is not None and "stop_loss" in out:
            loss_ratio = abs(out["stop_loss"]["net_pnl"]) / pos.margin
            out["stop_loss_loss_ratio"] = loss_ratio
            if loss_ratio > max_loss_pct:
                warnings.append(
                    f"止损净亏损占保证金 {loss_ratio:.2%}，超过设定的上限 {max_loss_pct:.2%}"
                )

    out["warnings"] = warnings
    return out
