import unittest

from invalidation_engine import _classify_structure_transition, _find_double_bottom_breakout, _find_double_top_breakdown, _find_invalidation, _range_state


def candle(price, index):
    return {
        "timestamp": index,
        "open": float(price),
        "high": float(price) + 0.5,
        "low": float(price) - 0.5,
        "close": float(price),
        "is_closed": True,
    }


def bearish_structure():
    prices = [
        100, 102, 105, 102, 99, 101, 104, 101, 98, 100,
        103, 100, 97, 99, 102, 99, 96, 98, 101, 98,
        95, 97, 100, 97, 94, 96, 99, 96, 93, 95,
    ]
    return [candle(price, i) for i, price in enumerate(prices)]


class InvalidationEngineTests(unittest.TestCase):
    def test_wick_above_protected_lower_high_does_not_invalidate(self):
        candles = bearish_structure()
        candles[-1] = {
            "timestamp": 29, "open": 94.0, "high": 102.0,
            "low": 92.0, "close": 95.0, "is_closed": True,
        }
        self.assertIsNone(_find_invalidation(candles))

    def test_close_above_protected_structure_confirms_invalidation(self):
        candles = bearish_structure()
        candles[-1] = {
            "timestamp": 29, "open": 94.0, "high": 102.0,
            "low": 93.0, "close": 101.0, "is_closed": True,
        }
        event = _find_invalidation(candles)
        self.assertIsNotNone(event)
        self.assertEqual(event["direction"], "BUY")
        self.assertEqual(event["invalidated_structure"], "BEARISH")
        self.assertIn(event["level_rank"], (
            "LAST_PROTECTED_HIGH", "SECOND_TO_LAST_PROTECTED_HIGH"
        ))


    def test_bullish_rally_below_protected_h4_lower_high_is_only_a_pullback(self):
        candles = bearish_structure()
        candles[-1] = {
            "timestamp": 29, "open": 96.0, "high": 98.5,
            "low": 95.0, "close": 98.0, "is_closed": True,
        }
        state = _classify_structure_transition(candles, "BEARISH")
        self.assertEqual(state["status"], "BEARISH_STRUCTURE_INTACT")
        self.assertEqual(state["movement_classification"], "CORRECTIVE_BULLISH_PULLBACK")
        self.assertFalse(state["invalidation_confirmed"])

    def test_h4_close_above_protected_lower_high_invalidates_bearish_structure(self):
        candles = bearish_structure()
        candles[-1] = {
            "timestamp": 29, "open": 96.0, "high": 102.0,
            "low": 95.0, "close": 101.0, "is_closed": True,
        }
        state = _classify_structure_transition(candles, "BEARISH")
        self.assertTrue(state["invalidation_confirmed"])
        self.assertFalse(state["new_structure_confirmed"])
        self.assertEqual(
            state["status"],
            "BEARISH_STRUCTURE_INVALIDATED_AWAITING_NEW_BULLISH_STRUCTURE",
        )


    def test_w_pattern_requires_two_bottoms_and_closed_neckline_break(self):
        prices = [105, 103, 101, 96, 92, 96, 99, 101, 98, 94, 92.5, 95, 98, 99, 97, 98, 99, 102]
        candles = []
        for i, price in enumerate(prices):
            candles.append({
                "timestamp": i, "open": float(price) - 0.4,
                "high": float(price) + 0.8, "low": float(price) - 0.8,
                "close": float(price), "is_closed": True,
            })
        candles[4].update({"open": 94.0, "high": 95.0, "low": 90.0, "close": 92.0})
        candles[10].update({"open": 94.0, "high": 95.0, "low": 90.5, "close": 92.5})
        candles[7].update({"open": 98.0, "high": 101.0, "low": 97.0, "close": 100.0})
        candles[16].update({"open": 98.0, "high": 99.0, "low": 97.0, "close": 98.0})
        candles[17].update({"open": 99.0, "high": 103.0, "low": 98.5, "close": 102.0})
        event = _find_double_bottom_breakout(candles)
        self.assertIsNotNone(event)
        self.assertEqual(event["direction"], "BUY")
        self.assertEqual(event["pattern"], "W_DOUBLE_BOTTOM")
        self.assertEqual(event["event"], "M15_DOUBLE_BOTTOM_NECKLINE_BREAK")


    def test_m_pattern_requires_two_tops_and_closed_neckline_break(self):
        prices = [92, 94, 97, 103, 108, 104, 101, 99, 102, 106, 107.5, 104, 101, 100, 102, 99, 98, 96]
        candles = []
        for i, price in enumerate(prices):
            candles.append({
                "timestamp": i, "open": float(price) + 0.4,
                "high": float(price) + 0.8, "low": float(price) - 0.8,
                "close": float(price), "is_closed": True,
            })
        candles[4].update({"open": 106.0, "high": 110.0, "low": 105.0, "close": 108.0})
        candles[10].update({"open": 106.0, "high": 109.5, "low": 105.0, "close": 107.5})
        candles[7].update({"open": 100.0, "high": 101.0, "low": 98.0, "close": 99.0})
        candles[16].update({"open": 99.0, "high": 100.0, "low": 97.0, "close": 98.0})
        candles[17].update({"open": 97.0, "high": 98.0, "low": 95.0, "close": 96.0})
        event = _find_double_top_breakdown(candles)
        self.assertIsNotNone(event)
        self.assertEqual(event["direction"], "SELL")
        self.assertEqual(event["pattern"], "M_DOUBLE_TOP")
        self.assertEqual(event["event"], "M15_DOUBLE_TOP_NECKLINE_BREAK")

    def test_h4_range_requires_two_tests_of_both_boundaries(self):
        candles = []
        for i in range(20):
            high = 110.0 if i in (3, 10) else 108.0
            low = 90.0 if i in (5, 15) else 92.0
            candles.append({
                "timestamp": i, "open": 100.0, "high": high,
                "low": low, "close": 100.0, "is_closed": True,
            })
        candles.append({
            "timestamp": 20, "open": 100.0, "high": 113.0,
            "low": 99.0, "close": 112.0, "is_closed": True,
        })
        result = _range_state(candles)
        self.assertEqual(result["status"], "RANGE_CONFIRMED")
        self.assertTrue(result["breakout_confirmed"])
        self.assertEqual(result["breakout_direction"], "BUY")


if __name__ == "__main__":
    unittest.main()
