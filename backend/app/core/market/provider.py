"""
Market data provider abstraction.

Routes historical candle fetches and LTP calls to the configured data broker.
Data broker is determined by CANDLES_SOURCE env var (ZERODHA | INDSTOCKS/INDMONEY).

Errors are NEVER swallowed silently. If a broker doesn't support an operation,
BrokerUnsupportedError is raised immediately with a clear message.
If a broker call fails (token expired, network error), the exception propagates
so the scheduler can log it with full context.
"""

import logging
import os
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from app.core.broker.registry import (
    BrokerUnsupportedError,
    get_data_broker,
    get_registry,
)

logger = logging.getLogger(__name__)

_ZERODHA_INTERVAL_MAP = {
    "1 Min":  "minute",
    "5 Min":  "5minute",
    "15 Min": "15minute",
    "1 Hour": "60minute",
    "Day":    "day",
    "Week":   "day",   # fetched as daily then aggregated
}


def get_candles_source() -> str:
    """Legacy helper — returns the data broker name."""
    return get_data_broker()


def is_indstocks() -> bool:
    return get_data_broker() == "INDMONEY"


# ── Historical candles ─────────────────────────────────────────────────────

def fetch_candles(
    symbol: str,
    interval_label: str,
    from_dt: datetime,
    to_dt: datetime,
) -> List[Dict]:
    """
    Fetch OHLCV candles for a symbol over a date range.

    Returns list of dicts: {date, open, high, low, close, volume}
    interval_label: "1 Min" | "5 Min" | "15 Min" | "1 Hour" | "Day" | "Week"

    Raises:
        BrokerUnsupportedError — if the configured broker doesn't support historical data
        RuntimeError / Exception — if the broker call itself fails (token expired, network, etc.)
    """
    broker = get_data_broker()
    reg = get_registry()
    reg.require(broker, "historical_data")  # raises BrokerUnsupportedError if not supported

    if broker == "INDMONEY":
        return _fetch_candles_indstocks(symbol, interval_label, from_dt, to_dt)
    if broker == "ZERODHA":
        return _fetch_candles_zerodha(symbol, interval_label, from_dt, to_dt)

    # Should never reach here — registry.require() would have raised already
    raise BrokerUnsupportedError(broker, "historical_data")


def _fetch_candles_zerodha(
    symbol: str,
    interval_label: str,
    from_dt: datetime,
    to_dt: datetime,
) -> List[Dict]:
    from app.core.broker.zerodha.client import get_kite_client
    from app.core.broker.zerodha.instruments import get_index_token, get_equity_token, INDEX_TOKENS

    kite = get_kite_client()
    sym = symbol.upper().strip()
    token = get_index_token(sym) if sym in INDEX_TOKENS else get_equity_token(sym, exchange="NSE")
    interval = _ZERODHA_INTERVAL_MAP.get(interval_label)
    if not interval:
        raise ValueError(
            f"Unsupported interval '{interval_label}' for Zerodha. "
            f"Valid: {list(_ZERODHA_INTERVAL_MAP)}"
        )

    candles = kite.historical_data(
        instrument_token=token,
        from_date=from_dt,
        to_date=to_dt,
        interval=interval,
    )
    return [
        {
            "date":   c["date"].replace(tzinfo=None) if hasattr(c["date"], "tzinfo") else c["date"],
            "open":   float(c["open"]),
            "high":   float(c["high"]),
            "low":    float(c["low"]),
            "close":  float(c["close"]),
            "volume": int(c["volume"]),
        }
        for c in candles
    ]


def _fetch_candles_indstocks(
    symbol: str,
    interval_label: str,
    from_dt: datetime,
    to_dt: datetime,
) -> List[Dict]:
    from app.core.broker.indstocks.market_data import fetch_historical, get_scrip_code

    sym = symbol.upper().strip()
    scrip_code = get_scrip_code(sym)  # raises KeyError if symbol not found — let it propagate
    return fetch_historical(scrip_code, interval_label, from_dt, to_dt)


# ── Live LTP ───────────────────────────────────────────────────────────────

