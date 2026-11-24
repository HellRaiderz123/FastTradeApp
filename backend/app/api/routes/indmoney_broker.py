"""
INDMoney broker API endpoints — positions, login, session status.
"""
from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import Dict, Any, List
import logging

from app.core.broker.indmoney.client import get_indmoney_client
from app.db.session import SessionLocal

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/indmoney", tags=["INDMoney"])


def _get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


@router.post("/login")
def indmoney_login(
    client_id: str = Body(..., description="Client ID from INDstocks access-tokens page"),
    mpin: str = Body(..., description="Account MPIN"),
    totp: str = Body(..., description="6-digit TOTP code from authenticator app"),
    db: Session = Depends(_get_db),
) -> Dict[str, Any]:
    """
    Authenticate with INDstocks via POST /generate/token.
    Requires Client ID (x-api-key), MPIN, and live TOTP code.
    Token is valid for 24 hours. Do NOT retry on failure — wrong TOTPs cause lockout.
    """
    from app.core.broker.indmoney.oauth import login
    try:
        login(db, client_id=client_id, mpin=mpin, totp=totp)
        return {"status": "ok", "message": "INDMoney login successful"}
    except RuntimeError as e:
        raise HTTPException(status_code=401, detail=str(e))


@router.get("/session-status")
def indmoney_session_status(db: Session = Depends(_get_db)) -> Dict[str, Any]:
    """Check whether an active INDMoney session exists in DB."""
    from app.core.broker.indmoney.oauth import get_active_session
    session = get_active_session(db)
    if session:
        mobile = session.mobile or ""
        masked = f"****{mobile[-4:]}" if len(mobile) >= 4 else mobile
        return {
            "active": True,
            "client_id": session.client_id,
            "mobile": masked,
            "expires_at": session.expires_at.isoformat() if session.expires_at else None,
        }
    return {"active": False}


@router.post("/set-token")
def indmoney_set_manual_token(
    access_token: str = Body(..., description="Access token from INDstocks"),
    client_id: str = Body(None, description="Optional client ID"),
    db: Session = Depends(_get_db),
) -> Dict[str, Any]:
    """
    Manually set an INDMoney access token.
    
    Use this when you have a token from another source (e.g., browser dev tools)
    and want to use it without going through the TOTP login flow.
    """
    from datetime import timedelta
    from app.db.models_indmoney import INDMoneySession
    from app.core.utils.time import now_ist
    
    access_token = (access_token or "").strip()
    if not access_token:
        raise HTTPException(status_code=400, detail="access_token is required")
    
    # Deactivate all existing sessions
    db.query(INDMoneySession).filter(INDMoneySession.is_active == 1).update({"is_active": 0})
    
    # Check if token already exists
    existing = db.query(INDMoneySession).filter(INDMoneySession.access_token == access_token).first()
    expires_at = now_ist() + timedelta(days=1)
    
    if existing:
        existing.is_active = 1
        existing.expires_at = expires_at
        if client_id:
            existing.client_id = client_id
        session = existing
    else:
        session = INDMoneySession(
            access_token=access_token,
            client_id=client_id,
            expires_at=expires_at,
            is_active=1,
        )
        db.add(session)
    
    db.commit()
    db.refresh(session)
    
    logger.info("INDMoney manual token set (client_id=%s)", client_id)
    return {
        "status": "ok",
        "message": "Token set successfully",
        "expires_at": session.expires_at.isoformat() if session.expires_at else None,
    }


def _to_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except Exception:
        return default


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(float(value))
    except Exception:
        return default


def _pick(data: Dict[str, Any], keys: List[str], default: Any = None) -> Any:
    for key in keys:
        if key in data and data[key] is not None:
            return data[key]
    return default


def _extract_list(obj: Any, preferred_keys: List[str]) -> List[Dict[str, Any]]:
    if isinstance(obj, list):
        return [x for x in obj if isinstance(x, dict)]
    if not isinstance(obj, dict):
        return []

    for key in preferred_keys:
        value = obj.get(key)
        if isinstance(value, list):
            return [x for x in value if isinstance(x, dict)]

    # One more level deep for shapes like {"data": {"positions": [...]}}
    nested_data = obj.get("data")
    if isinstance(nested_data, dict):
        for key in preferred_keys:
            value = nested_data.get(key)
            if isinstance(value, list):
                return [x for x in value if isinstance(x, dict)]
    if isinstance(nested_data, list):
        return [x for x in nested_data if isinstance(x, dict)]

    return []


