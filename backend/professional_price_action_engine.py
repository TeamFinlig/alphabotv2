"""Fast professional-style price-action signal engine for ALPHA BOT.

Research signals only: no order placement, account sizing, or execution.
Uses closed M5/M1 context plus the live developing M1 candle and tick impulse.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


def _num(value: Any) -> float | None:
    try:
        x = float(value)
        return x if x == x and abs(x) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _valid(c: dict[str, Any]) -> bool:
    try:
        o, h, l, cl = (float(c[k]) for k in ("open", "high", "low", "close"))
        return l <= min(o, cl) <= max(o, cl) <= h
    except (KeyError, TypeError, ValueError):
        return False


def _atr(candles: list[dict[str, Any]], period: int = 14) -> float | None:
    if len(candles) < period + 1:
        return None
    tr = []
    for i in range(1, len(candles)):
        c, p = candles[i], candles[i - 1]
        tr.append(max(float(c["high"]) - float(c["low"]),
                      abs(float(c["high"]) - float(p["close"])),
                      abs(float(c["low"]) - float(p["close"]))))
    value = sum(tr[-period:]) / period
    return value if value > 0 else None


def _swings(candles: list[dict[str, Any]], left: int = 2, right: int = 2):
    highs, lows = [], []
    for i in range(left, len(candles) - right):
        c = candles[i]
        around = candles[i-left:i] + candles[i+1:i+right+1]
        if all(float(c["high"]) > float(x["high"]) for x in around):
            highs.append((i, float(c["high"])))
        if all(float(c["low"]) < float(x["low"]) for x in around):
            lows.append((i, float(c["low"])))
    return highs, lows


def _trend(candles: list[dict[str, Any]]) -> str:
    highs, lows = _swings(candles)
    if len(highs) < 2 or len(lows) < 2:
        return "UNKNOWN"
    hh = highs[-1][1] > highs[-2][1]
    hl = lows[-1][1] > lows[-2][1]
    lh = highs[-1][1] < highs[-2][1]
    ll = lows[-1][1] < lows[-2][1]
    if hh and hl:
        return "BULLISH"
    if lh and ll:
        return "BEARISH"
    return "MIXED"


def _distinct_touches(candles, level, tolerance, field):
    indices = [i for i, c in enumerate(candles)
               if abs(float(c[field]) - level) <= tolerance]
    distinct = []
    for i in indices:
        if not distinct or i - distinct[-1] >= 2:
            distinct.append(i)
    return distinct


def _tick_impulse(ticks: list[dict[str, Any]], seconds: float = 3.0):
    clean = []
    for t in ticks:
        price, epoch = _num(t.get("price")), _num(t.get("epoch"))
        if price is not None and epoch is not None:
            clean.append((epoch, price))
    clean.sort(key=lambda x: x[0])
    if len(clean) < 2:
        return None, None
    end_t, end_p = clean[-1]
    eligible = [x for x in clean if x[0] <= end_t - seconds]
    if not eligible:
        return None, None
    start_t, start_p = eligible[-1]
    return end_p - start_p, end_t


def _forming_from_ticks(ticks, now):
    minute_start = int(now // 60) * 60
    rows = []
    for t in ticks:
        epoch, price = _num(t.get("epoch")), _num(t.get("price"))
        if epoch is not None and price is not None and epoch >= minute_start:
            rows.append((epoch, price))
    rows.sort(key=lambda x: x[0])
    if not rows:
        return None
    prices = [x[1] for x in rows]
    return {"timestamp": minute_start, "open": prices[0],
            "high": max(prices), "low": min(prices), "close": prices[-1],
            "is_closed": False, "tick_count": len(prices)}


def _range_context(m5):
    if len(m5) < 22:
        return {"status": "INSUFFICIENT_DATA"}
    atr = _atr(m5, 14)
    if not atr:
        return {"status": "INSUFFICIENT_ATR"}
    window = m5[-21:-1]
    hi = max(float(c["high"]) for c in window)
    lo = min(float(c["low"]) for c in window)
    tol = max(atr * 0.22, abs(hi) * 0.00001)
    ht = _distinct_touches(window, hi, tol, "high")
    lt = _distinct_touches(window, lo, tol, "low")
    width = hi - lo
    confirmed = width <= atr * 5.0 and len(ht) >= 2 and len(lt) >= 2
    return {"status": "RANGE_CONFIRMED" if confirmed else "NO_CONFIRMED_RANGE",
            "high": hi, "low": lo, "width": width, "atr": atr,
            "high_touches": len(ht), "low_touches": len(lt)}


def evaluate_professional_price_action(
    symbol: str,
    m1_closed: list[dict[str, Any]],
    m5_closed: list[dict[str, Any]],
    ticks: list[dict[str, Any]],
    latest_tick: dict[str, Any] | None,
    feed_connected: bool = True,
    now_epoch: float | None = None,
) -> dict[str, Any]:
    """Return at most one fast M1 signal candidate and transparent diagnostics."""
    now = float(now_epoch if now_epoch is not None else datetime.now(timezone.utc).timestamp())
    m1 = [c for c in m1_closed if _valid(c) and c.get("is_closed", True) is True]
    m5 = [c for c in m5_closed if _valid(c) and c.get("is_closed", True) is True]
    result = {
        "engine": "PROFESSIONAL PRICE ACTION",
        "engine_version": "1.0.0",
        "status": "WAIT",
        "reason": "WAITING_FOR_QUALIFIED_LIVE_PRICE_ACTION",
        "market_regime": "UNKNOWN",
        "trend_context": "UNKNOWN",
        "live_tick_impulse": None,
        "developing_candle": None,
        "signal": None,
        "automated_execution": False,
        "validated": False,
        "confidence": "NOT_CALIBRATED",
    }
    if not feed_connected or not latest_tick:
        result["reason"] = "LIVE_FEED_UNAVAILABLE"
        return result
    tick_epoch, price = _num(latest_tick.get("epoch")), _num(latest_tick.get("price"))
    if tick_epoch is None or price is None or now - tick_epoch > 10:
        result["reason"] = "LIVE_TICK_STALE_OR_INVALID"
        return result
    if len(m1) < 30 or len(m5) < 22:
        result["reason"] = "INSUFFICIENT_M1_M5_HISTORY"
        return result

    atr = _atr(m1, 14)
    if not atr:
        result["reason"] = "M1_ATR_UNAVAILABLE"
        return result
    forming = _forming_from_ticks(ticks, now)
    if not forming:
        result["reason"] = "NO_CURRENT_MINUTE_TICK_CANDLE"
        return result
    impulse, impulse_epoch = _tick_impulse(ticks, 3.0)
    if impulse is None:
        result["reason"] = "INSUFFICIENT_TICK_WINDOW"
        return result

    trend = _trend(m5)
    range_state = _range_context(m5)
    regime = "RANGING" if range_state["status"] == "RANGE_CONFIRMED" else (
        "TRENDING" if trend in ("BULLISH", "BEARISH") else "TRANSITIONAL"
    )
    result.update({
        "status": "ANALYZED",
        "reason": "NO_ENTRY_TRIGGER",
        "market_regime": regime,
        "trend_context": trend,
        "live_tick_impulse": round(impulse, 5),
        "developing_candle": forming,
        "range_context": range_state,
        "atr_m1": round(atr, 5),
    })

    o, h, l = float(forming["open"]), float(forming["high"]), float(forming["low"])
    candle_range = max(h - l, atr * 0.02)
    body = price - o
    lower_wick = min(o, price) - l
    upper_wick = h - max(o, price)
    impulse_threshold = max(atr * 0.07, abs(price) * 0.000002)
    live_bull = body > 0 and (price - l) / candle_range >= 0.62
    live_bear = body < 0 and (h - price) / candle_range >= 0.62
    recent = m1[-6:]
    prior_net = float(recent[-1]["close"]) - float(recent[0]["open"])
    pullback_bars = recent[-3:]
    pullback_against_bull = sum(1 for c in pullback_bars if float(c["close"]) < float(c["open"]))
    pullback_against_bear = sum(1 for c in pullback_bars if float(c["close"]) > float(c["open"]))

    candidates = []

    # Range-edge rejection: fade only a tested boundary, never the middle of the range.
    if regime == "RANGING":
        edge_buffer = max(atr * 0.30, range_state["width"] * 0.08)
        near_support = price <= range_state["low"] + edge_buffer
        near_resistance = price >= range_state["high"] - edge_buffer
        if near_support and lower_wick >= max(abs(body) * 0.65, atr * 0.08) and impulse >= impulse_threshold:
            candidates.append((4, "BUY", "RANGE_SUPPORT_REJECTION",
                               ["M5 range has repeated support and resistance tests",
                                "Developing M1 candle is rejecting the lower range boundary",
                                "Live tick impulse is moving away from support"]))
        if near_resistance and upper_wick >= max(abs(body) * 0.65, atr * 0.08) and impulse <= -impulse_threshold:
            candidates.append((4, "SELL", "RANGE_RESISTANCE_REJECTION",
                               ["M5 range has repeated support and resistance tests",
                                "Developing M1 candle is rejecting the upper range boundary",
                                "Live tick impulse is moving away from resistance"]))

    # Exhaustion reversal after a meaningful prior push and live rejection.
    if prior_net <= -0.65 * atr and lower_wick >= max(abs(body) * 0.8, atr * 0.10) and live_bull and impulse >= impulse_threshold:
        candidates.append((4, "BUY", "BULLISH_EXHAUSTION_REVERSAL",
                           ["Recent M1 sequence shows a substantial downward push",
                            "Developing M1 candle is rejecting its low",
                            "Live tick impulse has turned upward"]))
    if prior_net >= 0.65 * atr and upper_wick >= max(abs(body) * 0.8, atr * 0.10) and live_bear and impulse <= -impulse_threshold:
        candidates.append((4, "SELL", "BEARISH_EXHAUSTION_REVERSAL",
                           ["Recent M1 sequence shows a substantial upward push",
                            "Developing M1 candle is rejecting its high",
                            "Live tick impulse has turned downward"]))

    # Trend continuation after a short counter-move and live resumption.
    if trend == "BULLISH" and prior_net > 0 and pullback_against_bull >= 1 and live_bull and impulse >= impulse_threshold:
        candidates.append((3, "BUY", "BULLISH_PULLBACK_CONTINUATION",
                           ["M5 structure is making higher highs and higher lows",
                            "Recent M1 candles show a pullback within the bullish move",
                            "Developing M1 candle and live ticks show upward resumption"]))
    if trend == "BEARISH" and prior_net < 0 and pullback_against_bear >= 1 and live_bear and impulse <= -impulse_threshold:
        candidates.append((3, "SELL", "BEARISH_PULLBACK_CONTINUATION",
                           ["M5 structure is making lower highs and lower lows",
                            "Recent M1 candles show a pullback within the bearish move",
                            "Developing M1 candle and live ticks show downward resumption"]))

    # A clean live breakout of the tested M5 range can supersede range fading.
    if regime == "RANGING":
        breakout_buffer = max(atr * 0.08, abs(price) * 0.000002)
        if price > range_state["high"] + breakout_buffer and impulse >= impulse_threshold and live_bull:
            candidates.append((5, "BUY", "BULLISH_RANGE_BREAKOUT",
                               ["Live price has cleared the confirmed M5 range high",
                                "Developing M1 candle is bullish",
                                "Live tick impulse confirms upward breakout"]))
        if price < range_state["low"] - breakout_buffer and impulse <= -impulse_threshold and live_bear:
            candidates.append((5, "SELL", "BEARISH_RANGE_BREAKOUT",
                               ["Live price has cleared the confirmed M5 range low",
                                "Developing M1 candle is bearish",
                                "Live tick impulse confirms downward breakout"]))

    if not candidates:
        return result

    # Prefer a clean breakout, then range rejection, then exhaustion/continuation.
    candidates.sort(key=lambda x: x[0], reverse=True)
    score, direction, signal_type, reasons = candidates[0]
    if any(x[1] != direction and x[0] == score for x in candidates):
        result["reason"] = "CONFLICTING_LIVE_PRICE_ACTION"
        return result

    recent_lows = [float(c["low"]) for c in m1[-5:]] + [l]
    recent_highs = [float(c["high"]) for c in m1[-5:]] + [h]
    buffer = max(atr * 0.10, abs(price) * 0.000001)
    stop = min(recent_lows) - buffer if direction == "BUY" else max(recent_highs) + buffer
    risk = price - stop if direction == "BUY" else stop - price
    if risk <= 0 or risk > 2.0 * atr:
        result["reason"] = "STRUCTURAL_STOP_TOO_WIDE_OR_INVALID"
        return result

    sign = 1 if direction == "BUY" else -1
    stamp = datetime.fromtimestamp(now, tz=timezone.utc).isoformat()
    signal = {
        "symbol": symbol,
        "timeframe": "1m",
        "ready": True,
        "status": "QUALIFIED",
        "decision": f"{direction} NOW",
        "direction": direction,
        "signal_type": f"PRO PRICE ACTION — {signal_type.replace('_', ' ')}",
        "strategy_family": "PROFESSIONAL_PRICE_ACTION",
        "source_engine": "PROFESSIONAL PRICE ACTION",
        "entry": round(price, 5),
        "stop_loss": round(stop, 5),
        "targets": {
            "tp1": round(price + sign * risk, 5),
            "tp2": round(price + sign * 1.5 * risk, 5),
            "tp3": round(price + sign * 2.0 * risk, 5),
        },
        "risk_distance": round(risk, 5),
        "forecast_horizon": "1–3 minutes",
        "valid_until": None,
        "validity_seconds": None,
        "signal_validity": "STRUCTURE_AND_PRICE_BASED",
        "entry_chase_limit_r": 0.75,
        "retest_tolerance_r": 0.15,
        "issued_epoch": now,
        "evaluated_candle": forming.get("timestamp"),
        "issued_at": stamp,
        "signal_role": "ENTRY",
        "entry_timeframe": "1m",
        "trend_direction": direction,
        "trend_timeframes": ["5m", "1m"],
        "market_regime": regime,
        "trend_context": trend,
        "live_tick_impulse": round(impulse, 5),
        "checks_passed": score,
        "checks_required": 3,
        "final_gate": {
            "passed": True,
            "live_tick_confirmation": True,
            "developing_m1_candle": True,
            "m5_context_checked": True,
            "risk_passed": True,
            "completed_m1_close_required": False,
        },
        "reasons": reasons + [
            "Signal is based on live ticks and the developing M1 candle; it does not wait for M1 candle close."
        ],
        "confidence": "NOT_CALIBRATED",
        "validated": False,
        "automated_execution": False,
    }
    result.update({"status": "QUALIFIED", "reason": signal_type, "signal": signal})
    return result
