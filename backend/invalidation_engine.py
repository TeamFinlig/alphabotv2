"""ALPHA BOT structural invalidation and retest signal engine.

All decisions use completed OHLC candles. This module is deliberately
independent of EMA/momentum scoring and fails closed when structure is unclear.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


TIMEFRAME_ORDER = ("1d", "4h", "1h", "15m", "5m", "1m")
ENTRY_TIMEFRAMES = TIMEFRAME_ORDER
TIMEFRAME_SECONDS = {"1d": 86400, "4h": 14400, "1h": 3600, "15m": 900, "5m": 300, "1m": 60}


def _closed(candles: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [c for c in candles if c.get("is_closed", True) is True]


def _valid(c: dict[str, Any]) -> bool:
    try:
        values = [float(c[k]) for k in ("open", "high", "low", "close")]
        return all(v == v and abs(v) != float("inf") for v in values) and values[2] <= min(values[0], values[3]) <= max(values[0], values[3]) <= values[1]
    except (KeyError, TypeError, ValueError):
        return False


def _atr(candles: list[dict[str, Any]], period: int = 14) -> float | None:
    if len(candles) < period + 1:
        return None
    ranges = []
    for i in range(1, len(candles)):
        c, p = candles[i], candles[i - 1]
        ranges.append(max(float(c["high"]) - float(c["low"]),
                          abs(float(c["high"]) - float(p["close"])),
                          abs(float(c["low"]) - float(p["close"]))))
    recent = ranges[-period:]
    return sum(recent) / len(recent) if recent else None


def _swings(candles: list[dict[str, Any]], left: int = 2, right: int = 2) -> dict[str, list[dict[str, Any]]]:
    highs, lows = [], []
    for i in range(left, len(candles) - right):
        c = candles[i]
        neighbours = candles[i-left:i] + candles[i+1:i+right+1]
        if all(float(c["high"]) > float(x["high"]) for x in neighbours):
            highs.append({"index": i, "price": float(c["high"]), "timestamp": c.get("timestamp")})
        if all(float(c["low"]) < float(x["low"]) for x in neighbours):
            lows.append({"index": i, "price": float(c["low"]), "timestamp": c.get("timestamp")})
    return {"highs": highs, "lows": lows}


def _structure(candles: list[dict[str, Any]]) -> dict[str, Any]:
    swings = _swings(candles)
    highs, lows = swings["highs"], swings["lows"]
    high_pair = highs[-2:] if len(highs) >= 2 else []
    low_pair = lows[-2:] if len(lows) >= 2 else []
    high_label = None
    low_label = None
    if len(high_pair) == 2:
        high_label = "HH" if high_pair[-1]["price"] > high_pair[-2]["price"] else "LH" if high_pair[-1]["price"] < high_pair[-2]["price"] else "EQH"
    if len(low_pair) == 2:
        low_label = "HL" if low_pair[-1]["price"] > low_pair[-2]["price"] else "LL" if low_pair[-1]["price"] < low_pair[-2]["price"] else "EQL"
    if high_label == "HH" and low_label == "HL":
        trend = "BULLISH"
    elif high_label == "LH" and low_label == "LL":
        trend = "BEARISH"
    elif high_label and low_label:
        trend = "MIXED"
    else:
        trend = "UNKNOWN"
    return {
        "trend": trend,
        "high_label": high_label,
        "low_label": low_label,
        "swing_highs": highs[-4:],
        "swing_lows": lows[-4:],
        "protected_high": high_pair[-1] if high_label == "LH" else None,
        "protected_low": low_pair[-1] if low_label == "HL" else None,
    }


def _find_invalidation(candles: list[dict[str, Any]], max_lookback: int = 35) -> dict[str, Any] | None:
    """Find the latest close-based break of a protected LH/HL.

    The last and second-to-last protected swing levels are both evaluated.
    A wick through a level never qualifies; the candle must close beyond it.
    """
    start = max(8, len(candles) - max_lookback)
    events = []
    for i in range(start, len(candles)):
        prior = candles[:i]
        if len(prior) < 7:
            continue
        structure = _structure(prior)
        highs = structure["swing_highs"]
        lows = structure["swing_lows"]
        previous_close = float(candles[i - 1]["close"])
        close = float(candles[i]["close"])
        if structure["trend"] == "BEARISH" and len(highs) >= 2:
            # Crossing either of the two most recent lower highs is a valid
            # bearish-structure invalidation; record which level was tested.
            for rank, swing in enumerate(reversed(highs[-2:]), start=1):
                level = float(swing["price"])
                if previous_close <= level and close > level:
                    events.append({
                        "confirmed": True, "direction": "BUY",
                        "invalidated_structure": "BEARISH",
                        "event": "BEARISH_STRUCTURE_INVALIDATED",
                        "broken_level": level,
                        "level_rank": "LAST_PROTECTED_HIGH" if rank == 1 else "SECOND_TO_LAST_PROTECTED_HIGH",
                        "break_index": i, "break_candle": candles[i],
                        "previous_close": previous_close, "close": close,
                    })
        elif structure["trend"] == "BULLISH" and len(lows) >= 2:
            for rank, swing in enumerate(reversed(lows[-2:]), start=1):
                level = float(swing["price"])
                if previous_close >= level and close < level:
                    events.append({
                        "confirmed": True, "direction": "SELL",
                        "invalidated_structure": "BULLISH",
                        "event": "BULLISH_STRUCTURE_INVALIDATED",
                        "broken_level": level,
                        "level_rank": "LAST_PROTECTED_LOW" if rank == 1 else "SECOND_TO_LAST_PROTECTED_LOW",
                        "break_index": i, "break_candle": candles[i],
                        "previous_close": previous_close, "close": close,
                    })
    return events[-1] if events else None


def _find_double_bottom_breakout(candles: list[dict[str, Any]], max_lookback: int = 48) -> dict[str, Any] | None:
    """Detect a confirmed M15 W-bottom neckline breakout for countertrend BUYs.

    Two confirmed swing lows must form a comparable base, be separated by
    at least three candles, and have a defined intervening neckline. A
    completed M15 candle must cross and close above that neckline. The
    breakout may be up to two completed candles old so polling latency does
    not discard a valid setup.
    """
    if len(candles) < 12:
        return None
    atr = _atr(candles, 14)
    if not atr or atr <= 0:
        return None
    start = max(0, len(candles) - max_lookback)
    sample = candles[start:]
    swings = _swings(sample)
    lows = swings["lows"]
    if len(lows) < 2:
        return None
    tolerance = max(atr * 0.35, abs(float(candles[-1]["close"])) * 0.00005)
    candidates = []
    for j in range(1, len(lows)):
        first, second = lows[j - 1], lows[j]
        if second["index"] - first["index"] < 3:
            continue
        if abs(float(first["price"]) - float(second["price"])) > tolerance:
            continue
        between = sample[int(first["index"]) + 1:int(second["index"])]
        if not between:
            continue
        neckline = max(float(c["high"]) for c in between)
        candidates.append({
            "first_low": first, "second_low": second,
            "neckline": neckline,
            "pattern_low": min(float(first["price"]), float(second["price"])),
        })
    if not candidates:
        return None
    pattern = candidates[-1]
    neckline = float(pattern["neckline"])
    buffer = max(atr * 0.05, abs(neckline) * 0.00001)
    absolute_break_index = None
    for i in range(max(start + int(pattern["second_low"]["index"]) + 1, len(candles) - 3), len(candles)):
        previous_close = float(candles[i - 1]["close"])
        close = float(candles[i]["close"])
        if previous_close <= neckline + buffer and close > neckline + buffer:
            absolute_break_index = i
    if absolute_break_index is None or float(candles[-1]["close"]) <= neckline + buffer:
        return None
    break_candle = candles[absolute_break_index]
    return {
        "confirmed": True, "direction": "BUY",
        "invalidated_structure": "M15_DOUBLE_BOTTOM",
        "event": "M15_DOUBLE_BOTTOM_NECKLINE_BREAK",
        "broken_level": neckline,
        "level_rank": "M15_DOUBLE_BOTTOM_NECKLINE",
        "break_index": absolute_break_index,
        "break_candle": break_candle,
        "previous_close": float(candles[absolute_break_index - 1]["close"]),
        "close": float(break_candle["close"]),
        "pattern": "W_DOUBLE_BOTTOM",
        "first_bottom": pattern["first_low"],
        "second_bottom": pattern["second_low"],
        "neckline": neckline,
        "pattern_low": pattern["pattern_low"],
        "breakout_candles_ago": len(candles) - 1 - absolute_break_index,
    }


def _find_double_top_breakdown(candles: list[dict[str, Any]], max_lookback: int = 48) -> dict[str, Any] | None:
    """Detect a confirmed M15 M-top neckline breakdown for countertrend SELLs.

    Two confirmed swing highs must form a comparable top, separated by at
    least three candles. A completed M15 candle must cross and close below
    the intervening neckline. A recent completed breakout is retained briefly
    to tolerate scanner polling latency.
    """
    if len(candles) < 12:
        return None
    atr = _atr(candles, 14)
    if not atr or atr <= 0:
        return None
    start = max(0, len(candles) - max_lookback)
    sample = candles[start:]
    highs = _swings(sample)["highs"]
    if len(highs) < 2:
        return None
    tolerance = max(atr * 0.35, abs(float(candles[-1]["close"])) * 0.00005)
    candidates = []
    for j in range(1, len(highs)):
        first, second = highs[j - 1], highs[j]
        if int(second["index"]) - int(first["index"]) < 3:
            continue
        if abs(float(first["price"]) - float(second["price"])) > tolerance:
            continue
        between = sample[int(first["index"]) + 1:int(second["index"])]
        if not between:
            continue
        neckline = min(float(c["low"]) for c in between)
        candidates.append({
            "first_high": first, "second_high": second,
            "neckline": neckline,
            "pattern_high": max(float(first["price"]), float(second["price"])),
        })
    if not candidates:
        return None
    pattern = candidates[-1]
    neckline = float(pattern["neckline"])
    buffer = max(atr * 0.05, abs(neckline) * 0.00001)
    break_index = None
    for i in range(max(start + int(pattern["second_high"]["index"]) + 1, len(candles) - 3), len(candles)):
        if float(candles[i - 1]["close"]) >= neckline - buffer and float(candles[i]["close"]) < neckline - buffer:
            break_index = i
    if break_index is None or float(candles[-1]["close"]) >= neckline - buffer:
        return None
    break_candle = candles[break_index]
    return {
        "confirmed": True, "direction": "SELL",
        "invalidated_structure": "M15_DOUBLE_TOP",
        "event": "M15_DOUBLE_TOP_NECKLINE_BREAK",
        "broken_level": neckline,
        "level_rank": "M15_DOUBLE_TOP_NECKLINE",
        "break_index": break_index,
        "break_candle": break_candle,
        "previous_close": float(candles[break_index - 1]["close"]),
        "close": float(break_candle["close"]),
        "pattern": "M_DOUBLE_TOP",
        "first_top": pattern["first_high"],
        "second_top": pattern["second_high"],
        "neckline": neckline,
        "pattern_high": pattern["pattern_high"],
        "breakout_candles_ago": len(candles) - 1 - break_index,
    }


def _range_state(candles: list[dict[str, Any]], lookback: int = 20) -> dict[str, Any]:
    if len(candles) < lookback + 1:
        return {"status": "INSUFFICIENT_DATA"}
    atr = _atr(candles, 14)
    if not atr or atr <= 0:
        return {"status": "INSUFFICIENT_ATR"}
    window = candles[-(lookback + 1):-1]
    high = max(float(c["high"]) for c in window)
    low = min(float(c["low"]) for c in window)
    tolerance = max(atr * 0.20, abs(high) * 0.00002)
    high_touches = [c for c in window if abs(float(c["high"]) - high) <= tolerance]
    low_touches = [c for c in window if abs(float(c["low"]) - low) <= tolerance]
    # Require two distinct candle tests at both boundaries.
    valid_range = high - low <= atr * 4.0 and len(high_touches) >= 2 and len(low_touches) >= 2
    latest = candles[-1]
    close = float(latest["close"])
    buffer = atr * 0.05
    breakout = "BUY" if valid_range and close > high + buffer else "SELL" if valid_range and close < low - buffer else None
    return {
        "status": "RANGE_CONFIRMED" if valid_range else "NO_CONFIRMED_RANGE",
        "range_high": high, "range_low": low, "range_width": high - low,
        "high_touches": len(high_touches), "low_touches": len(low_touches),
        "breakout_direction": breakout,
        "breakout_confirmed": breakout is not None,
        "close": close, "atr": atr,
    }


def _origin_zone(candles: list[dict[str, Any]], event: dict[str, Any]) -> dict[str, Any] | None:
    """Last opposing candle immediately before the displacement/invalidation."""
    direction = event["direction"]
    index = int(event["break_index"])
    for i in range(index - 1, max(-1, index - 7), -1):
        c = candles[i]
        opposing = float(c["close"]) < float(c["open"]) if direction == "BUY" else float(c["close"]) > float(c["open"])
        if opposing:
            return {
                "low": float(c["low"]), "high": float(c["high"]),
                "timestamp": c.get("timestamp"), "index": i,
            }
    # If no opposing candle exists, the invalidated structural level is the
    # retest reference. This is still a close-confirmed structural level.
    level = float(event["broken_level"])
    return {"low": level, "high": level, "timestamp": None, "index": index - 1, "fallback": True}


def _retest_confirmation(candles: list[dict[str, Any]], event: dict[str, Any]) -> dict[str, Any]:
    direction = event["direction"]
    index = int(event["break_index"])
    after_break = candles[index + 1:]
    if not after_break or len(after_break) > 6:
        return {"confirmed": False, "reason": "WAITING_FOR_ORIGIN_RETEST", "touches": 0}
    zone = _origin_zone(candles, event)
    last = candles[-1]
    atr = _atr(candles, 14) or 0
    tolerance = max(atr * 0.15, abs(float(last["close"])) * 0.00002)
    touches = [c for c in after_break if float(c["low"]) <= zone["high"] + tolerance and float(c["high"]) >= zone["low"] - tolerance]
    close = float(last["close"])
    directional_close = close > float(last["open"]) if direction == "BUY" else close < float(last["open"])
    holds_level = close > float(event["broken_level"]) if direction == "BUY" else close < float(event["broken_level"])
    confirmed = bool(touches and directional_close and holds_level and last is after_break[-1])
    return {
        "confirmed": confirmed,
        "status": "ORIGIN_RETEST_CONFIRMED" if confirmed else "WAITING_FOR_ORIGIN_RETEST",
        "origin_zone": zone,
        "origin_retest_count": len(touches),
        "last_candle_touched_origin": bool(touches and touches[-1] is last),
        "retest_tolerance": tolerance,
        "reason": "Closed retest candle rejected the origin in the invalidation direction." if confirmed else "Price must revisit the origin and close directionally beyond the invalidated level.",
    }


def _m5_confirmation(candles: list[dict[str, Any]], direction: str) -> dict[str, Any]:
    if len(candles) < 3:
        return {"confirmed": False, "reason": "INSUFFICIENT_M5_CONFIRMATION"}
    last, previous = candles[-1], candles[-2]
    close = float(last["close"])
    directional = close > float(last["open"]) if direction == "BUY" else close < float(last["open"])
    micro_break = close > float(previous["high"]) if direction == "BUY" else close < float(previous["low"])
    return {
        "confirmed": directional and micro_break,
        "directional_candle": directional,
        "micro_structure_break": micro_break,
        "reason": "M5 closed candle confirms direction and breaks the previous candle extreme." if directional and micro_break else "Waiting for M5 candle-close confirmation.",
    }


def _find_range_invalidation(candles: list[dict[str, Any]], range_state: dict[str, Any]) -> dict[str, Any] | None:
    """Require a completed M15 close outside a confirmed H4 range boundary."""
    if range_state.get("status") != "RANGE_CONFIRMED" or len(candles) < 3:
        return None
    direction = range_state.get("breakout_direction")
    if direction not in ("BUY", "SELL"):
        return None
    level = float(range_state["range_high"] if direction == "BUY" else range_state["range_low"])
    atr = _atr(candles, 14) or 0
    buffer = max(atr * 0.05, abs(level) * 0.00001)
    start = max(1, len(candles) - 8)
    for i in range(start, len(candles)):
        previous_close = float(candles[i - 1]["close"])
        close = float(candles[i]["close"])
        crossed = previous_close <= level + buffer and close > level + buffer if direction == "BUY" else previous_close >= level - buffer and close < level - buffer
        if crossed:
            return {
                "confirmed": True, "direction": direction,
                "invalidated_structure": "RANGE",
                "event": "RANGE_RESISTANCE_INVALIDATED" if direction == "BUY" else "RANGE_SUPPORT_INVALIDATED",
                "broken_level": level,
                "level_rank": "CONFIRMED_RANGE_BOUNDARY",
                "break_index": i, "break_candle": candles[i],
                "previous_close": previous_close, "close": close,
            }
    return None


def _classify_structure_transition(candles: list[dict[str, Any]], trend: str) -> dict[str, Any]:
    """Separate a corrective rally from a genuine higher-timeframe reversal.

    In a bearish trend, bullish movement remains corrective until a completed
    H4 candle closes above a protected lower high. That close invalidates the
    bearish structure, but does not by itself establish a new bullish trend.
    A bullish trend is only confirmed after a post-break higher low and a
    subsequent close above the invalidation candle's high. The rules mirror
    for bearish reversals of bullish structure.
    """
    structure = _structure(candles)
    event = _find_invalidation(candles)
    if trend not in ("BEARISH", "BULLISH") and event:
        trend = event["invalidated_structure"]
    swings = structure.get("swing_highs", []) if trend == "BEARISH" else structure.get("swing_lows", [])
    protected = swings[-1] if swings else None
    previous_protected = swings[-2] if len(swings) >= 2 else None
    close = float(candles[-1]["close"]) if candles else None
    base = {
        "prior_trend": trend,
        "protected_level": protected.get("price") if protected else None,
        "second_to_last_protected_level": previous_protected.get("price") if previous_protected else None,
        "latest_completed_close": close,
        "invalidation_confirmed": False,
        "new_structure_confirmed": False,
    }
    if trend not in ("BEARISH", "BULLISH") or not protected:
        return {**base, "status": "STRUCTURE_UNCLEAR", "reason": "No confirmed protected swing is available."}

    if not event:
        pullback = False
        if len(candles) >= 3:
            recent = [float(c["close"]) for c in candles[-3:]]
            pullback = recent[-1] > recent[-2] if trend == "BEARISH" else recent[-1] < recent[-2]
        return {
            **base,
            "status": f"{trend}_STRUCTURE_INTACT",
            "movement_classification": "CORRECTIVE_BULLISH_PULLBACK" if trend == "BEARISH" and pullback else "CORRECTIVE_BEARISH_PULLBACK" if trend == "BULLISH" and pullback else "NO_CONFIRMED_REVERSAL",
            "reason": "A counter-directional rally/pullback has not closed beyond the protected swing. The existing structure remains valid; a wick or strong impulse alone is not invalidation.",
        }

    break_index = int(event["break_index"])
    break_candle = candles[break_index]
    post = candles[break_index + 1:]
    post_swings = _swings(candles[break_index + 1:])
    if trend == "BEARISH":
        prior_lows = [x for x in structure["swing_lows"] if int(x["index"]) < break_index]
        reference_low = prior_lows[-1]["price"] if prior_lows else None
        higher_low = any(reference_low is not None and x["price"] > reference_low for x in post_swings["lows"])
        higher_high_close = bool(post and float(post[-1]["close"]) > float(break_candle["high"]))
        confirmed = higher_low and higher_high_close
        return {
            **base, "status": "BULLISH_STRUCTURE_CONFIRMED" if confirmed else "BEARISH_STRUCTURE_INVALIDATED_AWAITING_NEW_BULLISH_STRUCTURE",
            "invalidation_confirmed": True, "new_structure_confirmed": confirmed,
            "invalidation_event": event, "reference_protected_low": reference_low,
            "higher_low_confirmed": higher_low, "close_above_invalidation_candle_high": higher_high_close,
            "reason": "H4 close invalidated the protected bearish swing; a higher low and subsequent close above the invalidation candle high are still required to confirm a new bullish structure." if not confirmed else "H4 bearish structure was invalidated and a post-break higher low plus bullish continuation close are confirmed.",
        }

    prior_highs = [x for x in structure["swing_highs"] if int(x["index"]) < break_index]
    reference_high = prior_highs[-1]["price"] if prior_highs else None
    lower_high = any(reference_high is not None and x["price"] < reference_high for x in post_swings["highs"])
    lower_low_close = bool(post and float(post[-1]["close"]) < float(break_candle["low"]))
    confirmed = lower_high and lower_low_close
    return {
        **base, "status": "BEARISH_STRUCTURE_CONFIRMED" if confirmed else "BULLISH_STRUCTURE_INVALIDATED_AWAITING_NEW_BEARISH_STRUCTURE",
        "invalidation_confirmed": True, "new_structure_confirmed": confirmed,
        "invalidation_event": event, "reference_protected_high": reference_high,
        "lower_high_confirmed": lower_high, "close_below_invalidation_candle_low": lower_low_close,
        "reason": "H4 close invalidated the protected bullish swing; a lower high and subsequent close below the invalidation candle low are still required to confirm a new bearish structure." if not confirmed else "H4 bullish structure was invalidated and a post-break lower high plus bearish continuation close are confirmed.",
    }


def _classify_chop(candles: list[dict[str, Any]]) -> bool:
    if len(candles) < 14:
        return False
    sample = candles[-14:]
    directions = ["UP" if float(c["close"]) > float(c["open"]) else "DOWN" if float(c["close"]) < float(c["open"]) else "FLAT" for c in sample]
    flips = sum(1 for a, b in zip(directions, directions[1:]) if a != "FLAT" and b != "FLAT" and a != b)
    atr = _atr(sample, min(10, len(sample) - 1))
    width = max(float(c["high"]) for c in sample) - min(float(c["low"]) for c in sample)
    return flips >= 9 and atr is not None and width <= atr * 4.5


def _tf_row(candles: list[dict[str, Any]]) -> dict[str, Any]:
    if len(candles) < 30:
        return {"ready": False, "status": "WAIT", "decision": "WAIT", "market_trend": "UNKNOWN", "reason": "At least 30 completed candles are required for confirmed structure"}
    structure = _structure(candles)
    decision = "BUY" if structure["trend"] == "BULLISH" else "SELL" if structure["trend"] == "BEARISH" else "WAIT"
    return {
        "ready": True, "status": "ANALYZED", "decision": decision,
        "market_trend": structure["trend"],
        "market_structure": structure,
        "latest_closed_candle": candles[-1].get("datetime") or candles[-1].get("timestamp"),
        "candles_analyzed": len(candles),
    }


def _evaluate_timeframe_entry(
    symbol: str,
    timeframe: str,
    candles: list[dict[str, Any]],
    now: float,
) -> tuple[dict[str, Any] | None, str]:
    """Evaluate one timeframe in isolation; no other timeframe is an entry gate."""
    if len(candles) < 30:
        return None, "INSUFFICIENT_COMPLETED_CANDLES"

    if _classify_chop(candles):
        return None, "CHOPPY_MARKET_NO_ENTRY"

    event = _find_invalidation(candles)
    pattern_candidates = [
        _find_double_bottom_breakout(candles),
        _find_double_top_breakdown(candles),
    ]
    pattern_event = max(
        [item for item in pattern_candidates if item],
        key=lambda item: item["break_index"],
        default=None,
    )
    if pattern_event and (event is None or pattern_event["break_index"] >= event["break_index"]):
        event = dict(pattern_event)
        event["invalidated_structure"] = event["invalidated_structure"].replace("M15", timeframe.upper())
        event["event"] = event["event"].replace("M15", timeframe.upper())
        event["level_rank"] = event["level_rank"].replace("M15", timeframe.upper())

    range_state = _range_state(candles)
    range_event = _find_range_invalidation(candles, range_state)
    if range_event and (event is None or range_event["break_index"] >= event["break_index"]):
        event = range_event

    if not event:
        return None, "WAITING_FOR_CONFIRMED_STRUCTURE_INVALIDATION"

    direction = event["direction"]
    countertrend_pattern = event.get("pattern") in ("W_DOUBLE_BOTTOM", "M_DOUBLE_TOP")
    if countertrend_pattern:
        pattern_price = float(event["pattern_low"] if direction == "BUY" else event["pattern_high"])
        retest = {
            "confirmed": True,
            "status": "PATTERN_NECKLINE_BREAKOUT_ENTRY",
            "origin_zone": {"low": pattern_price, "high": pattern_price, "index": event["break_index"]},
            "origin_retest_count": 0,
            "reason": f"Confirmed {event['pattern']} neckline break on {timeframe.upper()}; pattern breakout is the entry trigger.",
        }
    else:
        retest = _retest_confirmation(candles, event)
        if not retest.get("confirmed"):
            return None, retest.get("reason", "WAITING_FOR_ORIGIN_RETEST")

    atr = _atr(candles, 14)
    if not atr or atr <= 0:
        return None, "ATR_UNAVAILABLE_FOR_RISK"

    entry = float(candles[-1]["close"])
    origin = retest["origin_zone"]
    stop = (
        float(origin["low"]) - 0.15 * atr
        if direction == "BUY"
        else float(origin["high"]) + 0.15 * atr
    )
    risk = entry - stop if direction == "BUY" else stop - entry
    max_risk_atr = 5.0 if countertrend_pattern else 2.5
    if risk <= 0 or risk > max_risk_atr * atr:
        return None, f"STRUCTURAL_STOP_INVALID_OR_EXCEEDS_{max_risk_atr}_ATR"

    candle_timestamp = float(candles[-1].get("timestamp", now))
    timeframe_seconds = TIMEFRAME_SECONDS[timeframe]
    expiry_epoch = candle_timestamp + 3 * timeframe_seconds
    if now >= expiry_epoch:
        return None, f"{timeframe.upper()}_SETUP_EXPIRED"

    sign = 1 if direction == "BUY" else -1
    horizon = {
        "1m": "1–3 minutes", "5m": "5–15 minutes",
        "15m": "15–45 minutes", "1h": "3–9 hours",
        "4h": "12–36 hours", "1d": "3–9 days",
    }[timeframe]
    opportunity = {
        "symbol": symbol,
        "timeframe": timeframe,
        "ready": True,
        "status": "QUALIFIED",
        "decision": f"{direction} NOW",
        "direction": direction,
        "signal_type": f"{timeframe.upper()} {event.get('pattern') + ' NECKLINE BREAKOUT' if countertrend_pattern else 'STRUCTURAL INVALIDATION — ORIGIN RETEST'}",
        "entry": round(entry, 5),
        "stop_loss": round(stop, 5),
        "targets": {
            "tp1": round(entry + sign * risk, 5),
            "tp2": round(entry + sign * 2 * risk, 5),
            "tp3": round(entry + sign * 3 * risk, 5),
        },
        "risk_distance": round(risk, 5),
        "forecast_horizon": horizon,
        "valid_until": datetime.fromtimestamp(expiry_epoch, tz=timezone.utc).isoformat(),
        "validity_seconds": max(0, int(expiry_epoch - now)),
        "evaluated_candle": candles[-1].get("datetime") or candles[-1].get("timestamp"),
        "signal_role": "ENTRY",
        "entry_timeframe": timeframe,
        "trend_direction": direction,
        "trend_timeframes": [timeframe],
        "countertrend_setup": event.get("pattern") if countertrend_pattern else None,
        "invalidation_event": {
            "event": event["event"],
            "invalidated_structure": event["invalidated_structure"],
            "broken_level": round(float(event["broken_level"]), 5),
            "level_rank": event["level_rank"],
            "break_index": event["break_index"],
        },
        "origin_retest": {
            "zone": origin,
            "touch_count": retest["origin_retest_count"],
            "confirmed": True,
            "close_confirmed": True,
            "timeframe": timeframe,
        },
        "checks_passed": 3,
        "checks_required": 3,
        "final_gate": {
            "passed": True,
            "close_based_invalidation": True,
            "origin_retest": not countertrend_pattern,
            "pattern_neckline_breakout": countertrend_pattern,
            "risk_passed": True,
            "timeframe_independent": True,
        },
        "reasons": [
            f"{event['invalidated_structure']} invalidated by a completed {timeframe.upper()} candle close beyond {event['broken_level']:.5f}.",
            retest["reason"],
            f"Entry, structural stop and targets were calculated from the {timeframe.upper()} setup.",
        ],
        "confidence": "NOT_CALIBRATED",
        "validated": False,
        "automated_execution": False,
    }
    return opportunity, "QUALIFIED"


def evaluate_invalidation_strategy(
    symbol: str,
    candles_by_timeframe: dict[str, list[dict[str, Any]]],
    feed_connected: bool = True,
    latest_tick: dict[str, Any] | None = None,
    now_epoch: float | None = None,
) -> dict[str, Any]:
    """Evaluate D1/H4/H1/M15/M5/M1 independently for qualified entries."""
    now = float(now_epoch if now_epoch is not None else datetime.now(timezone.utc).timestamp())
    candles = {
        tf: [c for c in _closed(candles_by_timeframe.get(tf, [])) if _valid(c)]
        for tf in TIMEFRAME_ORDER
    }
    rows = {tf: _tf_row(candles[tf]) for tf in TIMEFRAME_ORDER}

    d1_trend = rows["1d"].get("market_trend", "UNKNOWN")
    h4_trend = rows["4h"].get("market_trend", "UNKNOWN")
    h1_trend = rows["1h"].get("market_trend", "UNKNOWN")
    macro_conflicts = (
        d1_trend in ("BULLISH", "BEARISH")
        and h4_trend in ("BULLISH", "BEARISH")
        and d1_trend != h4_trend
    )
    h4_range = _range_state(candles["4h"]) if candles["4h"] else {"status": "INSUFFICIENT_DATA"}
    market_condition = (
        "CHOPPY" if _classify_chop(candles["1h"]) or _classify_chop(candles["15m"])
        else "RANGING" if h4_range.get("status") == "RANGE_CONFIRMED" and not h4_range.get("breakout_direction")
        else "TRENDING" if h4_trend in ("BULLISH", "BEARISH") and h1_trend == h4_trend
        else "TRANSITIONAL"
    )

    m15_patterns = [
        _find_double_bottom_breakout(candles["15m"]),
        _find_double_top_breakdown(candles["15m"]),
    ]
    m15_pattern = max(
        [item for item in m15_patterns if item],
        key=lambda item: item["break_index"],
        default=None,
    )

    result = {
        "symbol": symbol,
        "engine": "STRUCTURAL INVALIDATION ENGINE",
        "engine_version": "1.2.0",
        "strategy": "INDEPENDENT MULTI-TIMEFRAME STRUCTURAL INVALIDATION + ORIGIN RETEST",
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "decision": "NO TRADE",
        "market_condition": {
            "condition": market_condition,
            "reason": "Market regime is reported as context; each timeframe qualifies its own entry independently.",
        },
        "timeframes_monitored": list(TIMEFRAME_ORDER),
        "entry_timeframes": list(ENTRY_TIMEFRAMES),
        "timeframes": rows,
        "timeframes_ready": sum(1 for row in rows.values() if row.get("ready")),
        "trend_direction": "BUY" if h4_trend == "BULLISH" else "SELL" if h4_trend == "BEARISH" else None,
        "higher_timeframe_context": f"D1 {d1_trend} · H4 {h4_trend} · H1 {h1_trend}",
        "higher_timeframe_structure": {
            "d1_structure": d1_trend,
            "h4_structure": h4_trend,
            "h1_structure": h1_trend,
            "d1_h4_conflict": macro_conflicts,
            "context_only": True,
        },
        "h4_range": h4_range,
        "invalidation": {
            tf: _find_invalidation(candles[tf]) if rows[tf].get("ready") else None
            for tf in TIMEFRAME_ORDER
        },
        "countertrend_reversal": {
            "setup_detected": bool(m15_pattern),
            "pattern": m15_pattern.get("pattern") if m15_pattern else None,
            "direction": m15_pattern.get("direction") if m15_pattern else None,
            "neckline": m15_pattern.get("neckline") if m15_pattern else None,
            "breakout_candles_ago": m15_pattern.get("breakout_candles_ago") if m15_pattern else None,
            "status": "NECKLINE_BROKEN_PATTERN_ENTRY_AVAILABLE" if m15_pattern else "NO_CONFIRMED_W_OR_M_PATTERN_BREAKOUT",
        },
        "structure_transition": {
            "d1": _classify_structure_transition(candles["1d"], d1_trend) if rows["1d"].get("ready") else {"status": "INSUFFICIENT_D1_DATA", "invalidation_confirmed": False, "new_structure_confirmed": False},
            "h4": _classify_structure_transition(candles["4h"], h4_trend) if rows["4h"].get("ready") else {"status": "INSUFFICIENT_H4_DATA", "invalidation_confirmed": False, "new_structure_confirmed": False},
        },
        "opportunities": [],
        "opportunity_count": 0,
        "timeframe_entry_status": {},
        "feed_connected": bool(feed_connected),
        "confidence": "NOT_CALIBRATED",
        "validated": False,
        "automated_execution": False,
        "disclaimer": "Experimental research logic. Signals require historical and demo validation; no profitability is implied.",
    }

    if not feed_connected or not latest_tick or now - float(latest_tick.get("epoch", 0) or 0) > 30:
        result["reason"] = "LIVE_FEED_UNAVAILABLE_OR_STALE"
        return result

    opportunities = []
    for timeframe in ENTRY_TIMEFRAMES:
        opportunity, status = _evaluate_timeframe_entry(
            symbol=symbol,
            timeframe=timeframe,
            candles=candles[timeframe],
            now=now,
        )
        result["timeframe_entry_status"][timeframe] = status
        if opportunity:
            opportunities.append(opportunity)

    opportunities.sort(key=lambda item: TIMEFRAME_ORDER.index(item["timeframe"]))
    result["opportunities"] = opportunities
    result["opportunity_count"] = len(opportunities)
    if opportunities:
        result["decision"] = opportunities[0]["direction"] if len({x["direction"] for x in opportunities}) == 1 else "MULTIPLE"
        result["reason"] = "INDEPENDENT_TIMEFRAME_ENTRIES_QUALIFIED"
    else:
        result["reason"] = "NO_TIMEFRAME_HAS_A_COMPLETE_INVALIDATION_AND_VALID_ENTRY_CONFIRMATION"
    return result
