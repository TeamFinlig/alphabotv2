"""Classification rules for independent 15M entries."""

from typing import Any, Dict, Optional


def classify_15m_signal(
    direction: Optional[str],
    reference_trend: Optional[str],
    price_action: Optional[Dict[str, Any]],
    reference_source: Optional[str] = "H4",
    higher_timeframe_reversal: Optional[Dict[str, Any]] = None,
) -> dict[str, Any]:
    """Classify a qualified 15M signal without using higher-timeframe bias as an entry gate."""
    direction = str(direction or "").upper()
    reference_trend = str(reference_trend or "").upper()
    signal_trend = {"BUY": "BULLISH", "SELL": "BEARISH"}.get(direction)

    if signal_trend is None:
        return {
            "signal_type": "TREND CONTINUATION",
            "countertrend": False,
            "reference_trend_direction": None,
            "reference_trend_source": None,
            "reversal_evidence": None,
            "classification": "No directional 15M signal is available to classify.",
        }

    if reference_trend not in ("BULLISH", "BEARISH"):
        return {
            "signal_type": "INDEPENDENT 15M ENTRY",
            "countertrend": False,
            "reference_trend_direction": None,
            "reference_trend_source": None,
            "reversal_evidence": None,
            "classification": (
                "No directional higher-timeframe reference is confirmed. "
                "This is an independent local 15M entry; no continuation or reversal claim is being made."
            ),
        }

    source = str(reference_source or "higher-timeframe reference")
    htf_reversal = higher_timeframe_reversal or {}
    htf_codes = {
        str(item.get("code") or "").upper()
        for item in (htf_reversal.get("evidence") or [])
        if isinstance(item, dict)
    }
    htf_reversal_confirmed = bool(
        htf_reversal.get("status") == "REVERSAL_CONFIRMED"
        and str(htf_reversal.get("opposite_direction") or "").upper() == signal_trend
        and "OPPOSITE_STRUCTURE_BREAK" in htf_codes
        and (
            "OPPOSITE_DISPLACEMENT" in htf_codes
            or "LIQUIDITY_SWEEP_REJECTION" in htf_codes
        )
    )
    if htf_reversal_confirmed:
        htf_summary = (
            "H4 Trend Guard confirmed an opposing structural break plus independent "
            f"confirmation against its {reference_trend} baseline."
        )
        reversal_evidence = {
            "confirmed": True,
            "method": "H4 close-based structure break plus independent displacement or liquidity-sweep rejection",
            "explanation": (
                f"{htf_summary} The independently qualified 15M {direction} entry is aligned "
                "with that confirmed H4 reversal. The 15M signal remains independently qualified."
            ),
            "reference_trend": reference_trend,
            "reference_source": source,
            "higher_timeframe_status": htf_reversal.get("status"),
            "higher_timeframe_evidence": htf_reversal.get("evidence") or [],
        }
        return {
            "signal_type": "CONFIRMED REVERSAL",
            "countertrend": True,
            "reference_trend_direction": reference_trend,
            "reference_trend_source": source,
            "reversal_evidence": reversal_evidence,
            "classification": "CONFIRMED REVERSAL: " + reversal_evidence["explanation"],
        }

    if signal_trend == reference_trend:
        return {
            "signal_type": "TREND CONTINUATION",
            "countertrend": False,
            "reference_trend_direction": reference_trend,
            "reference_trend_source": source,
            "reversal_evidence": None,
            "classification": (
                f"15M {direction} aligns with the {reference_trend} {source}; "
                "classified as trend continuation. The 15M entry remains independently qualified."
            ),
        }

    report = price_action or {}
    structure = report.get("structure_break") or {}
    displacement = report.get("displacement") or {}
    sweep = report.get("liquidity_sweep") or {}

    structure_matches = bool(
        report.get("status") == "ANALYZED"
        and structure.get("confirmed")
        and str(structure.get("direction") or "").upper() == signal_trend
    )
    displacement_matches = bool(
        displacement.get("detected")
        and str(displacement.get("direction") or "").upper() == signal_trend
    )
    matching_sweep_event = (
        "BULLISH LIQUIDITY SWEEP" if signal_trend == "BULLISH"
        else "BEARISH LIQUIDITY SWEEP"
    )
    sweep_matches = bool(
        sweep.get("detected")
        and str(sweep.get("event") or "").upper() == matching_sweep_event
    )
    independent_confirmation = displacement_matches or sweep_matches
    confirmed = structure_matches and independent_confirmation

    confirmation_parts = []
    if displacement_matches:
        confirmation_parts.append(f"{signal_trend.lower()} displacement")
    if sweep_matches:
        confirmation_parts.append(f"{signal_trend.lower()} liquidity-sweep rejection")

    level = structure.get("broken_level")
    level_text = f" at {float(level):.5f}" if isinstance(level, (int, float)) else ""

    if confirmed:
        signal_type = "CONFIRMED REVERSAL"
        evidence_text = (
            f"The latest completed 15M candle closed through a confirmed swing level{level_text} "
            f"({structure.get('event', 'STRUCTURE BREAK')}) in the {signal_trend.lower()} direction, "
            f"with {' and '.join(confirmation_parts)}. This confirms structural reversal evidence "
            f"against the {reference_trend} {source}; it does not guarantee follow-through."
        )
    else:
        signal_type = "EARLY REVERSAL"
        if report.get("status") != "ANALYZED":
            missing = (
                report.get("reason")
                or "Completed-candle 15M price-action analysis is unavailable."
            )
        elif not structure_matches and structure.get("confirmed"):
            broken_direction = str(structure.get("direction") or "unknown").lower()
            missing = (
                f"A fresh 15M structure break was detected in the {broken_direction} direction, "
                f"not the {signal_trend.lower()} direction of this setup."
            )
        elif not structure_matches:
            missing = (
                "No fresh completed 15M close beyond the latest confirmed swing level "
                f"in the {signal_trend.lower()} direction has been detected."
            )
        else:
            missing = (
                "A 15M swing-level break is present, but same-direction displacement "
                "or a matching liquidity-sweep rejection is still missing."
            )
        evidence_text = (
            f"15M {direction} opposes the {reference_trend} {source}. "
            f"The local 15M entry checks have qualified, but reversal confirmation is incomplete: "
            f"{missing} Treat this as an early/unconfirmed reversal, not a completed structure change."
        )

    reversal_evidence = {
        "confirmed": confirmed,
        "method": (
            "Fresh close beyond a confirmed 15M swing high/low plus same-direction displacement "
            "or a matching liquidity-sweep rejection"
        ),
        "explanation": evidence_text,
        "reference_trend": reference_trend,
        "reference_source": source,
        "structure_break_event": structure.get("event"),
        "structure_break_direction": structure.get("direction"),
        "broken_level": level,
        "displacement_confirmed": displacement_matches,
        "liquidity_sweep_event": sweep.get("event"),
        "liquidity_sweep_confirmed": sweep_matches,
        "price_action_status": report.get("status"),
    }

    return {
        "signal_type": signal_type,
        "countertrend": True,
        "reference_trend_direction": reference_trend,
        "reference_trend_source": source,
        "reversal_evidence": reversal_evidence,
        "classification": f"{signal_type}: {evidence_text}",
    }
