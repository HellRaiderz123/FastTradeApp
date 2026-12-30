from app.db.session import SessionLocal
from app.db.repository import save_strategy_run
from app.db.models import StrategyRun
from app.core.broker.option_symbols import build_option_symbol
from app.core.market.expiry import get_current_weekly_expiry, get_next_weekly_expiry_from_kite
from sqlalchemy.orm import Session

from app.core.signals.signals import generate_signal

"""
engine.py
---------
Master orchestration engine for 15m Option Spread strategy.
This replaces the Streamlit implementation entirely.
"""

from typing import Dict, Any, Optional
import os

# Services
from app.services.market_data import (
    get_spot,
    pick_atm_strike,
    get_option_chain,
)

# Strategy modules
from app.core.strategies.option_spread_15m.context import build_market_context
from app.core.strategies.option_spread_15m.decision import decide_strategy
from app.core.strategies.option_spread_15m.strikes import compute_spread_strikes
from app.core.strategies.option_spread_15m.risk import (
    check_spread_risk,
    check_condor_risk,
    check_straddle_strangle_risk,
    check_butterfly_risk,
    check_ratio_backspread_risk,
    check_naked_option_risk,
)
from app.core.risk.risk_limits_config import get_risk_limits

def _sanitize_for_json(obj):
    """Recursively convert non-JSON-serializable types (date, datetime) to strings."""
    import datetime
    if isinstance(obj, (datetime.date, datetime.datetime)):
        return obj.isoformat()
    if isinstance(obj, dict):
        return {k: _sanitize_for_json(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_sanitize_for_json(i) for i in obj]
    return obj


def _log_strategy_run(result: dict, underlying: str) -> Optional[int]:
    """
    Persist strategy run to DB.
    Never raises (DB failure must not block engine).
    Returns StrategyRun if saved, else None.
    """
    db = SessionLocal()
    try:
        run = save_strategy_run(
            db=db,
            strategy=str(result.get("strategy") or "NO_TRADE"),
            underlying=str(underlying),
            approved=bool(result.get("approved")),
            reason=str(result.get("reason") or ""),
            risk_metrics=result.get("risk_metrics") or {},
            ticket=_sanitize_for_json(result.get("ticket")),
            signal=_sanitize_for_json(result.get("signal") or {}),
            context=_sanitize_for_json(result.get("context") or {}),
        )
        return run.id if run is not None else None

    except Exception as e:
        print("⚠️ DB log failed:", e)
        return None

    finally:
        db.close()

def run_option_spread(db: Session, payload: Dict[str, Any]) -> Dict[str, Any]:
    """
    MAIN ENTRY POINT for 15m option spread strategy.

    This function is what:
    - API
    - Mobile app
    - Scheduler
    will call.

    payload must contain:
        underlying
        interval
        use_ml
        min_confidence
        risk_mode
        lots
        capital
    """

    # =====================================================
    # 1️⃣ SIGNAL GENERATION (ML + TA)
    # =====================================================
    sig = generate_signal(
        db=db,
        symbol=payload["underlying"],
        use_ml=payload.get("use_ml", False),
        skip_chain_enrichment=bool(payload.get("skip_chain_enrichment")),
    )


    confidence = float(sig.get("confidence", 0.0))

    # =====================================================
    # 2️⃣ MARKET CONTEXT
    # =====================================================
    ctx = build_market_context(sig)

    # =====================================================
    # 3️⃣ STRATEGY DECISION
    # =====================================================
    strategy_mode, strategy_reason = decide_strategy(
        sig=sig,
        ctx=ctx,
        confidence=confidence,
        min_confidence=payload.get("min_confidence", 75),
    )

    # =====================================================
    # BACKTEST MODE: signal-only (no live Zerodha calls)
    # =====================================================
    backtest_mode = bool(payload.get("backtest")) or (os.getenv("BACKTEST_MODE") == "1")
    if backtest_mode:
        spot = float(payload.get("spot") or 0.0)
        result = {
            "strategy": strategy_mode,
            "approved": strategy_mode != "NO_TRADE",
            "reason": f"BACKTEST_MODE: {strategy_reason}",
            "signal": sig,
            "context": ctx,
            "spot": spot,
        }
        run_id = _log_strategy_run(result, payload.get("underlying") or "")
        if run_id:
            result["run_id"] = run_id
        return result

    # =====================================================
    # 4️⃣ MARKET DATA (FETCH FOR ALL CASES - for analysis)
    # =====================================================
    underlying = payload["underlying"]
    spot = get_spot(underlying)
    atm = pick_atm_strike(underlying, spot)

    # =====================================================
    # 5️⃣ STRIKE SELECTION (CALCULATE FOR ALL CASES)
    # =====================================================
    # Normalise risk_mode to title-case expected by compute_spread_strikes
    _raw_risk_mode = str(payload.get("risk_mode") or "Conservative")
    _risk_mode_map = {
        "CONSERVATIVE": "Conservative",
        "BALANCED": "Balanced",
        "AGGRESSIVE": "Aggressive",
    }
    _normalised_risk_mode = _risk_mode_map.get(_raw_risk_mode.upper(), _raw_risk_mode)

    strikes = compute_spread_strikes(
        underlying=underlying,
        spot=spot,
        atm=atm,
        risk_mode=_normalised_risk_mode,
        iv_regime=str(ctx.get("iv_regime") or "LOW"),
        recommendation=str(sig.get("recommendation") or "NO_TRADE"),
    )

    if strategy_mode == "NO_TRADE":
        result = {
            "strategy": "NO_TRADE",
            "approved": False,
            "reason": strategy_reason,
            "signal": sig,
            "context": ctx,
            "spot": spot,
            "atm": atm,
            "strike_meta": strikes.get("meta"),
        }

        run_id = _log_strategy_run(result, payload["underlying"])
        if run_id:
            result["run_id"] = run_id
        return result

    # Needed later for lot size
    chain = get_option_chain(underlying)
    
    # Enrich with live LTP — skip for suggestions (only leg strikes needed, not full chain)
    if not payload.get("skip_chain_enrichment"):
        from app.services.market_data import enrich_chain_with_live_oi
        chain = enrich_chain_with_live_oi(chain)
    
    # Get lot_size from chain, with fallback based on underlying
    if not chain.empty:
        lot_size = int(chain.iloc[0]["lot_size"])
    else:
        # Fallback to standard lot sizes
        lot_size_map = {
            "NIFTY": 65,
            "BANKNIFTY": 30,
            "FINNIFTY": 60,
            "MIDCPNIFTY": 120,
        }
        lot_size = lot_size_map.get(underlying, 50)
        import logging
        logging.getLogger(__name__).warning(
            f"⚠️  Option chain empty for {underlying}, using fallback lot size: {lot_size}"
        )


    # ============================
    # EXTRACT STRIKES BY STRATEGY TYPE
    # ============================
    if strategy_mode == "BULL_PUT":
        short_strike, long_strike = strikes["bull"]
        opt_type = "PE"
    elif strategy_mode == "BEAR_CALL":
        short_strike, long_strike = strikes["bear"]
        opt_type = "CE"
    elif strategy_mode == "IRON_CONDOR":
        short_put, long_put, short_call, long_call = strikes["condor"]
    elif strategy_mode == "SHORT_STRADDLE":
        straddle_call, straddle_put = strikes["straddle"]
    elif strategy_mode == "LONG_STRADDLE":
        straddle_call, straddle_put = strikes["straddle"]
    elif strategy_mode == "SHORT_STRANGLE":
        strangle_call, strangle_put = strikes["strangle"]
    elif strategy_mode == "LONG_STRANGLE":
        strangle_call, strangle_put = strikes["strangle"]
    elif strategy_mode == "BUTTERFLY_SPREAD":
        butterfly_lower, butterfly_middle, butterfly_upper = strikes["butterfly_call"]
    elif strategy_mode == "CALL_RATIO_BACKSPREAD":
        ratio_short, ratio_long_near, ratio_long_far = strikes["call_ratio_backspread"]
    elif strategy_mode == "PUT_RATIO_BACKSPREAD":
        ratio_short, ratio_long_near, ratio_long_far = strikes["put_ratio_backspread"]
    elif strategy_mode in ["LONG_CALL", "SCALP_CALL"]:
        naked_strike = strikes["long_call"] if strategy_mode == "LONG_CALL" else strikes["scalp_call"]
        opt_type = "CE"
    elif strategy_mode in ["LONG_PUT", "SCALP_PUT"]:
        naked_strike = strikes["long_put"] if strategy_mode == "LONG_PUT" else strikes["scalp_put"]
        opt_type = "PE"
    else:
        return {
            "strategy": strategy_mode,
            "approved": False,
            "reason": "Strategy not supported",
            "signal": sig,
            "context": ctx,
        }

    # =====================================================
    # 6️⃣ RISK CHECK (FINAL GATE)
    # =====================================================
    # Load DB-backed risk limits (env/profile fallback if DB unavailable)
    # Pass db session to load from same transaction context
    risk_config = get_risk_limits(db=db)
    
    capital = float(payload.get("capital", 0))
    lots = int(payload.get("lots", 1))
    iv_regime_str = str(ctx.get("iv_regime") or "LOW")

    # Route to appropriate risk check function
    if strategy_mode in ["BULL_PUT", "BEAR_CALL"]:
        ok, risk_reason, risk_metrics = check_spread_risk(
            short_strike=short_strike,
            long_strike=long_strike,
            spot=spot,
            capital=capital,
            lot_size=lot_size,
            lots=lots,
            iv_regime=iv_regime_str,
            risk_config=risk_config,
        )
    elif strategy_mode == "IRON_CONDOR":
        ok, risk_reason, risk_metrics = check_condor_risk(
            short_put=short_put,
            long_put=long_put,
            short_call=short_call,
            long_call=long_call,
            spot=spot,
            capital=capital,
            lot_size=lot_size,
            lots=lots,
            iv_regime=iv_regime_str,
            risk_config=risk_config,
        )
    elif strategy_mode in ["SHORT_STRADDLE", "LONG_STRADDLE"]:
        ok, risk_reason, risk_metrics = check_straddle_strangle_risk(
            call_strike=straddle_call,
            put_strike=straddle_put,
            spot=spot,
            capital=capital,
            lot_size=lot_size,
            lots=lots,
            iv_regime=iv_regime_str,
            is_short=(strategy_mode == "SHORT_STRADDLE"),
            risk_config=risk_config,
        )
    elif strategy_mode in ["SHORT_STRANGLE", "LONG_STRANGLE"]:
        ok, risk_reason, risk_metrics = check_straddle_strangle_risk(
            call_strike=strangle_call,
            put_strike=strangle_put,
            spot=spot,
            capital=capital,
            lot_size=lot_size,
            lots=lots,
            iv_regime=iv_regime_str,
            is_short=(strategy_mode == "SHORT_STRANGLE"),
            risk_config=risk_config,
        )
    elif strategy_mode == "BUTTERFLY_SPREAD":
        ok, risk_reason, risk_metrics = check_butterfly_risk(
            lower_strike=butterfly_lower,
            middle_strike=butterfly_middle,
            upper_strike=butterfly_upper,
            spot=spot,
            capital=capital,
            lot_size=lot_size,
            lots=lots,
            iv_regime=iv_regime_str,
            risk_config=risk_config,
        )
    elif strategy_mode == "CALL_RATIO_BACKSPREAD":
        ok, risk_reason, risk_metrics = check_ratio_backspread_risk(
            short_strike=ratio_short,
            long_strike_near=ratio_long_near,
            long_strike_far=ratio_long_far,
            spot=spot,
            capital=capital,
            lot_size=lot_size,
            lots=lots,
            iv_regime=iv_regime_str,
            is_call=True,
            risk_config=risk_config,
        )
    elif strategy_mode == "PUT_RATIO_BACKSPREAD":
        ok, risk_reason, risk_metrics = check_ratio_backspread_risk(
            short_strike=ratio_short,
            long_strike_near=ratio_long_near,
            long_strike_far=ratio_long_far,
            spot=spot,
            capital=capital,
            lot_size=lot_size,
            lots=lots,
            iv_regime=iv_regime_str,
            is_call=False,
            risk_config=risk_config,
        )
    elif strategy_mode in ["LONG_CALL", "LONG_PUT"]:
        ok, risk_reason, risk_metrics = check_naked_option_risk(
            strike=naked_strike,
            spot=spot,
            capital=capital,
            lot_size=lot_size,
            lots=lots,
            iv_regime=iv_regime_str,
            is_scalp=False,
            risk_config=risk_config,
        )
    elif strategy_mode in ["SCALP_CALL", "SCALP_PUT"]:
        ok, risk_reason, risk_metrics = check_naked_option_risk(
            strike=naked_strike,
            spot=spot,
            capital=capital,
            lot_size=lot_size,
            lots=lots,
            iv_regime=iv_regime_str,
            is_scalp=True,
            risk_config=risk_config,
        )
    else:
        # Unknown strategy
        ok = False
        risk_reason = f"No risk check defined for {strategy_mode}"
        risk_metrics = {}


    if not ok:
        result = {
            "strategy": strategy_mode,
            "approved": False,
            "reason": risk_reason,
            "risk_metrics": risk_metrics,
            "signal": sig,
            "context": ctx,
        }

        run_id = _log_strategy_run(result, payload["underlying"])
        if run_id:
            result["run_id"] = run_id
        return result




    # =====================================================
    # 7️⃣ BUILD TICKET (PAPER)
    # =====================================================
    expiry = get_next_weekly_expiry_from_kite(underlying)
    lots = int(payload.get("lots", 1))

    # ============================
    # CREDIT/DEBIT SPREADS
    # ============================
    if strategy_mode in ["BULL_PUT", "BEAR_CALL"]:
        ticket = {
            "strategy": strategy_mode,
            "underlying": underlying,
            "lot_size": lot_size,
            "lots": lots,
            "expiry": str(expiry),  # Add expiry for strategy creation
            "legs": [
                {
                    "side": "SELL",
                    "strike": short_strike,
                    "type": opt_type,
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=short_strike,
                        option_type=opt_type,
                    ),
                },
                {
                    "side": "BUY",
                    "strike": long_strike,
                    "type": opt_type,
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=long_strike,
                        option_type=opt_type,
                    ),
                },
            ],
        }
    
    # ============================
    # IRON CONDOR
    # ============================
    elif strategy_mode == "IRON_CONDOR":
        ticket = {
            "strategy": strategy_mode,
            "underlying": underlying,
            "lot_size": lot_size,
            "lots": lots,
            "expiry": str(expiry),  # Add expiry for strategy creation
            "legs": [
                {
                    "side": "SELL",
                    "strike": short_put,
                    "type": "PE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=short_put,
                        option_type="PE",
                    ),
                },
                {
                    "side": "BUY",
                    "strike": long_put,
                    "type": "PE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=long_put,
                        option_type="PE",
                    ),
                },
                {
                    "side": "SELL",
                    "strike": short_call,
                    "type": "CE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=short_call,
                        option_type="CE",
                    ),
                },
                {
                    "side": "BUY",
                    "strike": long_call,
                    "type": "CE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=long_call,
                        option_type="CE",
                    ),
                },
            ],
        }
    
    # ============================
    # SHORT STRADDLE
    # ============================
    elif strategy_mode == "SHORT_STRADDLE":
        ticket = {
            "strategy": strategy_mode,
            "underlying": underlying,
            "lot_size": lot_size,
            "lots": lots,
            "expiry": str(expiry),  # Add expiry for strategy creation
            "legs": [
                {
                    "side": "SELL",
                    "strike": straddle_call,
                    "type": "CE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=straddle_call,
                        option_type="CE",
                    ),
                },
                {
                    "side": "SELL",
                    "strike": straddle_put,
                    "type": "PE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=straddle_put,
                        option_type="PE",
                    ),
                },
            ],
        }
    
    # ============================
    # LONG STRADDLE
    # ============================
    elif strategy_mode == "LONG_STRADDLE":
        ticket = {
            "strategy": strategy_mode,
            "underlying": underlying,
            "lot_size": lot_size,
            "lots": lots,
            "expiry": str(expiry),  # Add expiry for strategy creation
            "legs": [
                {
                    "side": "BUY",
                    "strike": straddle_call,
                    "type": "CE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=straddle_call,
                        option_type="CE",
                    ),
                },
                {
                    "side": "BUY",
                    "strike": straddle_put,
                    "type": "PE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=straddle_put,
                        option_type="PE",
                    ),
                },
            ],
        }
    
    # ============================
    # SHORT STRANGLE
    # ============================
    elif strategy_mode == "SHORT_STRANGLE":
        ticket = {
            "strategy": strategy_mode,
            "underlying": underlying,
            "lot_size": lot_size,
            "lots": lots,
            "expiry": str(expiry),  # Add expiry for strategy creation
            "legs": [
                {
                    "side": "SELL",
                    "strike": strangle_call,
                    "type": "CE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=strangle_call,
                        option_type="CE",
                    ),
                },
                {
                    "side": "SELL",
                    "strike": strangle_put,
                    "type": "PE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=strangle_put,
                        option_type="PE",
                    ),
                },
            ],
        }
    
    # ============================
    # LONG STRANGLE
    # ============================
    elif strategy_mode == "LONG_STRANGLE":
        ticket = {
            "strategy": strategy_mode,
            "underlying": underlying,
            "lot_size": lot_size,
            "lots": lots,
            "expiry": str(expiry),  # Add expiry for strategy creation
            "legs": [
                {
                    "side": "BUY",
                    "strike": strangle_call,
                    "type": "CE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=strangle_call,
                        option_type="CE",
                    ),
                },
                {
                    "side": "BUY",
                    "strike": strangle_put,
                    "type": "PE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=strangle_put,
                        option_type="PE",
                    ),
                },
            ],
        }
    
    # ============================
    # BUTTERFLY SPREAD (CALL)
    # ============================
    elif strategy_mode == "BUTTERFLY_SPREAD":
        ticket = {
            "strategy": strategy_mode,
            "underlying": underlying,
            "lot_size": lot_size,
            "lots": lots,
            "expiry": str(expiry),  # Add expiry for strategy creation
            "legs": [
                {
                    "side": "BUY",
                    "strike": butterfly_lower,
                    "type": "CE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=butterfly_lower,
                        option_type="CE",
                    ),
                },
                {
                    "side": "SELL",
                    "strike": butterfly_middle,
                    "type": "CE",
                    "lots_multiplier": 2,
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=butterfly_middle,
                        option_type="CE",
                    ),
                },
                {
                    "side": "BUY",
                    "strike": butterfly_upper,
                    "type": "CE",
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=butterfly_upper,
                        option_type="CE",
                    ),
                },
            ],
        }
    
    # ============================
    # CALL RATIO BACKSPREAD (Sell 1, Buy 2)
    # ============================
    elif strategy_mode == "CALL_RATIO_BACKSPREAD":
        ticket = {
            "strategy": strategy_mode,
            "underlying": underlying,
            "lot_size": lot_size,
            "lots": lots,
            "expiry": str(expiry),
            "legs": [
                {
                    "side": "SELL",
                    "strike": ratio_short,
                    "type": "CE",
                    "lots_multiplier": 1,
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=ratio_short,
                        option_type="CE",
                    ),
                },
                {
                    "side": "BUY",
                    "strike": ratio_long_near,
                    "type": "CE",
                    "lots_multiplier": 2,
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=ratio_long_near,
                        option_type="CE",
                    ),
                },
                {
                    "side": "BUY",
                    "strike": ratio_long_far,
                    "type": "CE",
                    "lots_multiplier": 2,
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=ratio_long_far,
                        option_type="CE",
                    ),
                },
            ],
        }
    
    # ============================
    # PUT RATIO BACKSPREAD (Sell 1, Buy 2)
    # ============================
    elif strategy_mode == "PUT_RATIO_BACKSPREAD":
        ticket = {
            "strategy": strategy_mode,
            "underlying": underlying,
            "lot_size": lot_size,
            "lots": lots,
            "expiry": str(expiry),
            "legs": [
                {
                    "side": "SELL",
                    "strike": ratio_short,
                    "type": "PE",
                    "lots_multiplier": 1,
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=ratio_short,
                        option_type="PE",
                    ),
                },
                {
                    "side": "BUY",
                    "strike": ratio_long_near,
                    "type": "PE",
                    "lots_multiplier": 2,
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=ratio_long_near,
                        option_type="PE",
                    ),
                },
                {
                    "side": "BUY",
                    "strike": ratio_long_far,
                    "type": "PE",
                    "lots_multiplier": 2,
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=ratio_long_far,
                        option_type="PE",
                    ),
                },
            ],
        }
    
    # ============================
    # NAKED OPTION BUYS (LOW IV)
    # ============================
    elif strategy_mode in ["LONG_CALL", "LONG_PUT", "SCALP_CALL", "SCALP_PUT"]:
        ticket = {
            "strategy": strategy_mode,
            "underlying": underlying,
            "lot_size": lot_size,
            "lots": lots,
            "expiry": str(expiry),
            "legs": [
                {
                    "side": "BUY",
                    "strike": naked_strike,
                    "type": opt_type,
                    "symbol": build_option_symbol(
                        underlying=underlying,
                        expiry=expiry,
                        strike=naked_strike,
                        option_type=opt_type,
                    ),
                },
            ],
        }
    
    else:
        return {
            "strategy": strategy_mode,
            "approved": False,
            "reason": "Ticket builder not implemented for this strategy",
            "signal": sig,
            "context": ctx,
        }

    # =====================================================
    # 8️⃣ P&L + SL/TP CALCULATION
    # =====================================================
    ctx["expiry"] = expiry

    # Build LTP lookup from chain: (strike, option_type) -> ltp
    ltp_map: dict = {}
    try:
        for row in chain.itertuples():
            ltp_map[(int(row.strike), row.option_type)] = float(row.ltp or 0)
    except Exception:
        pass

    # Enrich each leg with ltp, qty, and leg_pnl_if_expired_worthless
    net_premium = 0.0
    for leg in ticket["legs"]:
        m = leg.get("lots_multiplier", 1) or 1
        leg_qty = lot_size * lots * m
        ltp = ltp_map.get((leg["strike"], leg["type"]), 0.0)
        leg["ltp"] = round(ltp, 2)
        leg["qty"] = leg_qty
        # leg_premium: positive = credit received, negative = debit paid
        if leg["side"] == "SELL":
            leg["leg_premium"] = round(ltp * leg_qty, 2)
            net_premium += ltp * leg_qty
        else:
            leg["leg_premium"] = round(-ltp * leg_qty, 2)
            net_premium -= ltp * leg_qty

    net_premium = round(net_premium, 2)
    ticket["total_qty"] = lot_size * lots  # base qty (1 lot = lot_size shares)

    # max_loss from risk check (spread width * qty), max_profit = net credit collected
    max_loss_inr = round(float(risk_metrics.get("max_loss", 0.0)), 2)
    max_profit_inr = round(net_premium, 2) if net_premium > 0 else 0.0

    # SL = 100% of net premium collected (double the credit = exit)
    # TP = 50% of net premium collected (standard theta decay target)
    sl_inr = round(net_premium * 1.0, 2) if net_premium > 0 else max_loss_inr
    tp_inr = round(net_premium * 0.5, 2) if net_premium > 0 else 0.0

    # Per-lot equivalents for display
    sl_per_lot = round(sl_inr / lots, 2) if lots > 0 else sl_inr
    tp_per_lot = round(tp_inr / lots, 2) if lots > 0 else tp_inr

    result = {
        "strategy": strategy_mode,
        "approved": True,
        "reason": strategy_reason,
        "ticket": ticket,
        "risk_metrics": risk_metrics,
        "signal": sig,
        "context": ctx,
        "spot": spot,
        "atm": atm,
        "strike_meta": strikes["meta"],
        "expiry": expiry,
        "lot_size": lot_size,
        "lots": lots,
        "net_premium": net_premium,
        "max_profit_inr": max_profit_inr,
        "max_loss_inr": max_loss_inr,
        "sl_inr": sl_inr,
        "tp_inr": tp_inr,
        "sl_per_lot": sl_per_lot,
        "tp_per_lot": tp_per_lot,
    }

    run_id = _log_strategy_run(result, payload["underlying"])
    if run_id:
        result["run_id"] = run_id
    return result