def _extract_trade_qty(trade: Dict[str, Any]) -> int:
    return _to_int(_pick(trade, ["qty", "quantity", "traded_qty", "fill_qty"], 0), 0)


def _extract_trade_price(trade: Dict[str, Any]) -> float:
    return _to_float(_pick(trade, ["price", "trade_price", "average_price"], 0.0), 0.0)


def _extract_trade_side(trade: Dict[str, Any]) -> str:
    side = str(_pick(trade, ["txn_type", "transaction_type", "side"], "")).upper().strip()
    return side


def _extract_security_id(row: Dict[str, Any]) -> str:
    return str(_pick(row, ["security_id", "scrip_code", "securityId"], "")).strip()


def _normalize_order_symbol_map(order_book_payload: Dict[str, Any]) -> Dict[str, str]:
    out: Dict[str, str] = {}
    rows = _extract_list(order_book_payload, ["data", "orders"])
    for row in rows:
        sid = _extract_security_id(row)
        if not sid:
            continue
        sym = str(_pick(row, ["trading_symbol", "tradingsymbol", "symbol", "security_desc"], "")).strip()
        if sym:
            out[sid] = sym
    return out


def _derive_positions_from_trade_book(
    trade_book_payload: Dict[str, Any],
    symbol_by_security_id: Dict[str, str],
) -> List[Dict[str, Any]]:
    rows = _extract_list(trade_book_payload, ["data", "trades"])
    if not rows:
        return []

    agg: Dict[str, Dict[str, Any]] = {}
    for row in rows:
        sid = _extract_security_id(row)
        if not sid:
            continue

        side = _extract_trade_side(row)
        qty = _extract_trade_qty(row)
        price = _extract_trade_price(row)
        if qty <= 0:
            continue

        bucket = agg.setdefault(
            sid,
            {
                "security_id": sid,
                "buy_qty": 0,
                "sell_qty": 0,
                "buy_notional": 0.0,
                "sell_notional": 0.0,
            },
        )

        if side == "BUY":
            bucket["buy_qty"] += qty
            bucket["buy_notional"] += qty * price
        elif side == "SELL":
            bucket["sell_qty"] += qty
            bucket["sell_notional"] += qty * price

    out: List[Dict[str, Any]] = []
    for sid, a in agg.items():
        net_qty = int(a["buy_qty"] - a["sell_qty"])
        if net_qty == 0:
            continue

        if net_qty > 0:
            avg = (a["buy_notional"] / a["buy_qty"]) if a["buy_qty"] > 0 else 0.0
        else:
            avg = (a["sell_notional"] / a["sell_qty"]) if a["sell_qty"] > 0 else 0.0

        out.append(
            {
                "tradingsymbol": symbol_by_security_id.get(sid, sid),
                "quantity": net_qty,
                "average_price": round(float(avg), 4),
                "last_price": 0.0,
                "pnl": 0.0,
                "security_id": sid,
                "source": "trade_book_fallback",
            }
        )

    return out


def _normalize_position(p: Dict[str, Any]) -> Dict[str, Any]:
    buy_qty = _to_int(_pick(p, ["buy_qty", "buy_quantity", "buyQty"], 0), 0)
    sell_qty = _to_int(_pick(p, ["sell_qty", "sell_quantity", "sellQty"], 0), 0)

    quantity = _pick(p, ["quantity", "qty", "net_quantity", "net_qty", "netQuantity", "netQty"], None)
    if quantity is None:
        quantity = buy_qty - sell_qty
    qty_i = _to_int(quantity, 0)

    avg_price = _to_float(_pick(p, ["average_price", "avg_price", "avgPrice", "net_avg"], 0.0), 0.0)
    last_price = _to_float(_pick(p, ["last_traded_price", "last_price", "ltp", "mark_price"], 0.0), 0.0)
    pnl = _to_float(_pick(p, ["pnl", "m2m", "unrealised", "unrealized_pnl", "net_pnl"], 0.0), 0.0)

    symbol = _pick(
        p,
        ["tradingsymbol", "trading_symbol", "symbol", "security_desc", "security_name", "display_symbol"],
        "",
    )

    return {
        "tradingsymbol": str(symbol or ""),
        "quantity": qty_i,
        "average_price": avg_price,
        "last_price": last_price,
        "pnl": pnl,
        "raw": p,
    }


