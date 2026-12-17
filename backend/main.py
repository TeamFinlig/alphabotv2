import math
import os
import uuid
import asyncio
import json
import logging
from collections import deque
from contextvars import ContextVar
from collections.abc import MutableMapping
from contextlib import asynccontextmanager
from datetime import datetime, timezone

import websockets
from database import (
    init_db, upsert_historical_candles, upsert_live_tick,
    get_candles as get_stored_candles, record_import, database_stats,
    DB_PATH
)
from fastapi import FastAPI, Query, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from entry_risk_engine import evaluate_entry_quality, evaluate_drawdown_risk
from price_action_engine import analyze_price_action
from trade_management_engine import analyze_trade_management
from breakout_engine import evaluate_breakout
from trend_guard_engine import evaluate_trend_guard
from invalidation_engine import evaluate_invalidation_strategy
from professional_price_action_engine import evaluate_professional_price_action

# ==================================================
# V50 QUANT - LIVE MARKET + QUANTITATIVE RESEARCH
# ==================================================

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("v50quant")

DERIV_WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"
DEFAULT_SYMBOL = "R_50"
SUPPORTED_MARKETS = {"R_50": "Volatility 50", "1HZ75V": "Volatility 75 (1s)"}
_active_symbol = ContextVar("alpha_bot_active_symbol", default=DEFAULT_SYMBOL)

class MarketState:
    def __init__(self, symbol):
        self.symbol = symbol
        self.recent_ticks = deque(maxlen=5000)
        self.latest_tick = None
        self.feed_status = {"connected": False, "symbol": symbol, "last_error": None, "last_update": None}
        self.last_evaluated_candle = None
        self.signal_history = deque(maxlen=500)

_market_states = {symbol: MarketState(symbol) for symbol in SUPPORTED_MARKETS}

def current_symbol():
    return _active_symbol.get()

def market_state(symbol=None):
    return _market_states[symbol or current_symbol()]

def get_latest_tick():
    return market_state().latest_tick

def set_latest_tick(value):
    market_state().latest_tick = value

class _ScopedTicks:
    def __iter__(self): return iter(market_state().recent_ticks)
    def __len__(self): return len(market_state().recent_ticks)
    def __bool__(self): return bool(market_state().recent_ticks)
    def __getitem__(self, key): return market_state().recent_ticks[key]
    def append(self, value): market_state().recent_ticks.append(value)
    def clear(self): market_state().recent_ticks.clear()

class _ScopedFeedStatus(MutableMapping):
    def __getitem__(self, key): return market_state().feed_status[key]
    def __setitem__(self, key, value): market_state().feed_status[key] = value
    def __delitem__(self, key): del market_state().feed_status[key]
    def __iter__(self): return iter(market_state().feed_status)
    def __len__(self): return len(market_state().feed_status)
    def update(self, *args, **kwargs): market_state().feed_status.update(*args, **kwargs)

recent_ticks = _ScopedTicks()
feed_status = _ScopedFeedStatus()

TIMEFRAMES = {
    "1m": 60,
    "5m": 300,
    "15m": 900,
    "30m": 1800,
    "1h": 3600,
    "4h": 14400,
    "1d": 86400,
}

STRATEGY_NAME = "Default Quant Research"

# Historical candle bootstrap state. The lock prevents duplicate backfills
# when the Deriv stream reconnects while a previous import is still running.
_history_backfill_locks = {symbol: asyncio.Lock() for symbol in SUPPORTED_MARKETS}
_history_backfill_status = {
    symbol: {"running": False, "last_started": None, "last_completed": None, "timeframes": {}}
    for symbol in SUPPORTED_MARKETS
}


# ==================================================
# TIME HELPERS
# ==================================================

def utc_datetime(epoch):
    return datetime.fromtimestamp(
        epoch, tz=timezone.utc
    ).isoformat()


# ==================================================
# CANDLE ENGINE
# ==================================================

