"""
Telegram Bot Webhook — bridges Telegram messages to the FastTrade AI chat pipeline.

Setup:
  1. Set TELEGRAM_BOT_TOKEN and TELEGRAM_WEBHOOK_SECRET in backend/.env
  2. Register webhook once:
       curl "https://api.telegram.org/bot<TOKEN>/setWebhook" \
            -d "url=https://<your-host>/telegram/webhook" \
            -d "secret_token=<TELEGRAM_WEBHOOK_SECRET>"
  3. Optionally restrict to your chat_id via TELEGRAM_ALLOWED_CHAT_IDS (comma-separated).
"""

import hashlib
import hmac
import json
import logging
import os

import httpx
from fastapi import APIRouter, Request, Response
from sqlalchemy.orm import Session

from app.db.session import SessionLocal

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/telegram", tags=["Telegram Bot"])

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_WEBHOOK_SECRET = os.getenv("TELEGRAM_WEBHOOK_SECRET", "")
_raw_allowed = os.getenv("TELEGRAM_ALLOWED_CHAT_IDS", "")
ALLOWED_CHAT_IDS: set[str] = {c.strip() for c in _raw_allowed.split(",") if c.strip()}

_TG_API = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}"


def _send_message(chat_id: int | str, text: str) -> None:
    """Send a plain-text message to a Telegram chat (fire-and-forget)."""
    if not TELEGRAM_BOT_TOKEN:
        logger.warning("TELEGRAM_BOT_TOKEN not set — cannot send message")
        return
    # Telegram max message length is 4096 chars
    chunks = [text[i : i + 4000] for i in range(0, len(text), 4000)]
    for chunk in chunks:
        try:
            httpx.post(
                f"{_TG_API}/sendMessage",
                json={"chat_id": chat_id, "text": chunk, "parse_mode": "Markdown"},
                timeout=15.0,
            )
        except Exception as exc:
            logger.warning("Telegram sendMessage failed: %s", exc)


def _verify_secret(request_secret: str | None) -> bool:
    """Verify the X-Telegram-Bot-Api-Secret-Token header."""
    if not TELEGRAM_WEBHOOK_SECRET:
        return True  # no secret configured — allow all (dev mode)
    if not request_secret:
        return False
    # Constant-time comparison
    expected = hmac.new(
        TELEGRAM_WEBHOOK_SECRET.encode(),
        TELEGRAM_WEBHOOK_SECRET.encode(),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(request_secret, TELEGRAM_WEBHOOK_SECRET)


@router.post("/webhook")
async def telegram_webhook(request: Request):
    """Receive Telegram updates and respond via AI chat."""
    # ── 1. Verify secret token ────────────────────────────────────────────────
    secret_header = request.headers.get("x-telegram-bot-api-secret-token")
    if not _verify_secret(secret_header):
        logger.warning("Telegram webhook: invalid secret token")
        return Response(status_code=403)

    try:
        body = await request.json()
    except Exception:
        return Response(status_code=400)

    # ── 2. Extract message ────────────────────────────────────────────────────
    message = body.get("message") or body.get("edited_message")
    if not message:
        return Response(status_code=200)  # ignore non-message updates (polls, etc.)

    chat_id = message.get("chat", {}).get("id")
    text = (message.get("text") or "").strip()

    if not chat_id or not text:
        return Response(status_code=200)

    # ── 3. Allowed-list check ─────────────────────────────────────────────────
    if ALLOWED_CHAT_IDS and str(chat_id) not in ALLOWED_CHAT_IDS:
        logger.warning("Telegram: blocked chat_id=%s (not in allowed list)", chat_id)
        _send_message(chat_id, "⛔ You are not authorised to use this bot.")
        return Response(status_code=200)

    # ── 4. Handle commands ────────────────────────────────────────────────────
    if text.startswith("/start"):
        _send_message(
            chat_id,
            "👋 *FastTrade AI* is ready.\n\n"
            "Ask me anything — stock prices, market overview, swing ideas, "
            "portfolio P&L, FII/DII flows, or place a trade.\n\n"
            "Examples:\n"
            "• `tell me about RELIANCE`\n"
            "• `market overview`\n"
            "• `give me swing trade ideas`\n"
            "• `buy 10 TCS`",
        )
        return Response(status_code=200)

    if text.startswith("/help"):
        _send_message(
            chat_id,
            "*FastTrade AI — Quick Help*\n\n"
            "Just type naturally. I can:\n"
            "• Fetch live quotes & fundamentals\n"
            "• Show market sentiment, VIX, FII/DII\n"
            "• Run screener & swing scanner\n"
            "• Review your portfolio & journal\n"
            "• Place / close trades (with confirmation)\n"
            "• Manage watchlists & budgets\n\n"
            "Type `/clear` to reset conversation memory.",
        )
        return Response(status_code=200)

    if text.startswith("/clear"):
        db: Session = SessionLocal()
        try:
            from app.api.routes.ai_chat import _clear_memory
            count = _clear_memory(db, str(chat_id))
            _send_message(chat_id, f"🧹 Memory cleared ({count} turns removed).")
        finally:
            db.close()
        return Response(status_code=200)

    # ── 5. Send typing indicator (best-effort) ────────────────────────────────
    try:
        httpx.post(
            f"{_TG_API}/sendChatAction",
            json={"chat_id": chat_id, "action": "typing"},
            timeout=5.0,
        )
    except Exception:
        pass

    # ── 6. Call AI chat pipeline ──────────────────────────────────────────────
    db: Session = SessionLocal()
    try:
        from app.api.routes.ai_chat import _call_llm

        answer, _ = _call_llm(
            message=text,
            history=[],          # memory is loaded inside _call_llm via user_id
            db=db,
            voice_mode=False,
            assistant_style=None,
            auth_token=None,
            user_id=str(chat_id),
        )
    except Exception as exc:
        logger.exception("Telegram AI call failed: %s", exc)
        answer = f"⚠️ Error: {exc}"
    finally:
        db.close()

    # ── 7. Reply ──────────────────────────────────────────────────────────────
    _send_message(chat_id, answer)
    return Response(status_code=200)
