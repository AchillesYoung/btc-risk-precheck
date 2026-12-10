"""riskcalc 的单元测试：python3 -m unittest discover -s tests -v"""
import math
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from riskcalc import (  # noqa: E402
    InputError,
    Position,
    breakeven_price,
    evaluate,
    liquidation_price,
    pnl_at,
)


class TestSizing(unittest.TestCase):
    def test_notional_and_quantity(self):
        p = Position("long", entry_price=46000, margin=1000, leverage=10)
        self.assertAlmostEqual(p.notional, 10000)
        self.assertAlmostEqual(p.quantity, 10000 / 46000)

    def test_tradable_quantity_floor(self):
        p = Position("long", entry_price=46000, margin=1000, leverage=10, qty_step=0.001)
        self.assertAlmostEqual(p.tradable_quantity, 0.217)
        self.assertLess(p.tradable_quantity, p.quantity)


class TestLiquidation(unittest.TestCase):
    def test_long_liquidation(self):
        # P0*(1-1/L)/(1-mmr) = 46000*0.9/0.996
        p = Position("long", entry_price=46000, margin=1000, leverage=10,
                     maintenance_margin_rate=0.004, maintenance_amount=0)
        self.assertAlmostEqual(liquidation_price(p), 46000 * 0.9 / 0.996, places=6)

    def test_short_liquidation(self):
        # P0*(1+1/L)/(1+mmr) = 46000*1.1/1.004
        p = Position("short", entry_price=46000, margin=1000, leverage=10,
                     maintenance_margin_rate=0.004, maintenance_amount=0)
        self.assertAlmostEqual(liquidation_price(p), 46000 * 1.1 / 1.004, places=6)

    def test_equity_equals_maintenance_at_liquidation(self):
        """在强平价上，权益应恰好等于维持保证金要求。"""
        for side in ("long", "short"):
            p = Position(side, entry_price=46000, margin=1000, leverage=10,
                         maintenance_margin_rate=0.004, maintenance_amount=0)
            liq = liquidation_price(p)
            q = p.quantity
            gross = q * (liq - 46000) if side == "long" else q * (46000 - liq)
            equity = p.margin + gross
            mm = 0.004 * q * liq
            self.assertAlmostEqual(equity, mm, places=6)

    def test_maintenance_amount_shifts_liquidation(self):
        base = Position("long", entry_price=46000, margin=1000, leverage=10)
        with_amt = Position("long", entry_price=46000, margin=1000, leverage=10,
                            maintenance_amount=50)
        # 多单的固定维持金额会抬高强平价（更早被强平）
        self.assertGreater(liquidation_price(with_amt), liquidation_price(base))

    def test_higher_leverage_moves_liquidation_closer(self):
        """多单：杠杆越高，强平价越高（离开仓价越近）。"""
        low = liquidation_price(Position("long", 46000, 1000, 5))
        high = liquidation_price(Position("long", 46000, 1000, 20))
        self.assertGreater(high, low)
        self.assertLess(high, 46000)

    def test_short_higher_leverage_moves_liquidation_closer(self):
        """空单：杠杆越高，强平价越低（离开仓价越近）。"""
        low = liquidation_price(Position("short", 46000, 1000, 5))
        high = liquidation_price(Position("short", 46000, 1000, 20))
        self.assertLess(high, low)
        self.assertGreater(high, 46000)