def build_candles(timeframe="1m", limit=200):
    if timeframe not in TIMEFRAMES:
        raise ValueError("Unsupported timeframe")
    interval = TIMEFRAMES[timeframe]
    stored = get_stored_candles(current_symbol(), timeframe, limit)
    if stored:
        now_epoch = int(datetime.now(timezone.utc).timestamp())
        for candle in stored:
            candle["end_timestamp"] = candle["timestamp"] + interval
            candle["is_closed"] = candle["end_timestamp"] <= now_epoch
            candle["status"] = "closed" if candle["is_closed"] else "forming"
        return stored[-limit:]

    ticks = list(recent_ticks)
    if not ticks:
        return []
    candles = {}
    for tick in ticks:
        epoch, price = int(tick["epoch"]), float(tick["price"])
        start = (epoch // interval) * interval
        if start not in candles:
            candles[start] = {"symbol":current_symbol(),"timeframe":timeframe,
                "timestamp":start,"datetime":utc_datetime(start),"open":price,
                "high":price,"low":price,"close":price,"tick_count":1,
                "source":"live_fallback"}
        else:
            c=candles[start]; c["high"]=max(c["high"],price)
            c["low"]=min(c["low"],price); c["close"]=price; c["tick_count"]+=1
    now_epoch=int(datetime.now(timezone.utc).timestamp())
    result=[]
    for start,c in sorted(candles.items()):
        c["end_timestamp"]=start+interval
        c["is_closed"]=c["end_timestamp"]<=now_epoch
        c["status"]="closed" if c["is_closed"] else "forming"
        result.append(c)
    return result[-limit:]


# ==================================================
# TECHNICAL INDICATORS
# ==================================================

def calculate_ema(values, period):

    if len(values) < period:
        return None

    multiplier = 2 / (period + 1)

    ema = sum(values[:period]) / period

    for price in values[period:]:
        ema = (price * multiplier) + (
            ema * (1 - multiplier)
        )

    return ema


def calculate_rsi(values, period=14):

    if len(values) < period + 1:
        return None

    changes = [
        values[i] - values[i - 1]
        for i in range(1, len(values))
    ]

    recent = changes[-period:]

    gains = [max(change, 0) for change in recent]
    losses = [abs(min(change, 0)) for change in recent]

    average_gain = sum(gains) / period
    average_loss = sum(losses) / period

    if average_loss == 0:
        if average_gain == 0:
            return 50.0
        return 100.0

    relative_strength = average_gain / average_loss

    return 100 - (100 / (1 + relative_strength))


def calculate_atr(candles, period=14):

    if len(candles) < period + 1:
        return None

    true_ranges = []

    for i in range(1, len(candles)):

        current = candles[i]
        previous = candles[i - 1]

        true_range = max(
            current["high"] - current["low"],
            abs(current["high"] - previous["close"]),
            abs(current["low"] - previous["close"]),
        )

        true_ranges.append(true_range)

    recent_ranges = true_ranges[-period:]

    return sum(recent_ranges) / period


# ==================================================
# MARKET ANALYSIS ENGINE
# ==================================================

def analyze_market(timeframe="1m"):

    candles = build_candles(
        timeframe=timeframe,
        limit=250,
    )

    # Only use completed candles for strategy decisions.
    closed_candles = [
        candle for candle in candles
        if candle["is_closed"]
    ]

    if len(closed_candles) < 30:

        return {
            "ready": False,
            "reason": "Insufficient closed candles",
            "candles_available": len(closed_candles),
        }

    closes = [
        candle["close"]
        for candle in closed_candles
    ]

    ema9 = calculate_ema(closes, 9)
    ema21 = calculate_ema(closes, 21)
    rsi14 = calculate_rsi(closes, 14)
    atr14 = calculate_atr(closed_candles, 14)

    latest_close = closes[-1]
    previous_close = closes[-6]

    momentum_5 = latest_close - previous_close

    momentum_percent = (
        (momentum_5 / previous_close) * 100
        if previous_close else 0
    )

    if ema9 is None or ema21 is None:
        return {
            "ready": False,
            "reason": "EMA indicators are not ready",
        }

    if rsi14 is None or atr14 is None:
        return {
            "ready": False,
            "reason": "RSI or ATR indicators are not ready",
        }

    if ema9 > ema21:
        trend = "BULLISH"
    elif ema9 < ema21:
        trend = "BEARISH"
    else:
        trend = "NEUTRAL"

    return {
        "ready": True,
        "symbol": current_symbol(),
        "timeframe": timeframe,
        "candle_time": closed_candles[-1]["datetime"],
        "candles_analyzed": len(closed_candles),

        "price": latest_close,

        "indicators": {
            "ema_9": round(ema9, 5),
            "ema_21": round(ema21, 5),
            "rsi_14": round(rsi14, 2),
            "atr_14": round(atr14, 5),
            "momentum_5": round(momentum_5, 5),
            "momentum_percent": round(
                momentum_percent, 5
            ),
        },

        "market_structure": {
            "trend": trend,
            "price_above_ema9": latest_close > ema9,
            "price_below_ema9": latest_close < ema9,
        },
    }


# ==================================================
# DEFAULT QUANT STRATEGY
# ==================================================

def evaluate_default_strategy(timeframe="1m"):

    analysis = analyze_market(timeframe)

    if not analysis["ready"]:

        return {
            "decision": "NO TRADE",
            "strategy": STRATEGY_NAME,
            "reason": analysis["reason"],
            "analysis": analysis,
        }

    indicators = analysis["indicators"]
    structure = analysis["market_structure"]

    ema9 = indicators["ema_9"]
    ema21 = indicators["ema_21"]
    rsi = indicators["rsi_14"]
    atr = indicators["atr_14"]
    momentum = indicators["momentum_5"]
    price = analysis["price"]

    reasons = []

    # Check feed freshness.
    if get_latest_tick() is None:
        reasons.append("No live tick available")
    else:
        tick_age = (
            datetime.now(timezone.utc).timestamp()
            - get_latest_tick()["epoch"]
        )

        if tick_age > 30:
            reasons.append("Market data is stale")

    if not feed_status["connected"]:
        reasons.append("Market feed is disconnected")

    # Check that volatility is measurable.
    if atr <= 0:
        reasons.append("Insufficient market volatility")

    # Initial research rules.
    bullish_conditions = [
        ema9 > ema21,
        price > ema9,
        rsi >= 52 and rsi <= 68,
        momentum > 0,
    ]

    bearish_conditions = [
        ema9 < ema21,
        price < ema9,
        rsi >= 32 and rsi <= 48,
        momentum < 0,
    ]

    decision = "NO TRADE"

    if not reasons:

        if all(bullish_conditions):
            decision = "UP"
            reasons.append(
                "Bullish EMA alignment, RSI and momentum confirmation"
            )

        elif all(bearish_conditions):
            decision = "DOWN"
            reasons.append(
                "Bearish EMA alignment, RSI and momentum confirmation"
            )

        else:
            reasons.append(
                "The market does not meet all strategy conditions"
            )

    return {
        "symbol": current_symbol(),
        "timeframe": timeframe,
        "strategy": STRATEGY_NAME,
        "decision": decision,
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat(),

        "evaluated_candle": analysis.get(
            "candle_time"
        ),

        "reasons": reasons,
        "indicators": indicators,
        "market_structure": structure,

        "risk_status": (
            "RESEARCH_ONLY"
            if decision != "NO TRADE"
            else "NO_SETUP"
        ),

        "confidence": "NOT_CALIBRATED",
        "automated_execution": False,
        "analysis": analysis,
    }


def save_signal(signal):

    state = market_state()
    candle_time = signal.get("evaluated_candle")

    if candle_time is None:
        return

    if candle_time == state.last_evaluated_candle:
        return

    state.last_evaluated_candle = candle_time

    market_state().signal_history.append(signal)

    logger.info(
        "Strategy decision: %s | Price: %s",
        signal["decision"],
        signal.get("indicators", {}).get("ema_9"),
    )



# ==================================================
# MULTI-TIMEFRAME INTELLIGENCE ENGINE
# ==================================================

MTF_ORDER = ["4h", "1h", "30m", "15m", "5m", "1m"]

def analyze_all_timeframes():
    """Return a consistent snapshot of all six closed-candle analyses."""
    snapshot = {}
    for timeframe in MTF_ORDER:
        snapshot[timeframe] = analyze_market(timeframe)

    ready = all(snapshot[tf].get("ready") is True for tf in MTF_ORDER)

    if not ready:
        unavailable = [
            tf for tf in MTF_ORDER
            if snapshot[tf].get("ready") is not True
        ]
        return {
            "ready": False,
            "symbol": current_symbol(),
            "timeframes": snapshot,
            "unavailable_timeframes": unavailable,
            "reason": "One or more timeframe analyses are not ready",
        }

    return {
        "ready": True,
        "symbol": current_symbol(),
        "timeframes": snapshot,
    }


def evaluate_multi_timeframe_strategy():
    """
    Conservative research-only MTF rules:
    - 4h, 1h and 30m define higher-timeframe bias.
    - 15m and 5m confirm structure/setup.
    - 1m must provide the immediate trigger.
    No probability or profitability claim is made.
    """
    bundle = analyze_all_timeframes()

    if not bundle["ready"]:
        return {
            "symbol": current_symbol(),
            "strategy": "V50 Multi-Timeframe Research",
            "decision": "NO TRADE",
            "reason": bundle["reason"],
            "unavailable_timeframes": bundle["unavailable_timeframes"],
            "timeframes": bundle["timeframes"],
            "risk_status": "RESEARCH_ONLY",
            "confidence": "NOT_CALIBRATED",
            "automated_execution": False,
        }

    rows = bundle["timeframes"]
    directions = {}
    evidence = {}

    for tf in MTF_ORDER:
        analysis = rows[tf]
        trend = analysis["market_structure"]["trend"]
        indicators = analysis["indicators"]
        momentum = indicators["momentum_5"]
        rsi = indicators["rsi_14"]

        if trend == "BULLISH" and momentum > 0:
            direction = "UP"
        elif trend == "BEARISH" and momentum < 0:
            direction = "DOWN"
        else:
            direction = "NEUTRAL"

        directions[tf] = direction
        evidence[tf] = {
            "trend": trend,
            "direction": direction,
            "rsi_14": indicators["rsi_14"],
            "ema_9": indicators["ema_9"],
            "ema_21": indicators["ema_21"],
            "momentum_5": indicators["momentum_5"],
            "atr_14": indicators["atr_14"],
            "candle_time": analysis["candle_time"],
        }

    higher = ["4h", "1h", "30m"]
    structure = ["15m", "5m"]
    trigger = "1m"

    up_higher = all(directions[tf] == "UP" for tf in higher)
    down_higher = all(directions[tf] == "DOWN" for tf in higher)
    up_structure = all(directions[tf] == "UP" for tf in structure)
    down_structure = all(directions[tf] == "DOWN" for tf in structure)

    one_minute = rows[trigger]
    one_minute_rsi = one_minute["indicators"]["rsi_14"]
    one_minute_price = one_minute["price"]
    one_minute_ema9 = one_minute["indicators"]["ema_9"]

    up_trigger = (
        directions[trigger] == "UP"
        and one_minute_price > one_minute_ema9
        and 50 <= one_minute_rsi <= 70
    )
    down_trigger = (
        directions[trigger] == "DOWN"
        and one_minute_price < one_minute_ema9
        and 30 <= one_minute_rsi <= 50
    )

    # Require a live feed and a recent tick before publishing a directional result.
    data_issues = []
    if get_latest_tick() is None:
        data_issues.append("No live tick available")
    else:
        age = datetime.now(timezone.utc).timestamp() - get_latest_tick()["epoch"]
        if age > 30:
            data_issues.append(f"Live tick is stale ({int(age)} seconds old)")

    if not feed_status["connected"]:
        data_issues.append("Live market feed is disconnected")

    decision = "NO TRADE"
    reasons = []

    if data_issues:
        reasons.extend(data_issues)
    elif up_higher and up_structure and up_trigger:
        decision = "UP"
        reasons.append(
            "4h, 1h and 30m bullish bias; 15m and 5m confirmation; 1m trigger aligned"
        )
    elif down_higher and down_structure and down_trigger:
        decision = "DOWN"
        reasons.append(
            "4h, 1h and 30m bearish bias; 15m and 5m confirmation; 1m trigger aligned"
        )
    else:
        reasons.append(
            "Six-timeframe conditions are not fully aligned; waiting is preferred"
        )

    up_count = sum(1 for value in directions.values() if value == "UP")
    down_count = sum(1 for value in directions.values() if value == "DOWN")
    neutral_count = len(MTF_ORDER) - up_count - down_count

    return {
        "symbol": current_symbol(),
        "strategy": "V50 Multi-Timeframe Research",
        "decision": decision,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "evaluated_candle": rows["1m"].get("candle_time"),
        "reasons": reasons,
        "alignment": {
            "up": up_count,
            "down": down_count,
            "neutral": neutral_count,
            "total": len(MTF_ORDER),
            "higher_timeframes_aligned_up": up_higher,
            "higher_timeframes_aligned_down": down_higher,
            "structure_aligned_up": up_structure,
            "structure_aligned_down": down_structure,
            "one_minute_trigger_up": up_trigger,
            "one_minute_trigger_down": down_trigger,
        },
        "timeframe_evidence": evidence,
        "risk_status": "RESEARCH_ONLY",
        "confidence": "NOT_CALIBRATED",
        "automated_execution": False,
        "validated": False,
        "disclaimer": (
            "Experimental research rules only. Alignment is not a calibrated "
            "probability and does not establish a profitable trading edge."
        ),
    }




# ==================================================
# ALPHA PULLBACK v1.1 - NINE-CONFLUENCE RESEARCH ENGINE
# ==================================================

ALPHA_ORDER = ["1d", "4h", "1h", "30m", "15m", "5m", "1m"]
ALPHA_CONFLUENCES = [
    "support", "resistance", "order_block", "supply", "demand",
    "liquidity", "market_structure",
]
ALPHA_TOLERANCE_ATR = 0.25
ALPHA_ZONE_LOOKBACK = 80

def confirmed_swings(candles, left=2, right=2):
    """Confirmed pivots: candidate must exceed two candles on both sides."""
    highs, lows = [], []
    if len(candles) < left + right + 1:
        return {"highs": highs, "lows": lows}
    for i in range(left, len(candles) - right):
        candidate = candles[i]
        others = candles[i-left:i] + candles[i+1:i+right+1]
        if all(candidate["high"] > c["high"] for c in others):
            highs.append({"price": candidate["high"], "timestamp": candidate["timestamp"], "candle_index": i})
        if all(candidate["low"] < c["low"] for c in others):
            lows.append({"price": candidate["low"], "timestamp": candidate["timestamp"], "candle_index": i})
    return {"highs": highs, "lows": lows}


def alpha_closed_candles(timeframe, limit=250):
    return [c for c in build_candles(timeframe, limit=limit) if c.get("is_closed")]



def build_price_action_context():
    """Build independent multi-timeframe price-action research context."""

    timeframes = ("1d", "4h", "1h", "15m", "5m")
    results = {}

    for timeframe in timeframes:
        try:
            candles = alpha_closed_candles(timeframe, limit=250)

            if len(candles) < 20:
                results[timeframe] = {
                    "status": "INSUFFICIENT DATA",
                    "candles_available": len(candles),
                    "reason": "At least 20 completed candles are required.",
                }
                continue

            # ATR and price-action analysis use the exact same closed candles.
            atr = calculate_atr(candles, 14)

            analysis = analyze_price_action(
                candles,
                atr=atr,
                timeframe=timeframe.upper(),
            )

            analysis["atr"] = atr
            results[timeframe] = analysis

        except Exception as exc:
            logger.exception(
                "Price-action analysis failed for %s", timeframe
            )
            results[timeframe] = {
                "status": "ANALYSIS ERROR",
                "reason": str(exc),
            }

    ready_timeframes = [
        timeframe
        for timeframe, result in results.items()
        if result.get("status") == "ANALYZED"
    ]

    return {
        "symbol": current_symbol(),
        "ready": bool(ready_timeframes),
        "timeframes": results,
        "ready_timeframes": ready_timeframes,
        "unavailable_timeframes": [
            timeframe
            for timeframe in timeframes
            if timeframe not in ready_timeframes
        ],
        "research_only": True,
        "automated_execution": False,
    }


def detect_alpha_bos(timeframe, required_direction=None):
    """Find a recent closed-candle BOS, optionally requiring the strategy bias."""
    candles = alpha_closed_candles(timeframe)
    if len(candles) < 10:
        return {"ready": False, "confirmed": False, "reason": "Insufficient closed candles", "direction": None}
    # Search recent completed bars so a pullback can occur after BOS.
    first = max(3, len(candles) - 25)
    for i in range(len(candles) - 1, first - 1, -1):
        prior = candles[:i]
        swings = confirmed_swings(prior, 2, 2)
        sh = swings["highs"][-1] if swings["highs"] else None
        sl = swings["lows"][-1] if swings["lows"] else None
        bar = candles[i]
        direction = "BUY" if sh and bar["close"] > sh["price"] else ("SELL" if sl and bar["close"] < sl["price"] else None)
        if direction:
            evidence = {"ready": True, "confirmed": True, "direction": direction, "candle_time": bar.get("datetime"),
                        "close": bar["close"], "swing_high": sh, "swing_low": sl,
                        "bars_since_bos": len(candles)-1-i,
                        "rule": "Closed candle close beyond a confirmed 2-left/2-right swing"}
            if required_direction is None or direction == required_direction:
                return evidence
            return {"ready": True, "confirmed": False, "direction": None, "opposing_bos": evidence,
                    "reason": f"Latest M15 BOS is {direction}, not required {required_direction}",
                    "swing_high": sh, "swing_low": sl}
    return {"ready": True, "confirmed": False, "direction": None, "opposing_bos": None,
            "reason": f"No {required_direction or 'directional'} BOS found in the most recent 25 closed candles",
            "swing_high": None, "swing_low": None}


def alpha_timeframe_snapshot():
    snapshot = {tf: analyze_market(tf) for tf in ALPHA_ORDER}
    unavailable = [tf for tf in ALPHA_ORDER if not snapshot[tf].get("ready")]
    return {"ready": not unavailable, "symbol": current_symbol(), "timeframes": snapshot,
            "unavailable_timeframes": unavailable}


def classify_alpha_phase(snapshot):
    if not snapshot["ready"]:
        return "Consolidation", "Insufficient timeframe data; phase cannot be established."
    rows = snapshot["timeframes"]
    trends = [rows[tf]["market_structure"]["trend"] for tf in ("1d", "4h", "1h")]
    moms = [rows[tf]["indicators"]["momentum_5"] for tf in ("1d", "4h", "1h")]
    if all(t == "BULLISH" for t in trends) and all(m > 0 for m in moms):
        return "Strong Uptrend", "D1, H4 and H1 EMA trend and momentum agree bullish."
    if all(t == "BEARISH" for t in trends) and all(m < 0 for m in moms):
        return "Strong Downtrend", "D1, H4 and H1 EMA trend and momentum agree bearish."
    if all(t == "NEUTRAL" for t in trends):
        return "Consolidation", "Higher timeframes do not establish a directional trend."
    return "Pullback", "Higher-timeframe evidence is mixed; pullback qualification still requires full alignment."


def _near(price, low, high, tolerance):
    return low - tolerance <= price <= high + tolerance


def _zone_retest(candles, low, high, bias, tolerance):
    if not candles:
        return False
    c = candles[-1]
    touched = c["low"] <= high + tolerance and c["high"] >= low - tolerance
    rejected = c["close"] > c["open"] and c["close"] >= (c["low"] + c["high"]) / 2 if bias == "BUY" else c["close"] < c["open"] and c["close"] <= (c["low"] + c["high"]) / 2
    return touched and rejected


def _clear_rejection(candle, bias):
    """Directional wick rejection or engulfing candle; only closed OHLC is used."""
    body = abs(candle["close"] - candle["open"])
    span = max(candle["high"] - candle["low"], 1e-12)
    lower_wick = min(candle["open"], candle["close"]) - candle["low"]
    upper_wick = candle["high"] - max(candle["open"], candle["close"])
    if bias == "BUY":
        return (candle["close"] > candle["open"] and lower_wick >= max(body, span * 0.25)
                and candle["close"] >= candle["low"] + span * 0.60)
    return (candle["close"] < candle["open"] and upper_wick >= max(body, span * 0.25)
            and candle["close"] <= candle["low"] + span * 0.40)


def _find_recent_order_block(candles, bias, bos_level=None):
    """Last opposing candle before a same-direction displacement/BOS-like move."""
    if len(candles) < 8:
        return None
    for i in range(len(candles)-2, max(1, len(candles)-31), -1):
        c = candles[i]
        later = candles[i+1:min(i+4, len(candles))]
        if not later:
            continue
        displaced = max(x["close"] for x in later) > c["high"] if bias == "BUY" else min(x["close"] for x in later) < c["low"]
        opposing = c["close"] < c["open"] if bias == "BUY" else c["close"] > c["open"]
        if displaced and opposing:
            return {"low": c["low"], "high": c["high"], "timestamp": c["timestamp"], "index": i}
    return None


def _detect_alpha_confluences(bias, rows, bos):
    """Deterministic OHLC-based detectors. Missing evidence always fails closed."""
    m15 = alpha_closed_candles("15m", 250)
    m5 = alpha_closed_candles("5m", 250)
    m1 = alpha_closed_candles("1m", 250)
    h1 = alpha_closed_candles("1h", 250)
    result = {}
    if min(len(m15), len(m5), len(m1), len(h1)) < 30:
        return {name: {"confirmed": False, "aligned_with_bias": False, "status": "INSUFFICIENT_DATA", "reason": "Not enough closed OHLC candles."} for name in ALPHA_CONFLUENCES}

    price = m1[-1]["close"]
    atr = calculate_atr(m5, 14) or calculate_atr(m15, 14)
    tol = max((atr or 0) * ALPHA_TOLERANCE_ATR, abs(price) * 0.00005)
    sw15, sw5, sw1 = confirmed_swings(m15), confirmed_swings(m5), confirmed_swings(m1)
    highs15, lows15 = sw15["highs"], sw15["lows"]
    highs5, lows5 = sw5["highs"], sw5["lows"]
    last5, last1 = m5[-1], m1[-1]
    bullish = bias == "BUY"

    # Support / resistance: recent pivot retest, or a broken level retested from the other side.
    support_pivots = [x for x in lows15[-8:] if x["price"] <= price + tol]
    resistance_pivots = [x for x in highs15[-8:] if x["price"] >= price - tol]
    support_level = max((x["price"] for x in support_pivots), default=None)
    resistance_level = min((x["price"] for x in resistance_pivots), default=None)
    if bullish:
        support_ok = support_level is not None and _zone_retest(m5, support_level-tol, support_level+tol, bias, tol)
        resistance_ok = any(m15[i]["close"] > x["price"] and abs(m5[-1]["low"]-x["price"]) <= tol*2 for x in highs15[-8:] for i in range(max(0, len(m15)-12), len(m15)))
    else:
        resistance_ok = resistance_level is not None and _zone_retest(m5, resistance_level-tol, resistance_level+tol, bias, tol)
        support_ok = any(m15[i]["close"] < x["price"] and abs(m5[-1]["high"]-x["price"]) <= tol*2 for x in lows15[-8:] for i in range(max(0, len(m15)-12), len(m15)))
    result["support"] = {"confirmed": support_ok, "aligned_with_bias": support_ok, "status": "CONFIRMED" if support_ok else "UNCONFIRMED", "level": support_level, "reason": "Bullish support retest / bearish support-to-resistance flip required."}
    result["resistance"] = {"confirmed": resistance_ok, "aligned_with_bias": resistance_ok, "status": "CONFIRMED" if resistance_ok else "UNCONFIRMED", "level": resistance_level, "reason": "Bearish resistance retest / bullish resistance-to-support flip required."}

    ob = _find_recent_order_block(m15, bias)
    ob_ok = bool(ob and _zone_retest(m5, ob["low"], ob["high"], bias, tol))
    result["order_block"] = {"confirmed": ob_ok, "aligned_with_bias": ob_ok, "status": "CONFIRMED" if ob_ok else "UNCONFIRMED", "zone": ob, "reason": "Opposing candle before displacement, retested with directional rejection."}

    # Supply/demand zones from recent confirmed pivot candle ranges, including flips.
    demand_zone = None
    for pivot in reversed(lows15[-10:]):
        c = m15[pivot["candle_index"]]
        if c["close"] >= c["open"] or c["low"] < c["open"]:
            demand_zone = {"low": c["low"], "high": max(c["open"], c["close"])}
            break
    supply_zone = None
    for pivot in reversed(highs15[-10:]):
        c = m15[pivot["candle_index"]]
        if c["close"] <= c["open"] or c["high"] > c["open"]:
            supply_zone = {"low": min(c["open"], c["close"]), "high": c["high"]}
            break
    demand_ok = bool(demand_zone and _zone_retest(m5, demand_zone["low"], demand_zone["high"], bias, tol)) if bullish else bool(demand_zone and any(c["close"] < demand_zone["low"] for c in m15[-12:]) and _zone_retest(m5, demand_zone["low"], demand_zone["high"], bias, tol))
    supply_ok = bool(supply_zone and any(c["close"] > supply_zone["high"] for c in m15[-12:]) and _zone_retest(m5, supply_zone["low"], supply_zone["high"], bias, tol)) if bullish else bool(supply_zone and _zone_retest(m5, supply_zone["low"], supply_zone["high"], bias, tol))
    result["supply"] = {"confirmed": supply_ok, "aligned_with_bias": supply_ok, "status": "CONFIRMED" if supply_ok else "UNCONFIRMED", "zone": supply_zone, "reason": "Supply rejection for SELL or supply break-and-retest as demand for BUY."}
    result["demand"] = {"confirmed": demand_ok, "aligned_with_bias": demand_ok, "status": "CONFIRMED" if demand_ok else "UNCONFIRMED", "zone": demand_zone, "reason": "Demand reaction for BUY or demand break-and-retest as supply for SELL."}

    # Liquidity sweep and reclaim on M5.
    prior_highs = [x for x in highs5 if x["candle_index"] < len(m5)-1]
    prior_lows = [x for x in lows5 if x["candle_index"] < len(m5)-1]
    liquidity_ok = False
    liquidity_level = None
    if bullish and prior_lows:
        liquidity_level = prior_lows[-1]["price"]
        liquidity_ok = last5["low"] < liquidity_level and last5["close"] > liquidity_level
    elif not bullish and prior_highs:
        liquidity_level = prior_highs[-1]["price"]
        liquidity_ok = last5["high"] > liquidity_level and last5["close"] < liquidity_level
    result["liquidity"] = {"confirmed": liquidity_ok, "aligned_with_bias": liquidity_ok, "status": "CONFIRMED" if liquidity_ok else "UNCONFIRMED", "swept_level": liquidity_level, "reason": "M5 sweep of opposing-side liquidity followed by close back through the level."}

    # Structure: M15 confirmed BOS in bias plus continuation swing sequence.
    structure_ok = False
    if bullish and len(highs15) >= 2 and len(lows15) >= 2:
        structure_ok = highs15[-1]["price"] > highs15[-2]["price"] and lows15[-1]["price"] > lows15[-2]["price"] and bos.get("confirmed") and bos.get("direction") == "BUY"
    elif not bullish and len(highs15) >= 2 and len(lows15) >= 2:
        structure_ok = highs15[-1]["price"] < highs15[-2]["price"] and lows15[-1]["price"] < lows15[-2]["price"] and bos.get("confirmed") and bos.get("direction") == "SELL"
    result["market_structure"] = {"confirmed": structure_ok, "aligned_with_bias": structure_ok, "status": "CONFIRMED" if structure_ok else "UNCONFIRMED", "reason": "M15 BOS plus HH/HL for BUY or LH/LL for SELL."}
    return result


def alpha_pullback_evaluation():
    bundle = alpha_timeframe_snapshot()
    phase, phase_reason = classify_alpha_phase(bundle)
    rows = bundle["timeframes"]
    result = {
        "symbol": current_symbol(), "strategy": "ALPHA PULLBACK", "version": "2.0",
        "timestamp": datetime.now(timezone.utc).isoformat(), "evaluated_candle": rows.get("1m", {}).get("candle_time"), "decision": "NO TRADE",
        "bias": None, "market_phase": phase, "phase_reason": phase_reason,
        "timeframe_order": ALPHA_ORDER, "timeframes": rows,
        "risk_status": "RESEARCH_ONLY", "confidence": "NOT_CALIBRATED",
        "automated_execution": False, "validated": False, "confluences": {}, "reasons": [],
    }
    if not bundle["ready"]:
        result["reasons"].append("NO TRADE – WAIT: required timeframe data is unavailable.")
        result["unavailable_timeframes"] = bundle["unavailable_timeframes"]
        return result

    higher = {tf: rows[tf]["market_structure"]["trend"] for tf in ("1d", "4h", "1h")}
    if all(v == "BULLISH" for v in higher.values()):
        bias = "BUY"
    elif all(v == "BEARISH" for v in higher.values()):
        bias = "SELL"
    else:
        result["higher_timeframe_trends"] = higher
        result["reasons"].append("NO TRADE – WAIT: D1, H4 and H1 must agree on direction.")
        return result
    result["bias"] = bias
    result["higher_timeframe_trends"] = higher

    # Find a BOS in the required higher-timeframe direction, not merely the latest BOS.
    bos = detect_alpha_bos("15m", required_direction=bias)
    result["bos"] = bos
    if not bos.get("confirmed"):
        opposing = (bos.get("opposing_bos") or {}).get("direction")
        if opposing:
            result["reasons"].append(f"NO TRADE – WAIT: latest detected M15 BOS is {opposing}, conflicting with {bias} higher-timeframe bias; no qualifying {bias} BOS was found.")
        else:
            result["reasons"].append(f"NO TRADE – WAIT: no confirmed M15 BOS in the {bias} higher-timeframe bias.")

    confluences = _detect_alpha_confluences(bias, rows, bos)
    result["confluences"] = confluences
    passed = [n for n, v in confluences.items() if v.get("confirmed") and v.get("aligned_with_bias")]
    failed = [n for n in ALPHA_CONFLUENCES if n not in passed]
    tier = "PERFECT" if len(passed) == 7 else "STRONG" if len(passed) == 6 else "CAUTIOUS" if len(passed) == 5 else "WAIT"
    result["confluence_gate"] = {
        "required": 7, "confirmed": len(passed), "score": f"{len(passed)}/7",
        "tier": tier, "passed": len(passed) >= 5,
        "all_confirmed_and_aligned": len(passed) == 7, "failed": failed
    }
    if len(passed) < 5:
        result["reasons"].append("NO TRADE – WAIT: fewer than five of seven confluences are confirmed; failed: " + ", ".join(failed) + ".")
    elif len(passed) == 5:
        result["reasons"].append("CAUTIOUS SETUP (5/7): reduced exposure only; not a certainty claim.")
    elif len(passed) == 6:
        result["reasons"].append("STRONG SETUP (6/7): apply predefined risk limits.")
    else:
        result["reasons"].append("PERFECT CONFLUENCE GRADE (7/7): all seven align; this is not 100% certainty.")

    # Sequential confirmation: M15 BOS, M5 pullback/rejection, M1 directional trigger.
    m5 = alpha_closed_candles("5m")
    m1 = alpha_closed_candles("1m")
    m5_rejection = bool(m5 and _clear_rejection(m5[-1], bias))
    m1_trigger = bool(m1 and ((m1[-1]["close"] > m1[-1]["open"] and m1[-1]["close"] > m1[-2]["high"]) if bias == "BUY" else (m1[-1]["close"] < m1[-1]["open"] and m1[-1]["close"] < m1[-2]["low"]))) if len(m1) >= 2 else False
    result["pullback_status"] = "CONFIRMED" if m5_rejection else "UNCONFIRMED"
    result["rejection_status"] = "CONFIRMED" if m5_rejection else "UNCONFIRMED"
    bos_trigger = bool(bos.get("confirmed") and bos.get("direction") == bias)
    result["entry_status"] = "WAITING_FOR_QUALIFICATION"
    result["entry_trigger"] = {"m15_bos": bos_trigger, "m5_rejection": m5_rejection, "m1_break_of_rejection_candle": m1_trigger}
    if not bos_trigger:
        result["entry_status"] = "BLOCKED_BY_M15_BOS"
    elif failed:
        result["entry_status"] = "BLOCKED_BY_CONFLUENCES"
    elif not m5_rejection:
        result["entry_status"] = "WAITING_FOR_M5_REJECTION"
    elif not m1_trigger:
        result["entry_status"] = "WAITING_FOR_M1_TRIGGER"

    # Data freshness and live feed guard.
    data_issues = []
    if get_latest_tick() is None:
        data_issues.append("No live tick available")
    else:
        age = datetime.now(timezone.utc).timestamp() - get_latest_tick()["epoch"]
        if age > 30:
            data_issues.append(f"Live tick is stale ({int(age)} seconds old)")
    if not feed_status["connected"]:
        data_issues.append("Live market feed is disconnected")
    if data_issues:
        result["reasons"].extend(data_issues)

    # Structural stop: beyond most recent M5 swing, buffered by 0.1 ATR.
    entry = m1[-1]["close"] if m1 else None
    swings5 = confirmed_swings(m5) if m5 else {"highs": [], "lows": []}
    atr5 = calculate_atr(m5, 14) if len(m5) >= 15 else None
    buffer = (atr5 or 0) * 0.1
    stop = None
    if entry is not None and bias == "BUY" and swings5["lows"]:
        stop = swings5["lows"][-1]["price"] - buffer
    elif entry is not None and bias == "SELL" and swings5["highs"]:
        stop = swings5["highs"][-1]["price"] + buffer
    risk = abs(entry-stop) if entry is not None and stop is not None else None
    valid_rr = bool(risk and risk > 0)
    targets = {"tp1": None, "tp2": None, "tp3": None}
    if valid_rr:
        sign = 1 if bias == "BUY" else -1
        targets = {"tp1": round(entry + sign*risk, 5), "tp2": round(entry + sign*2*risk, 5), "tp3": round(entry + sign*3*risk, 5)}
        stop = round(stop, 5)
    all_gates = (len(passed) >= 5 and bos_trigger and m5_rejection and m1_trigger and not data_issues and valid_rr)
    # Never publish actionable prices for an unqualified setup.
    result["entry"] = round(entry, 5) if all_gates and entry is not None else None
    result["stop_loss"] = stop if all_gates else None
    result["take_profit"] = targets if all_gates else {"tp1": None, "tp2": None, "tp3": None}
    result["risk_reward"] = ({"tp1": "1:1", "tp2": "1:2", "tp3": "1:3", "risk_points": round(risk, 5)}
                             if all_gates else {"status": "NOT_CALCULATED_NO_QUALIFIED_SETUP", "tp1": None, "tp2": None, "tp3": None, "risk_points": None})
    if not valid_rr:
        result["reasons"].append("NO TRADE – WAIT: a valid structural M5 stop-loss swing is unavailable.")

    if all_gates:
        result["decision"] = bias
        result["entry_status"] = "CONFIRMED"
        result["signal_grade"] = result["confluence_gate"]["tier"]
        result["position_guidance"] = {
            "CAUTIOUS": "Reduced exposure only; five of seven confluences confirmed.",
            "STRONG": "Standard predefined risk limits; six of seven confirmed.",
            "PERFECT": "Highest confluence grade, not certainty; never increase risk beyond plan."
        }[result["signal_grade"]]
        result["reasons"].append(f"{len(passed)}/7 confluences and M15 → M5 → M1 entry sequence confirmed. Research signal only.")
    else:
        result["decision"] = "NO TRADE"
        result["entry_status"] = "BLOCKED_BY_QUALIFICATION_GATES"
        result["reasons"].append("NO TRADE – WAIT: one or more ALPHA PULLBACK qualification gates remain unconfirmed.")
    result["risk_status"] = "RESEARCH_ONLY" if result["decision"] != "NO TRADE" else "NO_SETUP"
    result["disclaimer"] = "Experimental rule-based research signal, not a calibrated probability or profitability claim. Demo validation and out-of-sample backtesting are required. Automated execution is disabled."
    return result


# ==================================================
# DERIV LIVE MARKET CONNECTION
# ==================================================

async def deriv_market_stream(symbol):

    token = _active_symbol.set(symbol)

    retry_delay = 2

    while True:

        try:

            logger.info(
                "Connecting to Deriv public market feed..."
            )

            async with websockets.connect(
                DERIV_WS_URL,
                ping_interval=20,
                ping_timeout=20,
                close_timeout=10,
            ) as ws:

                await ws.send(json.dumps({
                    "ticks": current_symbol(),
                    "subscribe": 1,
                    "req_id": 1,
                }))

                feed_status["connected"] = True
                feed_status["last_error"] = None

                retry_delay = 2

                logger.info("Subscribed to %s", current_symbol())

                # Restore historical OHLC after every backend start/reconnect.
                # This runs independently of the live tick reader.
                asyncio.create_task(backfill_all_timeframes())

                async for message in ws:

                    response = json.loads(message)

                    if response.get("error"):

                        error_message = response["error"].get(
                            "message",
                            "Unknown Deriv API error",
                        )

                        feed_status["last_error"] = error_message

                        logger.error(
                            "Deriv API error: %s",
                            error_message,
                        )

                        continue

                    if response.get("msg_type") != "tick":
                        continue

                    tick = response.get("tick", {})

                    if not tick:
                        continue

                    quote = float(tick["quote"])
                    epoch = int(tick["epoch"])

                    record = {
                        "symbol": current_symbol(),
                        "price": quote,
                        "epoch": epoch,
                        "datetime": utc_datetime(epoch),
                    }

                    set_latest_tick(record)
                    recent_ticks.append(record)
                    for tf_code, seconds in TIMEFRAMES.items():
                        upsert_live_tick(current_symbol(), tf_code, seconds, epoch, quote)
                    feed_status["last_update"] = record["datetime"]

                    logger.info(
                        "R_50 price: %s",
                        quote,
                    )

                raise ConnectionError(
                    "Deriv market stream closed unexpectedly"
                )

        except asyncio.CancelledError:
            raise

        except Exception as exc:

            feed_status["connected"] = False
            feed_status["last_error"] = str(exc)

            logger.warning(
                "Market feed disconnected: %s",
                exc,
            )

            logger.info(
                "Reconnecting in %s seconds...",
                retry_delay,            )

            await asyncio.sleep(retry_delay)

            retry_delay = min(
                retry_delay * 2,
                30,
            )

        finally:
            feed_status["connected"] = False


# ==================================================
# FASTAPI LIFECYCLE
# ==================================================

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    logger.info("SQLite database ready")
    feed_tasks = [asyncio.create_task(deriv_market_stream(symbol)) for symbol in SUPPORTED_MARKETS]
    monitor_task = asyncio.create_task(_independent_signal_monitor())
    yield
    all_tasks = [*feed_tasks, monitor_task]
    for task in all_tasks:
        task.cancel()
    for task in all_tasks:
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="V50 QUANT API",
    description=(
        "Quantitative research and live market intelligence API"
    ),
    version="3.4.0",
    lifespan=lifespan,
)

