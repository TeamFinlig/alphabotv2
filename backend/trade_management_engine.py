"""15M signal management using completed-candle price-action analysis.

This module produces management recommendations only.
It does not execute trades or generate independent entry signals.
"""

from typing import Any, Dict, List, Optional


def _number(value: Any) -> Optional[float]:
    try:
        result = float(value)
        return result if result == result and abs(result) != float("inf") else None
    except (TypeError, ValueError):
        return None


def _direction(value: Any) -> Optional[str]:
    text = str(value or "").strip().upper()

    if text in ("BUY", "BULLISH", "UP", "LONG"):
        return "BUY"
    if text in ("SELL", "BEARISH", "DOWN", "SHORT"):
        return "SELL"

    return None


def _confirmed_levels(swings: Any) -> List[Dict[str, Any]]:
    """Extract confirmed swing levels without assuming one report layout."""
    levels: List[Dict[str, Any]] = []

    def add_items(items: Any, level_type: str) -> None:
        if isinstance(items, dict):
            items = [items]

        if not isinstance(items, list):
            return

        for item in items:
            if not isinstance(item, dict):
                continue

            price = _number(item.get("price"))
            if price is None:
                continue

            levels.append({
                "type": level_type,
                "price": price,
                "index": item.get("index"),
                "timestamp": item.get("timestamp"),
            })

    if isinstance(swings, list):
        for item in swings:
            if not isinstance(item, dict):
                continue

            kind = str(
                item.get("type") or item.get("kind") or item.get("direction") or ""
            ).lower()

            if "high" in kind:
                add_items(item, "RESISTANCE")
            elif "low" in kind:
                add_items(item, "SUPPORT")

    elif isinstance(swings, dict):
        for key in ("highs", "swing_highs", "swing_high"):
            add_items(swings.get(key), "RESISTANCE")

        for key in ("lows", "swing_lows", "swing_low"):
            add_items(swings.get(key), "SUPPORT")

        # Some reports group levels under a "confirmed" object.
        confirmed = swings.get("confirmed")
        if isinstance(confirmed, dict):
            for key in ("highs", "swing_highs", "swing_high"):
                add_items(confirmed.get(key), "RESISTANCE")
            for key in ("lows", "swing_lows", "swing_low"):
                add_items(confirmed.get(key), "SUPPORT")

    # Remove duplicate levels while preserving their metadata.
    unique: Dict[tuple, Dict[str, Any]] = {}
    for level in levels:
        key = (level["type"], level["price"])
        unique[key] = level

    return list(unique.values())


def _nearest_level(
    levels: List[Dict[str, Any]],
    level_type: str,
    price: float,
) -> Optional[Dict[str, Any]]:
    candidates = [
        level for level in levels
        if level["type"] == level_type
        and (
            level["price"] > price
            if level_type == "RESISTANCE"
            else level["price"] < price
        )
    ]

    if not candidates:
        return None

    return min(
        candidates,
        key=lambda level: abs(level["price"] - price),
    )


def _event_direction(report: Dict[str, Any]) -> Optional[str]:
    """Read directional evidence from existing price-action report fields."""
    for field in ("structure_break", "displacement"):
        event = report.get(field)

        if isinstance(event, dict):
            direction = _direction(
                event.get("direction") or event.get("bias")
            )
            if direction:
                return direction

    return None


def _has_opposing_structure_break(
    report: Dict[str, Any],
    active_direction: str,
) -> bool:
    event = report.get("structure_break")

    if not isinstance(event, dict):
        return False

    if event.get("confirmed") is not True:
        return False

    event_direction = _direction(
        event.get("direction") or event.get("bias")
    )

    return event_direction == ("SELL" if active_direction == "BUY" else "BUY")


def _has_opposing_displacement(
    report: Dict[str, Any],
    active_direction: str,
) -> bool:
    event = report.get("displacement")

    if not isinstance(event, dict) or not event.get("detected"):
        return False

    event_direction = _direction(
        event.get("direction") or event.get("bias")
    )

    return event_direction == ("SELL" if active_direction == "BUY" else "BUY")


def _has_opposing_sweep(
    report: Dict[str, Any],
    active_direction: str,
    relevant_level: Optional[Dict[str, Any]] = None,
    atr: Optional[float] = None,
) -> bool:
    """Accept an opposing sweep only when it matches the relevant swing level."""
    sweep = report.get("liquidity_sweep")

    if not isinstance(sweep, dict) or sweep.get("detected") is not True:
        return False

    event = str(sweep.get("event") or "").upper()

    if event == "DOUBLE-SIDED LIQUIDITY SWEEP":
        return False

    sweep_direction = (
        "SELL" if "BEARISH LIQUIDITY SWEEP" in event
        else "BUY" if "BULLISH LIQUIDITY SWEEP" in event
        else None
    )

    expected_direction = "SELL" if active_direction == "BUY" else "BUY"

    if sweep_direction != expected_direction or not relevant_level:
        return False

    swept_level = _number(sweep.get("swept_level"))
    relevant_price = _number(relevant_level.get("price"))

    if swept_level is None or relevant_price is None:
        return False

    tolerance = max(
        (atr or 0.0) * 0.10,
        abs(relevant_price) * 1e-8,
    )

    return abs(swept_level - relevant_price) <= tolerance


def _is_consolidating(report: Dict[str, Any]) -> bool:
    consolidation = report.get("consolidation")

    if not isinstance(consolidation, dict):
        return False

    return bool(
        consolidation.get("detected")
        and not consolidation.get("breakout_confirmed")
    )


