"""
Конфиг агента: модели, гиперпараметры, LangSmith-трейсинг. Одна точка истины (ADR-019).

Выбор LLM и гиперпараметров — осознанный (см. ARCHITECTURE ADR-019):
- Router/Grader — дешёвая быстрая модель, temperature=0 (классификация, нужна детерминированность).
- Answer (синтез) — сильная модель, низкая temperature (faithfulness важнее креатива).
  ANSWER_MODEL вынесен в env → A/B «GPT-4o vs Claude» переключается одной переменной (ADR-020).
- Vision (скриншот при запросе) — Claude Sonnet (как на индексации, ADR-010).
"""

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(PROJECT_ROOT / ".env")

# --- LangSmith: трейсинг включается сам, если задан ключ (иначе тихо выключен) ---
if os.getenv("LANGSMITH_API_KEY"):
    os.environ.setdefault("LANGSMITH_TRACING", "true")
    os.environ.setdefault("LANGCHAIN_TRACING_V2", "true")  # совместимость
    os.environ.setdefault("LANGSMITH_PROJECT",
                          os.getenv("LANGSMITH_PROJECT", "product-knowledge-agent"))

# --- модели ---
ROUTER_MODEL = os.getenv("ROUTER_MODEL", "gpt-4o-mini")
ANSWER_MODEL = os.getenv("ANSWER_MODEL", "gpt-4o")       # A/B: gpt-4o | claude-sonnet-4-6
VISION_MODEL = os.getenv("VISION_MODEL", "claude-sonnet-4-6")

# --- гиперпараметры синтеза ответа (обоснование — ADR-019) ---
ANSWER_TEMPERATURE = float(os.getenv("ANSWER_TEMPERATURE", "0.1"))
ANSWER_TOP_P = float(os.getenv("ANSWER_TOP_P", "1.0"))
ANSWER_MAX_TOKENS = int(os.getenv("ANSWER_MAX_TOKENS", "900"))

# --- параметры графа ---
RETRIEVAL_TOP_K = int(os.getenv("RETRIEVAL_TOP_K", "5"))
MAX_RETRIEVE_ATTEMPTS = int(os.getenv("MAX_RETRIEVE_ATTEMPTS", "2"))  # лимит цикла refine


def chat(model, temperature=0.0, max_tokens=512, top_p=1.0):
    """Фабрика chat-LLM: claude* → Anthropic, иначе OpenAI. Возврат langchain ChatModel."""
    if model.startswith("claude"):
        from langchain_anthropic import ChatAnthropic
        return ChatAnthropic(model=model, temperature=temperature, max_tokens=max_tokens)
    from langchain_openai import ChatOpenAI
    return ChatOpenAI(model=model, temperature=temperature, max_tokens=max_tokens, top_p=top_p)


def answer_llm(model=None):
    """LLM для синтеза ответа (с гиперпараметрами из конфига; model переопределяется для A/B)."""
    return chat(model or ANSWER_MODEL, temperature=ANSWER_TEMPERATURE,
                max_tokens=ANSWER_MAX_TOKENS, top_p=ANSWER_TOP_P)


def router_llm():
    """Дешёвый детерминированный LLM для роутера/грейдера."""
    return chat(ROUTER_MODEL, temperature=0.0, max_tokens=256)


def langsmith_on():
    return bool(os.getenv("LANGSMITH_API_KEY"))