allowed_origins = [
    origin.strip()
    for origin in os.getenv(
        "FRONTEND_URL", "http://localhost:5173"
    ).split(",")
    if origin.strip()
]

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.middleware("http")
async def bind_market_context(request: Request, call_next):
    requested = request.query_params.get("symbol")
    if requested is None:
        requested = request.headers.get("x-alpha-market")
    if requested not in SUPPORTED_MARKETS:
        requested = DEFAULT_SYMBOL
    token = _active_symbol.set(requested)
    try:
        return await call_next(request)
    finally:
        _active_symbol.reset(token)



# ==================================================
# HISTORICAL CANDLE IMPORT
# ==================================================


async def fetch_deriv_candles(timeframe="1m", count=300):
    """Fetch historical OHLC candles with controlled retries."""

    if timeframe not in TIMEFRAMES:
        raise ValueError("Unsupported timeframe")

    req_id = 71001

    request = {
        "ticks_history": current_symbol(),
        "end": "latest",
        "count": int(count),
        "style": "candles",
        "granularity": TIMEFRAMES[timeframe],
        "req_id": req_id,
    }

    last_error = None

    for attempt in range(1, 4):
        try:
            logger.info(
                "Historical request attempt %s/3 for %s",
                attempt, timeframe
            )

            async with websockets.connect(
                DERIV_WS_URL,
                open_timeout=30,
                ping_interval=20,
                ping_timeout=20,
                close_timeout=10,
            ) as ws:

                await ws.send(json.dumps(request))

                while True:
                    raw = await asyncio.wait_for(
                        ws.recv(), timeout=40
                    )

                    response = json.loads(raw)

                    if response.get("req_id") not in (None, req_id):
                        continue

                    if response.get("error"):
                        raise RuntimeError(
                            response["error"].get(
                                "message", "Deriv API error"
                            )
                        )

                    if response.get("msg_type") != "candles":
                        continue

                    now = int(
                        datetime.now(timezone.utc).timestamp()
                    )

                    interval = TIMEFRAMES[timeframe]
                    unique = {}

                    for item in response.get("candles", []):
                        epoch = int(item["epoch"])

                        # Exclude the currently forming candle.
                        if epoch + interval > now:
                            continue

                        o, h, l, c = map(
                            float,
                            (
                                item["open"],
                                item["high"],
                                item["low"],
                                item["close"],
                            )
                        )

                        if not all(
                            math.isfinite(v) for v in (o, h, l, c)
                        ):
                            continue

                        if h < max(o, c, l) or l > min(o, c, h):
                            continue

                        unique[epoch] = {
                            "timestamp": epoch,
                            "open": o,
                            "high": h,
                            "low": l,
                            "close": c,
                        }

                    result = [
                        unique[k] for k in sorted(unique)
                    ]

                    logger.info(
                        "Received %s historical candles",
                        len(result)
                    )

                    return result

        except asyncio.CancelledError:
            raise

        except Exception as exc:
            last_error = exc

            logger.warning(
                "Historical request attempt %s failed: %s",
                attempt, exc
            )

            if attempt < 3:
                await asyncio.sleep(2 ** attempt)

    raise RuntimeError(
        f"Deriv historical connection failed after 3 attempts: {last_error}"
    )