@router.post("/refresh-instruments")
def refresh_indstocks_instruments() -> Dict[str, Any]:
    """
    Force-reload the INDstocks instruments cache (equity + fno + index).
    Call this after setting a new token, or when option chain LTPs show 0.
    """
    from app.core.broker.indstocks.market_data import _refresh_instruments_cache, _instruments_cache
    try:
        _refresh_instruments_cache()
        cache = _instruments_cache()
        fno_count = sum(1 for k in cache if "|" in k)  # lookup keys are UNDERLYING|EXPIRY|STRIKE|TYPE
        equity_count = sum(1 for k, v in cache.items() if "|" not in k and v.startswith("NSE_"))
        index_count = sum(1 for k, v in cache.items() if "|" not in k and v.startswith(("NIDX_", "BIDX_")))
        return {
            "status": "ok",
            "total_symbols": len(cache),
            "fno_contracts": fno_count,
            "equity_symbols": equity_count,
            "index_symbols": index_count,
        }
    except Exception as e:
        logger.error("instruments cache refresh failed: %s", e)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/instruments-status")
def indstocks_instruments_status() -> Dict[str, Any]:
    """Check current instruments cache size without refreshing."""
    from app.core.broker.indstocks.market_data import _instruments_cache, _cache_loaded_at
    import time
    cache = _instruments_cache()
    age_seconds = int(time.time() - _cache_loaded_at) if _cache_loaded_at else None
    fno_count = sum(1 for k in cache if "|" in k)
    return {
        "total_symbols": len(cache),
        "fno_contracts": fno_count,
        "cache_age_seconds": age_seconds,
        "is_empty": len(cache) == 0,
    }


@router.get("/debug-option")
def debug_option_lookup(
    underlying: str = "BANKNIFTY",
    expiry: str = "2026-11-12",
    strike: int = 58300,
    option_type: str = "PE",
) -> Dict[str, Any]:
    """Debug: check if a specific option lookup key exists in the instruments cache."""
    from app.core.broker.indstocks.market_data import _instruments_cache
    cache = _instruments_cache()
    lookup_key = f"{underlying.upper()}|{expiry}|{strike}|{option_type.upper()}"
    scrip = cache.get(lookup_key)
    # Show all expiries available for this underlying
    und_prefix = f"{underlying.upper()}|"
    expiries = sorted(set(k.split("|")[1] for k in cache if k.startswith(und_prefix) and "|" in k))[:10]
    # Sample keys for this underlying+expiry
    prefix = f"{underlying.upper()}|{expiry}|"
    samples = sorted(k for k in cache if k.startswith(prefix))[:20]
    # Also check what underlying names exist in cache for BANK
    bank_underlyings = sorted(set(
        k.split("|")[0] for k in cache if "BANK" in k.split("|")[0] and "|" in k
    ))[:10]
    return {
        "lookup_key": lookup_key,
        "scrip_code": scrip,
        "found": scrip is not None,
        "available_expiries": expiries,
        "sample_keys_for_expiry": samples,
        "bank_underlying_names_in_cache": bank_underlyings,
    }


@router.get("/holdings")
def get_indmoney_holdings() -> Dict[str, Any]:
    """
    Fetch equity holdings (Demat/CNC) from INDMoney /portfolio/holdings.
    Returns normalized list under `holdings` key.
    """
    try:
        client = get_indmoney_client()
        payload = client.get_holdings()
        holdings_list = _extract_list(payload, ["holdings", "data", "equity"])
        normalized = [
            {
                "tradingsymbol": str(_pick(h, ["trading_symbol", "tradingsymbol", "symbol", "security_desc"], "")),
                "quantity": _to_int(_pick(h, ["quantity", "qty", "holdingQty"], 0)),
                "average_price": _to_float(_pick(h, ["average_price", "avg_price", "avgPrice"], 0.0)),
                "last_price": _to_float(_pick(h, ["last_price", "ltp", "live_price"], 0.0)),
                "pnl": _to_float(_pick(h, ["pnl", "unrealised", "unrealized_pnl"], 0.0)),
                "security_id": str(_pick(h, ["security_id", "scrip_code"], "")),
                "raw": h,
            }
            for h in holdings_list
        ]
        return {"holdings": normalized, "count": len(normalized), "raw": payload}
    except Exception as e:
        logger.error("Error fetching INDMoney holdings: %s", e)
        raise HTTPException(status_code=500, detail=f"Failed to fetch holdings: {e}")


