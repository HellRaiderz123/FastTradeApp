"""
Real Options Chain — uses INDMoney /market/option-chain directly.
Expiry dates come from the instruments cache (already loaded at startup).
"""

from fastapi import APIRouter, HTTPException
from datetime import datetime, timedelta, date
from typing import Dict, Any, Optional, List
import logging
import math
import requests

from app.services.market_data_service import get_market_data_service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/options/real", tags=["options_real"])

_IND_INDEX_SCRIP = {
    "NIFTY":      "40000001",
    "BANKNIFTY":  "40000003",
    "FINNIFTY":   "40000076",
    "MIDCPNIFTY": "40000031",
    "SENSEX":     "1",
    "BANKEX":     "12",
}

_STRIKE_STEP = {
    "NIFTY": 50, "BANKNIFTY": 100, "FINNIFTY": 50, "MIDCPNIFTY": 25,
    "SENSEX": 100, "BANKEX": 100,
}


# ── Expiry helpers ─────────────────────────────────────────────────────────

def _get_expiries_from_instruments(symbol: str) -> List[date]:
    """Read real expiry dates from the instruments cache loaded at startup."""
    # Try INDMoney instruments cache directly first (most reliable)
    try:
        from app.core.broker.indstocks.market_data import _instruments_cache
        cache = _instruments_cache()
        prefix = f"{symbol.upper()}|"
        today = date.today()
        expiries = set()
        for key in cache:
            if key.startswith(prefix):
                parts = key.split("|")
                if len(parts) == 4:
                    try:
                        expiries.add(date.fromisoformat(parts[1]))
                    except ValueError:
                        pass
        result = sorted(e for e in expiries if e >= today)
        if result:
            return result
    except Exception as e:
        logger.warning("instruments cache direct lookup failed for %s: %s", symbol, e)

    # Fallback: go through the service (tries all adapters)
    try:
        svc = get_market_data_service()
        expiries = svc.get_option_expiries(symbol)
        if expiries:
            return expiries
    except Exception as e:
        logger.warning("service expiry lookup failed for %s: %s", symbol, e)
    return []


def _nearest_expiry(symbol: str) -> date:
    """Return the nearest upcoming expiry from instruments cache."""
    expiries = _get_expiries_from_instruments(symbol)
    today = date.today()
    future = [e for e in expiries if e >= today]
    if future:
        return future[0]
    # Hard fallback: next Monday (NIFTY current schedule) — 7 days out to be safe
    logger.warning("No expiries in instruments cache for %s, using 7-day fallback", symbol)
    days_to_monday = (7 - today.weekday()) % 7 or 7
    return today + timedelta(days=days_to_monday)


# ── Black-Scholes (fallback when broker doesn't return Greeks) ─────────────

def _calc_iv(ltp: float, spot: float, strike: float, t: float, r: float, opt_type: str) -> float:
    if ltp <= 0 or t <= 0:
        return 0.0
    intrinsic = max(spot - strike, 0) if opt_type == "CE" else max(strike - spot, 0)
    if ltp <= intrinsic:
        return 0.0
    vol = 0.3
    sqrt_t = math.sqrt(t)
    N_pdf = lambda x: math.exp(-0.5 * x ** 2) / math.sqrt(2 * math.pi)
    N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
    for _ in range(50):
        d1 = (math.log(spot / strike) + (r + 0.5 * vol ** 2) * t) / (vol * sqrt_t)
        d2 = d1 - vol * sqrt_t
        bs = (spot * N(d1) - strike * math.exp(-r * t) * N(d2)) if opt_type == "CE" else (strike * math.exp(-r * t) * N(-d2) - spot * N(-d1))
        vega = spot * N_pdf(d1) * sqrt_t
        diff = bs - ltp
        if abs(diff) < 0.001 or vega < 1e-10:
            break
        vol = max(0.001, min(vol - diff / vega, 5.0))
    return round(vol * 100, 2)


def _calc_greeks(spot: float, strike: float, t: float, vol_pct: float, r: float, opt_type: str) -> dict:
    try:
        vol = vol_pct / 100.0
        if t <= 0 or vol <= 0:
            return {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}
        sqrt_t = math.sqrt(t)
        d1 = (math.log(spot / strike) + (r + 0.5 * vol ** 2) * t) / (vol * sqrt_t)
        d2 = d1 - vol * sqrt_t
        N = lambda x: 0.5 * (1 + math.erf(x / math.sqrt(2)))
        N_pdf = lambda x: math.exp(-0.5 * x ** 2) / math.sqrt(2 * math.pi)
        gamma = round(N_pdf(d1) / (spot * vol * sqrt_t), 6)
        vega = round(spot * N_pdf(d1) * sqrt_t / 100, 4)
        if opt_type == "CE":
            delta = round(N(d1), 4)
            theta = round((-spot * N_pdf(d1) * vol / (2 * sqrt_t) - r * strike * math.exp(-r * t) * N(d2)) / 365, 4)
        else:
            delta = round(-N(-d1), 4)
            theta = round((-spot * N_pdf(d1) * vol / (2 * sqrt_t) + r * strike * math.exp(-r * t) * N(-d2)) / 365, 4)
        return {"delta": delta, "gamma": gamma, "theta": theta, "vega": vega}
    except Exception:
        return {"delta": 0.0, "gamma": 0.0, "theta": 0.0, "vega": 0.0}


