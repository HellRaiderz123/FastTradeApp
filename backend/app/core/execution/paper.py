from datetime import datetime
import os
from typing import Dict, Any

from app.core.execution.base import ExecutionAdapter, get_ticket
from app.core.market.ltp import get_ltp
from app.core.utils.time import now_ist


class PaperExecutionAdapter(ExecutionAdapter):
    """
    Simulates execution using live LTP.
    """

    @staticmethod
    def _resolve_leg_qty(leg: Dict[str, Any], ticket_qty: int) -> int:
        raw = leg.get("qty", leg.get("quantity"))
        if raw is None:
            return max(1, int(ticket_qty))
        try:
            value = int(raw)
        except Exception:
            return max(1, int(ticket_qty))
        if value <= 0:
            return max(1, int(ticket_qty))
        # If leg qty already equals ticket_qty, it's the total — don't multiply again.
        # Only multiply when leg qty looks like a lot count (< ticket_qty), which
        # happens for options where lot_size > 1 and qty stores lots not shares.
        if value < ticket_qty and ticket_qty > 1:
            return value * ticket_qty
        return value

    @staticmethod
    def _effective_leg_qty(leg: Dict[str, Any], ticket_qty: int) -> int:
        """Resolve base leg quantity and apply lots_multiplier exactly once."""
        multiplier = max(1, int(leg.get("lots_multiplier", 1) or 1))
        raw = leg.get("qty", leg.get("quantity"))
        if raw is None:
            return max(1, int(ticket_qty)) * multiplier
        try:
            value = int(raw)
        except Exception:
            value = max(1, int(ticket_qty))
        if value <= 0:
            value = max(1, int(ticket_qty))
        if value < ticket_qty and ticket_qty > 1:
            base = value * ticket_qty
        else:
            base = value
        if multiplier > 1 and value == ticket_qty * multiplier:
            return value
        return max(1, int(base)) * multiplier

    def estimate_margin_required(self, intent, entry_credit_total: float | None = None) -> float:
        """
        Fetch real margin from the active broker's margin API.
        Falls back to spread-width estimate if broker API is unavailable.
        """
        from app.core.broker.registry import get_active_broker
        broker = get_active_broker()

        # --- INDMoney: official single-order /margin API ---
        if broker == "INDMONEY":
            try:
                from app.core.broker.indmoney.client import get_indmoney_client
                from app.core.broker.indmoney.instruments import get_indmoney_instruments_resolver
                
                client = get_indmoney_client()
                resolver = get_indmoney_instruments_resolver(client)
                ticket = get_ticket(intent)
                lot_size = int(ticket.get("lot_size", 1))
                lots = int(ticket.get("lots", 1))
                qty = lot_size * lots
                legs = ticket.get("legs", [])
                has_hedged_spread = any(
                    str(a.get("side", "")).upper() == "SELL"
                    and str(a.get("type", "")).upper() in {"CE", "PE"}
                    and any(
                        str(b.get("side", "")).upper() == "BUY"
                        and str(b.get("type", "")).upper() == str(a.get("type", "")).upper()
                        for b in legs
                    )
                    for a in legs
                )
                if has_hedged_spread:
                    raise ValueError("INDstocks /margin does not calculate spread baskets")

                broker_margin = 0.0
                for leg in ticket.get("legs", []):
                    sym = leg.get("symbol", "")
                    sec_id = resolver.resolve_security_id(sym)
                    if not sec_id:
                        import re as _re
                        m = _re.search(r'_(\d+)$', sym.strip())
                        sec_id = m.group(1) if m else sym
                    
                    leg_multiplier = int(leg.get("lots_multiplier", 1) or 1)
                    leg_qty = qty * leg_multiplier
                    side = str(leg.get("side", "BUY")).upper()
                    live_price = leg.get("ltp") or leg.get("price") or leg.get("premium") or 0
                    resp = client.get_margin({
                        "segment": "DERIVATIVE",
                        "exchange": "NSE",
                        "securityID": sec_id,
                        "txnType": side,
                        "quantity": str(leg_qty),
                        "price": str(live_price or 0),
                        "product": "MARGIN",
                    })
                    data = resp.get("data") if isinstance(resp.get("data"), dict) else resp
                    margin_val = data.get("total_margin") or data.get("margin_required") or data.get("total")
                    if margin_val:
                        broker_margin += float(margin_val)
                if broker_margin > 0:
                    return round(broker_margin, 2)
            except Exception as e:
                import logging
                logging.getLogger(__name__).debug("INDMoney margin API failed: %s", e)
                pass

        # --- Zerodha: call basket margin API ---
        if broker == "ZERODHA":
            try:
                from app.core.broker.zerodha.client import get_kite_client
                from app.core.execution.zerodha import ZerodhaExecutionAdapter
                kite = get_kite_client()
                margin = ZerodhaExecutionAdapter(kite_client=kite, dry_run=True).calculate_margin_required(intent)
                if margin and float(margin) > 0:
                    return round(float(margin), 2)
            except Exception:
                pass

        # --- Fallback: spread-width estimate ---
        try:
            ticket = get_ticket(intent)
            qty = int(ticket.get("lot_size", 1)) * int(ticket.get("lots", 1))
            lots = int(ticket.get("lots", 1))
            entry_value = abs(float(
                entry_credit_total
                if entry_credit_total is not None
                else getattr(intent, "entry_credit", 0.0) or 0.0
            ))
            short_count = 0
            side_widths: list[float] = []

            for opt_type in ("CE", "PE"):
                sells: list[float] = []
                buys: list[float] = []
                for leg in ticket.get("legs", []):
                    if str(leg.get("type", "")).upper() != opt_type:
                        continue
                    strike = float(leg.get("strike", 0) or 0)
                    if strike <= 0:
                        continue
                    side = str(leg.get("side", "")).upper()
                    if side == "SELL":
                        short_count += 1
                        sells.append(strike)
                    elif side == "BUY":
                        buys.append(strike)

                protected_risk = 0.0
                for sell_strike in sells:
                    hedges = [b for b in buys if b >= sell_strike] if opt_type == "CE" else [b for b in buys if b <= sell_strike]
                    if hedges:
                        width = min(abs(h - sell_strike) for h in hedges)
                        # SEBI requires full spread-width margin for short spreads.
                        # Multiply by lot_size separately (qty already = lot_size * lots).
                        protected_risk += width * qty
                if protected_risk > 0:
                    side_widths.append(protected_risk)

            if side_widths:
                width_risk = max(side_widths) if len(side_widths) >= 2 else sum(side_widths)
                try:
                    broker_approx_per_lot = float(
                        os.getenv("INDMONEY_SPREAD_MARGIN_PER_LOT", "50000")
                    )
                except (TypeError, ValueError):
                    broker_approx_per_lot = 50000.0
                broker_approx = max(1, lots) * max(0.0, broker_approx_per_lot)
                return round(max(broker_approx, float(width_risk), entry_value), 2)

            if short_count > 0:
                # Naked short: use strike notional as a conservative fallback.
                short_strikes = [
                    float(leg.get("strike", 0) or 0)
                    for leg in ticket.get("legs", [])
                    if str(leg.get("side", "")).upper() == "SELL"
                    and float(leg.get("strike", 0) or 0) > 0
                ]
                notional = max(short_strikes, default=0.0) * qty
                naked_estimate = notional * 0.15
                return round(max(naked_estimate, entry_value), 2)

            return round(entry_value, 2)
        except Exception:
            return round(abs(float(entry_credit_total or 0.0)), 2)

    def execute(self, intent):
        ticket = get_ticket(intent)
        ticket_qty = int(ticket.get("lot_size", 1)) * int(ticket.get("lots", 1))

        # 1️⃣ Build symbol list (prefer stored symbol if exists)
        symbols = []
        for leg in ticket["legs"]:
            symbol = leg.get("symbol") or f'{leg["strike"]}{leg["type"]}'
            leg["symbol"] = symbol          # 🔐 normalize once
            symbols.append(symbol)

        # 2️⃣ Fetch LTP
        ltp_map = get_ltp(symbols)

        entry_credit = 0.0

        # 3️⃣ 🔥 STORE EXECUTED PRICE PER LEG (CRITICAL)
        # For INDMoney option symbols missing from instruments cache, retry once with a forced
        # cache refresh before falling back to 0 (avoids blocking paper execution entirely).
        from app.core.market.provider import is_indstocks
        _indstocks = is_indstocks()
        _missing_options = [
            leg["symbol"] for leg in ticket["legs"]
            if ltp_map.get(leg["symbol"]) is None
            and _indstocks
            and leg["symbol"].upper().endswith(("CE", "PE"))
        ]
        if _missing_options:
            # Force instruments cache refresh and retry LTP for missing option symbols
            try:
                from app.core.broker.indstocks.market_data import _refresh_instruments_cache
                _refresh_instruments_cache()
                retry_map = get_ltp(_missing_options)
                ltp_map.update(retry_map)
            except Exception:
                pass

        for leg in ticket["legs"]:
            symbol = leg["symbol"]
            price = ltp_map.get(symbol)
            if price is None or price == 0.0:
                if _indstocks and symbol.upper().endswith(("CE", "PE")):
                    import logging as _log
                    _log.getLogger(__name__).warning(
                        "LTP not found for option symbol '%s' in INDMoney instruments cache (source=fno). "
                        "Using 0 as fallback price. Ensure INDMONEY_ACCESS_TOKEN is valid.",
                        symbol,
                    )
                    price = 0.0
                else:
                    raise ValueError(f"LTP not found for symbol: {symbol}")

            leg["price"] = price            # ✅ THIS LINE FIXES EVERYTHING
            leg_qty = self._effective_leg_qty(leg, ticket_qty)
            leg["qty"] = leg_qty

            if leg["side"] == "SELL":
                entry_credit += price * leg_qty
            else:
                entry_credit -= price * leg_qty

        entry_credit_total = round(entry_credit, 2)
        margin_required = self.estimate_margin_required(intent, entry_credit_total)

        # 4️⃣ Return execution snapshot
        return {
            "filled_at": now_ist().isoformat(),
            "entry_credit": entry_credit_total,
            "margin_required": margin_required,
            "ltp_used": ltp_map,
            "mode": "PAPER",
        }


    def mtm(self, intent) -> float:
        """
        Unrealized PnL for paper trades. Writes leg_pnl + ltp back into ticket legs.
        """
        ticket = get_ticket(intent)
        ticket_qty = int(ticket.get("lot_size", 1)) * int(ticket.get("lots", 1))

        symbols = [leg.get("symbol") or f'{leg["strike"]}{leg["type"]}' for leg in ticket["legs"]]
        ltp_map = get_ltp(symbols)

        pnl = 0.0
        for leg in ticket["legs"]:
            symbol = leg.get("symbol") or f'{leg["strike"]}{leg["type"]}'
            raw_current = ltp_map.get(symbol)
            # Reject 0 and negative LTP — brokers send 0 for "no trade yet".
            # A zero current price would produce a phantom P&L spike (entry × qty).
            try:
                current = float(raw_current) if raw_current is not None else None
            except (TypeError, ValueError):
                current = None
            if current is None or current <= 0:
                continue
            entry = leg.get("price") if leg.get("price") is not None else leg.get("premium")
            if entry is None:
                continue
            # If entry was stored as 0 (LTP unavailable at execution), backfill it now
            if float(entry) == 0.0:
                leg["price"] = round(current, 2)
                entry = current
            m = int(leg.get("lots_multiplier", 1) or 1)
            leg_qty = self._effective_leg_qty(leg, ticket_qty)
            side = (leg.get("side") or leg.get("action") or "").upper()
            sign = 1.0 if side == "SELL" else -1.0
            leg_pnl = (float(entry) - float(current)) * sign * leg_qty
            leg["ltp"] = round(float(current), 2)
            leg["leg_pnl"] = round(leg_pnl, 2)
            pnl += leg_pnl

        # Persist updated leg data back into ticket
        intent.ticket = ticket
        return round(pnl, 2)

    def exit(self, intent):
        ticket = get_ticket(intent)
        ticket_qty = int(ticket.get("lot_size", 1)) * int(ticket.get("lots", 1))
        symbols = [leg["symbol"] for leg in ticket["legs"]]

        ltp_map = get_ltp(symbols)

        from app.core.market.provider import is_indstocks
        _indstocks = is_indstocks()
        _missing = [
            s for s in symbols
            if ltp_map.get(s) is None and _indstocks and s.upper().endswith(("CE", "PE"))
        ]
        if _missing:
            try:
                from app.core.broker.indstocks.market_data import _refresh_instruments_cache
                _refresh_instruments_cache()
                ltp_map.update(get_ltp(_missing))
            except Exception:
                pass

        import logging as _log
        _logger = _log.getLogger(__name__)

        exit_cost = 0.0
        for leg in ticket["legs"]:
            symbol = leg.get("symbol") or leg.get("tradingsymbol", "")
            price = ltp_map.get(symbol)
            if price is None or float(price) <= 0:
                if _indstocks and symbol.upper().endswith(("CE", "PE")):
                    _logger.warning(
                        "Exit LTP not found for option symbol '%s' — using entry price as fallback.",
                        symbol,
                    )
                    price = float(leg.get("price") or leg.get("premium") or 0.0)
                else:
                    raise ValueError(f"LTP not found for symbol: {symbol}")
            leg_qty = self._effective_leg_qty(leg, ticket_qty)
            side = (leg.get("side") or leg.get("action") or "").upper()
            if side == "SELL":
                exit_cost += price * leg_qty
            else:
                exit_cost -= price * leg_qty

        # Calculate final P&L
        entry_credit_total = float(intent.entry_credit or 0.0)
        exit_cost_total = exit_cost
        final_pnl = round(entry_credit_total - exit_cost_total, 2)

        return {
            "mode": "PAPER",
            "exit_cost": exit_cost_total,
            "final_pnl": final_pnl,
            "closed_at": now_ist().isoformat(),
        }
    