@app.post("/api/history/import")
async def import_historical_candles(
    timeframe: str = Query("1m", regex="^(1m|5m|15m|30m|1h|4h|1d)$"),
    count: int = Query(300, ge=30, le=500)
):
    started=datetime.now(timezone.utc).isoformat()
    try:
        candles=await fetch_deriv_candles(timeframe,count)
        stored=upsert_historical_candles(current_symbol(),timeframe,candles)
        record_import(current_symbol(),timeframe,count,stored,started,"success")
        return {"status":"success","symbol":current_symbol(),"timeframe":timeframe,
                "requested":count,"received":len(candles),"stored":stored,
                "message":"Completed historical candles stored; forming candle excluded."}
    except Exception as exc:
        record_import(current_symbol(),timeframe,count,0,started,"error",str(exc))
        logger.exception("Historical import failed")
        raise HTTPException(status_code=502,detail=f"Historical import failed: {exc}")

async def backfill_all_timeframes(count=300):
    """Populate closed historical OHLC candles for every supported timeframe."""
    symbol = current_symbol()
    backfill_lock = _history_backfill_locks[symbol]
    backfill_status = _history_backfill_status[symbol]
    if backfill_lock.locked():
        logger.info("Historical backfill already running for %s; skipping duplicate request", symbol)
        return

    async with backfill_lock:
        backfill_status["running"] = True
        backfill_status["last_started"] = datetime.now(timezone.utc).isoformat()
        semaphore = asyncio.Semaphore(2)

        async def import_one(tf):
            started = datetime.now(timezone.utc).isoformat()
            async with semaphore:
                try:
                    candles = await fetch_deriv_candles(tf, count)
                    stored = upsert_historical_candles(current_symbol(), tf, candles)
                    record_import(current_symbol(), tf, count, stored, started, "success")
                    closed_count = len([
                        c for c in get_stored_candles(current_symbol(), tf, count)
                        if int(c["timestamp"]) + TIMEFRAMES[tf]
                        <= int(datetime.now(timezone.utc).timestamp())
                    ])
                    timeframe_status = {
                        "status": "ready" if closed_count >= 30 else "insufficient_history",
                        "requested": count,
                        "received": len(candles),
                        "stored": stored,
                        "closed_candles": closed_count,
                        "required_minimum": 30,
                    }
                    backfill_status["timeframes"][tf] = timeframe_status
                    logger.info("Historical bootstrap %s: %s", tf, timeframe_status)
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    record_import(current_symbol(), tf, count, 0, started, "error", str(exc))
                    backfill_status["timeframes"][tf] = {
                        "status": "error", "requested": count, "error": str(exc)
                    }
                    logger.exception("Historical bootstrap failed for %s", tf)

        try:
            await asyncio.gather(*(import_one(tf) for tf in TIMEFRAMES))
        finally:
            backfill_status["running"] = False
            backfill_status["last_completed"] = datetime.now(timezone.utc).isoformat()


@app.get("/api/history/status")
def historical_status():
    now = int(datetime.now(timezone.utc).timestamp())
    readiness = {}
    for tf, seconds in TIMEFRAMES.items():
        rows = get_stored_candles(current_symbol(), tf, 1000)
        closed = [r for r in rows if int(r["timestamp"]) + seconds <= now]
        readiness[tf] = {
            "stored_candles": len(rows),
            "closed_candles": len(closed),
            "required_minimum": 30,
            "ready": len(closed) >= 30,
            "latest_closed_candle": rows[-1]["timestamp"] if closed else None,
        }
    return {
        "symbol": current_symbol(),
        "database": str(DB_PATH),
        "backfill": _history_backfill_status[current_symbol()],
        "timeframes": readiness,
    }

# ==================================================
# GENERAL ENDPOINTS
# ==================================================

@app.get("/")
def home():

    return {
        "project": "V50 QUANT",
        "status": "Backend online",
        "market": "Deriv Volatility 75 (1s)",
        "symbol": current_symbol(),
        "engine": "Quantitative Research Engine",
        "version": "3.3.0",
    }


@app.get("/api/health")
def health():

    return {
        "status": "healthy",
        "timestamp": datetime.now(
            timezone.utc
        ).isoformat(),
    }


# ==================================================
# LIVE MARKET ENDPOINTS
# ==================================================

@app.get("/api/market")
def market():
    return {
        "symbol": current_symbol(),
        "market_name": SUPPORTED_MARKETS.get(current_symbol(), current_symbol()),
        "feed_connected": feed_status["connected"],
        "latest_tick": get_latest_tick(),
        "last_update": feed_status["last_update"],
        "last_error": feed_status["last_error"],
        "prediction": "NO TRADE",
        "live_data": get_latest_tick() is not None,
        "supported_markets": [
            {"symbol": symbol, "name": name}
            for symbol, name in SUPPORTED_MARKETS.items()
        ],
    }


@app.post("/api/market/switch")
async def switch_market(request: Request):
    payload = await request.json()
    requested_symbol = str(payload.get("symbol", "")).strip()
    if requested_symbol not in SUPPORTED_MARKETS:
        raise HTTPException(status_code=400, detail="Unsupported market symbol")
    state = market_state(requested_symbol)
    return {
        "status": "selected",
        "symbol": requested_symbol,
        "market_name": SUPPORTED_MARKETS[requested_symbol],
        "feed_connected": state.feed_status["connected"],
    }


@app.get("/api/market/status")
def market_status():

    return {
        **feed_status,
        "ticks_stored": len(recent_ticks),
    }


@app.get("/api/market/history")
def market_history(
    limit: int = Query(100, ge=1, le=5000)
):

    ticks = list(recent_ticks)[-limit:]

    return {
        "symbol": current_symbol(),
        "count": len(ticks),
        "ticks": ticks,
    }


# ==================================================
# OHLC ENDPOINTS
# ==================================================

@app.get("/api/market/timeframes")
def market_timeframes():

    return {
        "symbol": current_symbol(),
        "supported_timeframes": [
            {
                "code": name,
                "seconds": seconds,
            }
            for name, seconds in TIMEFRAMES.items()
        ],
    }


@app.get("/api/market/candles")
def market_candles(
    timeframe: str = Query(
        "1m",
        regex="^(1m|5m|15m|30m|1h|4h|1d)$",
    ),
    limit: int = Query(200, ge=1, le=1000),
):

    if not feed_status["connected"] and not recent_ticks:
        raise HTTPException(
            status_code=503,
            detail="No market tick data is currently available",
        )

    candles = build_candles(
        timeframe=timeframe,
        limit=limit,
    )

    return {
        "symbol": current_symbol(),
        "market_name": SUPPORTED_MARKETS.get(current_symbol(), current_symbol()),
        "timeframe": timeframe,
        "interval_seconds": TIMEFRAMES[timeframe],
        "count": len(candles),
        "ticks_available": len(recent_ticks),
        "storage": "SQLite persistent candles",
        "feed_connected": feed_status["connected"],
        "latest_tick": get_latest_tick(),
        "candles": candles,
    }


# ==================================================
# INDICATOR ENDPOINT
# ==================================================

@app.get("/api/analysis")
def market_analysis(
    timeframe: str = Query(
        "1m",
        regex="^(1m|5m|15m|30m|1h|4h|1d)$",
    ),
):

    if not recent_ticks:
        raise HTTPException(
            status_code=503,
            detail="Waiting for live market data",
        )

    return analyze_market(timeframe)



# ==================================================
# MULTI-TIMEFRAME API ENDPOINTS
# ==================================================

@app.get("/api/analysis/multi-timeframe")
def multi_timeframe_analysis():
    if not recent_ticks:
        raise HTTPException(
            status_code=503,
            detail="Waiting for live market data",
        )
    return analyze_all_timeframes()


@app.get("/api/strategy/multi-timeframe")
def evaluate_multi_timeframe():
    if not recent_ticks:
        raise HTTPException(status_code=503, detail="Waiting for live market data")
    return build_opportunity_feed()




# ==================================================
# INDEPENDENT MULTI-TIMEFRAME OPPORTUNITY SCANNER
# ==================================================

OPPORTUNITY_TIMEFRAMES = ["1d", "4h", "1h", "15m", "5m"]
ENTRY_TIMEFRAMES = ("15m", "5m")
OPPORTUNITY_HORIZONS = {
    "1m": "2–3 minutes", "5m": "5–15 minutes", "15m": "15–45 minutes",
    "1h": "1–3 hours", "4h": "4–12 hours", "1d": "1–3 days",
}


def evaluate_timeframe_opportunity(timeframe):
    """Evaluate one timeframe independently; higher-timeframe bias is context only."""
    analysis = analyze_market(timeframe)
    if not analysis.get("ready"):
        return {
            "timeframe": timeframe, "status": "WAIT", "decision": "WAIT",
            "ready": False, "reason": analysis.get("reason", "Candle history is not ready"),
            "confidence": "NOT_CALIBRATED",
        }

    candles = [c for c in build_candles(timeframe, 250) if c.get("is_closed")]
    if len(candles) < 30:
        return {"timeframe": timeframe, "status": "WAIT", "decision": "WAIT",
                "ready": False, "reason": "At least 30 closed candles are required",
                "candles_available": len(candles), "confidence": "NOT_CALIBRATED"}

    indicators = analysis["indicators"]
    last, previous = candles[-1], candles[-2]
    price = float(last["close"])
    ema9, ema21 = indicators["ema_9"], indicators["ema_21"]
    rsi, momentum, atr = indicators["rsi_14"], indicators["momentum_5"], indicators["atr_14"]

    # Five independent checks. No higher-timeframe agreement is required.
    bullish = {
        "ema_alignment": ema9 > ema21,
        "price_position": price > ema9,
        "momentum": momentum > 0,
        "rsi_zone": 48 <= rsi <= 72,
        "candle_confirmation": last["close"] > last["open"] and last["close"] > previous["high"],
    }
    bearish = {
        "ema_alignment": ema9 < ema21,
        "price_position": price < ema9,
        "momentum": momentum < 0,
        "rsi_zone": 28 <= rsi <= 52,
        "candle_confirmation": last["close"] < last["open"] and last["close"] < previous["low"],
    }
    buy_score, sell_score = sum(bullish.values()), sum(bearish.values())
    direction = "BUY" if buy_score >= 4 and buy_score > sell_score else (
        "SELL" if sell_score >= 4 and sell_score > buy_score else None
    )
    checks = bullish if direction == "BUY" else bearish if direction == "SELL" else {}
    check_labels = {
        "ema_alignment": "EMA 9 / EMA 21 alignment",
        "price_position": "Closing price versus EMA 9",
        "momentum": "Five-candle momentum",
        "rsi_zone": "RSI directional zone",
        "candle_confirmation": "Closed-candle breakout confirmation",
    }
    check_details = [
        {
            "key": key,
            "label": check_labels[key],
            "passed": bool(value),
            "explanation": (
                f"EMA 9 ({ema9:.5f}) is {'above' if ema9 > ema21 else 'below' if ema9 < ema21 else 'equal to'} "
                f"EMA 21 ({ema21:.5f})." if key == "ema_alignment" else
                f"Close ({price:.5f}) is {'above' if price > ema9 else 'below' if price < ema9 else 'at'} EMA 9 ({ema9:.5f})." if key == "price_position" else
                f"Five-candle momentum is {momentum:.5f}." if key == "momentum" else
                f"RSI 14 is {rsi:.2f}; BUY zone 48–72, SELL zone 28–52." if key == "rsi_zone" else
                (f"Latest closed candle closed at {float(last['close']):.5f}; previous high {float(previous['high']):.5f}, previous low {float(previous['low']):.5f}.")
            ),
        }
        for key, value in (checks.items() if checks else (bullish.items() if buy_score >= sell_score else bearish.items()))
    ]

    now = datetime.now(timezone.utc).timestamp()
    data_issues = []
    if get_latest_tick() is None:
        data_issues.append("No live tick available")
    else:
        age = now - float(get_latest_tick().get("epoch", 0))
        if age > 30:
            data_issues.append(f"Live tick is stale ({int(age)} seconds old)")
    if not feed_status.get("connected"):
        data_issues.append("Live market feed is disconnected")

    interval = TIMEFRAMES[timeframe]
    candle_end = float(last.get("end_timestamp", last["timestamp"] + interval))
    expiry = candle_end + (2 * interval)
    if now >= expiry:
        data_issues.append("The setup is based on an expired candle")

    entry = round(price, 5)
    stop = None
    targets = {"tp1": None, "tp2": None, "tp3": None}
    risk = None
    if direction and atr and atr > 0:
        recent = candles[-6:]
        if direction == "BUY":
            stop = min(float(c["low"]) for c in recent) - (0.1 * atr)
            risk = entry - stop
        else:
            stop = max(float(c["high"]) for c in recent) + (0.1 * atr)
            risk = stop - entry
        # Avoid publishing setups whose structural stop is excessively wide.
        if risk <= 0 or risk > 2.5 * atr:
            data_issues.append("Structural stop is invalid or wider than 2.5 ATR")
            risk = None
        else:            sign = 1 if direction == "BUY" else -1
            stop = round(stop, 5)
            targets = {
                "tp1": round(entry + sign * risk, 5),
                "tp2": round(entry + sign * 1.5 * risk, 5),
                "tp3": round(entry + sign * 2 * risk, 5),
            }

    entry_quality = {
        "status": "NOT_APPLICABLE",
        "reason": "NO_DIRECTIONAL_TRIGGER",
    }
    drawdown_risk = {
        "status": "NOT_APPLICABLE",
        "reason": "NO_DIRECTIONAL_TRIGGER",
    }

    if direction is not None:
        entry_quality = evaluate_entry_quality(
            direction, candles, ema9, atr
        )

        if entry_quality.get("status") != "PASS":
            data_issues.append(
                "Entry quality gate: "
                + entry_quality.get("reason", "ENTRY_QUALITY_FAILED")
            )

        if stop is not None and atr is not None:
            drawdown_risk = evaluate_drawdown_risk(
                direction, entry, stop, atr
            )
        else:
            drawdown_risk = {
                "status": "BLOCK",
                "reason": "STOP_OR_ATR_NOT_AVAILABLE",
            }

        if drawdown_risk.get("status") == "BLOCK":
            data_issues.append(
                "Drawdown risk gate: "
                + drawdown_risk.get("reason", "RISK_GATE_BLOCKED")
            )

    if direction is None:
        decision, status = "WAIT", "NO_QUALIFIED_TRIGGER"
        reason = "Fewer than four of five timeframe-specific checks are confirmed"
    elif data_issues:
        decision, status = "WAIT", "BLOCKED_BY_DATA_OR_RISK"
        reason = "; ".join(data_issues)
    elif risk is None:
        decision, status = "WAIT", "RISK_NOT_DEFINED"
        reason = "A valid structural stop and target could not be calculated"
    else:
        decision, status = f"{direction} NOW", "QUALIFIED"
        reason = f"{sum(checks.values())}/5 local checks confirmed on {timeframe}"

    return {
        "symbol": current_symbol(), "timeframe": timeframe, "ready": True,
        "status": status, "decision": decision,
        "direction": direction if decision.endswith("NOW") else None,
        "signal_type": "TREND ENTRY" if timeframe in ("5m", "15m") else "TREND",
        "entry": entry if decision.endswith("NOW") else None,
        "stop_loss": stop if decision.endswith("NOW") else None,
        "targets": targets if decision.endswith("NOW") else None,
        "risk_distance": round(risk, 5) if risk is not None and decision.endswith("NOW") else None,
        "forecast_horizon": OPPORTUNITY_HORIZONS[timeframe],
        "valid_until": datetime.fromtimestamp(expiry, tz=timezone.utc).isoformat(),
        "validity_seconds": max(0, int(expiry - now)),
        "evaluated_candle": last.get("datetime"),
        "checks": checks,
        "checks_detail": check_details,
        "checks_passed": sum(checks.values()) if checks else max(buy_score, sell_score),
        "checks_required": 4,
        "entry_quality": entry_quality,
        "drawdown_risk": drawdown_risk,
        "final_gate": {
            "passed": decision.endswith("NOW"),
            "directional_threshold": "4/5",
            "entry_quality_passed": entry_quality.get("status") == "PASS",
            "drawdown_risk_passed": drawdown_risk.get("status") == "PASS",
        },
        "buy_score": buy_score,
        "sell_score": sell_score,
        "directional_score_explanation": (
            f"BUY scored {buy_score}/5; SELL scored {sell_score}/5. "
            f"{'BUY' if direction == 'BUY' else 'SELL' if direction == 'SELL' else 'Neither direction'} "
            f"{'won the score comparison.' if direction else 'reached the 4/5 threshold with a strict score lead.'}"
        ),
        "reasons": [reason],
        "indicators": indicators,
        "market_trend": analysis["market_structure"]["trend"],
        "confidence": "NOT_CALIBRATED",
        "validated": False,
        "automated_execution": False,
    }