def fetch_ltp(symbols: List[str]) -> Dict[str, float]:
    """
    Fetch last traded price for a list of symbols.
    Returns {symbol: ltp} for symbols that returned data.

    Raises BrokerUnsupportedError if broker doesn't support live LTP.
    """
    broker = get_data_broker()
    reg = get_registry()
    reg.require(broker, "live_ltp")

    if broker == "INDMONEY":
        return _fetch_ltp_indstocks(symbols)
    if broker == "ZERODHA":
        return _fetch_ltp_zerodha(symbols)

    raise BrokerUnsupportedError(broker, "live_ltp")


def _fetch_ltp_zerodha(symbols: List[str]) -> Dict[str, float]:
    from app.core.broker.zerodha.client import get_kite_client
    from app.core.broker.zerodha.instruments import get_index_token, INDEX_TOKENS

    kite = get_kite_client()
    normalized: Dict[str, str] = {}
    for sym in symbols:
        sym_upper = sym.upper()
        if sym_upper in INDEX_TOKENS:
            normalized[sym] = str(get_index_token(sym_upper))
        elif ":" in sym:
            normalized[sym] = sym
        else:
            is_option = (
                (sym_upper.endswith("CE") or sym_upper.endswith("PE")) and len(sym) > 10
            ) or sym_upper.endswith("FUT")
            normalized[sym] = f"NFO:{sym}" if is_option else f"NSE:{sym}"

    # Let exceptions propagate — caller (scheduler) will log with context
    data = kite.ltp(list(normalized.values()))

    result: Dict[str, float] = {}
    for original, key in normalized.items():
        info = data.get(key) or data.get(str(key))
        if info and isinstance(info, dict):
            price = float(info.get("last_price") or 0)
            if price > 0:
                result[original] = price
    return result


def _fetch_ltp_indstocks(symbols: List[str]) -> Dict[str, float]:
    from app.core.broker.indstocks.market_data import fetch_ltp_by_symbol
    return fetch_ltp_by_symbol(symbols)


# ── Bulk quotes (scanner-compatible shape) ────────────────────────────────

def get_bulk_quotes(symbols: List[str]) -> Dict[str, Dict]:
    """
    Return full quotes keyed by "NSE:SYMBOL" with last_price, ohlc, and volume.

    Raises BrokerUnsupportedError if broker doesn't support live quotes.
    """
    if not symbols:
        return {}

    broker = get_data_broker()
    reg = get_registry()
    reg.require(broker, "live_quotes")

    if broker == "INDMONEY":
        return _get_bulk_quotes_indstocks(symbols)
    if broker == "ZERODHA":
        return _get_bulk_quotes_zerodha(symbols)

    raise BrokerUnsupportedError(broker, "live_quotes")


def _get_bulk_quotes_zerodha(symbols: List[str]) -> Dict[str, Dict]:
    from app.core.broker.zerodha.client import get_kite_client
    from app.core.broker.zerodha.instruments import get_equity_token, INDEX_TOKENS, get_index_token

    kite = get_kite_client()
    instrument_keys = []
    sym_to_key: Dict[str, str] = {}
    for sym in symbols:
        sym_upper = sym.upper()
        if sym_upper in INDEX_TOKENS:
            key = str(get_index_token(sym_upper))
        else:
            key = f"NSE:{sym_upper}"
        instrument_keys.append(key)
        sym_to_key[sym_upper] = key

    result: Dict[str, Dict] = {}
    batch_size = 500
    for i in range(0, len(instrument_keys), batch_size):
        batch = instrument_keys[i: i + batch_size]
        try:
            data = kite.quote(batch)
            for sym_upper, key in sym_to_key.items():
                q = data.get(key)
                if not q:
                    continue
                result[f"NSE:{sym_upper}"] = {
                    "last_price": float(q.get("last_price") or 0),
                    "ohlc": q.get("ohlc", {}),
                    "volume": int(q.get("volume") or 0),
                    "average_price": float(q.get("average_price") or 0),
                }
        except Exception as exc:
            logger.warning("Zerodha quote() batch failed: %s", exc)
    return result



