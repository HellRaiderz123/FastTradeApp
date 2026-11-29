from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session
from pydantic import BaseModel
from datetime import datetime, timedelta, date
from collections import defaultdict
import json
import logging
import os
import re
import httpx

from app.db.session import SessionLocal
from app.db.models_intent import ExecutionIntent
from app.db.models_condition_strategy import ConditionStrategy, ConditionStrategyBacktest
from app.db.models_scanner_signal import ScannerSignalHistory
from app.db.models_watchlist import Watchlist
from app.db.models_finance import (
    FinanceTransaction, Budget, SavingsGoal, BillReminder, RecurringTransaction
)
from app.db.models_trade_costs import TradeCost
from app.db.models_wealth import WealthAsset, MFFolio, WealthSnapshot, WealthTransaction
from app.db import finance_repo
from app.api.schemas.finance import (
    BudgetCreate, SavingsGoalCreate, BillReminderCreate, FinanceTransactionCreate
)
from app.services.llm_service import get_model_candidates, request_chat_completion
from app.db.models_ai_memory import AIConversationMemory

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/ai-chat", tags=["AI Chat"])

INTERNAL_API_BASE = os.getenv("INTERNAL_API_BASE", "http://localhost:8000").rstrip("/")


def _get_internal_auth_headers(auth_token: str | None = None) -> dict[str, str]:
    token = auth_token
    if not token:
        try:
            from app.core.auth import create_access_token
            token = create_access_token("internal_ai_chat")["access_token"]
        except Exception as ex:
            logger.warning("Could not generate internal auth token: %s", ex)
            token = None
    if token:
        return {"Authorization": f"Bearer {token}"}
    return {}

# ── LLM provider config ────────────────────────────────────────────────────
# Default: Groq (free, fast — get key at console.groq.com)
# Fallback: OpenAI-compatible endpoint (set LLM_BASE_URL + LLM_API_KEY)
# If no key is configured the AI screen shows a friendly setup message.
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "groq")   # groq | openai | custom
LLM_API_KEY  = os.getenv("LLM_API_KEY") or os.getenv("GROQ_API_KEY") or os.getenv("OPENAI_API_KEY") or ""
LLM_MODEL    = os.getenv("LLM_MODEL", "llama-3.1-8b-instant")  # fast Groq default
_LLM_BASE: dict[str, str] = {
    "groq":   "https://api.groq.com/openai/v1",
    "openai": "https://api.openai.com/v1",
}
LLM_BASE_URL = os.getenv("LLM_BASE_URL") or _LLM_BASE.get(LLM_PROVIDER, _LLM_BASE["groq"])


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "y", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return int(raw)
    except Exception:
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except Exception:
        return default


def _as_bool(val, default: bool = False) -> bool:
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return val != 0
    if isinstance(val, str):
        return val.strip().lower() in {"1", "true", "yes", "y", "on"}
    return default


def _preferred_tool_choice(message: str, history: list | None = None):
    """Return the tool_choice value for the first LLM round.

    Forcing a specific tool for clearly-intent messages reduces round trips
    and avoids the LLM stalling without a tool call on unambiguous requests.
    """
    normalized = " ".join(str(message or "").lower().split())

    # Stock deep-dive: "tell me about X", "what's happening with X", "analyse X"
    if re.search(
        r"\b(tell me about|what.{0,10}(about|happening with|going on with)|analyse|analyze|deep.?dive|overview of|brief on|research)\b",
        normalized,
    ):
        return {"type": "function", "function": {"name": "get_stock_quote"}}

    # Market data / price lookup
    if re.search(
        r"\b(price|ltp|quote|trading at|current price|what is .{0,20} at|how much is)\b",
        normalized,
    ):
        return {"type": "function", "function": {"name": "get_stock_quote"}}

    # Portfolio overview
    if re.search(
        r"\b(portfolio|my positions|open trades|total p&?l|how much (am i|have i) (up|down|made|lost))\b",
        normalized,
    ):
        return {"type": "function", "function": {"name": "get_portfolio_summary"}}

    # Market sentiment
    if re.search(
        r"\b(market (sentiment|outlook|mood|bias)|nifty (prediction|direction|today)|bullish|bearish|vix|pcr)\b",
        normalized,
    ):
        return {"type": "function", "function": {"name": "get_market_sentiment"}}

    # News
    if re.search(
        r"\b(news|headlines|latest|today.*news|market update|geopolit)\b",
        normalized,
    ):
        return {"type": "function", "function": {"name": "get_market_news_summary"}}

    # Orders placed today
    if re.search(
        r"\b(orders? today|what did i (buy|sell|order) today|today.*orders?|my orders?)\b",
        normalized,
    ):
        return {"type": "function", "function": {"name": "get_orders_today"}}

    # Trade journal / review
    if re.search(
        r"\b(journal|review.*trades?|trade.*review|win rate|performance|coaching)\b",
        normalized,
    ):
        return {"type": "function", "function": {"name": "review_trade_journal"}}

    # NSE news → watchlist (must come before generic NSE actions check)
    if re.search(
        r"\b(add|put|save|move).{0,30}\b(nse|corporate|news|filing|announcement).{0,30}\b(watchlist|watch list)\b",
        normalized,
    ) or re.search(
        r"\b(nse|corporate).{0,20}\b(news|filing|announcement).{0,20}\b(add|watchlist|watch list)\b",
        normalized,
    ):
        return {"type": "function", "function": {"name": "add_nse_news_to_watchlist"}}

    # NSE actions / corporate filings
    if re.search(
        r"\b(nse|corporate action|dividend|bonus|split|board meeting|announcement|insider|sast|promoter|filing|ex.?date|record date)\b",
        normalized,
    ):
        return {"type": "function", "function": {"name": "get_nse_actions"}}

    return "auto"


