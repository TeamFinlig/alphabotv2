import unittest
from professional_price_action_engine import evaluate_professional_price_action


class ProfessionalPriceActionTests(unittest.TestCase):
    def test_stale_feed_fails_closed(self):
        result = evaluate_professional_price_action(
            "1HZ75V", [], [], [], {"epoch": 1, "price": 100},
            feed_connected=True, now_epoch=100,
        )
        self.assertEqual(result["reason"], "LIVE_TICK_STALE_OR_INVALID")
        self.assertIsNone(result["signal"])

    def test_missing_history_fails_closed(self):
        result = evaluate_professional_price_action(
            "1HZ75V", [], [], [{"epoch": 100, "price": 100}],
            {"epoch": 100, "price": 100}, now_epoch=100,
        )
        self.assertEqual(result["reason"], "INSUFFICIENT_M1_M5_HISTORY")

    def test_no_tick_window_fails_closed(self):
        m1 = [{"open": 100+i, "high": 102+i, "low": 99+i, "close": 101+i, "is_closed": True} for i in range(35)]
        m5 = [{"open": 100+i, "high": 102+i, "low": 99+i, "close": 101+i, "is_closed": True} for i in range(25)]
        result = evaluate_professional_price_action(
            "1HZ75V", m1, m5, [{"epoch": 100, "price": 140}],
            {"epoch": 100, "price": 140}, now_epoch=100,
        )
        self.assertEqual(result["reason"], "INSUFFICIENT_TICK_WINDOW")

    def test_signal_has_no_fixed_45_second_expiry(self):
        # The expiry contract is asserted on qualified signals by integration
        # tests; this guards the public signal schema against fixed TTL fields.
        source = open("professional_price_action_engine.py", encoding="utf-8").read()
        self.assertIn('"signal_validity": "STRUCTURE_AND_PRICE_BASED"', source)
        self.assertNotIn('"validity_seconds": 45', source)

    def test_engine_never_claims_automated_execution(self):
        result = evaluate_professional_price_action(
            "1HZ75V", [], [], [], None, now_epoch=100,
        )
        self.assertFalse(result["automated_execution"])


if __name__ == "__main__":
    unittest.main()
