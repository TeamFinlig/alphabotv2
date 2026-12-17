import unittest

from entry_risk_engine import (
    evaluate_entry_quality,
    evaluate_drawdown_risk,
)


def make_candles():
    candles = []
    for i in range(11):
        candles.append({
            "open": 99.0,
            "high": 101.0,
            "low": 98.0,
            "close": 100.0,
            "is_closed": True,
        })

    candles.append({
        "open": 100.0,
        "high": 103.0,
        "low": 100.0,
        "close": 102.0,
        "is_closed": True,
    })
    return candles


class EntryQualityTests(unittest.TestCase):

    def test_good_buy_entry_passes(self):
        result = evaluate_entry_quality(
            "BUY", make_candles(), 100.0, 2.0
        )
        self.assertEqual(result["status"], "PASS")

    def test_weak_buy_entry_waits(self):
        candles = make_candles()
        candles[-1].update({
            "open": 102.0,
            "high": 102.0,
            "low": 99.0,
            "close": 99.5,
        })

        result = evaluate_entry_quality(
            "BUY", candles, 100.0, 2.0
        )
        self.assertEqual(result["status"], "WAIT")

    def test_insufficient_candles_waits(self):
        result = evaluate_entry_quality(
            "BUY", make_candles()[:5], 100.0, 2.0
        )
        self.assertEqual(result["reason"], "INSUFFICIENT_DATA")


class DrawdownRiskTests(unittest.TestCase):

    def test_normal_buy_risk_passes(self):
        result = evaluate_drawdown_risk(
            "BUY", 100.0, 98.0, 2.0
        )
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["classification"], "LOW")

    def test_elevated_risk_is_flagged(self):
        result = evaluate_drawdown_risk(
            "BUY", 100.0, 96.0, 2.0
        )
        self.assertEqual(result["status"], "PASS")
        self.assertEqual(result["classification"], "ELEVATED")

    def test_excessive_risk_is_blocked(self):
        result = evaluate_drawdown_risk(
            "BUY", 100.0, 94.0, 2.0
        )
        self.assertEqual(result["status"], "BLOCK")

    def test_wrong_side_stop_is_blocked(self):
        result = evaluate_drawdown_risk(
            "BUY", 100.0, 101.0, 2.0
        )
        self.assertEqual(result["reason"], "STOP_ON_WRONG_SIDE")


if __name__ == "__main__":
    unittest.main()
