from typing import Any, Optional


def confirmed_swings(
    candles: list[dict[str, Any]],
    left: int = 2,
    right: int = 2,
) -> dict[str, list[dict[str, Any]]]:
    """
    Identify confirmed swing highs and lows.

    A swing is confirmed only after the required candles
    on both sides have closed.
    """
    highs = []
    lows = []

    if len(candles) < left + right + 1:
        return {"highs": highs, "lows": lows}

    for i in range(left, len(candles) - right):
        candle = candles[i]
        high = float(candle["high"])
        low = float(candle["low"])

        left_candles = candles[i - left:i]
        right_candles = candles[i + 1:i + right + 1]

        is_swing_high = all(
            high > float(item["high"])
            for item in left_candles + right_candles
        )

        is_swing_low = all(
            low < float(item["low"])
            for item in left_candles + right_candles
        )

        if is_swing_high:
            highs.append({
                "index": i,
                "price": high,
                "timestamp": candle.get("timestamp"),
            })

        if is_swing_low:
            lows.append({
                "index": i,
                "price": low,
                "timestamp": candle.get("timestamp"),
            })

    return {"highs": highs, "lows": lows}


def classify_swing_sequence(
    swings: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Classify successive confirmed swing highs and lows."""

    highs = swings.get("highs", [])
    lows = swings.get("lows", [])

    high_labels = []
    low_labels = []

    for previous, current in zip(highs, highs[1:]):
        label = "HH" if current["price"] > previous["price"] else (
            "LH" if current["price"] < previous["price"] else "EQH"
        )
        high_labels.append({
            "label": label,
            "price": current["price"],
            "timestamp": current.get("timestamp"),
        })

    for previous, current in zip(lows, lows[1:]):
        label = "HL" if current["price"] > previous["price"] else (
            "LL" if current["price"] < previous["price"] else "EQL"
        )
        low_labels.append({
            "label": label,
            "price": current["price"],
            "timestamp": current.get("timestamp"),
        })

    latest_high = high_labels[-1]["label"] if high_labels else None
    latest_low = low_labels[-1]["label"] if low_labels else None

    if latest_high == "HH" and latest_low == "HL":
        trend = "BULLISH STRUCTURE"
    elif latest_high == "LH" and latest_low == "LL":
        trend = "BEARISH STRUCTURE"
    elif latest_high and latest_low:
        trend = "MIXED STRUCTURE"
    else:
        trend = "INSUFFICIENT STRUCTURE DATA"

    return {
        "trend": trend,
        "highs": high_labels,
        "lows": low_labels,
        "latest_high": latest_high,
        "latest_low": latest_low,
    }


def detect_structure_break(
    candles: list[dict[str, Any]],
    swings: dict[str, list[dict[str, Any]]],
    structure: dict[str, Any],
) -> dict[str, Any]:
    """
    Detect a fresh structural break using the latest completed candle.

    The caller should supply completed candles and swings calculated
    from those candles. Explicitly unfinished candles are rejected.
    """

    if len(candles) < 2:
        return {
            "confirmed": False,
            "event": "NONE",
            "reason": "At least two completed candles are required",
        }

    latest = candles[-1]
    previous = candles[-2]

    if latest.get("is_closed") is False:
        return {
            "confirmed": False,
            "event": "NONE",
            "reason": "Latest candle is still forming",
        }

    close = float(latest["close"])
    previous_close = float(previous["close"])

    latest_index = len(candles) - 1

    highs = [
        swing for swing in swings.get("highs", [])
        if swing.get("index", -1) < latest_index
    ]

    lows = [
        swing for swing in swings.get("lows", [])
        if swing.get("index", -1) < latest_index
    ]

    swing_high = highs[-1] if highs else None
    swing_low = lows[-1] if lows else None

    bullish_break = (
        swing_high is not None
        and previous_close <= float(swing_high["price"])
        and close > float(swing_high["price"])
    )

    bearish_break = (
        swing_low is not None
        and previous_close >= float(swing_low["price"])
        and close < float(swing_low["price"])
    )

    if bullish_break and bearish_break:
        return {
            "confirmed": False,
            "event": "AMBIGUOUS DOUBLE-SIDED BREAK",
            "reason": "Latest candle closed beyond both swing boundaries",
            "timestamp": latest.get("timestamp"),
        }

    if not bullish_break and not bearish_break:
        return {
            "confirmed": False,
            "event": "NONE",
            "reason": "No fresh close beyond a confirmed swing level",
        }

    if bullish_break:
        direction = "BULLISH"
        broken_swing = swing_high
    else:
        direction = "BEARISH"
        broken_swing = swing_low

    bias = structure.get("trend")

    if bias == "BULLISH STRUCTURE":
        event = "BOS" if direction == "BULLISH" else "CHOCH"
    elif bias == "BEARISH STRUCTURE":
        event = "BOS" if direction == "BEARISH" else "CHOCH"
    else:
        event = "STRUCTURE BREAK"

    return {
        "confirmed": True,
        "event": event,
        "direction": direction,
        "broken_level": float(broken_swing["price"]),
        "close": close,
        "previous_close": previous_close,
        "timestamp": latest.get("timestamp"),
        "swing_timestamp": broken_swing.get("timestamp"),
        "previous_structure": bias,
    }



def detect_liquidity_sweep(
    candles: list[dict[str, Any]],
    swings: dict[str, list[dict[str, Any]]],
) -> dict[str, Any]:
    """Detect confirmed wick sweeps of previously established swing levels."""

    if len(candles) < 2:
        return {
            "detected": False,
            "event": "NONE",
            "reason": "At least two candles are required",
        }

    candle = candles[-1]

    if candle.get("is_closed") is False:
        return {
            "detected": False,
            "event": "NONE",
            "reason": "Latest candle is still forming",
        }

    high = float(candle["high"])
    low = float(candle["low"])
    close = float(candle["close"])
    latest_index = len(candles) - 1

    swing_highs = [
        swing for swing in swings.get("highs", [])
        if swing.get("index", -1) < latest_index
    ]

    swing_lows = [
        swing for swing in swings.get("lows", [])
        if swing.get("index", -1) < latest_index
    ]

    latest_high = swing_highs[-1] if swing_highs else None
    latest_low = swing_lows[-1] if swing_lows else None

    swept_high = (
        latest_high is not None
        and high > float(latest_high["price"])
        and close < float(latest_high["price"])
    )

    swept_low = (
        latest_low is not None
        and low < float(latest_low["price"])
        and close > float(latest_low["price"])
    )

    if swept_high and swept_low:
        return {
            "detected": True,
            "event": "DOUBLE-SIDED LIQUIDITY SWEEP",
            "swept_high": float(latest_high["price"]),
            "swept_low": float(latest_low["price"]),
            "close": close,
            "timestamp": candle.get("timestamp"),
        }

    if swept_high:
        return {
            "detected": True,
            "event": "BEARISH LIQUIDITY SWEEP",
            "swept_level": float(latest_high["price"]),
            "close": close,
            "timestamp": candle.get("timestamp"),
        }

    if swept_low:
        return {
            "detected": True,
            "event": "BULLISH LIQUIDITY SWEEP",
            "swept_level": float(latest_low["price"]),
            "close": close,
            "timestamp": candle.get("timestamp"),
        }

    return {
        "detected": False,
        "event": "NONE",
        "reason": "No confirmed swing-level wick sweep detected",
    }



def detect_consolidation(
    candles: list[dict[str, Any]],
    lookback: int = 20,
    max_range_atr: float = 3.0,
    atr: Optional[float] = None,
) -> dict[str, Any]:
    """Detect a bounded range and confirmed close-based breakouts."""

    if lookback < 3:
        return {
            "detected": False,
            "event": "INVALID CONFIGURATION",
            "reason": "Lookback must be at least 3 candles",
        }

    if len(candles) < lookback:
        return {
            "detected": False,
            "event": "INSUFFICIENT DATA",
            "reason": f"At least {lookback} candles are required",
        }

    recent = candles[-lookback:]

    if recent[-1].get("is_closed") is False:
        return {
            "detected": False,
            "event": "UNCONFIRMED CANDLE",
            "reason": "Latest candle is still forming",
        }

    if any(c.get("is_closed") is False for c in recent[:-1]):
        return {
            "detected": False,
            "event": "UNCONFIRMED DATA",
            "reason": "Range contains an unfinished candle",
        }

    if atr is None or atr <= 0:
        return {
            "detected": False,
            "event": "INSUFFICIENT ATR",
            "reason": "Valid ATR is required to classify consolidation",
        }

    # Exclude the latest candle when establishing the previous range.
    previous_range = recent[:-1]
    range_high = max(float(c["high"]) for c in previous_range)
    range_low = min(float(c["low"]) for c in previous_range)
    range_width = range_high - range_low
    latest_close = float(recent[-1]["close"])

    if range_width <= 0:
        return {
            "detected": False,
            "event": "INVALID RANGE",
            "reason": "Range width must be greater than zero",
        }

    if latest_close > range_high:
        event = "BULLISH RANGE BREAKOUT"
        detected = False
        position = "ABOVE RANGE"
    elif latest_close < range_low:
        event = "BEARISH RANGE BREAKOUT"
        detected = False
        position = "BELOW RANGE"
    else:
        detected = range_width <= atr * max_range_atr
        event = "CONSOLIDATION" if detected else "NO CONSOLIDATION"

        if detected:
            relative_position = (latest_close - range_low) / range_width
            position = (
                "UPPER RANGE" if relative_position >= 0.75
                else "LOWER RANGE" if relative_position <= 0.25
                else "MIDDLE RANGE"
            )
        else:
            position = "OUTSIDE CONSOLIDATION"

    return {
        "detected": detected,
        "event": event,
        "range_high": round(range_high, 5),
        "range_low": round(range_low, 5),
        "range_width": round(range_width, 5),
        "atr": round(atr, 5),
        "candles_in_range": len(previous_range),
        "price_position": position,
        "close": latest_close,
        "breakout_confirmed": event in (
            "BULLISH RANGE BREAKOUT",
            "BEARISH RANGE BREAKOUT",
        ),
    }



def detect_displacement(
    candles: list[dict[str, Any]],
    lookback: int = 10,
    body_multiplier: float = 1.5,
    min_body_ratio: float = 0.65,
) -> dict[str, Any]:
    """Detect strong directional displacement using completed candles."""

    if lookback < 2:
        return {
            "detected": False,
            "event": "INVALID CONFIGURATION",
            "reason": "Lookback must be at least 2 candles",
        }

    if len(candles) < lookback + 1:
        return {
            "detected": False,
            "event": "INSUFFICIENT DATA",
            "reason": f"At least {lookback + 1} candles are required",
        }

    previous = candles[-(lookback + 1):-1]
    latest = candles[-1]

    if latest.get("is_closed") is False:
        return {
            "detected": False,
            "event": "UNCONFIRMED CANDLE",
            "reason": "Latest candle is still forming",
        }

    if any(c.get("is_closed") is False for c in previous):
        return {
            "detected": False,
            "event": "UNCONFIRMED DATA",
            "reason": "Reference window contains an unfinished candle",
        }

    previous_bodies = [
        abs(float(c["close"]) - float(c["open"]))
        for c in previous
    ]

    average_body = sum(previous_bodies) / len(previous_bodies)

    open_price = float(latest["open"])
    close_price = float(latest["close"])
    high = float(latest["high"])
    low = float(latest["low"])

    body = abs(close_price - open_price)
    candle_range = high - low

    if candle_range <= 0:
        return {
            "detected": False,
            "event": "INVALID CANDLE",
            "reason": "Latest candle has no valid range",
        }

    if average_body <= 0:
        return {
            "detected": False,
            "event": "INSUFFICIENT REFERENCE",
            "reason": "Average reference candle body is zero",
        }

    if close_price == open_price:
        return {
            "detected": False,
            "event": "NONE",
            "reason": "Latest candle has no directional body",
        }

    body_ratio = body / candle_range
    body_multiple = body / average_body

    detected = (
        body_multiple >= body_multiplier
        and body_ratio >= min_body_ratio
    )

    direction = "BULLISH" if close_price > open_price else "BEARISH"

    if not detected:
        return {
            "detected": False,
            "event": "NONE",
            "direction": direction,
            "average_body": round(average_body, 5),
            "latest_body": round(body, 5),
            "body_ratio": round(body_ratio, 3),
            "body_multiple": round(body_multiple, 3),
            "reason": "Candle does not meet displacement conditions",
        }

    return {
        "detected": True,
        "event": direction + " DISPLACEMENT",
        "direction": direction,
        "average_body": round(average_body, 5),
        "latest_body": round(body, 5),
        "body_ratio": round(body_ratio, 3),
        "body_multiple": round(body_multiple, 3),
        "timestamp": latest.get("timestamp"),
    }




def detect_reversal_candle(candles: list[dict[str, Any]]) -> dict[str, Any]:
    """Detect bullish/bearish engulfing and rejection-pin candles on closed bars."""
    if len(candles) < 2:
        return {"detected": False, "direction": None, "pattern": "NONE"}
    current, previous = candles[-1], candles[-2]
    if current.get("is_closed") is False or previous.get("is_closed") is False:
        return {"detected": False, "direction": None, "pattern": "UNCONFIRMED"}
    o, h, low, c = (float(current[k]) for k in ("open", "high", "low", "close"))
    po, pc = float(previous["open"]), float(previous["close"])
    body, candle_range = abs(c - o), h - low
    if candle_range <= 0:
        return {"detected": False, "direction": None, "pattern": "NONE"}
    upper_wick, lower_wick = h - max(o, c), min(o, c) - low
    bullish_engulfing = pc < po and c > o and o <= pc and c >= po and body >= abs(pc - po) * 0.8
    bearish_engulfing = pc > po and c < o and o >= pc and c <= po and body >= abs(pc - po) * 0.8
    bullish_pin = lower_wick >= max(body * 2.0, candle_range * 0.5) and upper_wick <= candle_range * 0.25 and c > low + candle_range * 0.6
    bearish_pin = upper_wick >= max(body * 2.0, candle_range * 0.5) and lower_wick <= candle_range * 0.25 and c < low + candle_range * 0.4
    if bullish_engulfing:
        pattern, direction = "BULLISH ENGULFING", "BULLISH"
    elif bearish_engulfing:
        pattern, direction = "BEARISH ENGULFING", "BEARISH"
    elif bullish_pin:
        pattern, direction = "BULLISH REJECTION PIN", "BULLISH"
    elif bearish_pin:
        pattern, direction = "BEARISH REJECTION PIN", "BEARISH"
    else:
        pattern, direction = "NONE", None
    return {"detected": direction is not None, "direction": direction, "pattern": pattern, "timestamp": current.get("timestamp"), "open": o, "high": h, "low": low, "close": c}


def analyze_price_action(
    candles: list[dict[str, Any]],
    atr: Optional[float] = None,
    timeframe: str = "UNKNOWN",
    swing_left: int = 2,
    swing_right: int = 2,
    consolidation_lookback: int = 20,
    displacement_lookback: int = 10,
) -> dict[str, Any]:
    """
    Combine price-action detectors into one timeframe report.

    Explicitly unfinished candles are excluded before analysis.
    This function does not generate trading entries or execute trades.
    """

    completed = [
        candle for candle in candles
        if candle.get("is_closed") is not False
    ]

    minimum_required = max(
        swing_left + swing_right + 1,
        consolidation_lookback,
        displacement_lookback + 1,
        2,
    )

    if len(completed) < minimum_required:
        return {
            "timeframe": timeframe,
            "status": "INSUFFICIENT DATA",
            "candles_used": len(completed),
            "minimum_required": minimum_required,
            "events": [],
            "reason": "Not enough completed candles for combined analysis",
        }

    latest = completed[-1]

    swings = confirmed_swings(
        completed,
        left=swing_left,
        right=swing_right,
    )

    structure = classify_swing_sequence(swings)

    structure_break = detect_structure_break(
        completed,
        swings,
        structure,
    )

    liquidity = detect_liquidity_sweep(
        completed,
        swings,
    )

    consolidation = detect_consolidation(
        completed,
        lookback=consolidation_lookback,
        atr=atr,
    )

    displacement = detect_displacement(
        completed,
        lookback=displacement_lookback,
    )
    reversal_candle = detect_reversal_candle(completed)

    events = []

    if structure_break.get("confirmed"):
        events.append({
            "type": structure_break["event"],
            "direction": structure_break.get("direction"),
            "confirmed": True,
            "details": structure_break,
        })

    if liquidity.get("detected"):
        events.append({
            "type": liquidity["event"],
            "direction": (
                "BEARISH" if liquidity["event"] == "BEARISH LIQUIDITY SWEEP"
                else "BULLISH" if liquidity["event"] == "BULLISH LIQUIDITY SWEEP"
                else "BOTH"
            ),
            "confirmed": True,
            "details": liquidity,
        })

    if consolidation.get("breakout_confirmed"):
        events.append({
            "type": consolidation["event"],
            "direction": (
                "BULLISH"
                if consolidation["event"] == "BULLISH RANGE BREAKOUT"
                else "BEARISH"
            ),
            "confirmed": True,
            "details": consolidation,
        })
    elif consolidation.get("detected"):
        events.append({
            "type": "CONSOLIDATION",
            "direction": None,
            "confirmed": True,
            "details": consolidation,
        })

    if reversal_candle.get("detected"):
        events.append({
            "type": reversal_candle["pattern"],
            "direction": reversal_candle.get("direction"),
            "confirmed": True,
            "details": reversal_candle,
        })

    if displacement.get("detected"):
        events.append({
            "type": displacement["event"],
            "direction": displacement.get("direction"),
            "confirmed": True,
            "details": displacement,
        })

    return {
        "timeframe": timeframe,
        "status": "ANALYZED",
        "candles_used": len(completed),
        "latest_price": float(latest["close"]),
        "latest_timestamp": latest.get("timestamp"),
        "market_structure": structure,
        "swings": swings,
        "structure_break": structure_break,
        "liquidity_sweep": liquidity,
        "consolidation": consolidation,
        "displacement": displacement,
        "reversal_candle": reversal_candle,
        "events": events,
        "research_only": True,
        "automated_execution": False,
    }