class TestPnl(unittest.TestCase):
    def setUp(self):
        self.long = Position("long", entry_price=46000, margin=1000, leverage=10,
                             stop_loss=45000, take_profit=48000,
                             entry_fee_rate=0.0005, exit_fee_rate=0.0005)
        self.short = Position("short", entry_price=46000, margin=1000, leverage=10,
                              stop_loss=47000, take_profit=44000,
                              entry_fee_rate=0.0005, exit_fee_rate=0.0005)

    def test_long_stop_loss(self):
        q = 10000 / 46000
        r = pnl_at(self.long, 45000)
        self.assertAlmostEqual(r["gross_pnl"], q * -1000, places=6)
        self.assertAlmostEqual(r["entry_fee"], 5.0)
        self.assertAlmostEqual(r["exit_fee"], q * 45000 * 0.0005, places=6)
        self.assertAlmostEqual(r["net_pnl"], q * -1000 - 5 - q * 45000 * 0.0005, places=6)

    def test_long_take_profit(self):
        q = 10000 / 46000
        r = pnl_at(self.long, 48000)
        self.assertAlmostEqual(r["gross_pnl"], q * 2000, places=6)
        self.assertAlmostEqual(r["roi_on_margin"], r["net_pnl"] / 1000, places=9)

    def test_short_symmetry(self):
        """同一价格下多空毛盈亏互为相反数。"""
        self.assertAlmostEqual(pnl_at(self.long, 47000)["gross_pnl"],
                               -pnl_at(self.short, 47000)["gross_pnl"], places=6)

    def test_exit_at_entry_is_fee_loss(self):
        r = pnl_at(self.long, 46000)
        self.assertAlmostEqual(r["gross_pnl"], 0.0, places=9)
        self.assertLess(r["net_pnl"], 0)

    def test_breakeven(self):
        be = breakeven_price(self.long)
        self.assertGreater(be, 46000)
        self.assertAlmostEqual(pnl_at(self.long, be)["net_pnl"], 0.0, places=5)
        be_s = breakeven_price(self.short)
        self.assertLess(be_s, 46000)
        self.assertAlmostEqual(pnl_at(self.short, be_s)["net_pnl"], 0.0, places=5)


class TestEvaluate(unittest.TestCase):
    def test_risk_reward(self):
        r = evaluate(Position("long", 46000, 1000, 10, stop_loss=45000, take_profit=48000))
        self.assertAlmostEqual(r["risk_reward_gross"], 2.0, places=6)
        self.assertLess(r["risk_reward_net"], 2.0)  # 手续费压低净盈亏比

    def test_stop_loss_beyond_liquidation_warns(self):
        r = evaluate(Position("long", 46000, 1000, 50, stop_loss=44000))
        self.assertTrue(any("强平会先于止损" in w for w in r["warnings"]))

    def test_wrong_direction_warns(self):
        r = evaluate(Position("long", 46000, 1000, 10, stop_loss=47000, take_profit=45000))
        joined = " ".join(r["warnings"])
        self.assertIn("止损价", joined)
        self.assertIn("止盈价", joined)

    def test_missing_sl_tp_warns(self):
        r = evaluate(Position("long", 46000, 1000, 10))
        self.assertTrue(any("未设置止损" in w for w in r["warnings"]))
        self.assertTrue(any("未设置止盈" in w for w in r["warnings"]))

    def test_max_loss_pct_breach(self):
        r = evaluate(Position("long", 46000, 1000, 10, stop_loss=45000), max_loss_pct=0.2)
        self.assertTrue(any("超过设定的上限" in w for w in r["warnings"]))

    def test_max_loss_pct_ok(self):
        r = evaluate(Position("long", 46000, 1000, 10, stop_loss=45900), max_loss_pct=0.5)
        self.assertFalse(any("超过设定的上限" in w for w in r["warnings"]))


class TestValidation(unittest.TestCase):
    def test_bad_side(self):
        with self.assertRaises(InputError):
            Position("buy", 46000, 1000, 10)

    def test_non_positive(self):
        for kwargs in ({"entry_price": 0}, {"margin": -1}, {"leverage": 0.5},
                       {"stop_loss": -1}, {"entry_fee_rate": 1.5}):
            base = {"side": "long", "entry_price": 46000, "margin": 1000, "leverage": 10}
            base.update(kwargs)
            with self.assertRaises(InputError):
                Position(**base)

    def test_nan_rejected(self):
        with self.assertRaises(InputError):
            Position("long", math.nan, 1000, 10)


if __name__ == "__main__":
    unittest.main()