# ── Cache ──────────────────────────────────────────────────────────────────

_CHAIN_CACHE: Dict[str, Any] = {}
_EXPIRY_CACHE: Dict[str, Any] = {}


def _cache_get(cache: Dict, key: str, ttl: int) -> Optional[Any]:
    p = cache.get(key)
    if not p:
        return None
    if (datetime.now() - p["ts"]).total_seconds() > ttl:
        cache.pop(key, None)
        return None
    return p["value"]


def _cache_set(cache: Dict, key: str, value: Any) -> None:
    cache[key] = {"ts": datetime.now(), "value": value}


# ── INDMoney /market/option-chain ──────────────────────────────────────────

def _fetch_indmoney_chain(symbol: str, expiry_date: date) -> Optional[Dict]:
    """Call INDMoney /market/option-chain. Returns data dict or None."""
    try:
        from app.core.broker.indstocks.market_data import _access_token, _rate_limiter, BASE_URL

        scrip_id = _IND_INDEX_SCRIP.get(symbol.upper())
        if not scrip_id:
            logger.warning("No INDMoney scrip ID for %s", symbol)
            return None

        _rate_limiter.wait()
        resp = requests.get(
            f"{BASE_URL}/market/option-chain",
            params={
                "exchange": "NSE",
                "segment": "INDEX",
                "underlying-scrip": scrip_id,
                "expiry": expiry_date.strftime("%Y-%m-%d"),
                "strike_count": 15,
            },
            headers={"Authorization": _access_token()},
            timeout=15,
        )
        if resp.status_code != 200:
            logger.warning("INDMoney option-chain %s %s: HTTP %s — %s",
                           symbol, expiry_date, resp.status_code, resp.text[:200])
            return None

        body = resp.json()
        if body.get("status") != "success":
            logger.warning("INDMoney option-chain non-success for %s %s: %s", symbol, expiry_date, body)
            return None

        data = body.get("data") or {}
        strikes = data.get("strikes") or {}
        logger.info("INDMoney option-chain %s %s: %d strikes", symbol, expiry_date, len(strikes))
        return data
    except Exception as e:
        logger.warning("INDMoney option-chain fetch failed for %s %s: %s", symbol, expiry_date, e)
        return None


def _build_chain(data: Dict, spot: float, expiry_date: date) -> Dict[int, Dict]:
    """Convert INDMoney response into standard chain format."""
    today = date.today()
    days_to_expiry = (expiry_date - today).days
    t = max(days_to_expiry / 365, 0.001)
    r = 0.07

    spot = float(data.get("underlying_ltp") or spot)
    strikes_raw: Dict[str, Dict] = data.get("strikes") or {}
    chain: Dict[int, Dict] = {}

    for strike_str, legs in strikes_raw.items():
        try:
            strike = int(float(strike_str))
        except ValueError:
            continue

        chain[strike] = {"strike": strike, "call": None, "put": None}

        for opt_type, leg_key, side_key in [("CE", "ce", "call"), ("PE", "pe", "put")]:
            leg = legs.get(leg_key) or {}
            if not leg:
                continue

            ltp = float(leg.get("last_price") or 0)
            prev_close = float(leg.get("previous_close_price") or ltp)
            oi = int(leg.get("oi") or 0)
            prev_oi = int(leg.get("previous_oi") or 0)
            volume = int(leg.get("volume") or 0)
            iv = float(leg.get("iv") or 0)
            bid = float(leg.get("top_bid_price") or 0)
            ask = float(leg.get("top_ask_price") or 0)

            change = ltp - prev_close
            change_pct = round(change / prev_close * 100, 2) if prev_close > 0 else 0.0

            g = leg.get("greeks") or {}
            if g:
                greeks = {
                    "delta": float(g.get("delta") or 0),
                    "gamma": float(g.get("gamma") or 0),
                    "theta": float(g.get("theta") or 0),
                    "vega":  float(g.get("vega") or 0),
                }
            else:
                if iv == 0:
                    iv = _calc_iv(ltp, spot, strike, t, r, opt_type)
                greeks = _calc_greeks(spot, strike, t, iv, r, opt_type)

            intrinsic = max(spot - strike, 0) if opt_type == "CE" else max(strike - spot, 0)

            chain[strike][side_key] = {
                "ltp": ltp,
                "change": round(change, 2),
                "change_percent": change_pct,
                "volume": volume,
                "oi": oi,
                "prev_oi": prev_oi,
                "oi_change": oi - prev_oi,
                "iv": iv,
                "delta": greeks["delta"],
                "gamma": greeks["gamma"],
                "theta": greeks["theta"],
                "vega":  greeks["vega"],
                "rho": 0.0,
                "bid": bid,
                "ask": ask,
                "high": 0.0, "low": 0.0, "open": 0.0,
                "close": prev_close,
                "intrinsic": intrinsic,
                "time_value": max(ltp - intrinsic, 0),
            }

    return chain


