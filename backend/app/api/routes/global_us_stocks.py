"""
INDMoney Global Stocks (US stocks/ETFs) API proxy.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import time
from urllib.parse import quote
from typing import Any, Dict, List, Optional

import requests
from fastapi import APIRouter, Body, HTTPException, Query, WebSocket, WebSocketDisconnect
from app.core.auth import authenticate_websocket
from pydantic import BaseModel, Field, model_validator

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/us-stocks", tags=["US Stocks"])

GLOBAL_BASE_URL = "https://api.indmoney.com/global"
GLOBAL_WS_URL = "wss://api.indmoney.com/global/api/v1/ws/prices"
_INSTRUMENT_CACHE_TTL = 24 * 60 * 60
_instrument_cache: List[Dict[str, str]] = []
_instrument_cache_at = 0.0


def _access_token() -> str:
    from app.core.broker.indstocks.market_data import _access_token

    token = (_access_token() or "").strip()
    if not token:
        raise HTTPException(status_code=401, detail="INDMoney access token is missing")
    return token


def _global_request(method: str, path: str, *, params: Optional[Dict[str, Any]] = None,
                    json: Optional[Dict[str, Any]] = None) -> Any:
    try:
        response = requests.request(
            method,
            f"{GLOBAL_BASE_URL}{path}",
            headers={"Authorization": _access_token()},
            params=params,
            json=json,
            timeout=20,
        )
    except requests.RequestException as exc:
        raise HTTPException(status_code=502, detail=f"INDMoney Global Stocks request failed: {exc}") from exc

    if response.status_code >= 400:
        try:
            body = response.json()
        except Exception:
            body = {"raw": response.text[:500]}
        detail = body.get("message") or body.get("error") or body
        raise HTTPException(status_code=response.status_code, detail=detail)

    if "text/csv" in response.headers.get("content-type", "").lower():
        return response.text
    try:
        return response.json()
    except Exception:
        return {"raw": response.text}


def _load_instruments() -> List[Dict[str, str]]:
    global _instrument_cache, _instrument_cache_at
    now = time.time()
    if _instrument_cache and now - _instrument_cache_at < _INSTRUMENT_CACHE_TTL:
        return _instrument_cache

    csv_text = _global_request("GET", "/v1/market/instruments")
    rows = list(csv.DictReader(io.StringIO(csv_text)))
    _instrument_cache = [
        {
            "security_id": str(row.get("SECURITY_ID") or "").strip(),
            "symbol": str(row.get("SYMBOL") or "").strip().upper(),
            "name": str(row.get("NAME") or "").strip(),
            "exchange": str(row.get("EXCHANGE") or "").strip().upper(),
            "region": str(row.get("REGION") or "").strip().upper(),
            "instrument_type": str(row.get("INSTRUMENT_TYPE") or "").strip().upper(),
            "currency": str(row.get("CURRENCY") or "").strip().upper(),
            "trade_status": str(row.get("TRADE_STATUS") or "").strip().upper(),
            "is_tradable": str(row.get("IS_TRADABLE") or "").strip().lower(),
            "is_fractionable": str(row.get("IS_FRACTIONABLE") or "").strip().lower(),
            "ext_hours_eligible": str(row.get("EXT_HOURS_ELIGIBLE") or "").strip().lower(),
            "tick_size": str(row.get("TICK_SIZE") or "").strip(),
        }
        for row in rows
        if str(row.get("REGION") or "").strip().upper() == "US"
        and str(row.get("SECURITY_ID") or "").strip()
    ]
    _instrument_cache_at = now
    return _instrument_cache


class PlaceUSStockOrder(BaseModel):
    security_id: str = Field(min_length=1)
    txn_type: str
    order_type: str
    quantity: Optional[float] = None
    amount: Optional[float] = None
    price: Optional[float] = None
    validity: str = "DAY"
    extended_hours: bool = False
    sl_trigger_price: Optional[float] = None
    tgt_limit_price: Optional[float] = None
    remarks: Optional[str] = Field(default=None, max_length=100)

    @model_validator(mode="after")
    def validate_order(self):
        self.txn_type = self.txn_type.upper().strip()
        self.order_type = self.order_type.upper().strip()
        self.validity = self.validity.upper().strip()
        if self.txn_type not in {"BUY", "SELL"}:
            raise ValueError("txn_type must be BUY or SELL")
        if self.order_type not in {"MARKET", "LIMIT"}:
            raise ValueError("order_type must be MARKET or LIMIT")
        if self.validity not in {"DAY", "GTC"}:
            raise ValueError("validity must be DAY or GTC")
        if (self.quantity is None) == (self.amount is None):
            raise ValueError("Send exactly one of quantity or amount")
        if self.quantity is not None and self.quantity <= 0:
            raise ValueError("quantity must be greater than zero")
        if self.amount is not None and self.amount <= 0:
            raise ValueError("amount must be greater than zero")
        if self.order_type == "LIMIT" and (self.price is None or self.price <= 0):
            raise ValueError("price is required for LIMIT orders")
        if self.order_type == "MARKET" and self.price is not None:
            raise ValueError("price is not allowed for MARKET orders")
        if self.amount is not None and self.order_type != "MARKET":
            raise ValueError("amount is only allowed for MARKET orders")
        if self.amount is not None and self.validity != "DAY":
            raise ValueError("amount orders require validity DAY")
        if self.extended_hours and (self.order_type != "LIMIT" or self.validity != "DAY"):
            raise ValueError("extended_hours requires LIMIT + DAY")
        if self.sl_trigger_price is not None and self.sl_trigger_price <= 0:
            raise ValueError("sl_trigger_price must be greater than zero")
        if self.tgt_limit_price is not None and self.tgt_limit_price <= 0:
            raise ValueError("tgt_limit_price must be greater than zero")
        if self.order_type == "LIMIT" and (self.sl_trigger_price is not None or self.tgt_limit_price is not None):
            raise ValueError("bracket prices are only allowed for MARKET orders")
        if self.sl_trigger_price is not None and self.validity != "DAY":
            raise ValueError("stop-loss bracket orders require validity DAY")
        if self.tgt_limit_price is not None and self.validity != "DAY":
            raise ValueError("target bracket orders require validity DAY")
        return self


@router.get("/status")
def us_stock_status() -> Any:
    body = _global_request("GET", "/v1/market/status")
    rows = body.get("data", []) if isinstance(body, dict) else []
    return {"status": "success", "data": next((r for r in rows if r.get("exchange") == "US"), None)}


@router.get("/instruments")
def search_us_instruments(search: str = Query("", min_length=0), limit: int = Query(50, ge=1, le=100)) -> Dict[str, Any]:
    needle = search.upper().strip()
    rows = _load_instruments()
    if needle:
        rows = [r for r in rows if needle in r["symbol"] or needle in r["name"].upper()]
    return {"status": "success", "count": len(rows[:limit]), "data": rows[:limit]}


@router.get("/quote/{security_id}")
def us_stock_quote(security_id: str) -> Any:
    body = _global_request("GET", "/v1/market/quotes/full", params={"security_ids": security_id})
    data = body.get("data", {}) if isinstance(body, dict) else {}
    quote = data.get(security_id)
    if not quote:
        raise HTTPException(status_code=404, detail=f"Quote not found for security_id {security_id}")
    return {"status": "success", "data": quote}


@router.get("/quotes/{mode}")
def us_stock_quotes(mode: str, security_ids: str = Query(..., min_length=1)) -> Any:
    if mode.lower() not in {"ltp", "full"}:
        raise HTTPException(status_code=400, detail="mode must be ltp or full")
    ids = [s.strip() for s in security_ids.split(",") if s.strip()]
    if not ids or len(ids) > 1000:
        raise HTTPException(status_code=400, detail="security_ids must contain 1 to 1000 IDs")
    body = _global_request("GET", f"/v1/market/quotes/{mode.lower()}",
                           params={"security_ids": ",".join(ids)})
    return body


@router.post("/order/place")
def place_us_stock_order(payload: PlaceUSStockOrder) -> Any:
    body = payload.model_dump(exclude_none=True)
    return _global_request("POST", "/v1/order/place", json=body)


@router.get("/orders")
def get_us_stock_orders(status: str = "all", symbol: Optional[str] = None,
                        txn_type: Optional[str] = None, order_type: Optional[str] = None,
                        sort: str = "desc", limit: int = Query(10, ge=1, le=10),
                        offset: int = Query(0, ge=0, le=10000)) -> Any:
    params: Dict[str, Any] = {"status": status, "sort": sort, "limit": limit, "offset": offset}
    if symbol:
        params["symbol"] = symbol
    if txn_type:
        params["txn_type"] = txn_type.upper()
    if order_type:
        params["order_type"] = order_type.upper()
    return _global_request("GET", "/v1/orders", params=params)


@router.get("/orders/{order_id}")
def get_us_stock_order(order_id: str) -> Any:
    return _global_request("GET", f"/v1/orders/{order_id}")


@router.post("/order/cancel")
def cancel_us_stock_order(order_id: str = Body(..., embed=True)) -> Any:
    return _global_request("POST", "/v1/order/cancel", json={"order_id": order_id})


@router.get("/portfolio")
def get_us_stock_portfolio(symbol: Optional[str] = None, is_active: Optional[bool] = None,
                           limit: int = Query(10, ge=1, le=10),
                           offset: int = Query(0, ge=0, le=10000)) -> Any:
    params: Dict[str, Any] = {"limit": limit, "offset": offset}
    if symbol:
        params["symbol"] = symbol.upper()
    if is_active is not None:
        params["is_active"] = str(is_active).lower()
    return _global_request("GET", "/v1/portfolio", params=params)


@router.get("/wallet")
def get_us_stock_wallet() -> Any:
    return _global_request("GET", "/v1/wallet")


@router.get("/profile")
def get_us_stock_profile() -> Any:
    return _global_request("GET", "/v1/user/profile")


@router.websocket("/ws/{security_id}")
async def us_stock_ticks(websocket: WebSocket, security_id: str):
    """
    Proxy INDMoney Global Stocks full-price ticks to the FastTrade web client.
    FastTrade auth is validated using the same ?token=<FastTrade JWT> mechanism.
    """
    await websocket.accept()
    try:
        authenticate_websocket(websocket)
        token = _access_token()
        upstream_url = f"{GLOBAL_WS_URL}?auth={quote(token, safe='')}"
        import websockets

        async with websockets.connect(upstream_url, ping_interval=20, ping_timeout=10) as upstream:
            await upstream.send(json.dumps({
                "action": "subscribe",
                "mode": "full",
                "instruments": [security_id],
            }))
            async for message in upstream:
                await websocket.send_text(message)
    except WebSocketDisconnect:
        return
    except Exception as exc:
        logger.warning("US stock tick proxy failed for %s: %s", security_id, exc)
        try:
            await websocket.send_json({"type": "error", "message": str(exc)})
        except Exception:
            pass