# =====================================================
# STRATEGY CLASS (for registry)
# =====================================================

class OptionSpread15m:
    """Option Spread 15m Strategy - multi-strategy compatible"""
    
    def run(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """
        Execute strategy.
        
        Args:
            context: {
                underlying: str,
                parameters: Dict,
                config_id: int (optional),
                candle_history: List[Dict] (optional, for backtest)
            }
        
        Returns:
            Strategy execution result
        """
        candle = context.get("candle") or {}
        spot = candle.get("close") if isinstance(candle, dict) else None
        candle_history = context.get("candle_history")

        # Fast path for backtests: use in-memory candle history (no DB)
        if candle_history and spot is not None:
            return self._run_backtest_fast(context, candle_history, spot)

        db = SessionLocal()
        try:
            underlying = context.get("backtest_symbol") or context.get("underlying")

            payload = {
                "underlying": underlying,
                "interval": "15minute",
                "use_ml": context.get("parameters", {}).get("use_ml", False),
                "min_confidence": context.get("parameters", {}).get("min_confidence", 75),
                "risk_mode": context.get("parameters", {}).get("risk_mode", "Conservative"),
                "lots": context.get("parameters", {}).get("lots", 1),
                "capital": context.get("parameters", {}).get("capital", 100000),
                "backtest": True if spot is not None else False,
                "spot": float(spot) if spot is not None else None,
            }
            
            return run_option_spread(db, payload)
        
        finally:
            db.close()

    def _run_backtest_fast(self, context: Dict[str, Any], candle_history: list, spot: float) -> Dict[str, Any]:
        """In-memory backtest signal generation — no DB needed, ~100x faster."""
        from app.core.signals.signals import generate_signal_from_candles

        params = context.get("parameters", {}) if isinstance(context.get("parameters"), dict) else {}
        latest_candle = candle_history[-1] if candle_history else {}

        india_vix = latest_candle.get("india_vix", params.get("backtest_india_vix"))
        vix_rank = latest_candle.get("vix_rank", params.get("backtest_vix_rank"))
        iv_regime = latest_candle.get("iv_regime", params.get("backtest_iv_regime"))

        try:
            india_vix = float(india_vix) if india_vix is not None else None
        except (TypeError, ValueError):
            india_vix = None
        try:
            vix_rank = float(vix_rank) if vix_rank is not None else None
        except (TypeError, ValueError):
            vix_rank = None
        if iv_regime is not None:
            iv_regime = str(iv_regime).upper().strip()
            if iv_regime not in {"LOW", "NORMAL", "HIGH"}:
                iv_regime = None

        sig = generate_signal_from_candles(
            candles=candle_history,
            india_vix=india_vix,
            vix_rank=vix_rank,
            iv_regime=iv_regime,
        )
        confidence = float(sig.get("confidence", 0.0))
        ctx = build_market_context(sig)

        min_confidence = context.get("parameters", {}).get("min_confidence", 75)
        strategy_mode, strategy_reason = decide_strategy(
            sig=sig,
            ctx=ctx,
            confidence=confidence,
            min_confidence=min_confidence,
        )

        return {
            "strategy": strategy_mode,
            "approved": strategy_mode != "NO_TRADE",
            "reason": f"BACKTEST_FAST: {strategy_reason}",
            "signal": sig,
            "context": ctx,
            "spot": spot,
            "confidence": confidence,
            "quality_score": sig.get("quality_score", 0),
        }