@router.get("/positions")
def get_indmoney_positions(
    segment: str = "derivative",
    product: str = "margin",
) -> Dict[str, Any]:
    """
    Fetch live positions from INDMoney.

    Returns a normalized payload with `net` list to match frontend expectations.
    """
    try:
        client = get_indmoney_client()

        # Try requested pair first, then common alternates because broker payloads
        # may vary by account/product mode.
        attempts = [
            (segment, product),
            (segment.upper(), product.upper()),
            ("derivative", "intraday"),
            ("DERIVATIVE", "INTRADAY"),
            ("equity", "cnc"),
            ("EQUITY", "CNC"),
        ]

        seen = set()
        ordered_attempts = []
        for seg, prod in attempts:
            key = f"{seg}|{prod}"
            if key not in seen:
                seen.add(key)
                ordered_attempts.append((seg, prod))

        raw_responses: List[Dict[str, Any]] = []
        merged_net: List[Dict[str, Any]] = []
        merged_day: List[Dict[str, Any]] = []

        for seg, prod in ordered_attempts:
            try:
                payload = client.get_portfolio_positions(segment=seg, product=prod)
                if isinstance(payload, dict):
                    raw_responses.append({"segment": seg, "product": prod, "payload": payload})

                net_list = _extract_list(payload, ["net_positions", "netPositions", "positions", "net"])
                day_list = _extract_list(payload, ["day_positions", "dayPositions", "day"])

                for p in net_list:
                    merged_net.append(_normalize_position(p))
                for p in day_list:
                    merged_day.append(_normalize_position(p))
            except Exception as exc:
                logger.debug("INDMoney positions attempt failed (%s/%s): %s", seg, prod, exc)

        # Deduplicate by symbol+qty+avg to avoid repeats across attempt variants.
        dedup: Dict[str, Dict[str, Any]] = {}
        for p in merged_net:
            key = f"{p.get('tradingsymbol')}|{p.get('quantity')}|{p.get('average_price')}"
            dedup[key] = p
        net_positions = list(dedup.values())

        day_dedup: Dict[str, Dict[str, Any]] = {}
        for p in merged_day:
            key = f"{p.get('tradingsymbol')}|{p.get('quantity')}|{p.get('average_price')}"
            day_dedup[key] = p
        day_positions = list(day_dedup.values())

        # Some accounts return empty /portfolio/positions despite valid order/trade
        # activity. Fallback to trade-book derived net positions in that case.
        used_trade_fallback = False
        if not net_positions:
            try:
                order_book = client.get_order_book()
                trade_book_deriv = client.get_trade_book(segment="DERIVATIVE")
                trade_book_equity = client.get_trade_book(segment="EQUITY")

                symbol_map = _normalize_order_symbol_map(order_book)
                derived = _derive_positions_from_trade_book(trade_book_deriv, symbol_map)
                derived += _derive_positions_from_trade_book(trade_book_equity, symbol_map)

                # Dedup fallback as well.
                fallback_dedup: Dict[str, Dict[str, Any]] = {}
                for p in derived:
                    key = f"{p.get('security_id')}|{p.get('quantity')}"
                    fallback_dedup[key] = p
                net_positions = list(fallback_dedup.values())
                used_trade_fallback = bool(net_positions)
            except Exception as exc:
                logger.debug("INDMoney trade-book fallback failed: %s", exc)

        logger.info("Fetched %s INDMoney positions (net) after %s attempts", len(net_positions), len(ordered_attempts))
        return {
            "net": net_positions,
            "day": day_positions,
            "used_trade_fallback": used_trade_fallback,
            "raw": raw_responses,
        }
    except Exception as e:
        logger.error("Error fetching INDMoney positions: %s", e)
        raise HTTPException(
            status_code=500,
            detail=f"Failed to fetch positions from INDMoney: {str(e)}",
        )