def _build_15m_break_retest_opportunity(timeframe_rows, h4_bias=None):
    """
    15M entry model:
    1) H4 supplies the primary directional bias; H1 is used if H4 is unavailable.
    2) A completed 15M candle must break a recent swing level.
    3) Price must return to that broken level and reject it in the bias direction.
    4) Only the completed retest-confirmation candle can trigger the entry.
    """
    rows = timeframe_rows or {}
    h4 = rows.get("4h") or {}
    h1 = rows.get("1h") or {}
    h4_trend = str((h4_bias or {}).get("direction") or "").upper()
    if h4_trend not in ("BULLISH", "BEARISH"):
        h4_trend = str(h4.get("market_trend") or "").upper()
    h1_trend = str(h1.get("market_trend") or "").upper() if h1.get("ready") else ""

    # H4 has priority. H1 is the fallback if H4 has no directional reading;
    # H1 disagreement is recorded as context, not a veto.
    reference = h4_trend if h4_trend in ("BULLISH", "BEARISH") else h1_trend
    reference_source = "H4" if h4_trend in ("BULLISH", "BEARISH") else "H1"
    if reference not in ("BULLISH", "BEARISH"):
        return None

    candles = [c for c in build_candles("15m", 120) if c.get("is_closed")]
    if len(candles) < 35:
        return None

    last = candles[-1]
    atr = calculate_atr(candles, 14)
    if atr is None or float(atr) <= 0:
        return None
    atr = float(atr)
    close = float(last["close"])
    opn = float(last["open"])
    high = float(last["high"])
    low = float(last["low"])
    tolerance = max(0.12 * atr, 0.00001)
    break_buffer = max(0.05 * atr, 0.00001)

    direction = "BUY" if reference == "BULLISH" else "SELL"
    level = None
    breakout_index = None
    breakout_candle = None
    # Search for a recent breakout 1–4 completed candles before the current
    # candle. The current candle must be the retest and rejection confirmation.
    start = max(20, len(candles) - 6)
    for idx in range(len(candles) - 2, start - 1, -1):
        prior = candles[max(0, idx - 20):idx]
        if len(prior) < 15:
            continue
        if direction == "BUY":
            candidate_level = max(float(x["high"]) for x in prior)
            broke = float(candles[idx]["close"]) > candidate_level + break_buffer
        else:
            candidate_level = min(float(x["low"]) for x in prior)
            broke = float(candles[idx]["close"]) < candidate_level - break_buffer
        if broke:
            level, breakout_index, breakout_candle = candidate_level, idx, candles[idx]
            break

    if level is None or breakout_index is None:
        return None

    retest_candles = candles[breakout_index + 1:]
    if not retest_candles or len(retest_candles) > 4:
        return None

    if direction == "BUY":
        touched = low <= level + tolerance and low >= level - (2.0 * tolerance)
        held = close > level
        rejection = close > opn and close > level
        stop = low - (0.15 * atr)
        setup_name = "15M BULLISH BREAKOUT-RETEST"
    else:
        touched = high >= level - tolerance and high <= level + (2.0 * tolerance)
        held = close < level
        rejection = close < opn and close < level
        stop = high + (0.15 * atr)
        setup_name = "15M BEARISH BREAKDOWN-RETEST"

    if not (touched and held and rejection):
        return None

    now = datetime.now(timezone.utc).timestamp()
    latest_tick = get_latest_tick()
    if latest_tick is None or now - float(latest_tick.get("epoch", 0) or 0) > 30:
        return None
    if not feed_status.get("connected"):
        return None

    entry = close
    risk = entry - stop if direction == "BUY" else stop - entry
    if risk <= 0 or risk > 2.5 * atr:
        return None

    sign = 1 if direction == "BUY" else -1
    expiry_epoch = float(last.get("end_timestamp", last.get("timestamp", 0) + TIMEFRAMES["15m"])) + 2 * TIMEFRAMES["15m"]
    if now >= expiry_epoch:
        return None

    return {
        "symbol": current_symbol(), "timeframe": "15m", "ready": True,
        "status": "QUALIFIED", "decision": f"{direction} NOW", "direction": direction,
        "signal_type": setup_name, "entry": round(entry, 5),
        "stop_loss": round(stop, 5),
        "targets": {
            "tp1": round(entry + sign * risk, 5),
            "tp2": round(entry + sign * 1.5 * risk, 5),
            "tp3": round(entry + sign * 2.0 * risk, 5),
        },
        "risk_distance": round(risk, 5),
        "forecast_horizon": OPPORTUNITY_HORIZONS["15m"],
        "valid_until": datetime.fromtimestamp(expiry_epoch, tz=timezone.utc).isoformat(),
        "validity_seconds": max(0, int(expiry_epoch - now)),
        "evaluated_candle": last.get("datetime"),
        "checks": {
            "higher_timeframe_direction": True,
            "15m_breakout_confirmed": True,
            "15m_retest_of_broken_level": touched,
            "15m_rejection_confirmation": rejection,
        },
        "checks_passed": 4, "checks_required": 4,
        "break_retest": {
            "level": round(level, 5),
            "breakout_candle": breakout_candle.get("datetime") or breakout_candle.get("timestamp"),
            "retest_candle": last.get("datetime") or last.get("timestamp"),
            "retest_tolerance": round(tolerance, 5),
            "higher_timeframe_source": reference_source,
            "h4_direction": h4_trend or None,
            "h1_direction": h1_trend or None,
            "h1_conflicts_with_h4": bool(h4_trend in ("BULLISH", "BEARISH") and h1_trend in ("BULLISH", "BEARISH") and h4_trend != h1_trend),
        },
        "final_gate": {"passed": True, "setup": "confirmed breakout, retest and directional rejection", "risk_passed": True},
        "higher_timeframe_context": f"{reference_source} {reference}",
        "trend_direction": direction, "trend_timeframes": [reference_source.lower()],
        "entry_timeframe": "15m", "signal_role": "ENTRY", "countertrend": False,
        "continuation_setup": "BREAKOUT_RETEST_REJECTION",
        "reasons": [
            f"{reference_source} directional bias is {reference}.",
            f"15M closed candle broke the structural level at {level:.5f}.",
            f"Price retested the broken level and closed with {direction.lower()} rejection confirmation."
        ],
        "confidence": "NOT_CALIBRATED", "validated": False, "automated_execution": False,
    }

def _build_market_continuation(timeframe_rows, opportunities):
    """
    Keep directional market assessment running independently of signal expiry.
    This is a market-bias monitor, not an entry generator or broker position manager.
    """
    ordered = ("1d", "4h", "1h", "15m", "5m")
    trends = {}
    for timeframe in ordered:
        row = (timeframe_rows or {}).get(timeframe) or {}
        trend = str(row.get("market_trend") or "").upper()
        if row.get("ready") and trend in ("BULLISH", "BEARISH"):
            trends[timeframe] = trend

    bullish = [tf for tf, trend in trends.items() if trend == "BULLISH"]
    bearish = [tf for tf, trend in trends.items() if trend == "BEARISH"]
    total = len(trends)
    local_15m = trends.get("15m")

    if total < 3:
        direction = None
        status = "INSUFFICIENT_DIRECTIONAL_DATA"
        message = "Not enough ready timeframe readings to establish a reliable continuation bias."
        action = "WAIT_FOR_MORE_DATA"
    elif len(bullish) >= 3 and len(bullish) > len(bearish):
        direction = "BUY"
        status = "BULLISH_CONTINUATION_WATCH" if local_15m == "BULLISH" else "BULLISH_BIAS_CONFLICT"
        message = (
            "Bullish structure is aligned across multiple timeframes. Continue monitoring for a fresh BUY setup."
            if local_15m == "BULLISH" else
            "Higher-timeframe readings lean bullish, but 15M does not currently confirm that direction. Wait for alignment."
        )
        action = "WATCH_FOR_FRESH_BUY" if local_15m == "BULLISH" else "WAIT_FOR_BUY_ALIGNMENT"
    elif len(bearish) >= 3 and len(bearish) > len(bullish):
        direction = "SELL"
        status = "BEARISH_CONTINUATION_WATCH" if local_15m == "BEARISH" else "BEARISH_BIAS_CONFLICT"
        message = (
            "Bearish structure is aligned across multiple timeframes. Continue monitoring for a fresh SELL setup."
            if local_15m == "BEARISH" else
            "Higher-timeframe readings lean bearish, but 15M does not currently confirm that direction. Wait for alignment."
        )
        action = "WATCH_FOR_FRESH_SELL" if local_15m == "BEARISH" else "WAIT_FOR_SELL_ALIGNMENT"
    else:
        direction = None
        status = "MIXED_MARKET"
        message = "Timeframe structure is mixed. No directional continuation is strong enough to prioritize."
        action = "WAIT_FOR_ALIGNMENT"

    # Include the latest expired 15M signal as historical context only.
    expired_signal = None
    try:
        _hist_ensure()
        with _hist_db() as db:
            row = db.execute(
                """
                SELECT direction, signal_type, entry, outcome_price, issued_at,
                       valid_until, status, signal_key
                FROM opportunity_signal_history
                WHERE symbol = ? AND LOWER(timeframe) = '15m'
                  AND UPPER(status) = 'EXPIRED'
                ORDER BY issued_epoch DESC
                LIMIT 1
                """,
                (current_symbol(),),
            ).fetchone()
        if row:
            expired_signal = dict(row)
    except Exception:
        logger.exception("Unable to load expired signal context for continuation monitor")

    fresh = next(
        (
            item for item in reversed(opportunities or [])
            if str(item.get("timeframe", "")).lower() == "15m"
            and item.get("symbol", current_symbol()) == current_symbol()
            and item.get("direction") in ("BUY", "SELL")
        ),
        None,
    )

    if fresh and direction and fresh.get("direction") == direction:
        status = "FRESH_ENTRY_AVAILABLE"
        action = f"REVIEW_FRESH_{direction}"
        message = f"A new qualified {direction} setup is available. Review its new entry, stop and targets; do not reuse the expired signal levels."
    elif expired_signal and direction and expired_signal.get("direction") == direction:
        message += f" The previous {direction} signal has expired; its old entry is no longer valid."
    elif expired_signal and direction and expired_signal.get("direction") != direction:
        message += " Current directional bias differs from the previous expired signal; reassess rather than carrying forward its direction."

    evidence = [
        f"{tf.upper()}: {trend}"
        for tf, trend in trends.items()
    ]

    return {
        "symbol": current_symbol(),
        "status": status,
        "direction": direction,
        "suggested_action": action,
        "message": message,
        "timeframe_trends": trends,
        "bullish_timeframes": bullish,
        "bearish_timeframes": bearish,
        "ready_timeframes": total,        "local_15m_direction": local_15m,
        "evidence": evidence,
        "expired_signal_context": expired_signal,
        "fresh_opportunity": fresh,
        "research_only": True,
        "automated_execution": False,
    }


def _build_15m_trade_management(fresh_opportunities=None):
    """Manage the latest active 15M signal using completed-candle analysis."""
    import time

    try:
        context = build_price_action_context()
        report = (context.get("timeframes") or {}).get("15m") or {}

        if report.get("status") != "ANALYZED":
            return {
                "status": "UNAVAILABLE",
                "message": report.get("reason", "15M price-action analysis unavailable."),
                "research_only": True,
                "automated_execution": False,
            }

        # Prefer the freshly qualified signal from this feed.
        fresh_opportunities = fresh_opportunities or []
        fresh_signal = next(
            (
                item for item in reversed(fresh_opportunities)
                if str(item.get("timeframe", "")).lower() == "15m"
                and item.get("symbol", current_symbol()) == current_symbol()
                and item.get("direction") in ("BUY", "SELL")
                and float(item.get("validity_seconds") or 0) > 0
            ),
            None,
        )

        if fresh_signal is not None:
            result = analyze_trade_management(
                report,
                active_direction=fresh_signal["direction"],
                entry_price=fresh_signal.get("entry"),
                atr=report.get("atr"),
            )
            result.update({
                "signal_status": "FRESH_QUALIFIED",
                "signal_direction": fresh_signal["direction"],
                "signal_issued_at": fresh_signal.get("evaluated_candle"),
                "signal_valid_until": fresh_signal.get("valid_until"),
                "management_scope": "CURRENT_FEED_SIGNAL_ONLY_NOT_BROKER_POSITION",
            })
            return result

        terminal = ("TP3_HIT", "STOP_LOSS_HIT", "STOP_LOSS_AFTER_TP1", "EXPIRED")
        marks = ",".join("?" for _ in terminal)

        with _hist_db() as db:
            row = db.execute(
                f"""
                SELECT * FROM opportunity_signal_history
                WHERE symbol = ?
                  AND LOWER(timeframe) = '15m'
                  AND UPPER(status) NOT IN ({marks})
                  AND COALESCE(valid_until_epoch, 0) > ?
                ORDER BY rowid DESC
                LIMIT 1
                """,
                (current_symbol(), *terminal, time.time()),
            ).fetchone()

        if row is None:
            result = analyze_trade_management(
                report,
                atr=report.get("atr"),
            )
            result["message"] = (
                "No active, unexpired 15M signal. "
                + str(result.get("message", ""))
            )
            return result

        signal = dict(row)
        payload = {}
        try:
            payload = _hist_json.loads(signal.get("payload_json") or "{}")
        except (TypeError, ValueError):
            pass

        entry = signal.get("entry")
        if entry is None:
            entry = signal.get("entry_price")
        if entry is None:
            entry = payload.get("entry_price", payload.get("entry"))

        result = analyze_trade_management(
            report,
            active_direction=signal.get("direction"),
            entry_price=entry,
            atr=report.get("atr"),
        )

        result.update({
            "signal_key": signal.get("signal_key"),
            "signal_status": signal.get("status"),
            "signal_issued_at": signal.get("issued_at"),
            "signal_valid_until": signal.get("valid_until"),
            "management_scope": "PUBLISHED_SIGNAL_ONLY_NOT_BROKER_POSITION",
        })
        return result

    except Exception as exc:
        logger.exception("15M trade management failed")
        return {
            "status": "UNAVAILABLE",
            "message": "15M trade management is temporarily unavailable.",
            "reason": str(exc),
            "research_only": True,
            "automated_execution": False,
        }

