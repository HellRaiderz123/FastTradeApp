"""
Options Chain Data API
Delegates to options_real which uses the active broker (INDMoney or Zerodha).
"""

from fastapi import APIRouter, HTTPException
from typing import Optional
import logging

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/options", tags=["options"])


@router.get("/chain/{symbol}")
async def get_option_chain(symbol: str, expiry: Optional[str] = None):
    """
    Real options chain with live LTP, OI, volume, IV, and Greeks.
    Uses INDMoney /market/option-chain (ACTIVE_BROKER=INDMONEY) or
    Zerodha NFO instruments (ACTIVE_BROKER=ZERODHA).
    """
    from app.api.routes.options_real import get_real_option_chain
    return await get_real_option_chain(symbol=symbol, expiry=expiry)


@router.get("/expiries/{symbol}")
async def get_expiries(symbol: str):
    """Real expiry dates from the active broker's instruments cache."""
    from app.api.routes.options_real import get_real_expiries
    return await get_real_expiries(symbol=symbol)