# ── Zerodha fallback chain builder ───────────────────────────────────────────

def _fetch_zerodha_chain(symbol: str, expiry_date: date, spot: float) -> Optional[Dict]:
    """Build option chain from Zerodha NFO bulk quotes when INDMoney is unavailable."""
    try:
        from app.services.market_data_service import get_market_data_service
        svc = get_market_data_service()
        strikes_raw = svc.get_option_strikes(symbol, expiry_date)
        if not strikes_raw:
            return None

        nfo_symbols = []
        for strike, opt_type in strikes_raw:
            sym = svc.get_active_adapter().build_option_symbol(symbol, expiry_date, strike, opt_type)
            nfo_symbols.append(sym)

        quotes = svc.get_option_quotes(nfo_symbols)
        if not quotes:
            return None

        today = date.today()
        t = max((expiry_date - today).days / 365, 0.001)
        r = 0.07
        strike_step = _STRIKE_STEP.get(symbol, 50)
        atm_strike = round(spot / strike_step) * strike_step

        chain: Dict[int, Dict] = {}
        for sym, q in quotes.items():
            parsed = None
            try:
                from app.core.market.ltp import _parse_zerodha_option_symbol
                parsed = _parse_zerodha_option_symbol(sym)
            except Exception:
                pass
            if not parsed:
                continue
            _, _, strike, opt_type = parsed
            side_key = "call" if opt_type == "CE" else "put"
            ltp = float(q.ltp)
            prev_close = float(q.close) if q.close else ltp
            iv = _calc_iv(ltp, spot, strike, t, r, opt_type)
            greeks = _calc_greeks(spot, strike, t, iv, r, opt_type)
            intrinsic = max(spot - strike, 0) if opt_type == "CE" else max(strike - spot, 0)
            chain.setdefault(strike, {"strike": strike, "call": None, "put": None})
            chain[strike][side_key] = {
                "ltp": ltp,
                "change": round(ltp - prev_close, 2),
                "change_percent": round((ltp - prev_close) / prev_close * 100, 2) if prev_close else 0.0,
                "volume": int(q.volume),
                "oi": int(q.oi),
                "prev_oi": 0,
                "oi_change": 0,
                "iv": iv,
                "delta": greeks["delta"], "gamma": greeks["gamma"],
                "theta": greeks["theta"], "vega": greeks["vega"], "rho": 0.0,
                "bid": float(q.bid), "ask": float(q.ask),
                "high": 0.0, "low": 0.0, "open": 0.0, "close": prev_close,
                "intrinsic": intrinsic, "time_value": max(ltp - intrinsic, 0),
            }

        if not chain:
            return None

        strikes_list = [chain[s] for s in sorted(chain)]
        return {
            "symbol": symbol,
            "spot": round(spot, 2),
            "expiry": expiry_date.strftime("%Y-%m-%d"),
            "days_to_expiry": (expiry_date - today).days,
            "strikes": strikes_list,
            "atm_strike": atm_strike,
            "total_strikes": len(strikes_list),
            "data_source": "ZERODHA",
            "timestamp": datetime.now().isoformat(),
        }
    except Exception as e:
        logger.warning("Zerodha chain fallback failed for %s %s: %s", symbol, expiry_date, e)
        return None


# ── Routes ─────────────────────────────────────────────────────────────────