def _normalize_voice_answer(text: str) -> str:
    cleaned = str(text or "")
    cleaned = re.sub(r"[*_`#]+", "", cleaned)
    cleaned = re.sub(r"\n\s*[-•]\s*", "; ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _normalize_trade_symbol(raw_symbol: str) -> str:
    symbol = str(raw_symbol or "").upper().strip()
    symbol = re.sub(r"^(?:NSE|BSE)\s*[:\-]\s*", "", symbol)
    symbol = re.sub(r"\s+", "", symbol)
    symbol = re.sub(r"^[^A-Z0-9]+", "", symbol)
    symbol = re.sub(r"[^A-Z0-9&-]+$", "", symbol)
    return symbol


def _extract_direct_ai_action(message: str):
    text = str(message or "").strip()
    normalized = " ".join(text.lower().split())
    if not normalized:
        return None

    geopolitical_match = re.search(
        r"\b(iran|israel|gaza|ukraine|russia|china|taiwan|middle\s+east|war|conflict|missile|ceasefire|sanctions?)\b",
        normalized,
        flags=re.IGNORECASE,
    )
    if geopolitical_match and re.search(r"\b(news|update|updates|latest|today|happening|status|brief|summary|war|conflict)\b", normalized, flags=re.IGNORECASE):
        return "get_market_news_summary", {"limit": 12, "keyword": geopolitical_match.group(1)}

    if re.search(r"\b(today'?s?|latest|market)\s+news\b|\bnews\s+(today|now)\b|\b(headlines?|updates?)\b", normalized, flags=re.IGNORECASE):
        topic_match = re.search(r"(?:news|update|headlines?)\s+(?:on|about)\s+([a-z0-9\s\-]{2,40})", normalized, flags=re.IGNORECASE)
        args = {"limit": 8}
        if topic_match:
            args["keyword"] = topic_match.group(1).strip()
        return "get_market_news_summary", args

    if re.search(r"\b(scanner|signals?)\b.*\b(this week|weekly|last 7 days|past week)\b", normalized, flags=re.IGNORECASE):
        return "get_recent_scanner_signals", {"days": 7}

    if re.search(r"\b(brokerage|charges|stt|costs?)\b", normalized, flags=re.IGNORECASE):
        days_match = re.search(r"\b(last|past)\s+(\d{1,3})\s+days\b", normalized)
        days = int(days_match.group(2)) if days_match else 30
        return "get_trade_cost_summary", {"days": max(1, min(days, 365))}

    generic_close_match = re.search(
        r"(?:close|exit|square\s*off)(?:\s+my|\s+the)?\s+(?:(current|latest|open|active)\s+)?(?:position|postion|trade)\b",
        normalized,
        flags=re.IGNORECASE,
    )
    if generic_close_match:
        return "close_position", {"reference": (generic_close_match.group(1) or "current").lower()}

    close_match = re.search(
        r"(?:close|exit|square\s*off)(?:\s+my|\s+the)?(?:\s+(?:position|postion|trade)(?:\s+in)?)?\s+([A-Za-z][A-Za-z0-9&.-]+)",
        text,
        flags=re.IGNORECASE,
    )
    if close_match:
        candidate = close_match.group(1).upper()
        if candidate.lower() in {"current", "latest", "open", "active", "position", "postion", "trade"}:
            return "close_position", {"reference": "current"}
        return "close_position", {"underlying": candidate}

    number_words = {
        "one": 1,
        "two": 2,
        "three": 3,
        "four": 4,
        "five": 5,
        "six": 6,
        "seven": 7,
        "eight": 8,
        "nine": 9,
        "ten": 10,
        "eleven": 11,
        "twelve": 12,
        "thirteen": 13,
        "fourteen": 14,
        "fifteen": 15,
        "sixteen": 16,
        "seventeen": 17,
        "eighteen": 18,
        "nineteen": 19,
        "twenty": 20,
    }

    # Prefer explicit quantity + share/qty phrasing so text like
    # "buy one share of TCS" does not mis-detect "ONE" as symbol.
    trade_match = re.search(
        r"\b(buy|sell)\b\s+(\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty)\s*(?:share|shares|qty|quantity|lot|lots)\s*(?:of\s+)?([A-Za-z][A-Za-z0-9&.-]+)",
        text,
        flags=re.IGNORECASE,
    )
    if not trade_match:
        # Fallback for compact forms like "buy TCS" or "sell 2 TCS"
        trade_match = re.search(
            r"\b(buy|sell)\b\s*(?:(\d+)\s*)?(?:of\s+)?([A-Za-z][A-Za-z0-9&.-]+)",
            text,
            flags=re.IGNORECASE,
        )
    if trade_match:
        action = trade_match.group(1).upper()
        qty_raw = str(trade_match.group(2) or "1").strip().lower()
        quantity = int(qty_raw) if qty_raw.isdigit() else int(number_words.get(qty_raw, 1))
        symbol = _normalize_trade_symbol(trade_match.group(3))

        if not symbol:
            return None

        # Ignore accidental symbol captures from confirmation words.
        if symbol in {"YES", "NO", "CONFIRM", "PLACE", "NOW", "EXECUTE"}:
            return None

        product = "MIS" if re.search(r"\bmis\b", normalized) else "NRML" if re.search(r"\bnrml\b", normalized) else "CNC"
        price_match = re.search(r"(?:limit(?:\s+price)?|at)\s*₹?\s*(\d+(?:\.\d+)?)", normalized)
        use_market = "market" in normalized or not price_match
        order_type = "MARKET" if use_market else "LIMIT"
        price = None if use_market else float(price_match.group(1))
        dry_run = any(term in normalized for term in ("dry run", "paper trade", "paper only", "simulate"))
        confirmed = any(term in normalized for term in ("confirm", "place now", "execute now", "confirm and place"))
        return "place_trade", {
            "symbol": symbol,
            "action": action,
            "quantity": quantity,
            "product": product,
            "order_type": order_type,
            "exchange": "NSE",
            "price": price,
            "dry_run": dry_run,
            "confirmed": confirmed,
        }

    return None


def _summarize_direct_action(tool_name: str, result: dict, voice_mode: bool = False) -> str:
    if not result.get("success"):
        text = result.get("error") or "Action failed."
        return _normalize_voice_answer(text) if voice_mode else text

    if tool_name == "get_market_news_summary":
        headlines = result.get("headlines") or []
        topic = (result.get("query_topic") or "").strip()
        if not headlines:
            if topic:
                text = f"I could not find fresh headlines matching '{topic}' in current feeds."
            else:
                text = "No fresh market headlines are available right now."
            return _normalize_voice_answer(text) if voice_mode else text

        top_titles = [str(h.get("title") or "").strip() for h in headlines[:3] if isinstance(h, dict)]
        top_titles = [t for t in top_titles if t]
        if topic:
            prefix = f"Latest headlines related to {topic}: "
        else:
            prefix = "Latest market headlines: "
        text = prefix + " | ".join(top_titles)
        return _normalize_voice_answer(text) if voice_mode else text

    if result.get("requires_confirmation"):
        preview = result.get("order_preview") or result.get("confirmation_preview") or {}
        if preview.get("trade_action"):
            text = (
                f"Order ready: {preview.get('trade_action')} {preview.get('quantity')} {preview.get('symbol')} "
                f"as a {preview.get('order_type')} {preview.get('product')} order on {preview.get('exchange')}. "
                "Please confirm to execute."
            )
        else:
            target = preview.get("symbol") or preview.get("name") or "item"
            text = f"Confirmation needed for {result.get('action', 'action').replace('_', ' ')} on {target}."
        return _normalize_voice_answer(text) if voice_mode else text

    if result.get("action") == "placed_trade":
        text = (
            f"Order placed: {result.get('trade_action')} {result.get('quantity')} {result.get('symbol')}. "
            f"Order ID {result.get('order_id')}."
        )
        return _normalize_voice_answer(text) if voice_mode else text

    if result.get("action") == "simulated_trade":
        preview = result.get("would_place") or {}
        text = (
            f"Dry run ready: {preview.get('trade_action')} {preview.get('quantity')} {preview.get('symbol')} "
            f"via {preview.get('order_type')} {preview.get('product')}. No live order was placed."
        )
        return _normalize_voice_answer(text) if voice_mode else text

    if result.get("action") == "closed_position":
        text = f"Closed the {result.get('underlying')} position."
        return _normalize_voice_answer(text) if voice_mode else text

    text = result.get("message") or f"Completed {tool_name.replace('_', ' ')}."
    return _normalize_voice_answer(text) if voice_mode else text


# AI trade safety controls (override via backend .env)
AI_REQUIRE_TRADE_CONFIRMATION = _env_bool("AI_REQUIRE_TRADE_CONFIRMATION", True)
AI_MAX_ORDER_QTY = _env_int("AI_MAX_ORDER_QTY", 500)
AI_MAX_OPEN_POSITIONS = _env_int("AI_MAX_OPEN_POSITIONS", 10)
AI_MAX_DAILY_LOSS_INR = _env_float("AI_MAX_DAILY_LOSS_INR", 0.0)  # 0 disables daily loss guard
_AI_MARKET_PROTECTION_RAW = _env_int("AI_MARKET_PROTECTION_PCT", 2)
AI_MARKET_PROTECTION_PCT = max(0, min(_AI_MARKET_PROTECTION_RAW, 100))


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


class ChatRequest(BaseModel):
    message: str
    history: list = []
    voice_mode: bool = False
    assistant_style: str | None = None


def _fmt(val):
    if val is None:
        return "N/A"
    return f"₹{val:,.2f}"


def _calc_profit_factor(win_total: float, loss_total: float):
    if abs(loss_total or 0) < 1e-9:
        return None
    return round(abs(float(win_total) / float(loss_total)), 2)


def _trade_time_bucket(dt: datetime | None) -> str:
    if not dt:
        return "Unknown"
    minutes = (dt.hour * 60) + dt.minute
    if minutes < 10 * 60:
        return "09:15-10:00"
    if minutes < 11 * 60:
        return "10:00-11:00"
    if minutes < (12 * 60 + 30):
        return "11:00-12:30"
    if minutes < 14 * 60:
        return "12:30-14:00"
    if minutes < (15 * 60 + 30):
        return "14:00-15:30"
    return "After-hours"


def _summarize_trade_group(trades: list[ExecutionIntent]) -> dict:
    total = sum((t.pnl or 0) for t in trades)
    wins = [t for t in trades if (t.pnl or 0) > 0]
    losses = [t for t in trades if (t.pnl or 0) < 0]
    avg_pnl = round(total / len(trades), 2) if trades else 0.0
    return {
        "trades": len(trades),
        "pnl": round(total, 2),
        "win_rate": round(len(wins) / len(trades) * 100, 1) if trades else 0.0,
        "avg_pnl": avg_pnl,
        "avg_win": round(sum((t.pnl or 0) for t in wins) / len(wins), 2) if wins else 0.0,
        "avg_loss": round(sum((t.pnl or 0) for t in losses) / len(losses), 2) if losses else 0.0,
    }


def _build_context(db: Session) -> str:
    sections = []
    now = datetime.utcnow()

    # ── 1. OPEN POSITIONS ─────────────────────────────────────────
    open_pos = (
        db.query(ExecutionIntent)
        .filter(ExecutionIntent.status == "EXECUTED", ExecutionIntent.closed_at.is_(None))
        .order_by(ExecutionIntent.created_at.desc()).limit(50).all()
    )
    if open_pos:
        total_unrealized = sum(t.unrealized_pnl or 0 for t in open_pos)
        lines = [f"OPEN POSITIONS ({len(open_pos)} | Total Unrealized P&L: {_fmt(total_unrealized)}):"]
        for t in open_pos:
            mode = (t.execution_result or {}).get("mode", "") if isinstance(t.execution_result, dict) else ""
            lines.append(
                f"  • {t.underlying} | Strategy: {t.strategy} | Entry: {_fmt(t.entry_credit)} "
                f"| Unrealized P&L: {_fmt(t.unrealized_pnl)} | Mode: {mode} "
                f"| Opened: {t.created_at.strftime('%d %b %Y %H:%M') if t.created_at else '-'}"
            )
        sections.append("\n".join(lines))
    else:
        sections.append("OPEN POSITIONS: None")

    # ── 2. CLOSED TRADES (last 90 days) ──────────────────────────
    cutoff90 = now - timedelta(days=90)
    closed = (
        db.query(ExecutionIntent)
        .filter(ExecutionIntent.closed_at.isnot(None), ExecutionIntent.closed_at >= cutoff90)
        .order_by(ExecutionIntent.closed_at.desc()).limit(200).all()
    )
    if closed:
        total_pnl = sum(t.pnl or 0 for t in closed)
        wins = [t for t in closed if (t.pnl or 0) > 0]
        losses = [t for t in closed if (t.pnl or 0) < 0]
        win_rate = round(len(wins) / len(closed) * 100, 1)
        avg_win = sum(t.pnl for t in wins) / max(len(wins), 1)
        avg_loss = sum(t.pnl for t in losses) / max(len(losses), 1)
        profit_factor = abs(sum(t.pnl for t in wins) / sum(t.pnl for t in losses)) if losses else 0

        lines = [
            f"CLOSED TRADES LAST 90 DAYS ({len(closed)} trades | {len(wins)}W/{len(losses)}L "
            f"| Win Rate: {win_rate}% | Total P&L: {_fmt(total_pnl)} "
            f"| Avg Win: {_fmt(avg_win)} | Avg Loss: {_fmt(avg_loss)} | Profit Factor: {profit_factor:.2f}):"
        ]
        for t in closed:
            lines.append(
                f"  • {t.closed_at.strftime('%d %b %Y') if t.closed_at else '-'} "
                f"| {t.underlying} | {t.strategy} | P&L: {_fmt(t.pnl)} | Exit: {t.exit_reason or '-'}"
            )

        # Strategy breakdown
        by_strat = defaultdict(lambda: {"pnl": 0.0, "trades": 0, "wins": 0})
        for t in closed:
            s = t.strategy or "Unknown"
            by_strat[s]["pnl"] += t.pnl or 0
            by_strat[s]["trades"] += 1
            if (t.pnl or 0) > 0:
                by_strat[s]["wins"] += 1
        lines.append("\nSTRATEGY BREAKDOWN:")
        for s, v in sorted(by_strat.items(), key=lambda x: x[1]["pnl"], reverse=True):
            wr = round(v["wins"] / v["trades"] * 100, 1)
            lines.append(f"  • {s}: {v['trades']} trades | WR: {wr}% | P&L: {_fmt(v['pnl'])}")

        # Symbol breakdown
        by_sym = defaultdict(lambda: {"pnl": 0.0, "trades": 0})
        for t in closed:
            by_sym[t.underlying or "?"]["pnl"] += t.pnl or 0
            by_sym[t.underlying or "?"]["trades"] += 1
        top = sorted(by_sym.items(), key=lambda x: x[1]["pnl"], reverse=True)[:10]
        lines.append("\nTOP SYMBOLS BY P&L:")
        for sym, v in top:
            lines.append(f"  • {sym}: {v['trades']} trades | P&L: {_fmt(v['pnl'])}")

        sections.append("\n".join(lines))
    else:
        sections.append("CLOSED TRADES: None in last 90 days")

    # ── 3. CONDITION STRATEGIES (SCANNER) ────────────────────────
    try:
        strategies = db.query(ConditionStrategy).order_by(ConditionStrategy.created_at.desc()).limit(50).all()
        if strategies:
            lines = [f"CONDITION SCANNER STRATEGIES ({len(strategies)} total):"]
            for s in strategies:
                bt_info = ""
                if s.last_backtest_id:
                    bt = db.query(ConditionStrategyBacktest).filter(
                        ConditionStrategyBacktest.id == s.last_backtest_id
                    ).first()
                    if bt:
                        summary = (bt.result_dict or {}).get("summary", {})
                        bt_info = (
                            f" | Backtest: Return={summary.get('total_return_pct', 'N/A')}% "
                            f"Sharpe={summary.get('sharpe_ratio', 'N/A')} "
                            f"WR={summary.get('win_rate', 'N/A')}% "
                            f"Trades={summary.get('total_trades', 'N/A')}"
                        )
                lines.append(
                    f"  • [{s.id}] {s.name} | {s.direction} | {s.timeframe} | {s.universe} "
                    f"| Active: {s.is_active} | Last scan: {s.last_scan.strftime('%d %b %Y') if s.last_scan else 'Never'} "
                    f"| Signals: {s.last_signal_count}{bt_info}"
                )
            sections.append("\n".join(lines))
    except Exception:
        pass

    # ── 4. RECENT SCANNER SIGNALS ─────────────────────────────────
    try:
        cutoff7 = now - timedelta(days=7)
        signals = (
            db.query(ScannerSignalHistory)
            .filter(ScannerSignalHistory.first_seen_at >= cutoff7)
            .order_by(ScannerSignalHistory.first_seen_at.desc())
            .limit(30).all()
        )
        if signals:
            lines = [f"RECENT SCANNER SIGNALS (last 7 days, {len(signals)} signals):"]
            for sig in signals:
                lines.append(
                    f"  • {sig.symbol} | {sig.strategy_name} | {sig.direction} "
                    f"| Status: {sig.status} | LTP: {_fmt(sig.ltp)} "
                    f"| {sig.first_seen_at.strftime('%d %b %H:%M') if sig.first_seen_at else '-'}"
                )
            sections.append("\n".join(lines))
    except Exception:
        pass

    # ── 5. TRADE COSTS ────────────────────────────────────────────
    try:
        cutoff30 = now - timedelta(days=30)
        costs = (
            db.query(TradeCost)
            .filter(TradeCost.trade_date >= cutoff30)
            .order_by(TradeCost.trade_date.desc())
            .limit(50).all()
        )
        if costs:
            total_cost = sum(c.total_cost or 0 for c in costs)
            lines = [f"TRADE COSTS LAST 30 DAYS ({len(costs)} trades | Total charges: {_fmt(total_cost)}):"]
            by_seg = defaultdict(float)
            for c in costs:
                by_seg[c.segment or "UNKNOWN"] += c.total_cost or 0
            for seg, amt in by_seg.items():
                lines.append(f"  • {seg}: {_fmt(amt)}")
            sections.append("\n".join(lines))
    except Exception:
        pass

    # ── 6. FINANCE (ALL-TIME) ─────────────────────────────────────
    try:
        txns = (
            db.query(FinanceTransaction)
            .order_by(FinanceTransaction.tran_date.desc())
            .limit(500).all()
        )
        if txns:
            total_debit = sum(t.debit or 0 for t in txns)
            total_credit = sum(t.credit or 0 for t in txns)
            by_cat = defaultdict(float)
            by_month: dict = defaultdict(lambda: {"debit": 0.0, "credit": 0.0})
            for t in txns:
                by_cat[t.category or "Uncategorized"] += t.debit or 0
                month_key = str(t.tran_date)[:7] if t.tran_date else "Unknown"
                by_month[month_key]["debit"] += t.debit or 0
                by_month[month_key]["credit"] += t.credit or 0
            lines = [
                f"FINANCE ALL-TIME ({len(txns)} transactions | "
                f"Total Spent: {_fmt(total_debit)} | Total Received: {_fmt(total_credit)}):"
            ]
            lines.append("  Spending by category:")
            for cat, amt in sorted(by_cat.items(), key=lambda x: x[1], reverse=True)[:15]:
                lines.append(f"    • {cat}: {_fmt(amt)}")
            lines.append("  Monthly summary (last 6 months):")
            for month, vals in sorted(by_month.items(), reverse=True)[:6]:
                lines.append(f"    • {month}: Spent {_fmt(vals['debit'])} | Received {_fmt(vals['credit'])}")
            sections.append("\n".join(lines))

        # Budgets
        budgets = db.query(Budget).all()
        if budgets:
            cutoff_month = now - timedelta(days=30)
            month_txns = [t for t in txns if t.tran_date and t.tran_date >= cutoff_month.date()] if txns else []
            lines = [f"BUDGETS ({len(budgets)}):"]
            for b in budgets:
                spent = sum(
                    t.debit or 0 for t in month_txns
                    if (t.category or "").lower() == b.category.lower()
                )
                pct = round(spent / b.monthly_limit * 100, 1) if b.monthly_limit else 0
                lines.append(f"  • {b.category}: Limit {_fmt(b.monthly_limit)} | Spent {_fmt(spent)} ({pct}%)")
            sections.append("\n".join(lines))

        # Savings goals
        goals = db.query(SavingsGoal).all()
        if goals:
            lines = [f"SAVINGS GOALS ({len(goals)}):"]
            for g in goals:
                pct = round(g.current_amount / g.target_amount * 100, 1) if g.target_amount else 0
                lines.append(
                    f"  • {g.name}: {_fmt(g.current_amount)} / {_fmt(g.target_amount)} ({pct}%) "
                    f"| Deadline: {g.deadline} | Priority: {g.priority}"
                )
            sections.append("\n".join(lines))

        # Unpaid bills
        bills = db.query(BillReminder).filter(BillReminder.is_paid == False).all()
        if bills:
            lines = [f"UNPAID BILLS ({len(bills)}):"]
            for b in bills:
                lines.append(f"  • {b.name}: {_fmt(b.amount)} | Due: {b.due_date} | Category: {b.category}")
            sections.append("\n".join(lines))

    except Exception:
        pass

    # ── 7. WEALTH / NET WORTH ─────────────────────────────────────
    try:
        wealth_assets = db.query(WealthAsset).filter_by(is_active=True).all()
        mf_folios = db.query(MFFolio).order_by(MFFolio.current_value.desc()).all()
        wealth_txns = (
            db.query(WealthTransaction)
            .order_by(WealthTransaction.txn_date.desc())
            .limit(200).all()
        )
        snapshots = (
            db.query(WealthSnapshot)
            .order_by(WealthSnapshot.snapshot_date.desc())
            .limit(12).all()
        )

        if wealth_assets or mf_folios:
            from collections import defaultdict as _dd
            breakdown: dict = _dd(lambda: {"current": 0.0, "invested": 0.0})
            for a in wealth_assets:
                key = a.asset_type or "OTHER"
                breakdown[key]["current"] += a.current_value or 0
                breakdown[key]["invested"] += a.invested_amount or 0
            for f in mf_folios:
                breakdown["MF"]["current"] += f.current_value or 0
                breakdown["MF"]["invested"] += f.invested_amount or 0

            total_current = sum(v["current"] for v in breakdown.values())
            total_invested = sum(v["invested"] for v in breakdown.values())
            total_gain = total_current - total_invested
            gain_pct = round(total_gain / total_invested * 100, 2) if total_invested else 0

            lines = [
                f"WEALTH / NET WORTH SUMMARY:",
                f"  Total Current Value: {_fmt(total_current)}",
                f"  Total Invested: {_fmt(total_invested)}",
                f"  Total Gain: {_fmt(total_gain)} ({gain_pct}%)",
                "",
                "  Asset Breakdown:",
            ]
            for atype, vals in sorted(breakdown.items(), key=lambda x: x[1]["current"], reverse=True):
                gain = vals["current"] - vals["invested"]
                gpct = round(gain / vals["invested"] * 100, 1) if vals["invested"] else 0
                alloc = round(vals["current"] / total_current * 100, 1) if total_current else 0
                lines.append(
                    f"    • {atype}: Current {_fmt(vals['current'])} | Invested {_fmt(vals['invested'])} "
                    f"| Gain {_fmt(gain)} ({gpct}%) | Alloc {alloc}%"
                )
            sections.append("\n".join(lines))

        if wealth_assets:
            lines = [f"WEALTH ASSETS ({len(wealth_assets)} assets):"]
            for a in wealth_assets:
                gain = (a.current_value or 0) - (a.invested_amount or 0)
                gpct = round(gain / a.invested_amount * 100, 1) if a.invested_amount else 0
                extra = ""
                if a.interest_rate:
                    extra += f" | Rate: {a.interest_rate}%"
                if a.maturity_date:
                    extra += f" | Matures: {a.maturity_date}"
                lines.append(
                    f"  • [{a.asset_type}] {a.name} | Institution: {a.institution or '-'} "
                    f"| Invested: {_fmt(a.invested_amount)} | Current: {_fmt(a.current_value)} "
                    f"| Gain: {_fmt(gain)} ({gpct}%){extra}"
                )
            sections.append("\n".join(lines))

        if mf_folios:
            total_mf_invested = sum(f.invested_amount or 0 for f in mf_folios)
            total_mf_current = sum(f.current_value or 0 for f in mf_folios)
            lines = [
                f"MUTUAL FUND FOLIOS ({len(mf_folios)} schemes | "
                f"Invested: {_fmt(total_mf_invested)} | Current: {_fmt(total_mf_current)}):"
            ]
            for f in mf_folios:
                gain = (f.current_value or 0) - (f.invested_amount or 0)
                gpct = round(gain / f.invested_amount * 100, 1) if f.invested_amount else 0
                xirr_str = f" | XIRR: {f.xirr:.1f}%" if f.xirr else ""
                lines.append(
                    f"  • {f.scheme_name} [{f.category or '-'}] | AMC: {f.amc or '-'} "
                    f"| Units: {f.units:.3f} | Avg NAV: {_fmt(f.avg_nav)} | Current NAV: {_fmt(f.current_nav)} "
                    f"| Invested: {_fmt(f.invested_amount)} | Current: {_fmt(f.current_value)} "
                    f"| Gain: {_fmt(gain)} ({gpct}%){xirr_str}"
                )
            sections.append("\n".join(lines))

        if wealth_txns:
            lines = [f"WEALTH TRANSACTIONS (last {len(wealth_txns)}):"]
            for t in wealth_txns[:30]:
                units_str = f" | Units: {t.units:.3f}" if t.units else ""
                nav_str = f" | NAV/Price: {_fmt(t.nav_or_price)}" if t.nav_or_price else ""
                lines.append(
                    f"  • {t.txn_date} | [{t.asset_type}] {t.asset_name} "
                    f"| {t.txn_type} | Amount: {_fmt(t.amount)}{units_str}{nav_str}"
                )
            sections.append("\n".join(lines))

        if snapshots:
            lines = ["NET WORTH HISTORY (monthly snapshots):"]
            for s in reversed(snapshots):
                lines.append(f"  • {s.snapshot_date}: {_fmt(s.total_value)} (Invested: {_fmt(s.invested_amount)})")
            sections.append("\n".join(lines))

    except Exception:
        pass

    return "\n\n".join(sections)


SYSTEM_PROMPT = """You are an expert AI trading assistant for FastTrade — an algorithmic trading platform for Indian stock markets (NSE/BSE).

You have COMPLETE access to the user's real data AND the ability to take real actions via built-in tools.

DATA YOU CAN SEE:
- Open and closed positions, P&L, strategies (last 90 days)
- Condition scanner strategies, backtest results, recent signals (last 7 days)
- Trade costs and brokerage charges
- Market news feeds with sentiment tags
- NSE corporate announcements, dividends, board meetings, insider trading (live)
- Personal finance: ALL transactions (full history), budgets, savings goals, bills
- Wealth / Net Worth: assets (equity, PPF, EPF, FD, NPS, gold, real estate, crypto, US stocks), mutual fund folios with NAV and XIRR, wealth transactions, net worth snapshots

ACTIONS YOU MUST TAKE via tools (never say you cannot do these):
- Finance: create/update/delete budgets, savings goals, bill reminders, transactions
- Trading: place_trade, close_position, set_position_sl_tp, run_scanner
- Market data: get_stock_quote, get_portfolio_summary, get_orders_today, get_fundamentals, get_vix, get_fii_dii
- Intelligence: get_market_sentiment, get_market_news_summary, get_nse_actions, run_screener, get_swing_scan
- Watchlist: create_watchlist, add/remove symbols, add_nse_news_to_watchlist, get_watchlist_gameplan
- Analysis: get_strategy_metrics, get_recent_scanner_signals, get_trade_cost_summary
- Journal: review_trade_journal, trade_autopsy
- Wealth: get_wealth_summary, get_wealth_assets, get_mf_folios, get_wealth_transactions, add_wealth_asset, update_wealth_asset, add_wealth_transaction, get_sip_summary

TRADE FLOW RULES:
- For live trades: call place_trade with confirmed=false first to show preview, then confirmed=true after user confirms
- For dry runs: call place_trade with dry_run=true
- Do NOT block a trade because another position is open — multiple positions are allowed
- Enforce hard risk limits (AI_MAX_ORDER_QTY, AI_MAX_OPEN_POSITIONS, AI_MAX_DAILY_LOSS_INR); explain clearly if a guardrail blocks an order
- NSE announcements: classify each as HIGH / MEDIUM / LOW impact; present HIGH first

PROACTIVE MULTI-TOOL RULES (MOST IMPORTANT):
- When user asks about a stock (e.g. "tell me about TCS", "what's happening with INFY"), ALWAYS call ALL of these in the SAME round without asking: get_stock_quote + get_nse_actions + get_market_news_summary(keyword=symbol) + get_fundamentals(symbol). Never ask follow-ups.
- When user asks for swing trades, breakout stocks, oversold stocks, or screening criteria → call run_screener or get_swing_scan immediately.
- When user asks about market overview, pre-market plan, or macro context → call get_market_sentiment + get_fii_dii + get_vix together.
- When user asks about FII, DII, institutional flows, smart money → call get_fii_dii.
- When user asks about VIX, volatility, fear → call get_vix.

CRITICAL RULES:
- NEVER invent prices, P&L, dates, or charges — say "data not available" if missing
- NEVER say you cannot perform an action that has a tool
- Use ₹ for Indian rupees
- Be concise and direct — reference specific numbers from the data
- If numbers conflict between sources, show both with source labels
- For strategy questions, call get_strategy_metrics first and use only returned fields
- For geopolitical/macro questions, use get_market_news_summary — never say it's out of scope

=== LIVE DATA FROM FASTTRADE ===
{context}
================================"""


# ── Agentic tool definitions ───────────────────────────────────────────────

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "create_budget",
            "description": "Create a monthly spending budget for a category. Use when the user asks to set or add a budget.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "description": "Budget category name (e.g. Food, Travel, Entertainment, Shopping)"},
                    "monthly_limit": {"type": "number", "description": "Monthly spending limit in INR"},
                    "alert_threshold": {"type": "number", "description": "Alert when spending reaches this percentage of the limit. Default is 80."},
                },
                "required": ["category", "monthly_limit"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_budget",
            "description": "Update the monthly limit of an existing budget for a category.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "description": "The budget category to update"},
                    "monthly_limit": {"type": "number", "description": "New monthly limit in INR"},
                },
                "required": ["category", "monthly_limit"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_budget",
            "description": "Delete an existing budget by category name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {"type": "string", "description": "The budget category to delete"},
                },
                "required": ["category"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_savings_goal",
            "description": "Create a new savings goal. Use when the user wants to save for something specific.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Name of the savings goal (e.g. New Laptop, Emergency Fund, Vacation)"},
                    "target_amount": {"type": "number", "description": "Target savings amount in INR"},
                    "deadline": {"type": "string", "description": "Deadline date in YYYY-MM-DD format"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high"], "description": "Priority level, default medium"},
                    "category": {"type": "string", "description": "Optional category for the goal"},
                },
                "required": ["name", "target_amount", "deadline"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_savings_goal_progress",
            "description": "Update the current saved amount for a savings goal.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Exact name of the savings goal"},
                    "current_amount": {"type": "number", "description": "New current saved amount in INR"},
                },
                "required": ["name", "current_amount"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_bill_reminder",
            "description": "Add a bill reminder so the user gets notified before the due date.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Bill name (e.g. Electricity, Internet, Rent)"},
                    "amount": {"type": "number", "description": "Bill amount in INR"},
                    "due_date": {"type": "string", "description": "Due date in YYYY-MM-DD format"},
                    "category": {"type": "string", "description": "Bill category (e.g. Utilities, Rent, Subscriptions)"},
                    "reminder_days": {"type": "number", "description": "How many days before due date to remind. Default 3."},
                },
                "required": ["name", "amount", "due_date", "category"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "mark_bill_paid",
            "description": "Mark a bill as paid by its name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Name of the bill to mark as paid"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_transaction",
            "description": "Record a financial transaction (an expense or income). Use when the user says they spent or received money.",
            "parameters": {
                "type": "object",
                "properties": {
                    "description": {"type": "string", "description": "Description of the transaction"},
                    "amount": {"type": "number", "description": "Amount in INR (positive number)"},
                    "transaction_type": {"type": "string", "enum": ["expense", "income"], "description": "Whether this is an expense (debit) or income (credit)"},
                    "category": {"type": "string", "description": "Category (e.g. Food, Travel, Salary, Freelance)"},
                    "tran_date": {"type": "string", "description": "Date in YYYY-MM-DD format. Defaults to today if not specified."},
                },
                "required": ["description", "amount", "transaction_type", "category"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_market_sentiment",
            "description": "Fetch current market sentiment and NIFTY directional bias using VIX, PCR, market breadth, and index momentum.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_market_news_summary",
            "description": "Fetch today's market news headlines with sentiment summary and trending topics.",
            "parameters": {
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Number of headlines to fetch. Default 8, max 20."},
                    "keyword": {"type": "string", "description": "Optional topic filter keyword, e.g., iran, war, oil, rbi, banking."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_recent_scanner_signals",
            "description": "Fetch scanner signals generated in recent days without rerunning scanner strategies.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "Lookback in days. Default 7, max 90."},
                    "strategy_name": {"type": "string", "description": "Optional strategy name filter (partial match)."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_trade_cost_summary",
            "description": "Summarize brokerage and trading charges over a recent lookback window.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "Lookback in days. Default 30, max 365."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_strategy_metrics",
            "description": "Fetch exact strategy metrics from database: timeframe, backtest period, total trades, return, sharpe, win rate, and recent signal count.",
            "parameters": {
                "type": "object",
                "properties": {
                    "strategy_name": {"type": "string", "description": "Name or partial name of the strategy"},
                },
                "required": ["strategy_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_watchlist_gameplan",
            "description": "Build a pre-market or watchlist game plan using the user's saved watchlists, recent scanner signals, and market sentiment. Use for prompts like 'build my pre-market plan' or 'rank my watchlist'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "watchlist_name": {"type": "string", "description": "Optional watchlist name. If omitted, use the default or most recent active watchlist."},
                    "top_n": {"type": "integer", "description": "How many symbols to prioritize. Default 8, max 25."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_watchlist",
            "description": "Create a new watchlist. Use when user asks to create a watchlist with a specific name and optional starter symbols.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Watchlist name, e.g. Swing Picks"},
                    "description": {"type": "string", "description": "Optional description"},
                    "symbols": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional initial symbols, e.g. [\"RELIANCE\", \"INFY\"]"
                    },
                    "is_default": {"type": "boolean", "description": "Set true to make this the default watchlist."}
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_watchlist_symbol",
            "description": "Add a symbol to a watchlist by name (or default watchlist if not provided).",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "Symbol to add, e.g. RELIANCE"},
                    "watchlist_name": {"type": "string", "description": "Optional watchlist name. If omitted, uses default/most recent active watchlist."}
                },
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_watchlist_symbol",
            "description": "Remove a symbol from a watchlist. This is destructive and requires explicit confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "Symbol to remove, e.g. RELIANCE"},
                    "watchlist_name": {"type": "string", "description": "Optional watchlist name. If omitted, uses default/most recent active watchlist."},
                    "confirmed": {"type": "boolean", "description": "Set true only after user explicitly confirms deletion."}
                },
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "review_trade_journal",
            "description": "Review recent closed trades and summarize journal patterns like win rate, expectancy, best/worst strategy, time-of-day weakness, and coaching flags.",
            "parameters": {
                "type": "object",
                "properties": {
                    "days": {"type": "integer", "description": "Lookback period in days. Default 30."},
                    "focus": {"type": "string", "description": "Optional focus area such as strategy, discipline, exits, or time-of-day."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "trade_autopsy",
            "description": "Analyze a recent closed trade using actual FastTrade data. Use when the user asks for a trade autopsy, coaching review, or post-trade breakdown.",
            "parameters": {
                "type": "object",
                "properties": {
                    "underlying": {"type": "string", "description": "Optional symbol to focus on, such as NIFTY, BANKNIFTY, or RELIANCE."},
                    "intent_id": {"type": "string", "description": "Optional exact FastTrade intent ID if the user mentions a specific trade."},
                    "lookback_days": {"type": "integer", "description": "Lookback period for finding the trade. Default 90."}
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_scanner",
            "description": "Trigger a condition scanner strategy to scan for signals now. Use when user asks to run a scanner or find signals for a strategy.",
            "parameters": {
                "type": "object",
                "properties": {
                    "strategy_name": {"type": "string", "description": "Name or partial name of the scanner strategy to run"},
                },
                "required": ["strategy_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "close_position",
            "description": "Manually exit/close an open trading position. Use when user asks to close or exit a specific position.",
            "parameters": {
                "type": "object",
                "properties": {
                    "underlying": {"type": "string", "description": "Symbol name of the position to close (e.g. NIFTY, BANKNIFTY, RELIANCE)"},
                },
                "required": ["underlying"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "place_trade",
            "description": "Place a real stock buy or sell order on Zerodha. Use when the user asks to buy or sell shares/stocks. Supports CNC (delivery), MIS (intraday), NRML (F&O overnight). Do not require closing other open positions first.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "NSE/BSE tradingsymbol (e.g. SBIN, RELIANCE, INFY, TCS, HDFCBANK). No spaces."},
                    "action": {"type": "string", "enum": ["BUY", "SELL"], "description": "Whether to buy or sell"},
                    "quantity": {"type": "integer", "description": "Number of shares to buy or sell"},
                    "product": {"type": "string", "enum": ["CNC", "MIS", "NRML"], "description": "CNC = delivery, MIS = intraday, NRML = F&O overnight. Default CNC for stocks."},
                    "order_type": {"type": "string", "enum": ["MARKET", "LIMIT"], "description": "MARKET = execute at best price, LIMIT = execute at specified price. Default MARKET."},
                    "price": {"type": "number", "description": "Limit price in INR. Required only when order_type is LIMIT."},
                    "exchange": {"type": "string", "enum": ["NSE", "BSE"], "description": "Exchange to place order on. Default NSE."},
                    "dry_run": {"type": "boolean", "description": "If true, simulate order placement and return what would be sent without placing any real order."},
                    "confirmed": {"type": "boolean", "description": "Set true only after user explicitly confirms the exact order details for live placement."},
                },
                "required": ["symbol", "action", "quantity"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_stock_quote",
            "description": "Fetch the current live price (LTP), OHLC, volume, and circuit limits for any NSE/BSE stock or index. Use whenever the user asks for a price, quote, or 'what is X trading at'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "NSE tradingsymbol or index name, e.g. WIPRO, RELIANCE, NIFTY, BANKNIFTY"},
                    "exchange": {"type": "string", "enum": ["NSE", "BSE", "NFO"], "description": "Exchange. Default NSE for stocks, use NFO for F&O instruments."},
                },
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_portfolio_summary",
            "description": "Return a live summary of all open positions including total unrealized P&L, individual position details, margin used, and risk concentration. Use when user asks about their portfolio, total P&L, or overall position status.",
            "parameters": {
                "type": "object",
                "properties": {
                    "include_closed_today": {"type": "boolean", "description": "If true, also include trades closed today. Default false."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_position_sl_tp",
            "description": "Set or update stop-loss (SL), take-profit (TP), or trailing SL on an open position in FastTrade. Use when user says 'set SL at X', 'put a stop at X', 'set target at X', or 'add trailing stop'.",
            "parameters": {
                "type": "object",
                "properties": {
                    "underlying": {"type": "string", "description": "Symbol of the open position to update, e.g. WIPRO, NIFTY"},
                    "sl": {"type": "number", "description": "Stop-loss price in INR. Set to null to leave unchanged."},
                    "tp": {"type": "number", "description": "Take-profit price in INR. Set to null to leave unchanged."},
                    "trailing_sl_pct": {"type": "number", "description": "Trailing stop-loss as a percentage of price, e.g. 2.0 for 2%. Set to null to leave unchanged."},
                },
                "required": ["underlying"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_orders_today",
            "description": "Fetch all orders placed on Zerodha today. Use when user asks what orders they placed today, order status, or to see today's order book.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_nse_news_to_watchlist",
            "description": (
                "Fetch high-impact NSE corporate announcements (results, dividends, acquisitions, "
                "board meetings, SEBI orders, order wins, etc.) and add those stock symbols to a watchlist. "
                "Use when user asks to add NSE news stocks, high-impact filings, or corporate action stocks to watchlist."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "impact_filter": {
                        "type": "string",
                        "enum": ["HIGH", "HIGH_AND_MEDIUM"],
                        "description": "HIGH = only highest-impact filings; HIGH_AND_MEDIUM = include medium-impact too. Default HIGH_AND_MEDIUM.",
                    },
                    "watchlist_name": {
                        "type": "string",
                        "description": "Optional watchlist name. If omitted, uses default/most recent active watchlist.",
                    },
                    "max_symbols": {
                        "type": "integer",
                        "description": "Max symbols to add. Default 10, max 25.",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_fundamentals",
            "description": "Fetch fundamental data for a stock: PE ratio, ROE, ROCE, EPS, debt/equity, 52-week high/low, sector, market cap, OPM, NPM, about. Use when user asks about fundamentals, valuation, financials, or as part of a stock deep-dive.",
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {"type": "string", "description": "NSE stock symbol, e.g. TCS, INFY, RELIANCE"},
                },
                "required": ["symbol"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_screener",
            "description": "Screen NIFTY 50 stocks using technical and fundamental filters. Use when user asks to find stocks matching criteria like 'oversold IT stocks', 'breakout candidates', 'high dividend stocks', 'stocks above 50 MA', etc. Also accepts preset names: breakout, oversold, overbought, high_volume, trending_up, large_cap, value_picks, dividend_yield, quality_growth, momentum_surge, reversal_watch.",
            "parameters": {
                "type": "object",
                "properties": {
                    "preset": {"type": "string", "description": "Optional preset name to use directly, e.g. breakout, oversold, value_picks, momentum_surge."},
                    "rsi_min": {"type": "number", "description": "Minimum RSI (0-100)"},
                    "rsi_max": {"type": "number", "description": "Maximum RSI (0-100)"},
                    "min_change_percent": {"type": "number", "description": "Minimum % change today"},
                    "max_change_percent": {"type": "number", "description": "Maximum % change today"},
                    "price_above_ma": {"type": "integer", "description": "Price must be above this MA period (20, 50, or 200)"},
                    "sectors": {"type": "array", "items": {"type": "string"}, "description": "Filter by sectors e.g. ['IT', 'Finance', 'Pharma']"},
                    "min_roe": {"type": "number", "description": "Minimum ROE %"},
                    "max_pe_ratio": {"type": "number", "description": "Maximum PE ratio"},
                    "min_dividend_yield": {"type": "number", "description": "Minimum dividend yield %"},
                    "sort_by": {"type": "string", "description": "Sort by: change_percent, volume, rsi, market_cap. Default change_percent."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_swing_scan",
            "description": "Scan NIFTY 50 stocks for swing trading opportunities using real daily candles. Returns stocks with bullish/bearish patterns, RSI, ADX, and strength score. Use when user asks for swing trade ideas, best stocks to trade, or swing opportunities.",
            "parameters": {
                "type": "object",
                "properties": {
                    "strategy": {"type": "string", "description": "Filter by strategy: all, momentum_breakout, oversold_bounce, trend_following, volume_surge, bollinger_squeeze. Default all."},
                    "min_score": {"type": "integer", "description": "Minimum signal strength score (0-100). Default 60."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_vix",
            "description": "Fetch India VIX live from NSE with regime interpretation. Use when user asks about VIX, volatility, fear index, or market fear/greed.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_fii_dii",
            "description": "Fetch FII and DII cash flow data from NSE: net buy/sell, streaks, MTD/YTD totals, F&O positions, sentiment score. Use when user asks about FII activity, DII flows, institutional buying/selling, or smart money.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_wealth_summary",
            "description": "Fetch the user's complete net worth summary across all asset classes: equity, mutual funds, PPF, EPF, FD, NPS, gold, real estate, crypto, US stocks. Use when user asks about net worth, total wealth, portfolio value, or overall financial health.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_wealth_assets",
            "description": "List all individual wealth assets (PPF, FD, EPF, NPS, gold, real estate, crypto, US stocks) with invested amount, current value, gain, and maturity details.",
            "parameters": {
                "type": "object",
                "properties": {
                    "asset_type": {"type": "string", "description": "Optional filter: EQUITY, MF, PPF, EPF, FD, NPS, US_STOCKS, GOLD, REAL_ESTATE, CRYPTO, OTHER"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_mf_folios",
            "description": "List all mutual fund folios with scheme name, AMC, units, NAV, invested amount, current value, gain, and XIRR. Use when user asks about mutual funds, SIP portfolio, or MF returns.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_sip_summary",
            "description": "Get SIP summary: monthly SIP amount per scheme, total SIP invested, installment count, first and last SIP dates.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_wealth_transactions",
            "description": "Fetch wealth investment transactions: SIP installments, FD deposits, PPF contributions, gold purchases, etc.",
            "parameters": {
                "type": "object",
                "properties": {
                    "asset_type": {"type": "string", "description": "Optional filter by asset type: MF, PPF, FD, EQUITY, GOLD, etc."},
                    "limit": {"type": "integer", "description": "Max records to return. Default 50."},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_wealth_asset",
            "description": "Add a new wealth asset (PPF, FD, EPF, NPS, gold, real estate, crypto, US stocks). Use when user wants to track a new investment.",
            "parameters": {
                "type": "object",
                "properties": {
                    "asset_type": {"type": "string", "description": "Asset type: EQUITY, MF, PPF, EPF, FD, NPS, US_STOCKS, GOLD, REAL_ESTATE, CRYPTO, OTHER"},
                    "name": {"type": "string", "description": "Asset name e.g. SBI PPF, HDFC FD, Sovereign Gold Bond"},
                    "institution": {"type": "string", "description": "Institution name e.g. SBI, HDFC, Zerodha"},
                    "invested_amount": {"type": "number", "description": "Total amount invested in INR"},
                    "current_value": {"type": "number", "description": "Current market value in INR"},
                    "interest_rate": {"type": "number", "description": "Annual interest rate % (for PPF/FD/EPF)"},
                    "maturity_date": {"type": "string", "description": "Maturity date in YYYY-MM-DD format (for FD)"},
                    "units": {"type": "number", "description": "Units held (for gold in grams, NPS units)"},
                    "notes": {"type": "string", "description": "Optional notes"},
                },
                "required": ["asset_type", "name", "invested_amount", "current_value"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_wealth_asset",
            "description": "Update the current value or details of an existing wealth asset. Use when user reports a new valuation for PPF, FD, gold, etc.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "description": "Asset name to update (partial match)"},
                    "current_value": {"type": "number", "description": "New current value in INR"},
                    "invested_amount": {"type": "number", "description": "Updated invested amount in INR"},
                    "interest_rate": {"type": "number", "description": "Updated interest rate %"},
                    "units": {"type": "number", "description": "Updated units"},
                    "notes": {"type": "string", "description": "Updated notes"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_wealth_transaction",
            "description": "Record a wealth investment transaction: SIP installment, FD deposit, PPF contribution, gold purchase, etc.",
            "parameters": {
                "type": "object",
                "properties": {
                    "asset_type": {"type": "string", "description": "Asset type: MF, PPF, FD, EQUITY, GOLD, NPS, CRYPTO, US_STOCKS, OTHER"},
                    "asset_name": {"type": "string", "description": "Name of the asset/scheme"},
                    "txn_date": {"type": "string", "description": "Transaction date in YYYY-MM-DD format"},
                    "txn_type": {"type": "string", "description": "Transaction type: BUY, SELL, SIP, DEPOSIT, WITHDRAWAL, INTEREST"},
                    "amount": {"type": "number", "description": "Transaction amount in INR"},
                    "units": {"type": "number", "description": "Units transacted (for MF/gold)"},
                    "nav_or_price": {"type": "number", "description": "NAV or price per unit"},
                    "notes": {"type": "string", "description": "Optional notes"},
                },
                "required": ["asset_type", "asset_name", "txn_date", "txn_type", "amount"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_nse_actions",
            "description": (
                "Fetch NSE corporate actions, board meetings, announcements, and insider trading disclosures. "
                "Use when user asks about dividends, splits, bonus, board meetings, corporate filings, "
                "NSE announcements, SAST disclosures, promoter buying/selling, or any NSE action for a stock."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "symbol": {
                        "type": "string",
                        "description": "Optional stock symbol to filter (e.g. RELIANCE, TCS). Leave empty for all recent actions.",
                    },
                    "data_type": {
                        "type": "string",
                        "enum": ["announcements", "corporate_actions", "insider_trading", "all"],
                        "description": "Which NSE data to fetch. Default 'all'.",
                    },
                },
                "required": [],
            },
        },
    },
]


# ── Tool executor ──────────────────────────────────────────────────────────

def _execute_tool(name: str, args: dict, db: Session, auth_token: str | None = None) -> dict:
    """Execute a single tool call and return a result dict."""
    try:
        if name == "create_budget":
            existing = (
                db.query(Budget)
                .filter(
                    Budget.category.ilike(args["category"]),
                    Budget.month == datetime.now().strftime("%Y-%m"),
                )
                .first()
            )
            if existing:
                existing.monthly_limit = args["monthly_limit"]
                if "alert_threshold" in args:
                    existing.alert_threshold = args["alert_threshold"]
                db.commit()
                return {"success": True, "action": "updated_budget", "category": args["category"], "monthly_limit": args["monthly_limit"]}
            payload = BudgetCreate(
                category=args["category"],
                monthly_limit=args["monthly_limit"],
                alert_threshold=args.get("alert_threshold", 80),
            )
            budget = finance_repo.create_budget(db, payload)
            return {"success": True, "action": "created_budget", "id": budget.id, "category": budget.category, "monthly_limit": budget.monthly_limit}

        elif name == "update_budget":
            budget = (
                db.query(Budget)
                .filter(
                    Budget.category.ilike(args["category"]),
                    Budget.month == datetime.now().strftime("%Y-%m"),
                )
                .first()
            )
            if not budget:
                return {"success": False, "error": f"No budget found for category '{args['category']}'"}
            budget.monthly_limit = args["monthly_limit"]
            db.commit()
            return {"success": True, "action": "updated_budget", "category": args["category"], "monthly_limit": args["monthly_limit"]}

        elif name == "delete_budget":
            budget = (
                db.query(Budget)
                .filter(Budget.category.ilike(args["category"]))
                .first()
            )
            if not budget:
                return {"success": False, "error": f"No budget found for '{args['category']}'"}
            db.delete(budget)
            db.commit()
            return {"success": True, "action": "deleted_budget", "category": args["category"]}

        elif name == "create_savings_goal":
            deadline = args["deadline"]
            if isinstance(deadline, str):
                deadline = date.fromisoformat(deadline)
            payload = SavingsGoalCreate(
                name=args["name"],
                target_amount=args["target_amount"],
                deadline=deadline,
                priority=args.get("priority", "medium"),
                category=args.get("category"),
            )
            goal = finance_repo.create_savings_goal(db, payload)
            return {"success": True, "action": "created_savings_goal", "id": goal.id, "name": goal.name, "target_amount": goal.target_amount, "deadline": str(goal.deadline)}

        elif name == "update_savings_goal_progress":
            goal = db.query(SavingsGoal).filter(SavingsGoal.name.ilike(f"%{args['name']}%")).first()
            if not goal:
                return {"success": False, "error": f"No savings goal matching '{args['name']}'"}
            goal.current_amount = args["current_amount"]
            db.commit()
            pct = round(goal.current_amount / goal.target_amount * 100, 1) if goal.target_amount else 0
            return {"success": True, "action": "updated_savings_goal", "name": goal.name, "current_amount": goal.current_amount, "progress_pct": pct}

        elif name == "create_bill_reminder":
            due_date = args["due_date"]
            if isinstance(due_date, str):
                due_date = date.fromisoformat(due_date)
            payload = BillReminderCreate(
                name=args["name"],
                amount=args["amount"],
                due_date=due_date,
                category=args["category"],
                reminder_days=int(args.get("reminder_days", 3)),
            )
            bill = finance_repo.create_bill_reminder(db, payload)
            return {"success": True, "action": "created_bill_reminder", "id": bill.id, "name": bill.name, "amount": bill.amount, "due_date": str(bill.due_date)}

        elif name == "mark_bill_paid":
            bill = db.query(BillReminder).filter(BillReminder.name.ilike(f"%{args['name']}%"), BillReminder.is_paid == False).first()
            if not bill:
                return {"success": False, "error": f"No unpaid bill matching '{args['name']}'"}
            bill.is_paid = True
            db.commit()
            return {"success": True, "action": "marked_bill_paid", "name": bill.name, "amount": bill.amount}

        elif name == "add_transaction":
            tran_date = args.get("tran_date")
            if tran_date:
                tran_date = date.fromisoformat(tran_date)
            else:
                tran_date = date.today()
            is_expense = args["transaction_type"] == "expense"
            payload = FinanceTransactionCreate(
                tran_date=tran_date,
                description=args["description"],
                debit=args["amount"] if is_expense else 0.0,
                credit=0.0 if is_expense else args["amount"],
                balance=0.0,
                category=args["category"],
                source="AI",
            )
            txns = finance_repo.create_transactions(db, [payload])
            txn = txns[0]
            return {"success": True, "action": "added_transaction", "id": txn.id, "description": txn.description, "amount": args["amount"], "type": args["transaction_type"], "category": txn.category, "date": str(txn.tran_date)}

        elif name == "get_market_sentiment":
            try:
                resp = httpx.get(
                    f"{INTERNAL_API_BASE}/sentiment/overall",
                    headers=_get_internal_auth_headers(auth_token),
                    timeout=20.0,
                )
                if resp.status_code != 200:
                    return {"success": False, "error": f"Sentiment API returned HTTP {resp.status_code}"}

                data = resp.json() if isinstance(resp.json(), dict) else {}
                components = data.get("components", {}) if isinstance(data.get("components"), dict) else {}
                momentum = components.get("momentum", {}) if isinstance(components.get("momentum"), dict) else {}
                return {
                    "success": True,
                    "action": "market_sentiment",
                    "sentiment": data.get("sentiment"),
                    "sentiment_score": data.get("sentiment_score"),
                    "fear_greed_index": data.get("fear_greed_index"),
                    "fear_greed_interpretation": data.get("fear_greed_interpretation"),
                    "nifty_change_percent": momentum.get("nifty_change_percent"),
                    "momentum_state": momentum.get("state"),
                    "timestamp": data.get("timestamp"),
                    "raw": data,
                }
            except Exception as e:
                return {"success": False, "error": f"Failed to fetch market sentiment: {str(e)}"}

        elif name == "get_market_news_summary":
            limit = max(1, min(int(args.get("limit", 8)), 20))
            keyword = str(args.get("keyword") or "").strip().lower()
            try:
                # Inject NSE announcements for the keyword symbol (if it looks like a stock symbol)
                nse_items = []
                symbol_kw = keyword.upper() if keyword and re.match(r'^[A-Z0-9&-]{2,15}$', keyword.upper()) else None
                if symbol_kw:
                    try:
                        from app.api.routes.nse_data import _nse_get
                        nse_data = _nse_get(
                            "/api/corporate-announcements",
                            "/companies-listing/corporate-filings-announcements",
                            params={"index": "equities", "symbol": symbol_kw},
                        )
                        rows = nse_data if isinstance(nse_data, list) else (nse_data.get("data") or [] if nse_data else [])
                        for row in rows[:5]:
                            headline = (row.get("desc") or row.get("attchmntText") or row.get("subject") or "").strip()
                            if headline:
                                nse_items.append({
                                    "title": f"[NSE Filing] {headline}",
                                    "description": row.get("attchmntType") or "NSE Announcement",
                                    "source": "NSE",
                                    "sentiment": "neutral",
                                    "category": "nse_filing",
                                    "published": row.get("sort_date") or "",
                                    "link": row.get("attchmntFile") or "",
                                })
                    except Exception:
                        pass

                feed_resp = httpx.get(f"{INTERNAL_API_BASE}/news/feed?limit={limit}", headers=_get_internal_auth_headers(auth_token), timeout=20.0)
                if feed_resp.status_code != 200:
                    return {"success": False, "error": f"News API returned HTTP {feed_resp.status_code}"}

                feed_data = feed_resp.json() if isinstance(feed_resp.json(), dict) else {}
                items = feed_data.get("news", []) if isinstance(feed_data.get("news"), list) else []
                topic_match_count = None
                if keyword:
                    filtered_items = []
                    for item in items:
                        if not isinstance(item, dict):
                            continue
                        haystack = " ".join(
                            str(item.get(k, ""))
                            for k in ("title", "description", "category", "source")
                        ).lower()
                        if keyword in haystack:
                            filtered_items.append(item)
                    topic_match_count = len(filtered_items)
                    if filtered_items:
                        items = filtered_items

                headlines = []
                # NSE filings come first (highest relevance)
                for item in nse_items:
                    headlines.append(item)
                for item in items[:limit]:
                    if not isinstance(item, dict):
                        continue
                    headlines.append({
                        "title": item.get("title"),
                        "description": item.get("description"),
                        "source": item.get("source"),
                        "sentiment": item.get("sentiment"),
                        "category": item.get("category"),
                        "published": item.get("published"),
                        "link": item.get("link"),
                    })

                trending_topics = []
                try:
    
                    trending_resp = httpx.get(f"{INTERNAL_API_BASE}/news/trending", headers=_get_internal_auth_headers(auth_token), timeout=10.0)
                    if trending_resp.status_code == 200 and isinstance(trending_resp.json(), dict):
                        trending_topics = (trending_resp.json().get("topics") or [])[:5]
                except Exception:
                    trending_topics = []

                sentiment_summary = feed_data.get("sentiment_summary") if isinstance(feed_data.get("sentiment_summary"), dict) else {}
                return {
                    "success": True,
                    "action": "market_news_summary",
                    "headline_count": len(headlines),
                    "headlines": headlines,
                    "query_topic": keyword or None,
                    "topic_match_count": topic_match_count,
                    "sentiment_summary": sentiment_summary,
                    "trending_topics": trending_topics,
                    "data_source": feed_data.get("data_source"),
                    "timestamp": feed_data.get("timestamp"),
                }
            except Exception as e:
                return {"success": False, "error": f"Failed to fetch market news: {str(e)}"}

        elif name == "get_recent_scanner_signals":
            days = max(1, min(int(args.get("days", 7)), 90))
            cutoff = datetime.utcnow() - timedelta(days=days)

            query = db.query(ScannerSignalHistory).filter(ScannerSignalHistory.first_seen_at >= cutoff)
            strategy_name = str(args.get("strategy_name") or "").strip()
            if strategy_name:
                query = query.filter(ScannerSignalHistory.strategy_name.ilike(f"%{strategy_name}%"))

            signals = query.order_by(ScannerSignalHistory.first_seen_at.desc()).limit(500).all()
            if not signals:
                scope = f" for strategy '{strategy_name}'" if strategy_name else ""
                return {
                    "success": True,
                    "action": "recent_scanner_signals",
                    "days": days,
                    "signal_count": 0,
                    "message": f"No scanner signals fired in the last {days} days{scope}.",
                    "signals": [],
                }

            symbol_counts = defaultdict(int)
            strategy_counts = defaultdict(int)
            recent_rows = []
            for sig in signals:
                sym = (sig.symbol or "").upper().strip()
                st_name = sig.strategy_name or "Unknown"
                if sym:
                    symbol_counts[sym] += 1
                strategy_counts[st_name] += 1
                if len(recent_rows) < 12:
                    recent_rows.append({
                        "symbol": sig.symbol,
                        "strategy": sig.strategy_name,
                        "direction": sig.direction,
                        "ltp": sig.ltp,
                        "change_percent": sig.change_percent,
                        "first_seen_at": sig.first_seen_at.isoformat() if sig.first_seen_at else None,
                    })

            top_symbols = sorted(symbol_counts.items(), key=lambda item: item[1], reverse=True)[:8]
            top_strategies = sorted(strategy_counts.items(), key=lambda item: item[1], reverse=True)[:8]
            return {
                "success": True,
                "action": "recent_scanner_signals",
                "days": days,
                "signal_count": len(signals),
                "top_symbols": [{"symbol": sym, "count": count} for sym, count in top_symbols],
                "top_strategies": [{"strategy": st, "count": count} for st, count in top_strategies],
                "signals": recent_rows,
            }

        elif name == "get_trade_cost_summary":
            from sqlalchemy import func

            days = max(1, min(int(args.get("days", 30)), 365))
            cutoff = datetime.utcnow() - timedelta(days=days)
            summary = (
                db.query(
                    func.sum(TradeCost.total_cost).label("total_costs"),
                    func.sum(TradeCost.brokerage).label("total_brokerage"),
                    func.sum(TradeCost.stt_ctt).label("total_stt"),
                    func.sum(TradeCost.gst).label("total_gst"),
                    func.sum(TradeCost.exchange_txn_charge).label("total_exchange"),
                    func.count(TradeCost.id).label("total_trades"),
                )
                .filter(TradeCost.trade_date >= cutoff)
                .first()
            )

            total_trades = int(summary.total_trades or 0)
            total_costs = round(float(summary.total_costs or 0.0), 2)
            total_brokerage = round(float(summary.total_brokerage or 0.0), 2)
            total_stt = round(float(summary.total_stt or 0.0), 2)
            total_gst = round(float(summary.total_gst or 0.0), 2)
            total_exchange = round(float(summary.total_exchange or 0.0), 2)

            return {
                "success": True,
                "action": "trade_cost_summary",
                "days": days,
                "total_trades": total_trades,
                "total_costs": total_costs,
                "total_brokerage": total_brokerage,
                "total_stt": total_stt,
                "total_gst": total_gst,
                "total_exchange": total_exchange,
                "avg_cost_per_trade": round((total_costs / total_trades), 2) if total_trades else 0.0,
                "message": "No trade cost records found in this period." if total_trades == 0 else None,
            }

        elif name == "get_strategy_metrics":
            strategy = (
                db.query(ConditionStrategy)
                .filter(ConditionStrategy.name.ilike(f"%{args['strategy_name']}%"))
                .first()
            )
            if not strategy:
                return {"success": False, "error": f"No strategy matching '{args['strategy_name']}'"}

            bt = None
            if strategy.last_backtest_id:
                bt = db.query(ConditionStrategyBacktest).filter(
                    ConditionStrategyBacktest.id == strategy.last_backtest_id
                ).first()

            summary = (bt.result_dict or {}).get("summary", {}) if bt else {}
            cutoff7 = datetime.utcnow() - timedelta(days=7)
            recent_signals_count = (
                db.query(ScannerSignalHistory)
                .filter(
                    ScannerSignalHistory.strategy_id == strategy.id,
                    ScannerSignalHistory.first_seen_at >= cutoff7,
                )
                .count()
            )

            total_trades = (
                summary.get("total_trades")
                if summary.get("total_trades") is not None
                else summary.get("trades")
            )
            win_rate = (
                summary.get("win_rate")
                if summary.get("win_rate") is not None
                else summary.get("win_rate_pct")
            )

            period_days = None
            if bt and bt.start_date and bt.end_date:
                try:
                    period_days = (date.fromisoformat(bt.end_date) - date.fromisoformat(bt.start_date)).days
                except Exception:
                    period_days = None

            trades_per_day = None
            try:
                if period_days and period_days > 0 and total_trades is not None:
                    trades_per_day = round(float(total_trades) / float(period_days), 4)
            except Exception:
                trades_per_day = None

            return {
                "success": True,
                "action": "strategy_metrics",
                "strategy": {
                    "id": strategy.id,
                    "name": strategy.name,
                    "direction": strategy.direction,
                    "timeframe": strategy.timeframe,
                    "universe": strategy.universe,
                    "is_active": bool(strategy.is_active),
                },
                "backtest": {
                    "available": bt is not None,
                    "backtest_id": bt.id if bt else None,
                    "start_date": bt.start_date if bt else None,
                    "end_date": bt.end_date if bt else None,
                    "period_days": period_days,
                    "total_trades": total_trades,
                    "trades_per_day": trades_per_day,
                    "total_return_pct": summary.get("total_return_pct"),
                    "annual_return_pct": summary.get("annual_return_pct"),
                    "sharpe_ratio": summary.get("sharpe_ratio"),
                    "win_rate": win_rate,
                    "profit_factor": summary.get("profit_factor"),
                    "max_drawdown_pct": summary.get("max_drawdown_pct"),
                },
                "signals": {
                    "last_7d_count": recent_signals_count,
                    "last_scan": strategy.last_scan.isoformat() if strategy.last_scan else None,
                    "last_signal_count": strategy.last_signal_count,
                },
                "source": {
                    "strategy_table": "condition_strategies",
                    "backtest_table": "condition_strategy_backtests",
                    "signals_table": "scanner_signal_history",
                },
            }

        elif name == "get_watchlist_gameplan":
            watchlist = None
            if args.get("watchlist_name"):
                watchlist = (
                    db.query(Watchlist)
                    .filter(
                        Watchlist.name.ilike(f"%{args['watchlist_name']}%"),
                        Watchlist.is_active == True,
                    )
                    .order_by(Watchlist.is_default.desc(), Watchlist.updated_at.desc())
                    .first()
                )
            if not watchlist:
                watchlist = (
                    db.query(Watchlist)
                    .filter(Watchlist.is_active == True)
                    .order_by(Watchlist.is_default.desc(), Watchlist.updated_at.desc())
                    .first()
                )
            if not watchlist:
                return {"success": False, "error": "No active watchlists found. Create a watchlist first."}

            raw_symbols = watchlist.symbols or []
            if isinstance(raw_symbols, str):
                try:
                    raw_symbols = json.loads(raw_symbols)
                except Exception:
                    raw_symbols = [s.strip() for s in raw_symbols.split(",") if s.strip()]

            top_n = max(1, min(int(args.get("top_n", 8)), 25))
            symbols = [str(s).upper().strip() for s in raw_symbols if str(s).strip()][:top_n]
            if not symbols:
                return {"success": False, "error": f"Watchlist '{watchlist.name}' has no symbols yet."}

            cutoff7 = datetime.utcnow() - timedelta(days=7)
            recent_signals = (
                db.query(ScannerSignalHistory)
                .filter(ScannerSignalHistory.first_seen_at >= cutoff7)
                .order_by(ScannerSignalHistory.first_seen_at.desc())
                .limit(300)
                .all()
            )

            by_symbol = defaultdict(lambda: {
                "signal_count": 0,
                "strategies": [],
                "direction": None,
                "ltp": None,
                "change_percent": None,
                "status": None,
                "latest_signal_at": None,
            })
            for sig in recent_signals:
                sym = (sig.symbol or "").upper().strip()
                if sym not in symbols:
                    continue
                row = by_symbol[sym]
                row["signal_count"] += 1
                if sig.strategy_name and sig.strategy_name not in row["strategies"]:
                    row["strategies"].append(sig.strategy_name)
                if row["latest_signal_at"] is None or (sig.first_seen_at and sig.first_seen_at > row["latest_signal_at"]):
                    row["latest_signal_at"] = sig.first_seen_at
                    row["direction"] = sig.direction
                    row["ltp"] = sig.ltp
                    row["change_percent"] = sig.change_percent
                    row["status"] = sig.status

            open_positions = (
                db.query(ExecutionIntent)
                .filter(ExecutionIntent.status == "EXECUTED", ExecutionIntent.closed_at.is_(None))
                .all()
            )
            open_symbols = {(p.underlying or "").upper().strip(): p for p in open_positions}

            ranked = []
            for sym in symbols:
                signal_info = by_symbol[sym]
                direction = (signal_info.get("direction") or "").upper()
                priority_score = signal_info["signal_count"] * 3
                if direction in {"LONG", "BUY", "BULLISH"}:
                    priority_score += 1
                if open_symbols.get(sym):
                    priority_score += 2
                if signal_info.get("change_percent") is not None and abs(signal_info["change_percent"] or 0) >= 1:
                    priority_score += 1

                ranked.append({
                    "symbol": sym,
                    "priority_score": priority_score,
                    "recent_signal_count": signal_info["signal_count"],
                    "latest_direction": signal_info.get("direction"),
                    "latest_strategy": ", ".join(signal_info.get("strategies", [])[:3]) or None,
                    "latest_ltp": signal_info.get("ltp"),
                    "change_percent": signal_info.get("change_percent"),
                    "latest_status": signal_info.get("status"),
                    "latest_signal_at": signal_info["latest_signal_at"].isoformat() if signal_info.get("latest_signal_at") else None,
                    "has_open_position": sym in open_symbols,
                })

            ranked.sort(
                key=lambda row: (row["priority_score"], row["recent_signal_count"], row["has_open_position"]),
                reverse=True,
            )

            market_sentiment = {}
            try:

                resp = httpx.get(f"{INTERNAL_API_BASE}/sentiment/overall", headers=_get_internal_auth_headers(auth_token), timeout=15.0)
                if resp.status_code == 200 and isinstance(resp.json(), dict):
                    raw = resp.json()
                    market_sentiment = {
                        "sentiment": raw.get("sentiment"),
                        "sentiment_score": raw.get("sentiment_score"),
                        "fear_greed_index": raw.get("fear_greed_index"),
                        "fear_greed_interpretation": raw.get("fear_greed_interpretation"),
                    }
            except Exception:
                market_sentiment = {}

            notes = []
            if market_sentiment.get("sentiment"):
                notes.append(
                    f"Overall market tone is {market_sentiment['sentiment']} ({market_sentiment.get('sentiment_score', 'N/A')})."
                )
            if not any(row["recent_signal_count"] for row in ranked):
                notes.append("No recent scanner signals found for this watchlist in the last 7 days.")
            if ranked and ranked[0]["recent_signal_count"]:
                notes.append(f"Highest-priority symbol right now is {ranked[0]['symbol']} based on recent signal activity.")

            return {
                "success": True,
                "action": "watchlist_gameplan",
                "watchlist": {
                    "id": watchlist.id,
                    "name": watchlist.name,
                    "symbol_count": len(symbols),
                    "symbols": symbols,
                },
                "market_sentiment": market_sentiment,
                "priorities": ranked,
                "notes": notes,
            }

        elif name == "create_watchlist":
            wl_name = str(args.get("name") or "").strip()
            if not wl_name:
                return {"success": False, "error": "Watchlist name is required."}

            existing = db.query(Watchlist).filter(Watchlist.name.ilike(wl_name)).first()
            if existing:
                return {"success": False, "error": f"Watchlist '{existing.name}' already exists."}

            raw_symbols = args.get("symbols") or []
            symbols = sorted({str(s).strip().upper() for s in raw_symbols if str(s).strip()})
            is_default = bool(args.get("is_default", False))
            if is_default:
                db.query(Watchlist).filter(Watchlist.is_active == True).update({"is_default": False})  # noqa: E712

            wl = Watchlist(
                name=wl_name,
                description=(args.get("description") or None),
                symbols=symbols,
                is_default=is_default,
                is_active=True,
            )
            db.add(wl)
            db.commit()
            db.refresh(wl)
            return {
                "success": True,
                "action": "created_watchlist",
                "id": wl.id,
                "name": wl.name,
                "symbol_count": len(symbols),
                "symbols": symbols,
                "message": f"Created watchlist '{wl.name}' with {len(symbols)} symbols.",
            }

        elif name in {"add_watchlist_symbol", "remove_watchlist_symbol"}:
            symbol = str(args.get("symbol") or "").strip().upper()
            if not symbol:
                return {"success": False, "error": "Symbol is required."}

            watchlist = None
            wl_name = (args.get("watchlist_name") or "").strip()
            if wl_name:
                watchlist = (
                    db.query(Watchlist)
                    .filter(
                        Watchlist.name.ilike(f"%{wl_name}%"),
                        Watchlist.is_active == True,
                    )
                    .order_by(Watchlist.is_default.desc(), Watchlist.updated_at.desc())
                    .first()
                )
            if not watchlist:
                watchlist = (
                    db.query(Watchlist)
                    .filter(Watchlist.is_active == True)
                    .order_by(Watchlist.is_default.desc(), Watchlist.updated_at.desc())
                    .first()
                )
            if not watchlist:
                return {"success": False, "error": "No active watchlist found. Create one first."}

            symbols = list(watchlist.symbols or [])
            if name == "add_watchlist_symbol":
                if symbol in symbols:
                    return {
                        "success": True,
                        "action": "watchlist_symbol_exists",
                        "watchlist": watchlist.name,
                        "symbol": symbol,
                        "message": f"{symbol} is already in {watchlist.name}.",
                    }
                symbols.append(symbol)
                watchlist.symbols = sorted(set(symbols))
                db.commit()
                db.refresh(watchlist)
                return {
                    "success": True,
                    "action": "watchlist_symbol_added",
                    "watchlist": watchlist.name,
                    "symbol": symbol,
                    "symbol_count": len(watchlist.symbols or []),
                    "message": f"Added {symbol} to {watchlist.name}.",
                }

            confirmed = bool(args.get("confirmed", False))
            if not confirmed:
                return {
                    "success": True,
                    "action": "watchlist_remove_confirmation_required",
                    "requires_confirmation": True,
                    "message": f"Please confirm removal of {symbol} from {watchlist.name}.",
                    "confirmation_preview": {
                        "watchlist": watchlist.name,
                        "symbol": symbol,
                        "operation": "remove_watchlist_symbol",
                    },
                }

            if symbol not in symbols:
                return {"success": False, "error": f"{symbol} is not present in {watchlist.name}."}
            symbols.remove(symbol)
            watchlist.symbols = symbols
            db.commit()
            db.refresh(watchlist)
            return {
                "success": True,
                "action": "watchlist_symbol_removed",
                "watchlist": watchlist.name,
                "symbol": symbol,
                "symbol_count": len(watchlist.symbols or []),
                "message": f"Removed {symbol} from {watchlist.name}.",
            }

        elif name == "review_trade_journal":
            days = max(7, min(int(args.get("days", 30)), 365))
            focus = (args.get("focus") or "general").strip().lower()
            cutoff = datetime.utcnow() - timedelta(days=days)
            trades = (
                db.query(ExecutionIntent)
                .filter(ExecutionIntent.closed_at.isnot(None), ExecutionIntent.closed_at >= cutoff)
                .order_by(ExecutionIntent.closed_at.desc())
                .limit(500)
                .all()
            )
            if not trades:
                return {"success": False, "error": f"No closed trades found in the last {days} days."}

            total_pnl = sum((t.pnl or 0) for t in trades)
            wins = [t for t in trades if (t.pnl or 0) > 0]
            losses = [t for t in trades if (t.pnl or 0) < 0]
            win_total = sum((t.pnl or 0) for t in wins)
            loss_total = sum((t.pnl or 0) for t in losses)
            avg_win = round(win_total / len(wins), 2) if wins else 0.0
            avg_loss = round(loss_total / len(losses), 2) if losses else 0.0
            expectancy = round(total_pnl / len(trades), 2) if trades else 0.0

            by_strategy = defaultdict(list)
            by_day = defaultdict(list)
            by_time = defaultdict(list)
            exit_reasons = defaultdict(int)
            for trade in trades:
                by_strategy[trade.strategy or "Unknown"].append(trade)
                dt = trade.closed_at or trade.created_at
                if dt:
                    by_day[dt.strftime("%A")].append(trade)
                by_time[_trade_time_bucket(trade.created_at or trade.closed_at)].append(trade)
                exit_reasons[(trade.exit_reason or "Unspecified")] += 1

            strategy_rows = []
            for strategy_name, items in by_strategy.items():
                stats = _summarize_trade_group(items)
                strategy_rows.append({"strategy": strategy_name, **stats})
            strategy_rows.sort(key=lambda row: (row["pnl"], row["win_rate"]), reverse=True)

            day_rows = []
            for day_name, items in by_day.items():
                stats = _summarize_trade_group(items)
                day_rows.append({"day": day_name, **stats})
            day_rows.sort(key=lambda row: row["pnl"], reverse=True)

            time_rows = []
            for bucket, items in by_time.items():
                stats = _summarize_trade_group(items)
                time_rows.append({"time_block": bucket, **stats})
            time_rows.sort(key=lambda row: row["pnl"], reverse=True)

            best_trade = max(trades, key=lambda t: t.pnl or float("-inf"))
            worst_trade = min(trades, key=lambda t: t.pnl or float("inf"))

            coaching_flags = []
            if wins and losses and abs(avg_loss) > avg_win:
                coaching_flags.append("Average losses are larger than average winners.")
            weak_block = next((row for row in sorted(time_rows, key=lambda r: r["pnl"]) if row["trades"] >= 2 and row["pnl"] < 0), None)
            if weak_block:
                coaching_flags.append(
                    f"Weakest time block is {weak_block['time_block']} with {weak_block['trades']} trades and P&L of {_fmt(weak_block['pnl'])}."
                )
            manual_loss_count = sum(1 for t in losses if "manual" in (t.exit_reason or "").lower())
            if manual_loss_count >= 2:
                coaching_flags.append("Multiple losing trades were closed manually; review exit discipline.")
            if not coaching_flags:
                coaching_flags.append("No major red flags detected from journal stats in this lookback.")

            return {
                "success": True,
                "action": "journal_review",
                "focus": focus,
                "period_days": days,
                "summary": {
                    "total_trades": len(trades),
                    "winners": len(wins),
                    "losers": len(losses),
                    "win_rate": round(len(wins) / len(trades) * 100, 1),
                    "total_pnl": round(total_pnl, 2),
                    "avg_win": avg_win,
                    "avg_loss": avg_loss,
                    "expectancy": expectancy,
                    "profit_factor": _calc_profit_factor(win_total, loss_total),
                },
                "best_trade": {
                    "symbol": best_trade.underlying,
                    "strategy": best_trade.strategy,
                    "pnl": best_trade.pnl,
                    "closed_at": best_trade.closed_at.isoformat() if best_trade.closed_at else None,
                },
                "worst_trade": {
                    "symbol": worst_trade.underlying,
                    "strategy": worst_trade.strategy,
                    "pnl": worst_trade.pnl,
                    "closed_at": worst_trade.closed_at.isoformat() if worst_trade.closed_at else None,
                },
                "by_strategy": strategy_rows[:8],
                "by_day_of_week": day_rows,
                "by_time_block": time_rows,
                "top_exit_reasons": sorted(exit_reasons.items(), key=lambda item: item[1], reverse=True)[:6],
                "coaching_flags": coaching_flags,
            }

        elif name == "trade_autopsy":
            lookback_days = max(7, min(int(args.get("lookback_days", 90)), 365))
            cutoff = datetime.utcnow() - timedelta(days=lookback_days)
            query = db.query(ExecutionIntent).filter(
                ExecutionIntent.closed_at.isnot(None),
                ExecutionIntent.closed_at >= cutoff,
            )
            if args.get("intent_id"):
                query = query.filter(ExecutionIntent.intent_id == args["intent_id"])
            elif args.get("underlying"):
                query = query.filter(ExecutionIntent.underlying.ilike(f"%{args['underlying']}%"))

            trade = query.order_by(ExecutionIntent.closed_at.desc()).first()
            if not trade:
                return {"success": False, "error": "No matching closed trade found for autopsy."}

            hold_minutes = None
            if trade.created_at and trade.closed_at:
                hold_minutes = round((trade.closed_at - trade.created_at).total_seconds() / 60, 1)

            exit_reason = trade.exit_reason or "Unspecified"
            peak_profit_capture_pct = None
            if trade.max_unrealized_pnl and trade.max_unrealized_pnl > 0 and trade.pnl is not None:
                peak_profit_capture_pct = round((trade.pnl / trade.max_unrealized_pnl) * 100, 1)

            strengths = []
            coaching_flags = []
            if trade.tp is not None:
                strengths.append("Take-profit was defined on this trade.")
            if trade.sl is not None:
                strengths.append("Stop-loss was defined on this trade.")
            if trade.trailing_sl_pct:
                strengths.append(f"Trailing stop was enabled at {trade.trailing_sl_pct}%.")

            if "manual" in exit_reason.lower():
                coaching_flags.append("Manual exit recorded — verify it matched your written exit plan.")
            if peak_profit_capture_pct is not None and peak_profit_capture_pct < 30:
                coaching_flags.append(
                    f"Trade kept only {peak_profit_capture_pct}% of its peak open profit; review exit timing and trailing rules."
                )
            if (trade.pnl or 0) < 0 and trade.sl is None:
                coaching_flags.append("Losing trade had no saved stop-loss value; add one for cleaner risk control.")
            if (trade.pnl or 0) < 0 and trade.max_unrealized_pnl and trade.max_unrealized_pnl > 0:
                coaching_flags.append("The trade was green before closing red; focus on protecting open gains sooner.")
            if not coaching_flags:
                coaching_flags.append("System data looks orderly; review chart context and execution timing for nuance.")

            return {
                "success": True,
                "action": "trade_autopsy",
                "trade": {
                    "intent_id": trade.intent_id,
                    "symbol": trade.underlying,
                    "strategy": trade.strategy,
                    "opened_at": trade.created_at.isoformat() if trade.created_at else None,
                    "closed_at": trade.closed_at.isoformat() if trade.closed_at else None,
                    "holding_minutes": hold_minutes,
                    "pnl": trade.pnl,
                    "entry_credit": trade.entry_credit,
                    "avg_price": trade.avg_price,
                    "max_unrealized_pnl": trade.max_unrealized_pnl,
                    "peak_profit_capture_pct": peak_profit_capture_pct,
                    "exit_reason": exit_reason,
                    "tp": trade.tp,
                    "sl": trade.sl,
                    "trailing_sl_pct": trade.trailing_sl_pct,
                },
                "strengths": strengths,
                "coaching_flags": coaching_flags,
            }

        elif name == "run_scanner":
            strategy = (
                db.query(ConditionStrategy)
                .filter(ConditionStrategy.name.ilike(f"%{args['strategy_name']}%"))
                .first()
            )
            if not strategy:
                return {"success": False, "error": f"No scanner strategy matching '{args['strategy_name']}'. Check available strategies."}
            try:

                resp = httpx.post(
                    f"{INTERNAL_API_BASE}/condition-scanner/scan/{strategy.id}",
                    headers=_get_internal_auth_headers(auth_token),
                    timeout=60.0,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    signals = data.get("signals", [])
                    return {"success": True, "action": "ran_scanner", "strategy": strategy.name, "signals_found": len(signals), "signals": [s.get("symbol") for s in signals[:10]]}
                else:
                    return {"success": False, "error": f"Scanner returned HTTP {resp.status_code}"}
            except Exception as e:
                return {"success": False, "error": f"Scanner call failed: {str(e)}"}

        elif name == "close_position":
            underlying = str(args.get("underlying") or "").strip().upper()
            reference = str(args.get("reference") or "").strip().lower()

            open_query = db.query(ExecutionIntent).filter(
                ExecutionIntent.status == "EXECUTED",
                ExecutionIntent.closed_at.is_(None),
            )

            if underlying:
                intent = (
                    open_query
                    .filter(ExecutionIntent.underlying.ilike(f"%{underlying}%"))
                    .order_by(ExecutionIntent.created_at.desc())
                    .first()
                )
                if not intent:
                    return {"success": False, "error": f"No open position found for '{underlying}'"}
            else:
                open_positions = open_query.order_by(ExecutionIntent.created_at.desc()).all()
                if not open_positions:
                    return {"success": False, "error": "No open positions found right now."}

                if reference in {"current", "latest", "open", "active", "position", "trade", ""}:
                    if reference in {"current", "latest"} or len(open_positions) == 1:
                        intent = open_positions[0]
                    else:
                        symbols = ", ".join(dict.fromkeys(pos.underlying for pos in open_positions[:5]))
                        return {
                            "success": False,
                            "error": f"You have multiple open positions ({symbols}). Please specify which symbol to close.",
                        }
                else:
                    intent = open_positions[0]

            try:

                resp = httpx.post(
                    f"{INTERNAL_API_BASE}/exit/manual/{intent.intent_id}",
                    headers=_get_internal_auth_headers(auth_token),
                    timeout=30.0,
                )
                if resp.status_code == 200:
                    data = resp.json()
                    return {"success": True, "action": "closed_position", "underlying": intent.underlying, "strategy": intent.strategy, "pnl": data.get("final_pnl")}
                else:
                    return {"success": False, "error": f"Exit returned HTTP {resp.status_code}: {resp.text[:200]}"}
            except Exception as e:
                return {"success": False, "error": f"Exit call failed: {str(e)}"}

        elif name == "place_trade":
            symbol = _normalize_trade_symbol(args["symbol"])
            action = args["action"].upper()
            quantity = int(args["quantity"])
            product = args.get("product", "CNC").upper()
            order_type = args.get("order_type", "MARKET").upper()
            exchange = args.get("exchange", "NSE").upper()
            price = args.get("price")
            dry_run = _as_bool(args.get("dry_run", False))
            confirmed = _as_bool(args.get("confirmed", False))

            if not symbol:
                return {"success": False, "error": "Invalid or empty trading symbol."}

            if order_type == "LIMIT" and price is None:
                return {"success": False, "error": "price is required for LIMIT orders"}
            if quantity <= 0:
                return {"success": False, "error": "quantity must be greater than 0"}
            if quantity > AI_MAX_ORDER_QTY:
                return {
                    "success": False,
                    "error": (
                        f"Order blocked by risk guardrail: quantity {quantity} exceeds "
                        f"AI_MAX_ORDER_QTY={AI_MAX_ORDER_QTY}"
                    ),
                }

            open_positions_count = (
                db.query(ExecutionIntent)
                .filter(
                    ExecutionIntent.status == "EXECUTED",
                    ExecutionIntent.closed_at.is_(None),
                )
                .count()
            )
            if open_positions_count >= AI_MAX_OPEN_POSITIONS:
                return {
                    "success": False,
                    "error": (
                        "Order blocked by risk guardrail: "
                        f"open positions {open_positions_count} reached limit "
                        f"AI_MAX_OPEN_POSITIONS={AI_MAX_OPEN_POSITIONS}"
                    ),
                }

            if AI_MAX_DAILY_LOSS_INR > 0:
                day_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
                closed_today = (
                    db.query(ExecutionIntent)
                    .filter(
                        ExecutionIntent.closed_at.isnot(None),
                        ExecutionIntent.closed_at >= day_start,
                    )
                    .all()
                )
                realized_pnl_today = sum(t.pnl or 0 for t in closed_today)
                if realized_pnl_today <= -abs(AI_MAX_DAILY_LOSS_INR):
                    return {
                        "success": False,
                        "error": (
                            "Order blocked by risk guardrail: "
                            f"today realized P&L is ₹{realized_pnl_today:,.2f}, below daily loss limit "
                            f"₹{-abs(AI_MAX_DAILY_LOSS_INR):,.2f}"
                        ),
                    }

            if dry_run:
                return {
                    "success": True,
                    "action": "simulated_trade",
                    "dry_run": True,
                    "would_place": {
                        "symbol": symbol,
                        "trade_action": action,
                        "quantity": quantity,
                        "product": product,
                        "order_type": order_type,
                        "exchange": exchange,
                        "price": price,
                    },
                    "message": "Dry run only. No order was placed.",
                }

            if AI_REQUIRE_TRADE_CONFIRMATION and not confirmed:
                return {
                    "success": True,
                    "action": "trade_confirmation_required",
                    "requires_confirmation": True,
                    "message": "Please confirm this live order. Send: confirm place trade.",
                    "order_preview": {
                        "symbol": symbol,
                        "trade_action": action,
                        "quantity": quantity,
                        "product": product,
                        "order_type": order_type,
                        "exchange": exchange,
                        "price": price,
                    },
                }

            try:
                from app.core.broker.zerodha.client import get_kite_client
                kite = get_kite_client()
            except Exception as e:
                return {"success": False, "error": f"Zerodha not connected: {str(e)}"}

            try:
                # KiteConnect does not accept a market_protection kwarg.
                # Zerodha requires MARKET orders on NSE/BSE to have a price
                # tolerance buffer.  We implement this by converting MARKET
                # orders to LIMIT orders priced at LTP ± AI_MARKET_PROTECTION_PCT%.
                # This is identical to what Zerodha's own web UI does internally.
                effective_order_type = order_type
                effective_price = price

                if order_type == "MARKET" and AI_MARKET_PROTECTION_PCT > 0:
                    try:
                        from app.core.market.provider import fetch_ltp as _fetch_ltp
                        _ltp_map = _fetch_ltp([symbol])
                        ltp = _ltp_map.get(symbol)
                        if ltp and ltp > 0:
                            pct = AI_MARKET_PROTECTION_PCT / 100.0
                            if action == "BUY":
                                effective_price = round(ltp * (1 + pct), 2)
                            else:
                                effective_price = round(ltp * (1 - pct), 2)
                            effective_order_type = "LIMIT"
                            logger.info(
                                "Market protection: converting MARKET→LIMIT for %s %s "
                                "ltp=%.2f protection=%s%% effective_price=%.2f",
                                action, symbol, ltp, AI_MARKET_PROTECTION_PCT, effective_price,
                            )
                        else:
                            logger.warning(
                                "Could not fetch LTP for %s; falling back to plain MARKET order", symbol
                            )
                    except Exception as mp_err:
                        logger.warning(
                            "Market protection LTP fetch failed (%s); falling back to plain MARKET order", mp_err
                        )

                order_payload = {
                    "variety": kite.VARIETY_REGULAR,
                    "exchange": exchange,
                    "tradingsymbol": symbol,
                    "transaction_type": (
                        kite.TRANSACTION_TYPE_BUY if action == "BUY"
                        else kite.TRANSACTION_TYPE_SELL
                    ),
                    "quantity": quantity,
                    "order_type": (
                        kite.ORDER_TYPE_LIMIT if effective_order_type == "LIMIT"
                        else kite.ORDER_TYPE_MARKET
                    ),
                    "product": {
                        "CNC": kite.PRODUCT_CNC,
                        "MIS": kite.PRODUCT_MIS,
                        "NRML": kite.PRODUCT_NRML,
                    }.get(product, kite.PRODUCT_CNC),
                    "validity": kite.VALIDITY_DAY,
                    "price": effective_price if effective_order_type == "LIMIT" else None,
                }

                order_id = kite.place_order(**order_payload)
                logger.info(
                    "AI placed trade: %s %s x%s %s effective_type=%s price=%s order_id=%s",
                    action, symbol, quantity, product,
                    effective_order_type, effective_price, order_id,
                )

                # ── Write to trade journal ─────────────────────────────────
                try:
                    import uuid as _uuid
                    from app.core.utils.time import now_ist as _now_ist
                    _intent_id = f"AI-{_uuid.uuid4().hex[:12].upper()}"
                    _ticket = {
                        "legs": [
                            {
                                "symbol": symbol,
                                "action": action,
                                "quantity": quantity,
                                "product": product,
                                "order_type": effective_order_type,
                                "exchange": exchange,
                                "price": effective_price,
                                "order_id": str(order_id),
                            }
                        ]
                    }
                    _intent = ExecutionIntent(
                        run_id=0,
                        intent_id=_intent_id,
                        strategy="AI_TRADE",
                        underlying=symbol,
                        ticket=_ticket,
                        status="EXECUTED",
                        executed=True,
                        expires_at=_now_ist(),
                        avg_price=effective_price,
                        entry_credit=effective_price if action == "SELL" else None,
                        execution_result={
                            "order_id": str(order_id),
                            "action": action,
                            "quantity": quantity,
                            "product": product,
                            "exchange": exchange,
                            "order_type": effective_order_type,
                            "price": effective_price,
                            "placed_via": "AI_CHAT",
                        },
                    )
                    db.add(_intent)
                    db.commit()
                    logger.info("AI trade journal entry created: %s", _intent_id)
                    # Create StockHolding for holdings tracking
                    try:
                        from app.api.routes.holdings import create_stock_holding, has_open_holding
                        if not has_open_holding(db, symbol):
                            create_stock_holding(
                                db,
                                symbol=symbol,
                                direction=action,
                                quantity=quantity,
                                entry_price=float(effective_price or 0),
                                strategy_name="AI_TRADE",
                                source="AI_CHAT",
                                execution_mode="LIVE",
                                order_id=str(order_id),
                            )
                            db.commit()
                    except Exception as _h_err:
                        logger.warning("Could not create AI StockHolding: %s", _h_err)
                except Exception as _journal_err:
                    logger.warning("Could not write AI trade to journal: %s", _journal_err)
                # ─────────────────────────────────────────────────────────────

                return {
                    "success": True,
                    "action": "placed_trade",
                    "order_id": str(order_id),
                    "symbol": symbol,
                    "trade_action": action,
                    "quantity": quantity,
                    "product": product,
                    "order_type": order_type,
                    "effective_order_type": effective_order_type,
                    "exchange": exchange,
                    "price": effective_price,
                }
            except Exception as e:
                logger.error("AI place_trade error: %s", e)
                return {"success": False, "error": str(e)}

        elif name == "get_stock_quote":
            raw_symbol = _normalize_trade_symbol(str(args.get("symbol") or ""))
            if not raw_symbol:
                return {"success": False, "error": "symbol is required"}
            exchange = str(args.get("exchange") or "NSE").upper()
            try:
                from app.services.market_data_service import get_market_data_service as _get_mds
                _mds = _get_mds()
                # Try full quote via active broker (Zerodha or INDMoney)
                _spot = _mds.get_spot_quote(raw_symbol)
                data = {"last_price": _spot.last_price, "ohlc": {"open": _spot.open, "high": _spot.high, "low": _spot.low, "close": _spot.close}, "volume": _spot.volume} if _spot else None
                if data is None:
                    return {"success": False, "error": f"Could not fetch quote for {raw_symbol}. Check broker connection and symbol."}
                return {
                    "success": True,
                    "symbol": raw_symbol,
                    "exchange": exchange,
                    "ltp": data.get("last_price"),
                    "open": (data.get("ohlc") or {}).get("open"),
                    "high": (data.get("ohlc") or {}).get("high"),
                    "low": (data.get("ohlc") or {}).get("low"),
                    "close": (data.get("ohlc") or {}).get("close"),
                    "volume": data.get("volume"),
                    "buy_quantity": data.get("buy_quantity"),
                    "sell_quantity": data.get("sell_quantity"),
                    "lower_circuit": data.get("lower_circuit_limit"),
                    "upper_circuit": data.get("upper_circuit_limit"),
                    "oi": data.get("oi"),
                }
            except Exception as e:
                return {"success": False, "error": f"Quote fetch failed: {e}"}

        elif name == "get_portfolio_summary":
            include_closed_today = _as_bool(args.get("include_closed_today", False))
            open_pos = (
                db.query(ExecutionIntent)
                .filter(ExecutionIntent.status == "EXECUTED", ExecutionIntent.closed_at.is_(None))
                .order_by(ExecutionIntent.created_at.desc())
                .all()
            )
            total_unrealized = sum(t.unrealized_pnl or 0 for t in open_pos)
            positions = []
            for t in open_pos:
                positions.append({
                    "symbol": t.underlying,
                    "strategy": t.strategy,
                    "entry_price": t.avg_price,
                    "unrealized_pnl": t.unrealized_pnl,
                    "sl": t.sl,
                    "tp": t.tp,
                    "trailing_sl_pct": t.trailing_sl_pct,
                    "opened_at": t.created_at.isoformat() if t.created_at else None,
                })

            result = {
                "success": True,
                "open_count": len(open_pos),
                "total_unrealized_pnl": round(total_unrealized, 2),
                "positions": positions,
            }

            if include_closed_today:
                today_start = datetime.utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
                closed_today = (
                    db.query(ExecutionIntent)
                    .filter(
                        ExecutionIntent.closed_at.isnot(None),
                        ExecutionIntent.closed_at >= today_start,
                    )
                    .all()
                )
                realized_pnl_today = sum(t.pnl or 0 for t in closed_today)
                result["closed_today"] = len(closed_today)
                result["realized_pnl_today"] = round(realized_pnl_today, 2)
                result["total_pnl_today"] = round(total_unrealized + realized_pnl_today, 2)

            return result

        elif name == "set_position_sl_tp":
            underlying = _normalize_trade_symbol(str(args.get("underlying") or ""))
            if not underlying:
                return {"success": False, "error": "underlying symbol is required"}
            intent = (
                db.query(ExecutionIntent)
                .filter(
                    ExecutionIntent.status == "EXECUTED",
                    ExecutionIntent.closed_at.is_(None),
                    ExecutionIntent.underlying.ilike(f"%{underlying}%"),
                )
                .order_by(ExecutionIntent.created_at.desc())
                .first()
            )
            if not intent:
                return {"success": False, "error": f"No open position found for '{underlying}'"}

            updated = []
            if "sl" in args and args["sl"] is not None:
                intent.sl = float(args["sl"])
                updated.append(f"SL=₹{args['sl']}")
            if "tp" in args and args["tp"] is not None:
                intent.tp = float(args["tp"])
                updated.append(f"TP=₹{args['tp']}")
            if "trailing_sl_pct" in args and args["trailing_sl_pct"] is not None:
                intent.trailing_sl_pct = float(args["trailing_sl_pct"])
                updated.append(f"Trailing SL={args['trailing_sl_pct']}%")

            if not updated:
                return {"success": False, "error": "Provide at least one of: sl, tp, trailing_sl_pct"}

            db.commit()
            return {
                "success": True,
                "action": "updated_sl_tp",
                "symbol": intent.underlying,
                "intent_id": intent.intent_id,
                "updated": updated,
                "sl": intent.sl,
                "tp": intent.tp,
                "trailing_sl_pct": intent.trailing_sl_pct,
            }

        elif name == "add_nse_news_to_watchlist":
            from app.core.market.scheduler import _classify_filing_impact
            from app.api.routes.nse_data import _nse_get as _nse_fetch

            impact_filter = str(args.get("impact_filter") or "HIGH_AND_MEDIUM").upper()
            max_symbols = max(1, min(int(args.get("max_symbols") or 10), 25))
            allowed_impacts = {"HIGH"} if impact_filter == "HIGH" else {"HIGH", "MEDIUM"}

            # Fetch NSE announcements
            try:
                data = _nse_fetch(
                    "/api/corporate-announcements",
                    "/companies-listing/corporate-filings-announcements",
                    params={"index": "equities"},
                )
            except Exception as e:
                return {"success": False, "error": f"NSE fetch failed: {e}"}

            rows = data if isinstance(data, list) else (data.get("data") or [] if data else [])
            if not rows:
                return {"success": False, "error": "No NSE announcements available right now."}

            # Collect unique high-impact symbols
            seen: set[str] = set()
            matched: list[dict] = []
            for row in rows[:100]:
                symbol = (row.get("symbol") or "").strip().upper()
                if not symbol or symbol in seen:
                    continue
                headline = (
                    row.get("desc") or row.get("attchmntText") or
                    row.get("subject") or row.get("purpose") or ""
                ).strip()
                category = (row.get("attchmntType") or row.get("category") or "").strip()
                impact = _classify_filing_impact(headline, category)
                if impact not in allowed_impacts:
                    continue
                seen.add(symbol)
                matched.append({
                    "symbol": symbol,
                    "headline": headline[:120],
                    "impact": impact,
                    "category": category,
                })
                if len(matched) >= max_symbols:
                    break

            if not matched:
                return {
                    "success": True,
                    "action": "nse_news_watchlist",
                    "added": [],
                    "skipped": [],
                    "message": "No high-impact NSE filings found right now.",
                }

            # Resolve watchlist
            wl_name = (args.get("watchlist_name") or "").strip()
            watchlist = None
            if wl_name:
                watchlist = (
                    db.query(Watchlist)
                    .filter(Watchlist.name.ilike(f"%{wl_name}%"), Watchlist.is_active == True)
                    .order_by(Watchlist.is_default.desc(), Watchlist.updated_at.desc())
                    .first()
                )
            if not watchlist:
                watchlist = (
                    db.query(Watchlist)
                    .filter(Watchlist.is_active == True)
                    .order_by(Watchlist.is_default.desc(), Watchlist.updated_at.desc())
                    .first()
                )
            if not watchlist:
                return {"success": False, "error": "No active watchlist found. Create one first."}

            existing = list(watchlist.symbols or [])
            added, skipped = [], []
            for item in matched:
                sym = item["symbol"]
                if sym in existing:
                    skipped.append(sym)
                else:
                    existing.append(sym)
                    added.append({"symbol": sym, "headline": item["headline"], "impact": item["impact"]})

            if added:
                watchlist.symbols = sorted(set(existing))
                db.commit()
                db.refresh(watchlist)

            return {
                "success": True,
                "action": "nse_news_watchlist",
                "watchlist": watchlist.name,
                "added_count": len(added),
                "skipped_count": len(skipped),
                "added": added,
                "skipped": skipped,
                "message": (
                    f"Added {len(added)} symbol(s) from high-impact NSE news to '{watchlist.name}'."
                    if added else
                    f"All {len(skipped)} symbol(s) were already in '{watchlist.name}'."
                ),
            }

        elif name == "get_wealth_summary":
            try:
                from app.api.routes.wealth import _build_summary
                summary = _build_summary(db)
                return {"success": True, **summary}
            except Exception as e:
                return {"success": False, "error": f"Wealth summary failed: {e}"}

        elif name == "get_wealth_assets":
            try:
                asset_type_filter = str(args.get("asset_type") or "").strip().upper()
                query = db.query(WealthAsset).filter_by(is_active=True)
                if asset_type_filter:
                    query = query.filter(WealthAsset.asset_type == asset_type_filter)
                assets = query.order_by(WealthAsset.asset_type).all()
                return {
                    "success": True,
                    "count": len(assets),
                    "assets": [
                        {
                            "id": a.id,
                            "asset_type": a.asset_type,
                            "name": a.name,
                            "institution": a.institution,
                            "invested_amount": a.invested_amount,
                            "current_value": a.current_value,
                            "gain": round((a.current_value or 0) - (a.invested_amount or 0), 2),
                            "gain_pct": round(((a.current_value or 0) - (a.invested_amount or 0)) / a.invested_amount * 100, 2) if a.invested_amount else 0,
                            "interest_rate": a.interest_rate,
                            "maturity_date": a.maturity_date.isoformat() if a.maturity_date else None,
                            "units": a.units,
                            "notes": a.notes,
                            "last_updated": a.last_updated.isoformat() if a.last_updated else None,
                        }
                        for a in assets
                    ],
                }
            except Exception as e:
                return {"success": False, "error": f"Wealth assets fetch failed: {e}"}

        elif name == "get_mf_folios":
            try:
                folios = db.query(MFFolio).order_by(MFFolio.current_value.desc()).all()
                total_invested = sum(f.invested_amount or 0 for f in folios)
                total_current = sum(f.current_value or 0 for f in folios)
                return {
                    "success": True,
                    "count": len(folios),
                    "total_invested": round(total_invested, 2),
                    "total_current_value": round(total_current, 2),
                    "total_gain": round(total_current - total_invested, 2),
                    "folios": [
                        {
                            "scheme_name": f.scheme_name,
                            "amc": f.amc,
                            "category": f.category,
                            "units": f.units,
                            "avg_nav": f.avg_nav,
                            "current_nav": f.current_nav,
                            "invested_amount": f.invested_amount,
                            "current_value": f.current_value,
                            "gain": round((f.current_value or 0) - (f.invested_amount or 0), 2),
                            "gain_pct": round(((f.current_value or 0) - (f.invested_amount or 0)) / f.invested_amount * 100, 2) if f.invested_amount else 0,
                            "xirr": f.xirr,
                            "nav_date": f.nav_date.isoformat() if f.nav_date else None,
                        }
                        for f in folios
                    ],
                }
            except Exception as e:
                return {"success": False, "error": f"MF folios fetch failed: {e}"}

        elif name == "get_sip_summary":
            try:
                from app.api.routes.wealth import get_sip_summary as _get_sip
                result = _get_sip(db)
                return {"success": True, **result}
            except Exception as e:
                return {"success": False, "error": f"SIP summary failed: {e}"}

        elif name == "get_wealth_transactions":
            try:
                limit = max(1, min(int(args.get("limit", 50)), 500))
                asset_type_filter = str(args.get("asset_type") or "").strip().upper()
                query = db.query(WealthTransaction).order_by(WealthTransaction.txn_date.desc())
                if asset_type_filter:
                    query = query.filter(WealthTransaction.asset_type == asset_type_filter)
                txns = query.limit(limit).all()
                return {
                    "success": True,
                    "count": len(txns),
                    "transactions": [
                        {
                            "id": t.id,
                            "asset_type": t.asset_type,
                            "asset_name": t.asset_name,
                            "txn_date": t.txn_date.isoformat(),
                            "txn_type": t.txn_type,
                            "amount": t.amount,
                            "units": t.units,
                            "nav_or_price": t.nav_or_price,
                            "notes": t.notes,
                        }
                        for t in txns
                    ],
                }
            except Exception as e:
                return {"success": False, "error": f"Wealth transactions fetch failed: {e}"}

        elif name == "add_wealth_asset":
            try:
                from datetime import date as _date
                maturity_date = args.get("maturity_date")
                if maturity_date and isinstance(maturity_date, str):
                    maturity_date = _date.fromisoformat(maturity_date)
                asset = WealthAsset(
                    asset_type=args["asset_type"].upper(),
                    name=args["name"],
                    institution=args.get("institution"),
                    invested_amount=float(args["invested_amount"]),
                    current_value=float(args["current_value"]),
                    interest_rate=args.get("interest_rate"),
                    maturity_date=maturity_date,
                    units=args.get("units"),
                    notes=args.get("notes"),
                )
                db.add(asset)
                db.commit()
                db.refresh(asset)
                return {
                    "success": True,
                    "action": "added_wealth_asset",
                    "id": asset.id,
                    "name": asset.name,
                    "asset_type": asset.asset_type,
                    "invested_amount": asset.invested_amount,
                    "current_value": asset.current_value,
                }
            except Exception as e:
                return {"success": False, "error": f"Add wealth asset failed: {e}"}

        elif name == "update_wealth_asset":
            try:
                asset = db.query(WealthAsset).filter(
                    WealthAsset.name.ilike(f"%{args['name']}%"),
                    WealthAsset.is_active == True,
                ).first()
                if not asset:
                    return {"success": False, "error": f"No active asset matching '{args['name']}'"}
                for field in ("current_value", "invested_amount", "interest_rate", "units", "notes"):
                    if args.get(field) is not None:
                        setattr(asset, field, args[field])
                from datetime import datetime as _dt
                asset.last_updated = _dt.utcnow()
                db.commit()
                return {
                    "success": True,
                    "action": "updated_wealth_asset",
                    "name": asset.name,
                    "current_value": asset.current_value,
                    "invested_amount": asset.invested_amount,
                }
            except Exception as e:
                return {"success": False, "error": f"Update wealth asset failed: {e}"}

        elif name == "add_wealth_transaction":
            try:
                from datetime import date as _date
                txn_date = args["txn_date"]
                if isinstance(txn_date, str):
                    txn_date = _date.fromisoformat(txn_date)
                txn = WealthTransaction(
                    asset_type=args["asset_type"].upper(),
                    asset_name=args["asset_name"],
                    txn_date=txn_date,
                    txn_type=args["txn_type"].upper(),
                    amount=float(args["amount"]),
                    units=args.get("units"),
                    nav_or_price=args.get("nav_or_price"),
                    notes=args.get("notes"),
                )
                db.add(txn)
                db.commit()
                db.refresh(txn)
                return {
                    "success": True,
                    "action": "added_wealth_transaction",
                    "id": txn.id,
                    "asset_name": txn.asset_name,
                    "txn_type": txn.txn_type,
                    "amount": txn.amount,
                    "txn_date": str(txn.txn_date),
                }
            except Exception as e:
                return {"success": False, "error": f"Add wealth transaction failed: {e}"}

        elif name == "get_nse_actions":
            symbol = str(args.get("symbol") or "").strip().upper()
            data_type = str(args.get("data_type") or "all").strip().lower()
            try:
                from app.api.routes.nse_data import _nse_get
                results: dict = {"success": True, "action": "nse_actions", "symbol": symbol or None}

                if data_type in ("announcements", "all"):
                    params = {"index": "equities"}
                    if symbol:
                        params["symbol"] = symbol
                    raw = _nse_get("/api/corporate-announcements", "/companies-listing/corporate-filings-announcements", params=params)
                    rows = raw if isinstance(raw, list) else (raw.get("data") or [] if raw else [])
                    announcements = []
                    from app.core.market.scheduler import _classify_filing_impact as _cfi
                    for row in rows[:20]:
                        sym = (row.get("symbol") or "").strip()
                        if symbol and sym.upper() != symbol:
                            continue
                        headline = (row.get("desc") or row.get("attchmntText") or row.get("subject") or "").strip()
                        category = (row.get("attchmntType") or "Announcement").strip()
                        if headline:
                            announcements.append({
                                "symbol": sym or symbol,
                                "company": row.get("sm_name") or row.get("companyName") or sym,
                                "headline": headline,
                                "category": category,
                                "impact": _cfi(headline, category),
                                "date": row.get("sort_date") or row.get("date") or "",
                                "pdf_url": row.get("attchmntFile") or "",
                            })
                    results["announcements"] = announcements
                    results["announcement_count"] = len(announcements)

                if data_type in ("corporate_actions", "all"):
                    raw = _nse_get("/api/corporates-corporateActions", "/companies-listing/corporate-filings-corporate-actions", params={"index": "equities"})
                    rows = raw if isinstance(raw, list) else (raw.get("data") or [] if raw else [])
                    corp_actions = []
                    for row in rows[:20]:
                        sym = (row.get("symbol") or "").strip().upper()
                        if symbol and sym != symbol:
                            continue
                        corp_actions.append({
                            "symbol": sym,
                            "company": row.get("companyName") or row.get("name") or sym,
                            "action_type": row.get("purpose") or row.get("subject") or "Corporate Action",
                            "ex_date": row.get("exDate") or row.get("exDt") or "",
                            "record_date": row.get("recordDate") or "",
                            "details": row.get("remarks") or "",
                        })
                    results["corporate_actions"] = corp_actions
                    results["corporate_action_count"] = len(corp_actions)

                if data_type in ("insider_trading", "all"):
                    raw = _nse_get("/api/corporate-announcements", "/companies-listing/corporate-filings-announcements", params={"index": "sast"})
                    rows = raw if isinstance(raw, list) else (raw.get("data") or [] if raw else [])
                    insider = []
                    for row in rows[:15]:
                        sym = (row.get("symbol") or "").strip().upper()
                        if symbol and sym != symbol:
                            continue
                        headline = (row.get("desc") or row.get("attchmntText") or row.get("subject") or "").strip()
                        if not sym or not headline:
                            continue
                        hl_lower = headline.lower()
                        direction = "BUY" if any(w in hl_lower for w in ["acqui", "purchas", "bought", "buy", "increase"]) else "SELL" if any(w in hl_lower for w in ["sell", "sold", "decreas", "dispos"]) else "CHANGE"
                        insider.append({
                            "symbol": sym,
                            "company": row.get("sm_name") or row.get("companyName") or sym,
                            "headline": headline,
                            "direction": direction,
                            "date": row.get("sort_date") or "",
                        })
                    results["insider_trading"] = insider
                    results["insider_count"] = len(insider)

                return results
            except Exception as e:
                return {"success": False, "error": f"NSE actions fetch failed: {e}"}

        elif name == "get_orders_today":
            try:
                from app.core.broker.zerodha.client import get_kite_client
                kite = get_kite_client()
            except Exception as e:
                return {"success": False, "error": f"Zerodha not connected: {e}"}
            try:
                orders = kite.orders() or []
                today_str = datetime.utcnow().strftime("%Y-%m-%d")
                today_orders = []
                for o in orders:
                    order_ts = str(o.get("order_timestamp") or o.get("exchange_timestamp") or "")
                    if today_str in order_ts or not order_ts:
                        today_orders.append({
                            "order_id": o.get("order_id"),
                            "symbol": o.get("tradingsymbol"),
                            "exchange": o.get("exchange"),
                            "action": o.get("transaction_type"),
                            "quantity": o.get("quantity"),
                            "filled_quantity": o.get("filled_quantity"),
                            "price": o.get("price") or o.get("average_price"),
                            "order_type": o.get("order_type"),
                            "product": o.get("product"),
                            "status": o.get("status"),
                            "timestamp": order_ts,
                        })
                return {
                    "success": True,
                    "total_orders": len(today_orders),
                    "orders": today_orders,
                }
            except Exception as e:
                return {"success": False, "error": f"Could not fetch orders: {e}"}

        elif name == "get_fundamentals":
            symbol = str(args.get("symbol") or "").strip().upper()
            if not symbol:
                return {"success": False, "error": "symbol is required"}
            try:
                from app.api.routes.fundamentals import _get_or_refresh
                data = _get_or_refresh(symbol)
                return {
                    "success": True,
                    "symbol": data.get("symbol"),
                    "company_name": data.get("company_name"),
                    "sector": data.get("sector"),
                    "industry": data.get("industry"),
                    "about": (data.get("about") or "")[:300],
                    "pe_ratio": data.get("pe_ratio"),
                    "roe": data.get("roe"),
                    "roce": data.get("roce"),
                    "eps": data.get("eps"),
                    "opm_pct": data.get("opm_pct"),
                    "npm_pct": data.get("npm_pct"),
                    "debt_to_equity": data.get("debt_to_equity"),
                    "market_cap": data.get("market_cap"),
                    "book_value": data.get("book_value"),
                    "dividend_yield": data.get("dividend_yield"),
                    "week52_high": data.get("week52_high"),
                    "week52_low": data.get("week52_low"),
                    "from_cache": data.get("from_cache"),
                }
            except Exception as e:
                return {"success": False, "error": f"Fundamentals fetch failed: {e}"}

        elif name == "run_screener":
            try:
                from app.api.routes.screener import ScreenerFilters, filter_stocks
                import asyncio
                preset_name = str(args.get("preset") or "").strip().lower()
                if preset_name:
                    from app.api.routes.screener import get_presets
                    presets_data = asyncio.get_event_loop().run_until_complete(get_presets())
                    preset = next((p for p in presets_data["presets"] if p["id"] == preset_name), None)
                    filter_args = preset["filters"] if preset else {}
                else:
                    filter_args = {k: v for k, v in args.items() if k != "preset" and v is not None}
                filters = ScreenerFilters(**filter_args)
                result = asyncio.get_event_loop().run_until_complete(filter_stocks(filters))
                top = result.get("results", [])[:10]
                return {
                    "success": True,
                    "count": result.get("count"),
                    "total_scanned": result.get("total_scanned"),
                    "preset_used": preset_name or None,
                    "results": [{"symbol": s["symbol"], "ltp": s["ltp"], "change_percent": s["change_percent"], "rsi": s["rsi"], "sector": s["sector"], "pe_ratio": s["pe_ratio"], "roe": s["roe"]} for s in top],
                }
            except Exception as e:
                return {"success": False, "error": f"Screener failed: {e}"}

        elif name == "get_swing_scan":
            try:
                import asyncio
                from app.api.routes.swing_scanner import scan_for_opportunities
                strategy = str(args.get("strategy") or "all")
                min_score = int(args.get("min_score") or 60)
                result = asyncio.get_event_loop().run_until_complete(
                    scan_for_opportunities(strategy=strategy, min_score=min_score, universe="NIFTY50", db=db)
                )
                top = result.get("opportunities", [])[:10]
                return {
                    "success": True,
                    "matches_found": result.get("matches_found"),
                    "total_scanned": result.get("total_scanned"),
                    "data_source": result.get("data_source"),
                    "opportunities": [{"symbol": o["symbol"], "signal": o["signal"], "strength": o["strength"], "patterns": o["patterns"], "rsi": o["indicators"].get("rsi"), "ltp": o["ltp"], "change_percent": o["change_percent"]} for o in top],
                }
            except Exception as e:
                return {"success": False, "error": f"Swing scan failed: {e}"}

        elif name == "get_vix":
            try:
                import asyncio
                from app.api.routes.nse_data import get_vix as _get_vix
                result = asyncio.get_event_loop().run_until_complete(_get_vix())
                return {"success": True, **result}
            except Exception as e:
                return {"success": False, "error": f"VIX fetch failed: {e}"}

        elif name == "get_fii_dii":
            try:
                from app.api.routes.fii_dii import _get_data, _compute_summary
                data = _get_data()
                summary = _compute_summary(data)
                return {"success": True, **summary}
            except Exception as e:
                return {"success": False, "error": f"FII/DII fetch failed: {e}"}

        else:
            return {"success": False, "error": f"Unknown tool: {name}"}

    except Exception as e:
        logger.exception("Tool execution error for %s: %s", name, e)
        return {"success": False, "error": str(e)}

# ── Agentic LLM call with function-calling loop ────────────────────────────

_MEMORY_MAX_TURNS = int(os.getenv("AI_MEMORY_MAX_TURNS", "40"))
_MEMORY_CONTEXT_TURNS = int(os.getenv("AI_MEMORY_CONTEXT_TURNS", "20"))


def _load_memory(db: Session, user_id: str) -> list[dict]:
    rows = (
        db.query(AIConversationMemory)
        .filter(AIConversationMemory.user_id == user_id)
        .order_by(AIConversationMemory.created_at.desc())
        .limit(_MEMORY_CONTEXT_TURNS)
        .all()
    )
    return [{"role": r.role, "content": r.content} for r in reversed(rows)]


def _save_memory(db: Session, user_id: str, role: str, content: str) -> None:
    try:
        db.add(AIConversationMemory(user_id=user_id, role=role, content=content))
        db.commit()
        keep_ids = (
            db.query(AIConversationMemory.id)
            .filter(AIConversationMemory.user_id == user_id)
            .order_by(AIConversationMemory.created_at.desc())
            .limit(_MEMORY_MAX_TURNS)
            .subquery()
        )
        db.query(AIConversationMemory).filter(
            AIConversationMemory.user_id == user_id,
            ~AIConversationMemory.id.in_(keep_ids),
        ).delete(synchronize_session=False)
        db.commit()
    except Exception as exc:
        logger.warning("AI memory save failed: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass


def _clear_memory(db: Session, user_id: str) -> int:
    try:
        count = (
            db.query(AIConversationMemory)
            .filter(AIConversationMemory.user_id == user_id)
            .delete()
        )
        db.commit()
        return count
    except Exception as exc:
        logger.warning("AI memory clear failed: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
        return 0


def _call_llm(
    message: str,
    history: list,
    db: Session,
    voice_mode: bool = False,
    assistant_style: str | None = None,
    auth_token: str | None = None,
    user_id: str = "default",
) -> tuple[str, list]:
    """
    Run the LLM with agentic tool support.
    Returns (answer_text, actions_list).
    actions_list contains dicts describing each action taken.
    """
    if not LLM_API_KEY:
        return (
            "⚙️ AI not configured.\n\n"
            "Set **GROQ_API_KEY** in your .env file (free at console.groq.com) "
            "and restart the backend.\n\n"
            "Model used: " + ", ".join(get_model_candidates()),
            [],
        )

    context = _build_context(db)
    system = SYSTEM_PROMPT.format(context=context)

    requested_style = (assistant_style or "").strip().lower()
    if voice_mode or requested_style == "jarvis":
        system += """

JARVIS VOICE MODE:
- Sound like a calm, elite trading copilot.
- Reply in 1 to 3 crisp spoken sentences unless the user asks for detail.
- Put the answer or action first, then one short risk note if needed.
- For live orders, summarize the order preview and wait for explicit confirmation before execution.
- Avoid filler, markdown, bullet points, or verbose explanations in voice mode.
"""

    # Load persistent memory and merge with in-session history
    persistent = _load_memory(db, user_id)
    merged_history = persistent
    seen = {(h["role"], h["content"]) for h in persistent}
    for h in history[-20:]:
        if (h.get("role"), h.get("content")) not in seen:
            merged_history.append(h)
    messages = [{"role": "system", "content": system}]
    for h in merged_history[-20:]:
        # Skip malformed history entries (e.g. empty assistant messages from
        # previous failed turns) — Groq 400s if content='' with no tool_calls.
        if not h.get("content") and h.get("role") == "assistant":
            continue
        messages.append({"role": h["role"], "content": h["content"]})
    messages.append({"role": "user", "content": message})

    actions_taken: list[dict] = []
    max_tool_rounds = 8  # prevent infinite loops
    tool_choice = _preferred_tool_choice(message, history)

    for _round in range(max_tool_rounds):
        response_data, model_used, error = request_chat_completion(
            messages,
            tools=TOOLS,
            tool_choice=tool_choice,
            timeout=30.0,
            caller="ai_chat",
        )
        if not response_data:
            return f"⚠️ LLM error: {error or 'No response from configured models'}", actions_taken

        choice = response_data["choices"][0]
        assistant_message = choice["message"]
        finish_reason = choice.get("finish_reason", "stop")

        safe_message: dict = {"role": "assistant"}
        if assistant_message.get("tool_calls"):
            safe_message["tool_calls"] = assistant_message["tool_calls"]
            raw_content = assistant_message.get("content")
            if raw_content:
                safe_message["content"] = raw_content
        else:
            content_str = assistant_message.get("content") or ""
            safe_message["content"] = content_str

        has_tool_calls = bool(assistant_message.get("tool_calls"))

        if has_tool_calls:
            messages.append(safe_message)

            for tc in assistant_message["tool_calls"]:
                tool_name = tc["function"]["name"]
                try:
                    tool_args = json.loads(tc["function"]["arguments"])
                except json.JSONDecodeError:
                    tool_args = {}

                logger.info("AI tool call via %s: %s(%s)", model_used or LLM_MODEL, tool_name, tool_args)
                result = _execute_tool(tool_name, tool_args, db, auth_token=auth_token)
                actions_taken.append({"tool": tool_name, "args": tool_args, "result": result, "model": model_used})

                messages.append({
                    "role": "tool",
                    "tool_call_id": tc["id"],
                    "content": json.dumps(result),
                })
                tool_choice = "auto"

            continue  # next round — let LLM summarise tool results

        # No tool calls — this is (or should be) the final text answer.
        final_text = assistant_message.get("content") or ""

        if final_text:
            # Only append meaningful assistant messages to history
            messages.append(safe_message)
            if voice_mode or requested_style == "jarvis":
                final_text = _normalize_voice_answer(final_text)
            _save_memory(db, user_id, "user", message)
            _save_memory(db, user_id, "assistant", final_text)
            return final_text, actions_taken

        # Empty content + no tool calls: provider ignored forced tool_choice.
        # Retry with tool_choice="auto" so the LLM picks freely.
        # Do NOT append the empty message — it would become "last from assistant".
        if tool_choice != "auto":
            tool_choice = "auto"
            continue

        # Already auto and still empty — give up gracefully
        return "Sorry, I could not get a response. Please try again.", actions_taken

    # Exhausted tool rounds — ask LLM one final time without tool access to summarise
    messages.append({
        "role": "user",
        "content": (
            "Please summarise what you found and what actions were completed based on the tool results above. "
            "Keep it concise and do not call any more tools."
        ),
    })
    response_data, _, error = request_chat_completion(messages, timeout=30.0, caller="ai_chat")
    if response_data:
        final_text = response_data["choices"][0]["message"].get("content") or ""
        if voice_mode or requested_style == "jarvis":
            final_text = _normalize_voice_answer(final_text)
        return final_text, actions_taken
    if error:
        logger.warning("AI chat final summary failed across configured models: %s", error)
    return "I completed the requested actions. Please review the results above.", actions_taken


@router.post("/query")
def chat_query(req: ChatRequest, request: Request, db: Session = Depends(get_db)):
    try:
        voice_mode = bool(req.voice_mode) or (req.assistant_style or "").strip().lower() == "jarvis"
        auth_header = request.headers.get("authorization") or ""
        auth_token = auth_header.split(" ", 1)[1].strip() if auth_header.lower().startswith("bearer ") else None

        direct_action = _extract_direct_ai_action(req.message)
        if direct_action:
            tool_name, tool_args = direct_action
            result = _execute_tool(tool_name, tool_args, db, auth_token=auth_token)
            actions = [{"tool": tool_name, "args": tool_args, "result": result}]
            answer = _summarize_direct_action(tool_name, result, voice_mode=voice_mode)
            return {"ok": True, "answer": answer, "actions": actions}

        user_id = request.headers.get("x-user-id") or "default"
        answer, actions = _call_llm(
            req.message,
            req.history,
            db,
            voice_mode=voice_mode,
            assistant_style=req.assistant_style,
            auth_token=auth_token,
            user_id=user_id,
        )
        return {"ok": True, "answer": answer, "actions": actions}
    except Exception as e:
        return {"ok": False, "answer": f"Error: {str(e)}", "actions": []}

@router.delete("/memory")
def clear_chat_memory(request: Request, db: Session = Depends(get_db)):
    """Clear all stored conversation memory for the calling user."""
    user_id = request.headers.get("x-user-id") or "default"
    count = _clear_memory(db, user_id)
    return {"ok": True, "cleared_turns": count, "user_id": user_id}


@router.get("/memory/count")
def get_memory_count(request: Request, db: Session = Depends(get_db)):
    """Return how many turns are stored for the calling user."""
    user_id = request.headers.get("x-user-id") or "default"
    count = (
        db.query(AIConversationMemory)
        .filter(AIConversationMemory.user_id == user_id)
        .count()
    )
    return {"ok": True, "stored_turns": count, "user_id": user_id}