def analyze_trade_management(
    price_action: Dict[str, Any],
    active_direction: Optional[str] = None,
    entry_price: Optional[float] = None,
    atr: Optional[float] = None,
    proximity_atr: float = 0.50,
) -> Dict[str, Any]:
    """Return the current 15M management state.

    active_direction:
        BUY or SELL for an existing qualified signal.
        None when there is no active signal to manage.

    proximity_atr:
        Distance from a confirmed swing level, expressed as a fraction
        of ATR. This is a warning threshold, not a close threshold.
    """
    report = price_action if isinstance(price_action, dict) else {}

    price = _number(report.get("latest_price"))
    atr = _number(atr) or _number(report.get("atr"))

    result: Dict[str, Any] = {
        "timeframe": "15m",
        "status": "WAIT",
        "message": "Waiting for a qualified 15M entry or management condition.",
        "active_direction": _direction(active_direction),
        "latest_price": price,
        "latest_timestamp": report.get("latest_timestamp"),
        "nearest_resistance": None,
        "nearest_support": None,
        "distance_to_resistance": None,
        "distance_to_support": None,
        "proximity_atr": proximity_atr,
        "reason": None,
        "suggested_action": "WAIT",
        "close_recommendation": False,
        "opposing_entry_qualified": False,
        "research_only": True,
        "automated_execution": False,
    }

    if price is None:
        result["status"] = "DATA_UNAVAILABLE"
        result["message"] = "15M price-action data is unavailable."
        result["reason"] = "MISSING_LATEST_PRICE"
        return result

    levels = _confirmed_levels(report.get("swings"))
    resistance = _nearest_level(levels, "RESISTANCE", price)
    support = _nearest_level(levels, "SUPPORT", price)

    result["nearest_resistance"] = resistance
    result["nearest_support"] = support

    if resistance:
        result["distance_to_resistance"] = round(
            resistance["price"] - price, 8
        )

    if support:
        result["distance_to_support"] = round(
            price - support["price"], 8
        )

    direction = _direction(active_direction)

    if direction is None:
        result["status"] = (
            "CONSOLIDATING"
            if _is_consolidating(report)
            else "WAIT"
        )
        result["message"] = (
            "The 15M market is consolidating; wait for a qualified setup."
            if result["status"] == "CONSOLIDATING"
            else "No active qualified 15M signal is being managed."
        )
        result["reason"] = result["status"]
        return result

    result["active_direction"] = direction

    relevant_level = resistance if direction == "BUY" else support
    opposing_sweep = _has_opposing_sweep(
        report,
        direction,
        relevant_level=relevant_level,
        atr=atr,
    )
    opposing_structure = _has_opposing_structure_break(report, direction)
    opposing_displacement = _has_opposing_displacement(report, direction)

    # A confirmed opposing liquidity sweep is treated as rejection evidence.
    # A structure break plus opposing displacement is an alternative
    # confirmation route. A level touch alone is never enough.
    confirmed_rejection = opposing_sweep or (
        opposing_structure and opposing_displacement
    )

    if confirmed_rejection:
        result["status"] = "CLOSE_BUY" if direction == "BUY" else "CLOSE_SELL"
        result["message"] = (
            "Confirmed bearish rejection detected. Consider closing the BUY."
            if direction == "BUY"
            else "Confirmed bullish rejection detected. Consider closing the SELL."
        )
        result["reason"] = "CONFIRMED_OPPOSING_REJECTION"
        result["suggested_action"] = result["status"]
        result["close_recommendation"] = True
        return result

    if opposing_structure or opposing_displacement or opposing_sweep:
        result["status"] = "REVERSAL_DEVELOPING"
        result["message"] = (
            "Opposing bearish evidence is developing. Monitor the BUY; "
            "close conditions are not yet fully met."
            if direction == "BUY"
            else "Opposing bullish evidence is developing. Monitor the SELL; "
            "close conditions are not yet fully met."
        )
        result["reason"] = "OPPOSING_EVIDENCE_DEVELOPING"
        result["suggested_action"] = "MONITOR"
        return result

    if _is_consolidating(report):
        result["status"] = "CONSOLIDATING"
        result["message"] = (
            "The 15M market is consolidating. Monitor the active signal "
            "for a confirmed breakout or rejection."
        )
        result["reason"] = "MARKET_CONSOLIDATION"
        result["suggested_action"] = "MONITOR"
        return result

    if atr is not None and atr > 0:
        warning_distance = atr * max(0.0, proximity_atr)

        if direction == "BUY" and resistance:
            distance = resistance["price"] - price
            if distance <= warning_distance:
                result["status"] = "RESISTANCE_WARNING"
                result["message"] = (
                    "Price is approaching confirmed resistance. This is a "
                    "warning only; no confirmed rejection has been detected."
                )
                result["reason"] = "APPROACHING_RESISTANCE"
                result["suggested_action"] = "MONITOR"

        elif direction == "SELL" and support:
            distance = price - support["price"]
            if distance <= warning_distance:
                result["status"] = "SUPPORT_WARNING"
                result["message"] = (
                    "Price is approaching confirmed support. This is a "
                    "warning only; no confirmed rejection has been detected."
                )
                result["reason"] = "APPROACHING_SUPPORT"
                result["suggested_action"] = "MONITOR"

    if result["status"] == "WAIT":
        result["status"] = "ACTIVE"
        result["message"] = (
            "The 15M signal remains active. No confirmed opposing rejection "
            "or nearby key level has been detected."
        )
        result["reason"] = "NO_MANAGEMENT_TRIGGER"
        result["suggested_action"] = "HOLD_AND_MONITOR"

    return result
