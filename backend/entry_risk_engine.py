"""Independent entry-quality and stop-risk checks for ALPHA BOT."""

def _number(value):
    try:
        result = float(value)
        return result if result == result and abs(result) != float("inf") else None
    except (TypeError, ValueError):
        return None


def evaluate_entry_quality(direction, candles, ema_9, atr_14):
    """Assess entry conditions. This is a rule-based quality check, not a prediction."""
    if direction not in ("BUY", "SELL"):
        return {"status": "WAIT", "reason": "INVALID_DIRECTION"}

    ema = _number(ema_9)
    atr = _number(atr_14)
    closed = [c for c in candles if c.get("is_closed", True)]

    if ema is None or atr is None or atr <= 0 or len(closed) < 12:
        return {"status": "WAIT", "reason": "INSUFFICIENT_DATA"}

    try:
        latest = closed[-1]
        previous = closed[-12:-1]

        entry = _number(latest["close"])
        open_price = _number(latest["open"])

        if entry is None or open_price is None:
            raise ValueError("Invalid latest candle")

        prior_high = max(float(c["high"]) for c in previous)
        prior_low = min(float(c["low"]) for c in previous)

        bullish = direction == "BUY"
        directional_candle = (
            entry > open_price if bullish else entry < open_price
        )
        structural_break = (
            entry > prior_high if bullish else entry < prior_low
        )

        extension_atr = abs(entry - ema) / atr

        last_three = closed[-3:]
        opposing_candles = sum(
            1 for candle in last_three
            if (
                float(candle["close"]) < float(candle["open"])
                if bullish
                else float(candle["close"]) > float(candle["open"])
            )
        )

        checks = {
            "directional_candle": directional_candle,
            "structural_break": structural_break,
            "not_overextended": extension_atr <= 1.0,
            "limited_opposing_pressure": opposing_candles < 2,
        }

        score = sum(checks.values())
        passed = (
            score >= 3
            and directional_candle
            and opposing_candles < 2
        )

        return {
            "status": "PASS" if passed else "WAIT",
            "score": score,
            "checks": checks,
            "entry_extension_atr": round(extension_atr, 3),
            "opposing_candles_last_3": opposing_candles,
            "swing_high_11": prior_high,
            "swing_low_11": prior_low,
            "reason": (
                "ENTRY_QUALITY_ACCEPTABLE"
                if passed else "WAIT_FOR_BETTER_ENTRY"
            ),
        }

    except (KeyError, TypeError, ValueError):
        return {"status": "WAIT", "reason": "INVALID_CANDLE_DATA"}


def evaluate_drawdown_risk(direction, entry, stop_loss, atr_14):
    """Measure stop distance in ATR units; this is a risk proxy, not predicted MAE."""
    entry = _number(entry)
    stop = _number(stop_loss)
    atr = _number(atr_14)

    if (
        direction not in ("BUY", "SELL")
        or entry is None
        or stop is None
        or atr is None
        or atr <= 0
    ):
        return {"status": "BLOCK", "reason": "INVALID_RISK_INPUT"}

    if (direction == "BUY" and stop >= entry) or (
        direction == "SELL" and stop <= entry
    ):
        return {"status": "BLOCK", "reason": "STOP_ON_WRONG_SIDE"}

    risk_distance = abs(entry - stop)
    risk_atr = risk_distance / atr

    if risk_atr > 2.5:
        classification = "EXCESSIVE"
        status = "BLOCK"
    elif risk_atr > 1.5:
        classification = "ELEVATED"
        status = "PASS"
    else:
        classification = "LOW"
        status = "PASS"

    return {
        "status": status,
        "classification": classification,
        "risk_distance": round(risk_distance, 8),
        "risk_atr": round(risk_atr, 3),
        "reason": (
            "STOP_RISK_EXCEEDS_2_5_ATR"
            if status == "BLOCK" else "STOP_RISK_WITHIN_LIMIT"
        ),
        "risk_basis": "STOP_DISTANCE_ATR_PROXY",
    }
