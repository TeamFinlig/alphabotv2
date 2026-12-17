from datetime import datetime, timezone

SETUPS = {}


def _swings(candles, left=2, right=2):
    highs, lows = [], []

    for i in range(left, len(candles) - right):
        bar = candles[i]
        neighbours = candles[i-left:i] + candles[i+1:i+right+1]

        if all(bar["high"] > c["high"] for c in neighbours):
            highs.append({"price": float(bar["high"]), "index": i})

        if all(bar["low"] < c["low"] for c in neighbours):
            lows.append({"price": float(bar["low"]), "index": i})

    return highs, lows


def _choch(candles, direction):
    """
    Confirm CHoCH using the latest completed candle against
    previously confirmed swing structure.
    """
    if len(candles) < 10:
        return False

    prior = candles[:-1]
    latest_close = float(candles[-1]["close"])
    swings_high, swings_low = _swings(prior)

    if direction == "BUY":
        return bool(
            swings_high and
            latest_close > swings_high[-1]["price"]
        )

    if direction == "SELL":
        return bool(
            swings_low and
            latest_close < swings_low[-1]["price"]
        )

    return False


def evaluate_breakout(symbol, candles_15m, candles_5m):
    """
    Experimental breakout setup tracker.
    Uses completed candles only.
    State is isolated by market symbol.
    """

    state = SETUPS.get(symbol)

    c15 = [c for c in candles_15m if c.get("is_closed")]
    c5 = [c for c in candles_5m if c.get("is_closed")]

    if len(c15) < 30 or len(c5) < 30:
        return {
            "status": "WAIT",
            "reason": "Insufficient completed candles",
            "symbol": symbol,
        }

    last = c15[-1]
    last_timestamp = last.get("timestamp")
    close = float(last["close"])

    if state:
        level = state["level"]
        direction = state["direction"]

        # Only process breakout invalidation and retest on a new 15M candle.
        new_15m_candle = (
            last_timestamp != state.get("last_15m_timestamp")
        )

        if new_15m_candle:
            state["last_15m_timestamp"] = last_timestamp

            failed = (
                close < level if direction == "BUY"
                else close > level
            )

            if failed:
                SETUPS.pop(symbol, None)
                return {
                    "status": "FALSE_BREAKOUT",
                    "direction": None,
                    "symbol": symbol,
                    "broken_level": level,
                    "reason": "A completed 15M candle closed back inside the broken level.",
                }

            if direction == "BUY":
                retest = float(last["low"]) <= level and close > level
            else:
                retest = float(last["high"]) >= level and close < level

            if retest:
                state["retest_confirmed"] = True
                state["retest_candle"] = {
                    "high": float(last["high"]),
                    "low": float(last["low"]),
                    "close": close,
                    "timestamp": last_timestamp,
                }

            if _choch(c15, direction):
                state["choch_15m_confirmed"] = True

        # Refresh 5M confirmation on every evaluation, even when
        # the current 15M candle has not changed.
        if _choch(c5, direction):
            state["choch_5m_confirmed"] = True

        confirm_15m = state.get("choch_15m_confirmed", False)
        confirm_5m = state.get("choch_5m_confirmed", False)
        retest_confirmed = state.get("retest_confirmed", False)

        if confirm_15m and confirm_5m and retest_confirmed:
            retest_candle = state["retest_candle"]
            entry = close

            stop = (
                retest_candle["low"] if direction == "BUY"
                else retest_candle["high"]
            )

            risk_distance = (
                entry - stop if direction == "BUY"
                else stop - entry
            )

            if risk_distance <= 0:
                state["result"] = {
                    "status": "WAIT",
                    "direction": direction,
                    "symbol": symbol,
                    "broken_level": level,
                    "reason": "Invalid structural risk distance. Waiting for a valid entry.",
                }
                return state["result"]

            sign = 1 if direction == "BUY" else -1

            result = {
                "status": "QUALIFIED",
                "decision": direction,
                "direction": direction,
                "symbol": symbol,
                "timeframe": "15m",
                "signal_type": "SUPPORT_RESISTANCE_BREAKOUT",
                "entry": round(entry, 5),
                "stop_loss": round(stop, 5),
                "targets": {
                    "tp1": round(entry + sign * risk_distance, 5),
                    "tp2": round(entry + sign * 1.5 * risk_distance, 5),
                    "tp3": round(entry + sign * 2 * risk_distance, 5),
                },
                "broken_level": level,
                "retest_confirmed": True,
                "choch_15m": True,
                "choch_5m": True,
                "evaluated_candle": str(last_timestamp),
                "valid_until": datetime.fromtimestamp(
                    float(last.get("end_timestamp", last_timestamp + 900)) + 1800,
                    tz=timezone.utc,
                ).isoformat(),
                "forecast_horizon": "15–45 minutes",
                "research_only": True,
                "automated_execution": False,
            }

            SETUPS.pop(symbol, None)
            return result

        state["result"] = {
            "status": "MONITORING",
            "direction": direction,
            "symbol": symbol,
            "broken_level": level,
            "retest_confirmed": retest_confirmed,
            "choch_15m": confirm_15m,
            "choch_5m": confirm_5m,
            "reason": "Monitoring retest and independent 15M/5M CHoCH confirmation.",
        }
        return state["result"]

    # Discover a new breakout using the latest completed 15M candle.
    previous = c15[:-1]
    highs, lows = _swings(previous[-30:])

    recent_highs = [
        item for item in highs
        if item["index"] < len(previous[-30:]) - 2
    ]
    recent_lows = [
        item for item in lows
        if item["index"] < len(previous[-30:]) - 2
    ]

    resistance = recent_highs[-1]["price"] if recent_highs else None
    support = recent_lows[-1]["price"] if recent_lows else None

    direction = None
    level = None

    if resistance is not None and close > resistance:
        direction, level = "BUY", resistance
    elif support is not None and close < support:
        direction, level = "SELL", support

    if direction is None:
        return {
            "status": "WAIT",
            "symbol": symbol,
            "reason": "No confirmed 15M support or resistance breakout.",
            "resistance": resistance,
            "support": support,
        }

    state = {
        "symbol": symbol,
        "direction": direction,
        "level": level,
        "last_15m_timestamp": last_timestamp,
        "retest_confirmed": False,
        "choch_15m_confirmed": _choch(c15, direction),
        "choch_5m_confirmed": _choch(c5, direction),
    }

    state["result"] = {
        "status": "BREAKOUT_DETECTED",
        "direction": direction,
        "symbol": symbol,
        "broken_level": level,
        "retest_confirmed": False,
        "choch_15m": state["choch_15m_confirmed"],
        "choch_5m": state["choch_5m_confirmed"],
        "reason": "15M breakout detected. Monitoring retest and dual CHoCH.",
    }

    SETUPS[symbol] = state
    return state["result"]
