"""ALPHA TREND GUARD: closed-candle trend exhaustion and reversal-risk analysis.

This module produces research warnings only. It never executes or closes trades.
"""
from typing import Any


def _rsi_series(closes: list[float], period: int = 14) -> list[float | None]:
    values: list[float | None] = [None] * len(closes)
    if len(closes) <= period:
        return values
    for end in range(period, len(closes)):
        changes = [closes[i] - closes[i - 1] for i in range(end - period + 1, end + 1)]
        gains = sum(max(change, 0.0) for change in changes) / period
        losses = sum(abs(min(change, 0.0)) for change in changes) / period
        if losses == 0:
            values[end] = 100.0 if gains > 0 else 50.0
        else:
            rs = gains / losses
            values[end] = 100.0 - (100.0 / (1.0 + rs))
    return values


def _ema(values: list[float], period: int) -> float | None:
    if len(values) < period:
        return None
    alpha = 2.0 / (period + 1.0)
    result = sum(values[:period]) / period
    for value in values[period:]:
        result = value * alpha + result * (1.0 - alpha)
    return result


def evaluate_trend_guard(
    candles: list[dict[str, Any]],
    trend_direction: str | None,
    indicators: dict[str, Any] | None = None,
    timeframe: str = "4H",
) -> dict[str, Any]:
    """Score exhaustion evidence from completed OHLC candles only."""
    completed = [c for c in candles if c.get("is_closed") is not False]
    direction = str(trend_direction or "").upper()
    if direction not in ("BULLISH", "BEARISH") or len(completed) < 40:
        return {
            "timeframe": timeframe, "status": "UNAVAILABLE",
            "trend_direction": direction or None, "score": 0,
            "warnings": [], "evidence": [],
            "reason": "A directional trend and at least 40 completed candles are required.",
        }

    closes = [float(c["close"]) for c in completed]
    highs = [float(c["high"]) for c in completed]
    lows = [float(c["low"]) for c in completed]
    opens = [float(c["open"]) for c in completed]
    rsi_values = _rsi_series(closes, 14)
    latest_rsi = rsi_values[-1]
    evidence: list[dict[str, Any]] = []

    def add(code: str, label: str, points: int, detail: str) -> None:
        evidence.append({"code": code, "signal": label, "points": points, "detail": detail})

    bullish = direction == "BULLISH"
    opposite = "BEARISH" if bullish else "BULLISH"

    # Confirmed structural change against the prevailing trend.
    recent_high = max(highs[-21:-1])
    recent_low = min(lows[-21:-1])
    latest = completed[-1]
    prev = completed[-2]
    choch = (float(latest["close"]) < recent_low and float(prev["close"]) >= recent_low) if bullish else (
        float(latest["close"]) > recent_high and float(prev["close"]) <= recent_high
    )
    if choch:
        add("OPPOSITE_STRUCTURE_BREAK", "Opposing close-based structure break", 3,
            "Latest completed candle closed beyond the prior 20-candle extreme against the trend.")

    # Opposing displacement: large body and decisive close.
    bodies = [abs(closes[i] - opens[i]) for i in range(max(0, len(completed)-11), len(completed)-1)]
    avg_body = sum(bodies) / len(bodies) if bodies else 0.0
    latest_body = abs(closes[-1] - opens[-1])
    span = max(highs[-1] - lows[-1], 1e-12)
    body_ratio = latest_body / span
    opposite_candle = closes[-1] < opens[-1] if bullish else closes[-1] > opens[-1]
    if avg_body > 0 and opposite_candle and latest_body >= avg_body * 1.5 and body_ratio >= 0.65:
        add("OPPOSITE_DISPLACEMENT", "Strong displacement against trend", 2,
            "Latest closed candle body is at least 1.5 times the recent average and occupies at least 65% of its range.")

    # Wick sweep and close-back-through a prior 20-candle extreme.
    swept = (highs[-1] > recent_high and closes[-1] < recent_high) if bullish else (
        lows[-1] < recent_low and closes[-1] > recent_low
    )
    if swept:
        add("LIQUIDITY_SWEEP_REJECTION", "Liquidity sweep and rejection against trend", 2,
            "Latest completed candle swept and closed back through the prior 20-candle extreme.")

    # Reversal candle: strong rejection wick with close in the opposite half.
    upper_wick = highs[-1] - max(opens[-1], closes[-1])
    lower_wick = min(opens[-1], closes[-1]) - lows[-1]
    if bullish:
        rejection = upper_wick >= max(latest_body * 1.8, span * 0.45) and closes[-1] < lows[-1] + span * 0.4
    else:
        rejection = lower_wick >= max(latest_body * 1.8, span * 0.45) and closes[-1] > lows[-1] + span * 0.6
    if rejection:
        add("REVERSAL_REJECTION", "Opposing rejection candle", 1,
            "A completed candle rejected the trend extreme and closed decisively in the opposite portion of its range.")

    # RSI divergence across recent price extremes.
    if len(closes) >= 30 and latest_rsi is not None:
        window = 12
        old_slice = slice(-2 * window, -window)
        new_slice = slice(-window, None)
        old_rsi = [v for v in rsi_values[old_slice] if v is not None]
        new_rsi = [v for v in rsi_values[new_slice] if v is not None]
        if old_rsi and new_rsi:
            if bullish:
                price_extended = max(highs[new_slice]) > max(highs[old_slice])
                momentum_faded = max(new_rsi) < max(old_rsi) - 3.0
            else:
                price_extended = min(lows[new_slice]) < min(lows[old_slice])
                momentum_faded = min(new_rsi) > min(old_rsi) + 3.0
            if price_extended and momentum_faded:
                add("RSI_DIVERGENCE", "Momentum divergence", 2,
                    "Price extended to a new extreme while RSI failed to confirm the move.")

    # EMA compression: a narrowing EMA9/EMA21 gap, measured on completed closes.
    ema_gap_now = None
    ema_gap_prior = None
    if len(closes) >= 40:
        ema_gap_now = abs((_ema(closes[-30:], 9) or 0.0) - (_ema(closes[-30:], 21) or 0.0))
        ema_gap_prior = abs((_ema(closes[-35:-5], 9) or 0.0) - (_ema(closes[-35:-5], 21) or 0.0))
    compression = bool(ema_gap_prior and ema_gap_now < ema_gap_prior * 0.75)
    if compression:
        add("EMA_COMPRESSION", "EMA trend momentum compression", 1,
            "The EMA9/EMA21 separation has contracted by at least 25% versus the prior completed-candle window.")

    score = sum(item["points"] for item in evidence)
    codes = {item["code"] for item in evidence}
    structural_confirmation = "OPPOSITE_STRUCTURE_BREAK" in codes and (
        "OPPOSITE_DISPLACEMENT" in codes or "LIQUIDITY_SWEEP_REJECTION" in codes
    )
    if structural_confirmation:
        status = "REVERSAL_CONFIRMED"
    elif score >= 4:
        status = "EXHAUSTED"
    elif score >= 2:
        status = "WEAKENING"
    else:
        status = "HEALTHY"

    return {
        "timeframe": timeframe,
        "status": status,
        "trend_direction": direction,
        "opposite_direction": opposite,
        "score": score,
        "maximum_score": 11,
        "evidence": evidence,
        "warnings": [item["signal"] for item in evidence],
        "latest_closed_candle": latest.get("datetime") or latest.get("timestamp"),
        "latest_rsi_14": round(latest_rsi, 2) if latest_rsi is not None else None,
        "ema_gap_now": round(ema_gap_now, 6) if ema_gap_now is not None else None,
        "ema_gap_prior": round(ema_gap_prior, 6) if ema_gap_prior is not None else None,
        "research_only": True,
        "automated_execution": False,
        "interpretation": {
            "HEALTHY": "No material exhaustion cluster detected.",
            "WEAKENING": "Early warning: reduce confidence in fresh continuation entries and monitor open risk.",
            "EXHAUSTED": "Multiple exhaustion signals: block new continuation entries in the prevailing direction.",
            "REVERSAL_CONFIRMED": "Opposing structural break plus independent confirmation; the previous trend bias is invalidated.",
        }[status],
    }
