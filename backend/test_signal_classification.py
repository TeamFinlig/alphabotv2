import unittest

from signal_classification import classify_15m_signal


def price_action(structure=None, displacement=None, sweep=None, status="ANALYZED"):
    return {
        "status": status,
        "structure_break": structure or {"confirmed": False, "event": "NONE"},
        "displacement": displacement or {"detected": False, "event": "NONE"},
        "liquidity_sweep": sweep or {"detected": False, "event": "NONE"},
    }


class SignalClassificationTests(unittest.TestCase):

    def test_aligned_signal_is_trend_continuation(self):
        result = classify_15m_signal("BUY", "BULLISH", price_action())
        self.assertEqual(result["signal_type"], "TREND CONTINUATION")
        self.assertFalse(result["countertrend"])
        self.assertIsNone(result["reversal_evidence"])

    def test_opposing_signal_without_structure_is_early_reversal(self):
        result = classify_15m_signal("BUY", "BEARISH", price_action())
        self.assertEqual(result["signal_type"], "EARLY REVERSAL")
        self.assertTrue(result["countertrend"])
        self.assertFalse(result["reversal_evidence"]["confirmed"])

    def test_structure_plus_matching_displacement_confirms_reversal(self):
        report = price_action(
            structure={
                "confirmed": True, "event": "CHOCH",
                "direction": "BULLISH", "broken_level": 100.5,
            },
            displacement={
                "detected": True, "event": "BULLISH DISPLACEMENT",
                "direction": "BULLISH",
            },
        )
        result = classify_15m_signal("BUY", "BEARISH", report)
        self.assertEqual(result["signal_type"], "CONFIRMED REVERSAL")
        self.assertTrue(result["reversal_evidence"]["confirmed"])

    def test_structure_plus_matching_liquidity_sweep_confirms_reversal(self):
        report = price_action(
            structure={
                "confirmed": True, "event": "CHOCH",
                "direction": "BEARISH", "broken_level": 98.5,
            },
            sweep={
                "detected": True, "event": "BEARISH LIQUIDITY SWEEP",
            },
        )
        result = classify_15m_signal("SELL", "BULLISH", report)
        self.assertEqual(result["signal_type"], "CONFIRMED REVERSAL")
        self.assertTrue(result["reversal_evidence"]["liquidity_sweep_confirmed"])

    def test_structure_break_without_independent_confirmation_stays_early(self):
        report = price_action(structure={
            "confirmed": True, "event": "CHOCH", "direction": "BULLISH",
        })
        result = classify_15m_signal("BUY", "BEARISH", report)
        self.assertEqual(result["signal_type"], "EARLY REVERSAL")
        self.assertFalse(result["reversal_evidence"]["confirmed"])

    def test_wrong_direction_displacement_does_not_confirm(self):
        report = price_action(
            structure={
                "confirmed": True, "event": "CHOCH", "direction": "BULLISH",
            },
            displacement={
                "detected": True, "event": "BEARISH DISPLACEMENT",
                "direction": "BEARISH",
            },
        )
        result = classify_15m_signal("BUY", "BEARISH", report)
        self.assertEqual(result["signal_type"], "EARLY REVERSAL")

    def test_wrong_direction_structure_break_does_not_confirm(self):
        report = price_action(
            structure={
                "confirmed": True, "event": "CHOCH", "direction": "BEARISH",
            },
            displacement={
                "detected": True, "event": "BULLISH DISPLACEMENT",
                "direction": "BULLISH",
            },
        )
        result = classify_15m_signal("BUY", "BEARISH", report)
        self.assertEqual(result["signal_type"], "EARLY REVERSAL")


    def test_confirmed_h4_reversal_labels_aligned_15m_entry_as_reversal(self):
        guard = {
            "status": "REVERSAL_CONFIRMED",
            "trend_direction": "BEARISH",
            "opposite_direction": "BULLISH",
            "evidence": [
                {"code": "OPPOSITE_STRUCTURE_BREAK"},
                {"code": "OPPOSITE_DISPLACEMENT"},
            ],
        }
        result = classify_15m_signal(
            "BUY", "BEARISH", price_action(),
            reference_source="H4 primary confluence",
            higher_timeframe_reversal=guard,
        )
        self.assertEqual(result["signal_type"], "CONFIRMED REVERSAL")
        self.assertTrue(result["reversal_evidence"]["confirmed"])
        self.assertIn("H4 Trend Guard confirmed", result["reversal_evidence"]["explanation"])

    def test_h4_reversal_requires_structure_and_independent_confirmation(self):
        guard = {
            "status": "REVERSAL_CONFIRMED",
            "trend_direction": "BEARISH",
            "opposite_direction": "BULLISH",
            "evidence": [{"code": "OPPOSITE_STRUCTURE_BREAK"}],
        }
        result = classify_15m_signal(
            "BUY", "BEARISH", price_action(),
            reference_source="H4 primary confluence",
            higher_timeframe_reversal=guard,
        )
        self.assertEqual(result["signal_type"], "EARLY REVERSAL")


    def test_unavailable_price_action_cannot_reuse_stale_structure_data(self):
        report = price_action(
            structure={
                "confirmed": True, "event": "CHOCH", "direction": "BULLISH",
            },
            displacement={
                "detected": True, "event": "BULLISH DISPLACEMENT",
                "direction": "BULLISH",
            },
            status="INSUFFICIENT DATA",
        )
        result = classify_15m_signal("BUY", "BEARISH", report)
        self.assertEqual(result["signal_type"], "EARLY REVERSAL")
        self.assertFalse(result["reversal_evidence"]["confirmed"])
        self.assertIn("unavailable", result["reversal_evidence"]["explanation"].lower())

    def test_missing_reference_keeps_15m_entry_independent(self):
        result = classify_15m_signal("SELL", None, price_action())
        self.assertEqual(result["signal_type"], "INDEPENDENT 15M ENTRY")
        self.assertFalse(result["countertrend"])
        self.assertIsNone(result["reference_trend_direction"])
        self.assertIn("independent local 15M entry", result["classification"])


if __name__ == "__main__":
    unittest.main()
