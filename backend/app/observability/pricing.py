"""LLM rate card, in USD per 1M tokens.

* Keyed by **base model id**: dated/preview/numbered ids and ``models/`` prefixes
  collapse onto their base model (``normalize_model_id``).
* ``PRICE_CHANGES`` rows apply from a date; a call is priced by its trace's start
  date.
* ``LLM_PRICING_OVERRIDES`` (JSON ``{"model": {"input": .., "output": ..}}``)
  fixes a price without a deploy.
* A model missing here is recorded at $0 with ``priced=false`` (shown as "no
  price" in Traces-ui and counted in ``unpriced_calls``).

Prices were taken from public listings on ``PRICES_VERIFIED_ON``; check
https://ai.google.dev/gemini-api/docs/pricing and https://groq.com/pricing
before relying on them for billing.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime
from functools import lru_cache
from typing import Any

from app.observability import trace_config

logger = logging.getLogger(__name__)

PRICES_VERIFIED_ON = "2026-12-17"


@dataclass(frozen=True)
class ModelPrice:
    provider: str
    input: float
    output: float
    cached_input: float | None = None
    cache_write: float | None = None
    long_context_above: int | None = None
    long_input: float | None = None
    long_output: float | None = None
    long_cached_input: float | None = None
    self_hosted: bool = False
    free_tier: bool = False
    note: str = ""


@dataclass(frozen=True)
class PriceChange:
    model: str
    effective: date
    price: ModelPrice


RATE_CARD: dict[str, ModelPrice] = {
    # Google Gemini (paid tier, text). Long-context rates apply above 200k input.
    "gemini-3-pro-preview": ModelPrice(
        "google",
        2.00,
        12.00,
        cached_input=0.20,
        long_context_above=200_000,
        long_input=4.00,
        long_output=18.00,
        long_cached_input=0.40,
        note="preview model",
    ),
    # Checked 2026-12-22 against Google's announcement and its pricing page.
    "gemini-3.1-flash-lite": ModelPrice("google", 0.25, 1.50, cached_input=0.025),
    "gemini-2.5-pro": ModelPrice(
        "google",
        1.25,
        10.00,
        cached_input=0.125,
        long_context_above=200_000,
        long_input=2.50,
        long_output=15.00,
        long_cached_input=0.25,
    ),
    "gemini-2.5-flash": ModelPrice("google", 0.30, 2.50, cached_input=0.03),
    "gemini-2.5-flash-lite": ModelPrice("google", 0.10, 0.40, cached_input=0.01),
    "gemini-2.0-flash": ModelPrice("google", 0.10, 0.40, cached_input=0.025),
    "gemini-2.0-flash-lite": ModelPrice("google", 0.075, 0.30),
    # Groq (on-demand).
    "llama-3.3-70b-versatile": ModelPrice("groq", 0.59, 0.79),
    "llama-3.1-70b-versatile": ModelPrice(
        "groq", 0.59, 0.79, note="retired on Groq; kept to price old traces"
    ),
    "llama-3.1-8b-instant": ModelPrice("groq", 0.05, 0.08),
}

# Providers whose every model has the same price.
PROVIDER_DEFAULTS: dict[str, ModelPrice] = {
    "nvidia": ModelPrice(
        "nvidia",
        0.0,
        0.0,
        free_tier=True,
        note="NVIDIA API Catalog developer credits: no per-token charge",
    ),
    "ollama": ModelPrice("ollama", 0.0, 0.0, self_hosted=True, note="self-hosted"),
}

PRICE_CHANGES: list[PriceChange] = []

_PROVIDER_ALIASES = {
    "google": "google",
    "gemini": "google",
    "google-genai": "google",
    "google_genai": "google",
    "googlegenai": "google",
    "chatgooglegenerativeai": "google",
    "vertex": "google",
    "vertexai": "google",
    "openai": "openai",
    "chatopenai": "openai",
    "anthropic": "anthropic",
    "chatanthropic": "anthropic",
    "groq": "groq",
    "chatgroq": "groq",
    "nvidia": "nvidia",
    "nvidia_nim": "nvidia",
    "chatnvidia": "nvidia",
    "ollama": "ollama",
    "chatollama": "ollama",
    "huggingface": "huggingface",
}

_SNAPSHOT_SUFFIXES = (
    re.compile(r"-preview-\d{2}-\d{2,4}$"),
    re.compile(r"-exp-\d{2}-\d{2,4}$"),
    re.compile(r"-\d{2}-\d{4}$"),
    re.compile(r"-\d{4}-?\d{2}-?\d{2}$"),
    re.compile(r"-\d{3}$"),
    re.compile(r"-latest$"),
)


def canonical_provider(provider: str | None, model: str | None = None) -> str | None:
    """Map SDK / LangChain names to the rate-card vendor."""
    if provider:
        key = re.sub(r"[\s]", "", str(provider)).lower()
        return _PROVIDER_ALIASES.get(key, key)
    m = (model or "").lower()
    if m.startswith(("gemini", "models/gemini")):
        return "google"
    if m.startswith(("gpt-", "o1", "o3", "o4")):
        return "openai"
    if m.startswith("claude"):
        return "anthropic"
    return None


def normalize_model_id(model: str | None) -> str:
    m = (model or "").strip().lower()
    for prefix in ("models/", "google/"):
        if m.startswith(prefix):
            m = m[len(prefix) :]
    return m


def _strip_snapshot(model: str) -> str:
    for pattern in _SNAPSHOT_SUFFIXES:
        stripped = pattern.sub("", model)
        if stripped != model:
            return stripped
    return model


def is_snapshot_of(model: str, base: str) -> bool:
    return model == base or model.startswith(base + "-")


@lru_cache(maxsize=8)
def _parse_overrides(raw: str) -> dict[str, ModelPrice]:
    out: dict[str, ModelPrice] = {}
    try:
        data = json.loads(raw)
    except ValueError:
        logger.warning("LLM_PRICING_OVERRIDES is not valid JSON; ignored")
        return out
    if not isinstance(data, dict):
        return out
    for model, spec in data.items():
        if not isinstance(spec, dict):
            continue
        try:
            fields = {
                k: v for k, v in spec.items() if k in ModelPrice.__dataclass_fields__
            }
            fields.setdefault("provider", canonical_provider(None, model) or "unknown")
            fields.setdefault("input", 0.0)
            fields.setdefault("output", 0.0)
            out[normalize_model_id(model)] = ModelPrice(**fields)
        except TypeError:
            logger.warning("LLM_PRICING_OVERRIDES entry for %s ignored", model)
    return out


def overrides() -> dict[str, ModelPrice]:
    raw = trace_config.env("LLM_PRICING_OVERRIDES") or ""
    return _parse_overrides(raw) if raw.strip() else {}


def _card_at(when: date | None) -> dict[str, ModelPrice]:
    when = when or date.today()
    card = dict(RATE_CARD)
    for change in sorted(PRICE_CHANGES, key=lambda c: c.effective):
        if change.effective <= when:
            card[change.model] = change.price
    card.update(overrides())
    return card


def resolve(
    provider: str | None, model: str | None, *, when: date | None = None
) -> tuple[str, ModelPrice | None]:
    """Return ``(rate_key, price)`` for a call; price is ``None`` if unknown."""
    norm = normalize_model_id(model)
    card = _card_at(when)
    if norm in card:
        return norm, card[norm]
    base = _strip_snapshot(norm)
    if base in card:
        return base, card[base]
    candidates = [k for k in card if is_snapshot_of(base, k)]
    if candidates:
        key = max(candidates, key=len)
        return key, card[key]
    vendor = canonical_provider(provider, model)
    if vendor in PROVIDER_DEFAULTS:
        return norm or vendor, PROVIDER_DEFAULTS[vendor]
    return norm, None


def cost_breakdown(
    provider: str | None,
    model: str | None,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cached_input_tokens: int = 0,
    cache_write_tokens: int = 0,
    when: date | datetime | None = None,
) -> dict[str, Any]:
    """Price one call. ``input_tokens`` is the whole prompt incl. cache."""
    day = when.date() if isinstance(when, datetime) else when
    rate_key, price = resolve(provider, model, when=day)
    if price is None:
        return {"cost_usd": 0.0, "priced": False, "rate_key": rate_key}
    long_ctx = bool(
        price.long_context_above and input_tokens > price.long_context_above
    )
    in_rate = (
        price.long_input if long_ctx and price.long_input is not None else price.input
    )
    out_rate = (
        price.long_output
        if long_ctx and price.long_output is not None
        else price.output
    )
    cached_rate = (
        price.long_cached_input
        if long_ctx and price.long_cached_input is not None
        else price.cached_input
    )
    cached = max(0, int(cached_input_tokens or 0))
    written = max(0, int(cache_write_tokens or 0))
    fresh = max(0, int(input_tokens or 0) - cached - written)
    input_cost = fresh * in_rate
    cached_cost = cached * (cached_rate if cached_rate is not None else in_rate)
    write_cost = written * (
        price.cache_write if price.cache_write is not None else in_rate
    )
    output_cost = max(0, int(output_tokens or 0)) * out_rate
    total = (input_cost + cached_cost + write_cost + output_cost) / 1_000_000
    return {
        "cost_usd": round(total, 10),
        "priced": True,
        "rate_key": rate_key,
        "long_context": long_ctx,
        "self_hosted": price.self_hosted,
        "free_tier": price.free_tier,
    }


def rate_card_rows(when: date | None = None) -> list[dict[str, Any]]:
    """Rows for ``GET /traces/rate-card``."""
    when = when or date.today()
    over = overrides()
    card = _card_at(when)
    rows: list[dict[str, Any]] = []
    for model, price in card.items():
        upcoming = [
            {"effective": c.effective.isoformat(), **asdict(c.price)}
            for c in PRICE_CHANGES
            if c.model == model and c.effective > when
        ]
        rows.append(
            {
                "model": model,
                **asdict(price),
                "override": model in over,
                "upcoming": upcoming,
            }
        )
    for vendor, price in PROVIDER_DEFAULTS.items():
        rows.append(
            {
                "model": f"{vendor}/*",
                **asdict(price),
                "override": False,
                "upcoming": [],
            }
        )
    rows.sort(key=lambda r: (r["provider"], -r["input"], r["model"]))
    return rows