def _build_h4_primary_bias(timeframe_rows):
    """H4-led directional bias from independent closed-candle confluences; H1 is advisory."""
    h4 = (timeframe_rows or {}).get("4h") or {}
    h1 = (timeframe_rows or {}).get("1h") or {}
    if not h4.get("ready"):
        return {"direction": None, "status": "WAITING_FOR_H4_DATA", "score": 0, "evidence": [], "h4": {}, "h1": {}}

    candles = alpha_closed_candles("4h", limit=250)
    if len(candles) < 30:
        return {"direction": None, "status": "INSUFFICIENT_H4_CANDLES", "score": 0, "evidence": [], "h4": {}, "h1": {}}

    atr = calculate_atr(candles, 14)
    pa = analyze_price_action(candles, atr=atr, timeframe="4H")
    structure = pa.get("market_structure") or {}
    swing_trend = structure.get("trend")
    bos = pa.get("structure_break") or {}
    sweep = pa.get("liquidity_sweep") or {}
    displacement = pa.get("displacement") or {}
    reversal = pa.get("reversal_candle") or {}
    consolidation = pa.get("consolidation") or {}
    ema_trend = str(h4.get("market_trend") or "").upper()

    evidence = {"BULLISH": [], "BEARISH": []}
    def add(direction, label, weight=1):
        if direction in evidence:
            evidence[direction].append({"signal": label, "weight": weight})

    if ema_trend in ("BULLISH", "BEARISH"):
        add(ema_trend, "H4 EMA9/EMA21 trend", 1)
    if swing_trend == "BULLISH STRUCTURE":
        add("BULLISH", "H4 higher-high / higher-low swing structure", 2)
    elif swing_trend == "BEARISH STRUCTURE":
        add("BEARISH", "H4 lower-high / lower-low swing structure", 2)
    if bos.get("confirmed"):
        add(bos.get("direction"), "H4 " + str(bos.get("event")), 2)
    if sweep.get("detected"):
        event = str(sweep.get("event") or "")
        if event == "BULLISH LIQUIDITY SWEEP":
            add("BULLISH", event, 2)
        elif event == "BEARISH LIQUIDITY SWEEP":
            add("BEARISH", event, 2)
    if displacement.get("detected"):
        add(displacement.get("direction"), "H4 displacement", 1)
    if reversal.get("detected"):
        add(reversal.get("direction"), "H4 " + str(reversal.get("pattern")), 2)
    if consolidation.get("breakout_confirmed"):
        event = str(consolidation.get("event") or "")
        add("BULLISH" if "BULLISH" in event else "BEARISH", event, 2)

    scores = {direction: sum(item["weight"] for item in items) for direction, items in evidence.items()}
    leader = "BULLISH" if scores["BULLISH"] > scores["BEARISH"] else "BEARISH" if scores["BEARISH"] > scores["BULLISH"] else None
    # Require at least three weighted points from at least two distinct evidence groups.
    if leader and scores[leader] >= 3 and len(evidence[leader]) >= 2:
        direction, status = leader, "H4_CONFLUENCE_CONFIRMED"
    else:
        direction, status = None, "H4_CONFLUENCE_NOT_CONFIRMED"

    h1_trend = str(h1.get("market_trend") or "").upper() if h1.get("ready") else "UNAVAILABLE"
    h1_relation = "SUPPORTS" if direction and h1_trend == direction else "CONTRADICTS" if direction and h1_trend in ("BULLISH", "BEARISH") else "NEUTRAL_OR_UNAVAILABLE"
    return {
        "direction": direction, "status": status,
        "score": scores.get(leader, 0) if leader else 0,
        "bullish_score": scores["BULLISH"], "bearish_score": scores["BEARISH"],
        "evidence": evidence.get(leader, []) if leader else [],
        "all_evidence": evidence,
        "h4": {"ema_trend": ema_trend, "swing_structure": swing_trend, "latest_closed_candle": candles[-1].get("datetime") or candles[-1].get("timestamp"), "price_action": pa},
        "h1": {"trend": h1_trend, "relation": h1_relation, "latest_closed_candle": h1.get("candle_time")},
        "h1_is_veto": False,
    }


def _build_alpha_trend_guard(timeframe_rows, h4_bias):
    """Evaluate trend health using completed H4 candles; H1/M15 are advisory."""
    snapshots = {}
    for timeframe in ("4h", "1h", "15m"):
        row = (timeframe_rows or {}).get(timeframe) or {}
        candles = alpha_closed_candles(timeframe, limit=250)
        if not row.get("ready") or len(candles) < 40:
            snapshots[timeframe] = {
                "status": "UNAVAILABLE",
                "trend_direction": None,
                "score": 0,
                "warnings": [],
                "reason": "At least 40 completed candles and a ready timeframe analysis are required.",
            }
            continue
        indicators = row.get("indicators") or {}
        trend = str(row.get("market_trend") or "").upper()
        if timeframe == "4h" and h4_bias.get("direction") in ("BULLISH", "BEARISH"):
            trend = h4_bias["direction"]
        snapshots[timeframe] = evaluate_trend_guard(
            candles=candles,
            trend_direction=trend,
            indicators=indicators,
            timeframe=timeframe.upper(),
        )
    h4 = snapshots["4h"]
    h1 = snapshots["1h"]
    m15 = snapshots["15m"]
    return {
        "engine": "ALPHA TREND GUARD",
        "version": "1.0",
        "h4": h4,
        "h1": h1,
        "m15": m15,
        "authority": "H4",
        "supporting_timeframes": ["1h", "15m"],
        "entry_blocked": h4.get("status") in ("EXHAUSTED", "REVERSAL_CONFIRMED"),
        "research_only": True,
        "automated_execution": False,
    }



def build_opportunity_feed():
    """Combine structural invalidation entries with independent live price-action scalps."""
    candles_by_timeframe = {
        tf: [c for c in build_candles(tf, 300) if c.get("is_closed")]
        for tf in ("1d", "4h", "1h", "15m", "5m", "1m")
    }
    engine = evaluate_invalidation_strategy(
        symbol=current_symbol(),
        candles_by_timeframe=candles_by_timeframe,
        feed_connected=bool(feed_status.get("connected")),
        latest_tick=get_latest_tick(),
    )

    # Independent fast signal source: M5 market context + M1 developing candle
    # + rolling live ticks. It supplements rather than vetoes structural signals.
    professional_pa = evaluate_professional_price_action(
        symbol=current_symbol(),
        m1_closed=candles_by_timeframe["1m"],
        m5_closed=candles_by_timeframe["5m"],
        ticks=list(recent_ticks),
        latest_tick=get_latest_tick(),
        feed_connected=bool(feed_status.get("connected")),
    )
    opportunities = list(engine.get("opportunities", []))
    if professional_pa.get("signal"):
        opportunities.append(professional_pa["signal"])

    trend_context = []
    for tf in ("4h", "1h"):
        row = engine.get("timeframes", {}).get(tf, {})
        trend = row.get("market_trend")
        if row.get("ready") and trend in ("BULLISH", "BEARISH"):
            direction = "BUY" if trend == "BULLISH" else "SELL"
            trend_context.append({
                "symbol": current_symbol(), "timeframe": tf, "ready": True,
                "status": "CONTEXT_ONLY", "decision": f"{direction} BIAS",
                "direction": direction, "signal_type": f"{tf.upper()} STRUCTURE CONTEXT",
                "signal_role": "TREND_CONTEXT", "entry_timeframe": tf,
                "trend_direction": direction, "countertrend": False,
                "higher_timeframe_context": "Structural context only — not an entry signal.",
                "evaluated_candle": row.get("latest_closed_candle"),
                "reasons": [f"{tf.upper()} confirmed swing structure is {trend.lower()}; each timeframe can publish its own close-confirmed invalidation and origin-retest entry."],
                "automated_execution": False, "validated": False,
            })
    engine["opportunities"] = [*opportunities, *trend_context]
    engine["opportunity_count"] = len(opportunities)
    engine["professional_price_action"] = professional_pa
    engine["entry_timeframes"] = ["1d", "4h", "1h", "15m", "5m", "1m"]
    engine["trend_timeframes"] = ["4h", "1h"]
    engine["trend_signal_timeframes"] = ["4h", "1h"]
    engine["trade_management_15m"] = _build_15m_trade_management(opportunities)
    engine["market_continuation"] = None
    engine["timeframes_monitored"] = ["1d", "4h", "1h", "15m", "5m", "1m"]
    return engine


# ==================================================
# ALPHA PULLBACK API
# ==================================================


# Persistent independent opportunity signal history.
import json as _hist_json
import os as _hist_os
import sqlite3 as _hist_sqlite3
from datetime import datetime as _hist_datetime, timezone as _hist_timezone

def _hist_db():
    db = _hist_sqlite3.connect(DB_PATH, timeout=15)
    db.row_factory = _hist_sqlite3.Row
    return db

def _hist_ensure():
    with _hist_db() as db:
        db.execute("CREATE TABLE IF NOT EXISTS opportunity_signal_history (id INTEGER PRIMARY KEY AUTOINCREMENT, signal_key TEXT UNIQUE NOT NULL, symbol TEXT, timeframe TEXT, signal_type TEXT, direction TEXT, entry REAL, stop_loss REAL, tp1 REAL, tp2 REAL, tp3 REAL, issued_at TEXT, issued_epoch REAL, evaluated_candle TEXT, valid_until TEXT, valid_until_epoch REAL, forecast_horizon TEXT, status TEXT DEFAULT 'OPEN', last_checked_epoch REAL DEFAULT 0, outcome_price REAL, outcome_at TEXT, payload_json TEXT)")
        db.execute("CREATE INDEX IF NOT EXISTS idx_opp_hist_issued ON opportunity_signal_history(issued_epoch DESC)")
        db.execute("CREATE TABLE IF NOT EXISTS opportunity_signal_events (id INTEGER PRIMARY KEY AUTOINCREMENT, signal_id INTEGER NOT NULL, event_type TEXT NOT NULL, price REAL, event_at TEXT NOT NULL, event_epoch REAL NOT NULL, FOREIGN KEY(signal_id) REFERENCES opportunity_signal_history(id))")
        db.execute("CREATE INDEX IF NOT EXISTS idx_opp_events_signal ON opportunity_signal_events(signal_id,event_epoch)")

