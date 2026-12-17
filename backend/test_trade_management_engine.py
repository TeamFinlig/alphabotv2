import unittest

from trade_management_engine import analyze_trade_management


def base_report():
    return {
        "timeframe": "15m",
        "status": "ANALYZED",
        "latest_price": 100.0,
        "latest_timestamp": 1234567890,
        "swings": {
            "highs": [
                {"index": 10, "price": 102.0, "timestamp": 1000},
            ],
            "lows": [
                {"index": 11, "price": 98.0, "timestamp": 2000},
            ],
        },
        "structure_break": {
            "confirmed": False,
            "event": "NONE",
        },
        "liquidity_sweep": {
            "detected": False,
            "event": "NONE",
        },
        "consolidation": {
            "detected": False,
            "breakout_confirmed": False,
        },
        "displacement": {
            "detected": False,
            "event": "NONE",
        },
    }


class TradeManagementTests(unittest.TestCase):

    def test_buy_resistance_warning(self):
        report = base_report()
        report["latest_price"] = 101.8

        result = analyze_trade_management(
            report,
            active_direction="BUY",
            atr=1.0,
        )

        self.assertEqual(result["status"], "RESISTANCE_WARNING")
        self.assertFalse(result["close_recommendation"])
        self.assertEqual(result["suggested_action"], "MONITOR")

    def test_sell_support_warning(self):
        report = base_report()
        report["latest_price"] = 98.2

        result = analyze_trade_management(
            report,
            active_direction="SELL",
            atr=1.0,
        )

        self.assertEqual(result["status"], "SUPPORT_WARNING")
        self.assertFalse(result["close_recommendation"])

    def test_bearish_sweep_recommends_close_buy(self):
        report = base_report()
        report["liquidity_sweep"] = {
            "detected": True,
            "event": "BEARISH LIQUIDITY SWEEP",
            "swept_level": 102.0,
        }

        result = analyze_trade_management(
            report,
            active_direction="BUY",
            atr=1.0,
        )

        self.assertEqual(result["status"], "CLOSE_BUY")
        self.assertTrue(result["close_recommendation"])

    def test_bullish_sweep_recommends_close_sell(self):
        report = base_report()
        report["liquidity_sweep"] = {
            "detected": True,
            "event": "BULLISH LIQUIDITY SWEEP",
            "swept_level": 98.0,
        }

        result = analyze_trade_management(
            report,
            active_direction="SELL",
            atr=1.0,
        )

        self.assertEqual(result["status"], "CLOSE_SELL")
        self.assertTrue(result["close_recommendation"])

    def test_unrelated_bearish_sweep_does_not_close_buy(self):
        report = base_report()
        report["liquidity_sweep"] = {
            "detected": True,
            "event": "BEARISH LIQUIDITY SWEEP",
            "swept_level": 105.0,
        }
        result = analyze_trade_management(
            report, active_direction="BUY", atr=1.0
        )
        self.assertNotEqual(result["status"], "CLOSE_BUY")
        self.assertFalse(result["close_recommendation"])

    def test_unrelated_bullish_sweep_does_not_close_sell(self):
        report = base_report()
        report["liquidity_sweep"] = {
            "detected": True,
            "event": "BULLISH LIQUIDITY SWEEP",
            "swept_level": 95.0,
        }
        result = analyze_trade_management(
            report, active_direction="SELL", atr=1.0
        )
        self.assertNotEqual(result["status"], "CLOSE_SELL")
        self.assertFalse(result["close_recommendation"])

    def test_sweep_without_level_does_not_close(self):
        report = base_report()
        report["liquidity_sweep"] = {
            "detected": True,
            "event": "BEARISH LIQUIDITY SWEEP",
        }
        result = analyze_trade_management(
            report, active_direction="BUY", atr=1.0
        )
        self.assertNotEqual(result["status"], "CLOSE_BUY")
        self.assertFalse(result["close_recommendation"])

    def test_double_sided_sweep_does_not_close(self):
        report = base_report()
        report["liquidity_sweep"] = {
            "detected": True,
            "event": "DOUBLE-SIDED LIQUIDITY SWEEP",
            "swept_level": 102.0,
        }
        result = analyze_trade_management(
            report, active_direction="BUY", atr=1.0
        )
        self.assertNotEqual(result["status"], "CLOSE_BUY")
        self.assertFalse(result["close_recommendation"])

    def test_structure_break_and_displacement_recommend_close(self):
        report = base_report()
        report["structure_break"] = {
            "confirmed": True,
            "event": "CHOCH",
            "direction": "BEARISH",
        }
        report["displacement"] = {
            "detected": True,
            "event": "BEARISH DISPLACEMENT",
            "direction": "BEARISH",
        }

        result = analyze_trade_management(
            report,
            active_direction="BUY",
            atr=1.0,
        )

        self.assertEqual(result["status"], "CLOSE_BUY")

    def test_single_opposing_structure_break_is_developing(self):
        report = base_report()
        report["structure_break"] = {
            "confirmed": True,
            "event": "CHOCH",
            "direction": "BEARISH",
        }

        result = analyze_trade_management(
            report,
            active_direction="BUY",
            atr=1.0,
        )

        self.assertEqual(result["status"], "REVERSAL_DEVELOPING")
        self.assertFalse(result["close_recommendation"])

    def test_consolidation_is_reported(self):
        report = base_report()
        report["consolidation"] = {
            "detected": True,
            "event": "CONSOLIDATION",
            "breakout_confirmed": False,
        }

        result = analyze_trade_management(
            report,
            active_direction="BUY",
            atr=1.0,
        )

        self.assertEqual(result["status"], "CONSOLIDATING")

    def test_no_active_signal_returns_wait(self):
        result = analyze_trade_management(
            base_report(),
            atr=1.0,
        )

        self.assertEqual(result["status"], "WAIT")
        self.assertFalse(result["close_recommendation"])

    def test_level_touch_without_rejection_does_not_close(self):
        report = base_report()
        report["latest_price"] = 102.0

        result = analyze_trade_management(
            report,
            active_direction="BUY",
            atr=1.0,
        )

        self.assertNotEqual(result["status"], "CLOSE_BUY")
        self.assertFalse(result["close_recommendation"])

    def test_opposite_entry_is_never_generated_by_manager(self):
        report = base_report()
        report["liquidity_sweep"] = {
            "detected": True,
            "event": "BEARISH LIQUIDITY SWEEP",
            "swept_level": 102.0,
        }

        result = analyze_trade_management(
            report,
            active_direction="BUY",
            atr=1.0,
        )

        self.assertFalse(result["opposing_entry_qualified"])
        self.assertIn(result["suggested_action"], ("CLOSE_BUY",))


if __name__ == "__main__":
    unittest.main()