def _get_bulk_quotes_indstocks(symbols: List[str]) -> Dict[str, Dict]:
    from app.core.broker.indstocks.market_data import fetch_full_quotes_by_symbol
    from app.core.market.ltp import _is_scrip_code, _is_option_symbol, _fetch_ltp_indmoney_options

    # Strip exchange prefix ("NFO:", "NSE:", "BSE:") before resolving
    prefix_to_key: Dict[str, str] = {}  # plain -> original (with prefix)
    plain_symbols: List[str] = []
    for sym in symbols:
        plain = sym.split(":", 1)[-1] if ":" in sym else sym
        prefix_to_key[plain.upper()] = sym
        plain_symbols.append(plain)

    result: Dict[str, Dict] = {}

    # Split: scrip-codes and equity go through fetch_full_quotes_by_symbol
    # Zerodha-format option symbols (e.g. NIFTY26N1224750PE) need cache key resolution
    option_syms = [s for s in plain_symbols if _is_option_symbol(s) and not _is_scrip_code(s)]
    other_syms  = [s for s in plain_symbols if s not in option_syms]

    # Resolve option symbols via instruments cache (handles weekly->monthly fallback)
    if option_syms:
        ltp_map = _fetch_ltp_indmoney_options(option_syms)
        for plain, ltp in ltp_map.items():
            original_key = prefix_to_key.get(plain.upper(), plain)
            result[original_key] = {
                "last_price": float(ltp),
                "ohlc": {"open": ltp, "high": ltp, "low": ltp, "close": ltp},
                "volume": 0,
                "average_price": float(ltp),
                "depth": {
                    "buy":  [{"price": 0.0, "quantity": 0}],
                    "sell": [{"price": 0.0, "quantity": 0}],
                },
            }

    # Resolve scrip-codes and equity symbols
    if other_syms:
        quotes = fetch_full_quotes_by_symbol(other_syms)
        for plain, q in quotes.items():
            ltp = q.get("ltp", 0)
            prev_close = q.get("prev_close", 0)
            original_key = prefix_to_key.get(plain.upper(), plain)
            result[original_key] = {
                "last_price": ltp,
                "ohlc": {
                    "open":  q.get("open", ltp),
                    "high":  q.get("high", ltp),
                    "low":   q.get("low", ltp),
                    "close": prev_close,  # ohlc.close = prev_close for change calculation
                },
                "prev_close": prev_close,  # also expose directly
                "volume": q.get("volume", 0),
                "average_price": ltp,
                "depth": {
                    "buy":  [{"price": q.get("bid", 0.0), "quantity": q.get("bid_qty", 0)}],
                    "sell": [{"price": q.get("ask", 0.0), "quantity": q.get("ask_qty", 0)}],
                },
            }

    return result


# ── Spot price ─────────────────────────────────────────────────────────────

def fetch_spot(underlying: str) -> Optional[float]:
    """
    Fetch live spot price for an index/underlying.
    Returns None if unavailable (caller should fall back to candle close).
    Does NOT raise — spot price is best-effort.
    """
    try:
        prices = fetch_ltp([underlying])
        return prices.get(underlying)
    except BrokerUnsupportedError as exc:
        logger.warning("fetch_spot: broker does not support live LTP — %s", exc)
        return None
    except Exception as exc:
        logger.warning("fetch_spot failed for %s: %s", underlying, exc)
        return None


# ── Broker info helpers ────────────────────────────────────────────────────

def get_broker_info() -> Dict:
    """Return current broker configuration for diagnostics/UI."""
    broker = get_data_broker()
    try:
        caps = get_registry().get(broker)
        return {
            "data_broker": broker,
            "display_name": caps.display_name,
            "historical_data": caps.historical_data,
            "live_ltp": caps.live_ltp,
            "live_quotes": caps.live_quotes,
            "market_depth": caps.market_depth,
        }
    except BrokerUnsupportedError:
        return {"data_broker": broker, "error": f"Broker '{broker}' is not registered"}