def _hist_save(feed):
    _hist_ensure()
    now = _hist_datetime.now(_hist_timezone.utc)
    with _hist_db() as db:
        for s in feed.get("opportunities", []):
            candle = s.get("evaluated_candle")
            tf, direction, symbol = s.get("timeframe"), s.get("direction"), s.get("symbol")
            if s.get("signal_role") == "TREND_CONTEXT":
                continue
            if not candle or not tf or direction not in ("BUY", "SELL"):
                continue
            key = "|".join(str(x or "") for x in (symbol, tf, direction, candle))
            targets = s.get("targets") or {}
            expiry = s.get("valid_until")
            try:
                expiry_epoch = _hist_datetime.fromisoformat(expiry.replace("Z", "+00:00")).timestamp() if expiry else None
            except (TypeError, ValueError):
                expiry_epoch = None
            db.execute("INSERT OR IGNORE INTO opportunity_signal_history (signal_key,symbol,timeframe,signal_type,direction,entry,stop_loss,tp1,tp2,tp3,issued_at,issued_epoch,evaluated_candle,valid_until,valid_until_epoch,forecast_horizon,status,last_checked_epoch,payload_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (key,symbol,tf,s.get("signal_type"),direction,s.get("entry"),s.get("stop_loss"),targets.get("tp1"),targets.get("tp2"),targets.get("tp3"),now.isoformat(),now.timestamp(),candle,expiry,expiry_epoch,s.get("forecast_horizon"),"OPEN",now.timestamp(),_hist_json.dumps(s,default=str)))

def _hist_monitor():
    _hist_ensure()
    ticks = list(recent_ticks)
    if not ticks:
        return
    terminal = ("TP3_HIT","STOP_LOSS_HIT","STOP_LOSS_AFTER_TP1","EXPIRED","MISSED")
    marks = ",".join("?" for _ in terminal)
    with _hist_db() as db:
        rows = db.execute("SELECT * FROM opportunity_signal_history WHERE symbol = ? AND status NOT IN (" + marks + ")", (current_symbol(), *terminal)).fetchall()
        for row in rows:
            status = row["status"]
            last = float(row["last_checked_epoch"] or row["issued_epoch"])
            checked, out_price, out_at = last, None, None
            fresh = sorted((t for t in ticks if float(t.get("epoch",0) or 0) > last), key=lambda t: float(t.get("epoch",0) or 0))
            for tick in fresh:
                epoch, price = float(tick.get("epoch",0) or 0), float(tick.get("price",0) or 0)
                if not price:
                    continue
                checked = max(checked, epoch)
                buy = row["direction"] == "BUY"
                stop = row["stop_loss"]
                tp1, tp2, tp3 = row["tp1"], row["tp2"], row["tp3"]
                stop_hit = stop is not None and (price <= stop if buy else price >= stop)
                hit1 = tp1 is not None and (price >= tp1 if buy else price <= tp1)
                hit2 = tp2 is not None and (price >= tp2 if buy else price <= tp2)
                hit3 = tp3 is not None and (price >= tp3 if buy else price <= tp3)
                stamp = _hist_datetime.fromtimestamp(epoch, tz=_hist_timezone.utc).isoformat()
                # Preserve each milestone as its own immutable event.
                prior_status = status
                reached = []
                if hit1 and status in ("OPEN","WAITING_FOR_RETEST"): reached.append("TP1_HIT")
                if hit2 and status in ("OPEN", "TP1_HIT"): reached.append("TP2_HIT")
                if hit3 and status in ("OPEN", "TP1_HIT", "TP2_HIT"): reached.append("TP3_HIT")
                for milestone in reached:
                    db.execute("INSERT INTO opportunity_signal_events (signal_id,event_type,price,event_at,event_epoch) VALUES (?,?,?,?,?)",
                               (row["id"],milestone,price,stamp,epoch))
                    status = milestone
                if stop_hit:
                    stop_status = "STOP_LOSS_AFTER_TP1" if status in ("TP1_HIT","TP2_HIT") else "STOP_LOSS_HIT"
                    db.execute("INSERT INTO opportunity_signal_events (signal_id,event_type,price,event_at,event_epoch) VALUES (?,?,?,?,?)",
                               (row["id"],stop_status,price,stamp,epoch))
                    status = stop_status
                    out_price, out_at = price, stamp
                    break
                if hit3:
                    status, out_price, out_at = "TP3_HIT", price, stamp
                    break

                # Live price-action scalps remain valid by structure, not by a
                # 45-second clock. Move them to retest state if price pulls
                # against the entry, and mark them MISSED if price runs too far
                # in the intended direction before TP1.
                try:
                    payload = _hist_json.loads(row["payload_json"] or "{}")
                except (TypeError, ValueError):
                    payload = {}
                if payload.get("strategy_family") == "PROFESSIONAL_PRICE_ACTION" and status not in ("TP1_HIT","TP2_HIT"):
                    entry = float(row["entry"] or 0)
                    risk = abs(entry - float(stop or 0))
                    if entry > 0 and risk > 0:
                        signed_move = (price - entry) * (1 if buy else -1)
                        chase_limit = float(payload.get("entry_chase_limit_r", 0.75))
                        retest_tolerance = float(payload.get("retest_tolerance_r", 0.15))
                        if signed_move >= chase_limit * risk:
                            status = "MISSED"
                            db.execute("INSERT INTO opportunity_signal_events (signal_id,event_type,price,event_at,event_epoch) VALUES (?,?,?,?,?)",
                                       (row["id"],"MISSED",price,stamp,epoch))
                            out_price, out_at = price, stamp
                            break
                        if signed_move <= -retest_tolerance * risk:
                            if status != "WAITING_FOR_RETEST":
                                db.execute("INSERT INTO opportunity_signal_events (signal_id,event_type,price,event_at,event_epoch) VALUES (?,?,?,?,?)",
                                           (row["id"],"WAITING_FOR_RETEST",price,stamp,epoch))
                            status = "WAITING_FOR_RETEST"
                        elif status == "WAITING_FOR_RETEST" and abs(signed_move) <= retest_tolerance * risk:
                            status = "OPEN"
                            db.execute("INSERT INTO opportunity_signal_events (signal_id,event_type,price,event_at,event_epoch) VALUES (?,?,?,?,?)",
                                       (row["id"],"ENTRY_RETESTED",price,stamp,epoch))
            expiry = row["valid_until_epoch"]
            is_structure_validity = False
            try:
                stored_payload = _hist_json.loads(row["payload_json"] or "{}")
                is_structure_validity = stored_payload.get("signal_validity") == "STRUCTURE_AND_PRICE_BASED"
            except (TypeError, ValueError):
                pass
            if status not in terminal and not is_structure_validity and expiry is not None and checked >= float(expiry):
                status = "EXPIRED"
                db.execute("INSERT INTO opportunity_signal_events (signal_id,event_type,price,event_at,event_epoch) VALUES (?,?,?,?,?)",
                           (row["id"],"EXPIRED",None,_hist_datetime.now(_hist_timezone.utc).isoformat(),checked))
                if out_price is None and ticks:
                    out_price = float(ticks[-1].get("price",0) or 0) or None
                    out_at = _hist_datetime.now(_hist_timezone.utc).isoformat()
            db.execute("UPDATE opportunity_signal_history SET status=?,last_checked_epoch=?,outcome_price=COALESCE(?,outcome_price),outcome_at=COALESCE(?,outcome_at) WHERE id=?",
                       (status,checked,out_price,out_at,row["id"]))

@app.get("/api/trade-history")
def get_trade_history(limit: int = 10, offset: int = 0):
    limit = max(1, min(int(limit), 100))
    offset = max(0, int(offset))
    _hist_ensure()
    _hist_monitor()
    with _hist_db() as db:
        total = db.execute("SELECT COUNT(*) FROM opportunity_signal_history WHERE symbol = ?", (current_symbol(),)).fetchone()[0]
        rows = db.execute("SELECT * FROM opportunity_signal_history WHERE symbol = ? ORDER BY issued_epoch DESC LIMIT ? OFFSET ?", (current_symbol(), limit, offset)).fetchall()
        signals = []
        for row in rows:
            item = dict(row)
            item["events"] = [dict(e) for e in db.execute("SELECT event_type,price,event_at,event_epoch FROM opportunity_signal_events WHERE signal_id=? ORDER BY event_epoch,id", (row["id"],)).fetchall()]
            signals.append(item)
    return {"symbol": current_symbol(), "count": len(signals), "total": total, "limit": limit, "offset": offset, "signals": signals}

@app.get("/api/performance")
def performance_analytics(limit: int = 10, offset: int = 0):
    """Observed signal outcomes; not broker fills or calibrated probabilities."""
    limit = max(1, min(int(limit), 100))
    offset = max(0, int(offset))
    _hist_ensure()
    _hist_monitor()
    with _hist_db() as db:
        total = db.execute("SELECT COUNT(*) FROM opportunity_signal_history WHERE symbol = ?", (current_symbol(),)).fetchone()[0]
        rows = db.execute("SELECT * FROM opportunity_signal_history WHERE symbol = ? ORDER BY issued_epoch DESC", (current_symbol(),)).fetchall()
        record_rows = db.execute("SELECT * FROM opportunity_signal_history WHERE symbol = ? ORDER BY issued_epoch DESC LIMIT ? OFFSET ?", (current_symbol(), limit, offset)).fetchall()
        events = db.execute("SELECT signal_id,event_type,price,event_at,event_epoch FROM opportunity_signal_events ORDER BY event_epoch,id").fetchall()
    event_map = {}
    for event in events:
        event_map.setdefault(event["signal_id"], []).append(dict(event))

    completed_wins = completed_losses = expired = missed = open_count = 0
    tp1_count = tp2_count = tp3_count = 0
    by_timeframe = {}
    by_grade = {}
    for raw in rows:
        row = dict(raw)
        status = row.get("status") or "OPEN"
        ev = [e["event_type"] for e in event_map.get(row["id"], [])]
        tp1 = "TP1_HIT" in ev or status in ("TP1_HIT", "TP2_HIT", "TP3_HIT", "STOP_LOSS_AFTER_TP1")
        tp2 = "TP2_HIT" in ev or status in ("TP2_HIT", "TP3_HIT")
        tp3 = "TP3_HIT" in ev or status == "TP3_HIT"
        tp1_count += int(tp1); tp2_count += int(tp2); tp3_count += int(tp3)
        if status == "TP3_HIT": completed_wins += 1
        elif status in ("STOP_LOSS_HIT", "STOP_LOSS_AFTER_TP1"): completed_losses += 1
        elif status == "EXPIRED": expired += 1
        elif status == "MISSED": missed += 1
        else: open_count += 1

        tf = row.get("timeframe") or "Unknown"
        bucket = by_timeframe.setdefault(tf, {"signals": 0, "tp1": 0, "tp2": 0, "tp3": 0, "stops": 0, "expired": 0, "missed": 0})
        bucket["signals"] += 1; bucket["tp1"] += int(tp1); bucket["tp2"] += int(tp2); bucket["tp3"] += int(tp3)
        bucket["stops"] += int(status in ("STOP_LOSS_HIT", "STOP_LOSS_AFTER_TP1")); bucket["expired"] += int(status == "EXPIRED"); bucket["missed"] += int(status == "MISSED")
        try:
            payload = json.loads(row.get("payload_json") or "{}")
        except (TypeError, ValueError):
            payload = {}
        grade = payload.get("signal_grade") or payload.get("grade") or "UNSPECIFIED"
        gb = by_grade.setdefault(grade, {"signals": 0, "tp3": 0, "stops": 0, "expired": 0, "missed": 0})
        gb["signals"] += 1; gb["tp3"] += int(tp3); gb["stops"] += int(status in ("STOP_LOSS_HIT", "STOP_LOSS_AFTER_TP1")); gb["expired"] += int(status == "EXPIRED"); gb["missed"] += int(status == "MISSED")

    records = []
    for raw in record_rows:
        item = dict(raw)
        item["events"] = event_map.get(item["id"], [])
        try:
            payload = json.loads(item.get("payload_json") or "{}")
        except (TypeError, ValueError):
            payload = {}
        item["grade"] = payload.get("signal_grade") or payload.get("grade") or "UNSPECIFIED"
        records.append(item)

    resolved = completed_wins + completed_losses
    return {
        "records": records,
        "total": total,
        "limit": limit,
        "offset": offset,
        "symbol": current_symbol(),
        "sample_size": len(rows),
        "completed": resolved,
        "open_or_in_progress": open_count,
        "expired": expired,
        "missed": missed,
        "tp_milestones": {"tp1": tp1_count, "tp2": tp2_count, "tp3": tp3_count},
        "completed_signal_accuracy": round(completed_wins / resolved * 100, 1) if resolved else None,
        "completed_tp3": completed_wins,
        "completed_stops": completed_losses,
        "by_timeframe": by_timeframe,
        "by_grade": by_grade,
        "metric_notes": {
            "accuracy": "TP3 outcomes divided by completed TP3 or stop outcomes; excludes open and expired signals.",
            "profitability": "Not calculated. Signal prices are not broker fills; stake, payout, spread, slippage and user execution are unavailable.",
            "drawdown": "Not calculated because actual executed positions and account equity history are not recorded.",
            "calibration": "Not calculated because signal confidence is not a calibrated probability."
        },
        "updated_at": datetime.now(timezone.utc).isoformat()
    }


async def _independent_signal_monitor():
    """Continuously scan supported markets and persist qualified signals."""
    while True:
        try:
            for symbol in SUPPORTED_MARKETS:
                token = _active_symbol.set(symbol)
                try:
                    if market_state(symbol).recent_ticks:
                        feed = build_opportunity_feed()
                        # Persist the signal before any other monitoring work.
                        _hist_save(feed)
                        _hist_monitor()
                except Exception:
                    logger.exception("Independent signal scan failed for %s", symbol)
                finally:
                    _active_symbol.reset(token)
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.exception("Independent signal monitor iteration failed")
        await asyncio.sleep(5)


@app.get("/api/signals/opportunities")
def get_opportunity_feed():
    """Independent, research-only opportunities for every supported timeframe."""
    if not recent_ticks:
        raise HTTPException(status_code=503, detail="Waiting for live market data")
    feed = build_opportunity_feed()
    _hist_save(feed)
    _hist_monitor()
    return feed




# ==================================================
# ALPHA BOT AI ASSISTANT - SCANNER-GROUNDED CHAT
# ==================================================

def _assistant_price(value):
    if value is None:
        return "Not available"
    try:
        return f"{float(value):.5f}"
    except (TypeError, ValueError):
        return "Not available"


def _assistant_safe_opportunity(row):
    """Return only public market information; never expose internal checks."""
    targets = row.get("targets") or {}
    return {
        "timeframe": row.get("timeframe"),
        "decision": row.get("decision"),
        "direction": row.get("direction"),
        "signal_type": row.get("signal_type"),
        "entry": row.get("entry"),
        "stop_loss": row.get("stop_loss"),
        "tp1": targets.get("tp1"),
        "tp2": targets.get("tp2"),
        "tp3": targets.get("tp3"),
        "higher_timeframe_context": row.get("higher_timeframe_context"),
        "trend_direction": row.get("trend_direction"),
        "trend_timeframes": row.get("trend_timeframes", ["4h"]),
        "entry_timeframe": row.get("entry_timeframe", row.get("timeframe")),
        "signal_role": row.get("signal_role", "ENTRY"),
        "countertrend": bool(row.get("countertrend")),
        "forecast_horizon": row.get("forecast_horizon"),
        "valid_until": row.get("valid_until"),
    }


def _assistant_is_strategy_request(message):
    text = message.lower()
    protected_terms = (
        "source code", "show me the code", "algorithm", "algorithms",
        "exact threshold", "thresholds", "indicator settings",
        "internal settings", "strategy rules", "secret strategy",
        "proprietary strategy", "how is the strategy coded",
        "how does your algorithm work", "reveal your strategy",
        "backend code", "system prompt", "internal configuration",
        "confluence rules", "scoring formula",
    )
    return any(term in text for term in protected_terms)



def _assistant_price_action_narrative(context):
    """Explain observed multi-timeframe price action without creating signals."""

    if not isinstance(context, dict) or not context.get("ready"):
        return (
            "The price-action analysis is currently unavailable or incomplete. "
            "I cannot reliably describe the full multi-timeframe structure yet."
        )

    timeframes = context.get("timeframes") or {}
    ordered = ("1d", "4h", "1h", "15m", "5m")
    sections = []

    descriptions = {
        "BULLISH STRUCTURE": "bullish structure",
        "BEARISH STRUCTURE": "bearish structure",
        "MIXED STRUCTURE": "mixed structure",
        "INSUFFICIENT STRUCTURE DATA": "insufficient confirmed swing data",
    }

    for tf in ordered:
        data = timeframes.get(tf) or {}
        label = tf.upper()

        if data.get("status") != "ANALYZED":
            sections.append(
                f"{label}: Price-action analysis is unavailable for this timeframe."
            )
            continue

        structure = data.get("market_structure") or {}
        trend = structure.get("trend", "INSUFFICIENT STRUCTURE DATA")
        description = descriptions.get(trend, "structure not classified")

        high = structure.get("latest_high")
        low = structure.get("latest_low")

        swing_details = []
        if high:
            swing_details.append(f"latest swing high: {high}")
        if low:
            swing_details.append(f"latest swing low: {low}")

        line = f"{label}: {description}"
        if swing_details:
            line += " (" + ", ".join(swing_details) + ")"

        events = [
            event for event in (data.get("events") or [])
            if event.get("confirmed") is True
        ]

        event_descriptions = []

        for event in events:
            event_type = str(event.get("type") or "").upper()
            direction = str(event.get("direction") or "").upper()

            if event_type == "BOS":
                event_descriptions.append(
                    f"confirmed {direction.lower()} break of structure"
                )
            elif event_type == "CHOCH":
                event_descriptions.append(
                    f"confirmed {direction.lower()} change-of-character break"
                )
            elif "LIQUIDITY SWEEP" in event_type:
                event_descriptions.append(
                    f"{direction.lower()} liquidity sweep detected"
                )
            elif "RANGE BREAKOUT" in event_type:
                event_descriptions.append(
                    f"confirmed candle-close {direction.lower()} range breakout"
                )
            elif event_type == "CONSOLIDATION":
                event_descriptions.append(
                    "consolidation detected within the observed range"
                )
            elif "DISPLACEMENT" in event_type:
                event_descriptions.append(
                    f"{direction.lower()} displacement candle detected"
                )
            elif event_type == "STRUCTURE BREAK":
                event_descriptions.append(
                    f"confirmed {direction.lower()} structural break"
                )
            else:
                event_descriptions.append(
                    f"{event_type.lower()} detected"
                )

        if event_descriptions:
            line += ". Events: " + "; ".join(event_descriptions)
        else:
            line += ". No qualifying price-action event was detected."

        sections.append(line + ".")

    higher = []
    for tf in ("1d", "4h"):
        data = timeframes.get(tf) or {}
        structure = data.get("market_structure") or {}
        if data.get("status") == "ANALYZED":
            higher.append(structure.get("trend", "UNKNOWN"))

    if higher and all(value == "BULLISH STRUCTURE" for value in higher):
        overview = (
            "The daily and 4-hour structures are both bullish. "
            "These provide the broader directional context."
        )
    elif higher and all(value == "BEARISH STRUCTURE" for value in higher):
        overview = (
            "The daily and 4-hour structures are both bearish. "
            "These provide the broader directional context."
        )
    else:
        overview = (
            "The higher-timeframe structures are not fully aligned. "
            "The daily and 4-hour readings should be considered separately."
        )

    return (
        "CURRENT MULTI-TIMEFRAME PRICE ACTION\n\n"
        + overview
        + "\n\n"
        + "\n\n".join(sections)
        + "\n\n"
        "Interpretation: Lower-timeframe movements can occur inside a "
        "different higher-timeframe structure. A CHOCH or breakout is a "
        "detected structural event, not automatic proof of a sustained "
        "trend reversal. A range breakout here means a completed candle "
        "closed beyond the observed range; it does not establish that "
        "the breakout has held or passed a retest. "
        "The swing classifications describe observed successive swings "
        "and should not be treated as a guaranteed forecast.\n\n"
        "WAIT means the opportunity scanner has not qualified an entry. "
        "It does not mean the market is inactive."
    )


@app.post("/api/assistant/chat")
async def alpha_assistant_chat(request: Request):
    """Research assistant using the same live feed as the dashboard."""
    try:
        payload = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="A valid JSON request is required.")

    message = payload.get("message", "") if isinstance(payload, dict) else ""
    if not isinstance(message, str) or not message.strip():
        raise HTTPException(status_code=400, detail="Please enter a question.")
    if len(message) > 1000:
        raise HTTPException(status_code=400, detail="Question is too long. Please use 1,000 characters or fewer.")

    question = message.strip()
    text = question.lower()

    if _assistant_is_strategy_request(question):
        return {
            "answer": (
                "I can explain ALPHA BOT's market outlook, published signals, "
                "risk levels and general trading concepts. I can't disclose "
                "proprietary strategy rules, algorithms, exact indicator "
                "thresholds, internal configuration or source code."
            ),
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "source": "ALPHA BOT security policy",
            "opportunities": [],
        }

    # Handle greetings before requiring live market data.
    normalized_words = "".join(
        char if char.isalnum() else " " for char in text
    ).split()

    greeting_words = {
        "hi", "hello", "hey", "greetings",
        "morning", "afternoon", "evening"
    }

    if (
        normalized_words
        and normalized_words[0] in greeting_words
        and len(normalized_words) <= 5
    ):
        return {
            "answer": (
                "Hello! Welcome to ALPHA BOT. I'm here to help you "
                "understand the live Volatility 50 market, analyse "
                "qualified opportunities and interpret trading signals. "
                "What would you like to explore today?"
            ),
            "timestamp": datetime.now(timezone.utc).isoformat(),            "source": "ALPHA BOT conversational assistant",
            "suggestions": [
                "What is the current market direction?",
                "When can I buy?",
                "Should I sell?",
                "Explain the live opportunities",
                "Why is 5M waiting?",
                "Explain my entry, stop loss and take-profit levels",
            ],
            "automated_execution": False,
        }

    if not recent_ticks:
        raise HTTPException(status_code=503, detail="The live market feed is not ready. Please try again when market data is connected.")

    feed = build_opportunity_feed()
    opportunities = feed.get("opportunities", [])
    safe_opportunities = [_assistant_safe_opportunity(row) for row in opportunities]

    def describe(row):
        targets = row.get("targets") or {}
        direction = row.get("direction") or row.get("decision") or "UNSPECIFIED"
        parts = [
            f"{row.get('timeframe', '?').upper()} {direction}",
            f"Entry: {_assistant_price(row.get('entry'))}",
            f"Stop loss: {_assistant_price(row.get('stop_loss'))}",
            f"TP1: {_assistant_price(targets.get('tp1'))}",
            f"TP2: {_assistant_price(targets.get('tp2'))}",
            f"TP3: {_assistant_price(targets.get('tp3'))}",
        ]
        if row.get("countertrend"):
            parts.append(
                f"Warning: this opportunity is countertrend against the "
                f"{row.get('higher_timeframe_context', 'higher-timeframe')} context."
            )
        if row.get("valid_until"):
            parts.append(f"Valid until: {row.get('valid_until')}")
        return " | ".join(parts)

    answer = ""
    buy_question = any(word in text for word in ("buy", "buying", "long"))
    sell_question = any(word in text for word in ("sell", "selling", "short"))
    wait_question = any(word in text for word in ("wait", "waiting", "why no", "why is"))
    direction_question = any(word in text for word in ("market direction", "market trend", "overall direction", "market outlook"))

    timeframe = next(
        (tf for tf in ("1d", "4h", "1h", "15m", "5m") if tf in text.replace(" ", "")),
        None
    )

    if buy_question or sell_question:
        wanted = "BUY" if buy_question and not sell_question else "SELL" if sell_question and not buy_question else None
        matching = [
            row for row in opportunities
            if wanted and row.get("direction") == wanted
            and row.get("status") == "QUALIFIED"
        ]
        if matching:
            answer = (
                f"ALPHA BOT currently reports {len(matching)} qualified "
                f"{wanted} opportunity/ opportunities. These are research signals, "
                f"not guaranteed trades:\n\n"
                + "\n\n".join(describe(row) for row in matching)
                + "\n\nCheck the live price, spread and execution conditions before making any decision."
            )
        else:
            answer = (
                f"There is currently no qualified {wanted or 'BUY or SELL'} "
                f"opportunity in the live scanner. Do not treat an unqualified "
                f"setup as an entry. Wait for the scanner to confirm a valid opportunity."
            )

    elif wait_question and timeframe:
        row = (feed.get("timeframes") or {}).get(timeframe)
        if row:
            answer = (
                f"{timeframe.upper()} status: {row.get('decision', 'WAITING')}. "
                f"Market trend: {row.get('market_trend') or 'Not available'}. "
                f"Reason: {row.get('reason') or 'The scanner has not supplied a specific reason.'}"
            )
            if row.get("status") == "QUALIFIED":
                answer += " This timeframe is qualified; see the Live Signals panel for its published levels."
        else:
            answer = f"I couldn't retrieve the {timeframe.upper()} timeframe status from the current feed."
    elif wait_question:
        waiting = [
            f"{tf.upper()}: {row.get('reason') or row.get('decision') or 'Waiting for confirmation'}"
            for tf, row in (feed.get("timeframes") or {}).items()
            if row.get("status") != "QUALIFIED"
        ]
        answer = (
            "The scanner is waiting on these timeframes:\n\n" + "\n".join(waiting)
            if waiting else
            "All monitored timeframes are currently ready. Readiness does not itself mean there is a qualified trading opportunity."
        )

    elif direction_question:
        try:
            price_action_context = build_price_action_context()
            answer = _assistant_price_action_narrative(price_action_context)

            answer += (
                f"\n\nThe opportunity scanner currently reports "
                f"{len(opportunities)} qualified opportunities."
            )

        except Exception:
            logger.exception("Assistant price-action narrative failed")
            answer = (
                f"The current combined higher-timeframe context is "
                f"{feed.get('higher_timeframe_context', 'MIXED')}. "
                "Detailed price-action analysis is temporarily unavailable."
            )

    elif any(word in text for word in ("tp1", "tp2", "tp3", "target reached", "hit target", "has it reached")):
        answer = (
            "I can show the targets published with a qualified opportunity, "
            "but this chat endpoint does not yet verify whether a target has "
            "actually been reached. Please check the live signal and trade-history "
            "monitor before treating a target as hit."
        )

    elif opportunities:
        answer = (
            f"The live scanner currently reports {len(opportunities)} qualified "
            f"opportunities. Here are the published levels:\n\n"
            + "\n\n".join(describe(row) for row in opportunities)
            + "\n\nAsk me about a timeframe, BUY/SELL direction or the current market context."
        )
    else:
        answer = (
            "There are currently no qualified opportunities. The scanner is "
            "monitoring the market and will publish a setup only when its "
            "qualification and risk checks are satisfied. You can ask me about "
            "a timeframe's WAIT status or the overall market context."
        )

    return {
        "answer": answer,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "source": "Live ALPHA BOT opportunity scanner",
        "higher_timeframe_context": feed.get("higher_timeframe_context"),
        "opportunities": safe_opportunities,
        "automated_execution": False,
        "disclaimer": feed.get("disclaimer"),
    }