@router.get("/debug-oi/{symbol}")
async def debug_oi(symbol: str):
    """Debug: shows what INDMoney returns. GET /api/options/real/debug-oi/NIFTY"""
    import asyncio
    symbol = symbol.upper()
    expiries = _get_expiries_from_instruments(symbol)
    today = date.today()
    candidates = [e for e in expiries if e >= today][:4]
    if not candidates:
        # fallback: try next 3 Tuesdays
        for i in range(3):
            delta = (1 - today.weekday()) % 7 or 7
            candidates.append(today + timedelta(days=delta + i * 7))

    loop = asyncio.get_running_loop()
    results = []
    for exp in candidates:
        data = await loop.run_in_executor(None, _fetch_indmoney_chain, symbol, exp)
        strikes = (data or {}).get("strikes") or {}
        results.append({
            "expiry": str(exp),
            "strikes_count": len(strikes),
            "underlying_ltp": (data or {}).get("underlying_ltp"),
            "sample": [
                {"strike": k,
                 "ce_oi": (v.get("ce") or {}).get("oi"),
                 "pe_oi": (v.get("pe") or {}).get("oi")}
                for k, v in list(strikes.items())[:3]
            ] if strikes else [],
        })
        if strikes:
            break  # found working expiry

    return {"symbol": symbol, "instruments_expiries": [str(e) for e in expiries[:6]], "results": results}


@router.get("/chain/{symbol}")
async def get_real_option_chain(symbol: str, expiry: Optional[str] = None):
    """Fetch real option chain from INDMoney with OI, volume, IV, Greeks."""
    import asyncio

    try:
        symbol = symbol.upper().strip()

        # Resolve expiry from instruments cache
        if expiry:
            expiry_date = datetime.strptime(expiry, "%Y-%m-%d").date()
        else:
            expiry_date = _nearest_expiry(symbol)

        cache_key = f"{symbol}:{expiry_date.isoformat()}"
        cached = _cache_get(_CHAIN_CACHE, cache_key, ttl=30)
        if cached is not None:
            return cached

        # Get spot
        svc = get_market_data_service()
        spot_quote = svc.get_spot_quote(symbol)
        spot = float(spot_quote.last_price) if spot_quote else 0.0

        loop = asyncio.get_running_loop()

        # Try INDMoney native option-chain first; fall back to Zerodha NFO quotes
        ind_data = await loop.run_in_executor(None, _fetch_indmoney_chain, symbol, expiry_date)

        if not ind_data or not ind_data.get("strikes"):
            # Zerodha fallback: build chain from NFO bulk quotes
            zerodha_payload = await loop.run_in_executor(
                None, _fetch_zerodha_chain, symbol, expiry_date, spot
            )
            if zerodha_payload:
                _cache_set(_CHAIN_CACHE, cache_key, zerodha_payload)
                return zerodha_payload
            raise HTTPException(
                status_code=503,
                detail=f"No option chain data for {symbol} {expiry_date} from any broker. "
                       f"Instruments cache expiries: "
                       f"{[str(e) for e in _get_expiries_from_instruments(symbol)[:4]]}",
            )

        if not spot:
            spot = float(ind_data.get("underlying_ltp") or 0)

        chain = _build_chain(ind_data, spot, expiry_date)
        strike_step = _STRIKE_STEP.get(symbol, 50)
        atm_strike = round(spot / strike_step) * strike_step
        strikes_list = [chain[s] for s in sorted(chain)]

        total_oi = sum(
            (s.get("call") or {}).get("oi", 0) + (s.get("put") or {}).get("oi", 0)
            for s in strikes_list
        )
        logger.info("Chain %s %s: %d strikes, total OI=%d", symbol, expiry_date, len(strikes_list), total_oi)

        payload = {
            "symbol": symbol,
            "spot": round(spot, 2),
            "expiry": expiry_date.strftime("%Y-%m-%d"),
            "days_to_expiry": (expiry_date - date.today()).days,
            "strikes": strikes_list,
            "atm_strike": atm_strike,
            "total_strikes": len(strikes_list),
            "data_source": "INDMONEY",
            "timestamp": datetime.now().isoformat(),
        }
        _cache_set(_CHAIN_CACHE, cache_key, payload)
        return payload

    except HTTPException:
        raise
    except Exception as e:
        logger.error("Real options chain error: %s", e, exc_info=True)
        raise HTTPException(status_code=500, detail=f"Failed to fetch options chain: {e}")


@router.get("/expiries/{symbol}")
async def get_real_expiries(symbol: str):
    """Get expiry dates from instruments cache (loaded at startup from INDMoney)."""
    symbol = symbol.upper()
    cached = _cache_get(_EXPIRY_CACHE, symbol, ttl=300)
    if cached:
        return cached

    expiries = _get_expiries_from_instruments(symbol)
    if not expiries:
        raise HTTPException(status_code=404, detail=f"No expiries found for {symbol}. Instruments may not be synced yet.")

    payload = {
        "symbol": symbol,
        "expiries": [e.strftime("%Y-%m-%d") for e in expiries],
        "count": len(expiries),
        "data_source": "INDMONEY",
    }
    _cache_set(_EXPIRY_CACHE, symbol, payload)
    return payload
