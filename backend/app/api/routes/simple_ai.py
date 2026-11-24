import logging
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from app.services.llm_service import (
    LLM_MODEL,
    LLM_PROVIDER,
    call_llm,
    call_llm_with_provider,
    is_available,
    list_configured_models,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/simple-ai", tags=["Simple AI"])

DEFAULT_SYSTEM_PROMPT = (
    "You are an expert AI assistant for Indian financial markets (NSE/BSE). "
    "You specialise in equity trading, F&O, technical analysis, fundamental analysis, "
    "portfolio management, and algorithmic trading strategies. "
    "Answer clearly, directly, and concisely. Use ₹ for Indian rupees. "
    "When asked for code, provide working Python examples using standard libraries. "
    "Never invent prices, P&L figures, or market data — say 'data not available' if unsure."
)


class ChatMessage(BaseModel):
    role: Literal["user", "assistant", "system"]
    content: str = Field(min_length=1, max_length=8000)


class SimpleChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)
    history: list[ChatMessage] = Field(default_factory=list)
    system_prompt: str | None = None
    temperature: float = Field(default=0.3, ge=0.0, le=1.5)
    max_tokens: int = Field(default=1500, ge=50, le=8000)
    # playground: "provider::model_name" e.g. "gemini::gemini-2.0-flash"
    model_id: str | None = None


def _build_messages(message: str, history: list[ChatMessage], system_prompt: str) -> list[dict]:
    msgs: list[dict] = [{"role": "system", "content": system_prompt}]
    for item in history[-10:]:
        msgs.append({"role": item.role, "content": item.content.strip()})
    msgs.append({"role": "user", "content": message.strip()})
    return msgs


@router.get("/health")
def simple_ai_health() -> dict:
    return {
        "ok": True,
        "provider": LLM_PROVIDER,
        "model": LLM_MODEL,
        "configured": is_available(),
        "chat_endpoint": "/simple-ai/chat",
        "models_endpoint": "/simple-ai/models",
    }


@router.get("/models")
def simple_ai_models() -> dict:
    """Return all configured provider/model combos for the playground UI."""
    return {"models": list_configured_models()}


@router.post("/chat")
def simple_ai_chat(req: SimpleChatRequest) -> dict:
    if not is_available():
        raise HTTPException(status_code=503, detail="No LLM provider is configured")

    system_prompt = req.system_prompt or DEFAULT_SYSTEM_PROMPT

    # Playground: route to a specific provider::model
    if req.model_id and "::" in req.model_id:
        provider_id, model_name = req.model_id.split("::", 1)
        messages = _build_messages(req.message, req.history, system_prompt)
        answer, error = call_llm_with_provider(
            messages,
            provider_id=provider_id,
            model_name=model_name,
            max_tokens=req.max_tokens,
            temperature=req.temperature,
            timeout=30.0,
            caller="playground",
        )
        if not answer:
            raise HTTPException(status_code=502, detail=error or "Model returned no response")
        return {"ok": True, "provider": provider_id, "model": model_name, "answer": answer}

    # Default: use primary provider with normal fallback chain
    messages = _build_messages(req.message, req.history, system_prompt)
    # call_llm uses a flat prompt; use request_chat_completion for history support
    from app.services.llm_service import request_chat_completion
    response_json, model_used, error = request_chat_completion(
        messages,
        max_tokens=req.max_tokens,
        temperature=req.temperature,
        timeout=30.0,
        caller="simple_ai",
    )
    if not response_json:
        raise HTTPException(status_code=502, detail=error or "LLM returned no response")

    try:
        answer = response_json["choices"][0]["message"].get("content", "").strip()
    except Exception:
        raise HTTPException(status_code=502, detail="Failed to parse LLM response")

    return {
        "ok": True,
        "provider": LLM_PROVIDER,
        "model": model_used or LLM_MODEL,
        "answer": answer,
    }