@app.get("/api/alpha-pullback")
def get_alpha_pullback():
    """Compatibility route; returns the replacement engine, never the legacy pullback model."""
    if not recent_ticks:
        raise HTTPException(status_code=503, detail="Waiting for live market data")
    return build_opportunity_feed()


@app.get("/api/alpha-pullback/rules")
def alpha_pullback_rules():
    return {
        "strategy": "STRUCTURAL INVALIDATION + ORIGIN RETEST + PROFESSIONAL LIVE PRICE ACTION",
        "version": "1.1.0",
        "independent_signal_engines": ["STRUCTURAL INVALIDATION + ORIGIN RETEST", "PROFESSIONAL LIVE PRICE ACTION"],
        "professional_price_action": {"entry_timeframe": "1m", "context_timeframe": "5m", "uses_live_ticks": True, "uses_developing_candle": True, "waits_for_m1_close": False, "automated_execution": False},
        "timeframe_order": ["1d", "4h", "1h", "15m", "5m"],
        "entry_timeframe": "15m",
        "confirmation_timeframe": "5m",
        "invalidation_rule": "A completed candle must close beyond a protected swing; wick-only breaches are liquidity sweeps.",
        "protected_levels": ["latest protected swing", "second-to-last protected swing"],
        "range_rule": "H4 range uses 20 completed candles and requires at least two distinct tests of both boundaries; breakout requires a candle close beyond the boundary.",
        "entry_rule": "Wait for the origin of the displacement to be retested and a completed M15 candle to reject it; M5 must then confirm direction.",
        "choppy_market_rule": "Do not publish entries while the market is classified as choppy.",
        "risk_reward_targets": {"tp1": "1:1", "tp2": "1:2", "tp3": "1:3"},
        "automated_execution": False,
    }



# ==================================================
# ALPHA BOT HISTORICAL CONTEXT + SCREENSHOT ARCHIVE
# ==================================================

@app.get("/api/market/history/previous-session")
def previous_session_context(timeframe: str = Query("15m", regex="^(1m|5m|15m|30m|1h|4h|1d)$"),
                             limit: int = Query(300, ge=30, le=1000)):
    """Compare current session clock-time with the prior calendar session's stored candles.
    This is historical context, not a prediction or a guarantee of the next signal."""
    candles = get_stored_candles(current_symbol(), timeframe, limit)
    if not candles:
        return {"ready": False, "reason": "No stored historical candles for this timeframe.", "timeframe": timeframe}
    now = datetime.now(timezone.utc)
    previous_date = (now.date()).toordinal() - 1
    from datetime import timedelta
    prior_day = now.date() - timedelta(days=1)
    prior = []
    for c in candles:
        ts = c.get("timestamp")
        if ts is None:
            continue
        dt = datetime.fromtimestamp(ts, tz=timezone.utc)
        if dt.date() == prior_day:
            prior.append(c)
    current = [c for c in candles if datetime.fromtimestamp(c["timestamp"], tz=timezone.utc).date() == now.date()]
    return {
        "ready": bool(prior), "symbol": current_symbol(), "timeframe": timeframe,
        "comparison_date_utc": str(prior_day), "current_date_utc": str(now.date()),
        "previous_session_candles": prior, "current_session_candles": current,
        "note": "Historical comparison only. Similar past behaviour does not predict future price movement."
    }


@app.post("/api/market/screenshot")
async def archive_market_screenshot(request: Request):
    """Archive a chart screenshot for later review; does not claim AI interpretation."""
    content_type = request.headers.get("content-type", "").lower()
    allowed = {"image/png": ".png", "image/jpeg": ".jpg"}
    if content_type not in allowed:
        raise HTTPException(status_code=415, detail="Upload PNG or JPEG chart screenshots only.")
    body = await request.body()
    if not body or len(body) > 8 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Screenshot must be between 1 byte and 8 MB.")
    if content_type == "image/png" and not body.startswith(b"\x89PNG\r\n\x1a\n"):
        raise HTTPException(status_code=400, detail="Invalid PNG file.")
    if content_type == "image/jpeg" and not body.startswith(b"\xff\xd8\xff"):
        raise HTTPException(status_code=400, detail="Invalid JPEG file.")
    folder = os.path.join(os.path.dirname(__file__), "market_screenshots")
    os.makedirs(folder, exist_ok=True)
    name = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}_{uuid.uuid4().hex[:10]}{allowed[content_type]}"
    target = os.path.join(folder, name)
    with open(target, "wb") as f:
        f.write(body)
    return {"saved": True, "filename": name, "size_bytes": len(body),
            "message": "Screenshot archived for analyst review. Automated visual interpretation is not enabled."}


# ==================================================
# STRATEGY ENDPOINTS
# ==================================================

@app.get("/api/strategy/default")
def default_strategy():
    return {
        "name": "STRUCTURAL INVALIDATION + ORIGIN RETEST + PROFESSIONAL LIVE PRICE ACTION",
        "symbol": current_symbol(),
        "description": "Existing independent structural entries plus a fast M1 live price-action signal engine using M5 context, developing-candle behaviour and live tick momentum.",
        "signal_engines": ["STRUCTURAL INVALIDATION + ORIGIN RETEST", "PROFESSIONAL LIVE PRICE ACTION"],
        "professional_price_action": {"entry_timeframe": "1m", "context_timeframe": "5m", "live_tick_confirmation": True, "developing_candle_confirmation": True, "m1_close_required": False},
        "timeframes": ["1d", "4h", "1h", "15m", "5m"],
        "entry_timeframe": "15m",
        "confirmation_timeframe": "5m",
        "execution": "Research signal only",
        "validated": False,
        "automated_execution": False,
    }


@app.get("/api/strategy/evaluate")
def evaluate_strategy(
    timeframe: str = Query("15m", regex="^(5m|15m|1h|4h|1d)$"),
):
    if not recent_ticks:
        raise HTTPException(status_code=503, detail="Waiting for live market data")
    result = build_opportunity_feed()
    result["requested_timeframe"] = timeframe
    result["note"] = "All directional entries are generated by the structural invalidation engine; 15M is the entry timeframe and 5M is confirmation only."
    return result


@app.get("/api/strategy/history")
def strategy_history(
    limit: int = Query(50, ge=1, le=500),
):

    return {
        "count": min(limit, len(market_state().signal_history)),
        "signals": list(market_state().signal_history)[-limit:],
    }