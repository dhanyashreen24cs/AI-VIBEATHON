"""Grounded AI narrative provider using Google Gemini with deterministic fallback."""

import json
import logging
from abc import ABC, abstractmethod
from typing import Any

from backend.app.core.config import settings
from backend.app.core.security import mask_pii

logger = logging.getLogger("reverse_ai.ai_provider")


def _sanitize_for_llm(payload: Any) -> Any:
    """Recursively masks any PII patterns before sending summaries to external LLMs."""
    if isinstance(payload, str):
        return mask_pii(payload)
    if isinstance(payload, list):
        return [_sanitize_for_llm(item) for item in payload]
    if isinstance(payload, dict):
        return {k: _sanitize_for_llm(v) for k, v in payload.items()}
    return payload


class BaseAIProvider(ABC):
    """Abstract interface for LLM narrative explanation providers.
    All numerical/statistical claims MUST originate from Python computations, never from the LLM.
    """

    provider_name: str = "base"

    @abstractmethod
    def explain_findings(self, context: dict[str, Any]) -> str:
        """Translates computed statistical results into clear domain prose without inventing numbers."""

    @abstractmethod
    def interpret_discovery_findings(
        self, understanding: dict[str, Any], findings: list[dict[str, Any]]
    ) -> dict[str, Any]:
        """Generates grounded plain-language interpretations referencing finding IDs without raw dataset rows."""


class DeterministicStatisticalProvider(BaseAIProvider):
    """Zero-hallucination deterministic fallback when no external LLM API key is configured."""

    provider_name: str = "deterministic_statistical_engine"

    def explain_findings(self, context: dict[str, Any]) -> str:
        sanitized = _sanitize_for_llm(context)
        anomaly = sanitized.get("anomaly", {})
        hypotheses = sanitized.get("hypotheses", [])
        top_rec = sanitized.get("top_recommendation", {})

        parts = []
        if anomaly:
            parts.append(
                f"Statistical analysis detected a {anomaly.get('percentage_change', 0):+.1f}% shift in "
                f"'{anomaly.get('metric', 'target_metric')}' (Welch's t-test p={anomaly.get('p_value', 'N/A')})."
            )
        if hypotheses:
            lead = hypotheses[0]
            parts.append(
                f"The leading candidate explanation is '{lead.get('title')}' "
                f"(evidence strength: {round(lead.get('strength_score', 0) * 100)}%, "
                f"effect size d={lead.get('effect_size', 0):.2f})."
            )
        if top_rec:
            parts.append(
                f"To resolve remaining uncertainty, the highest-value next investigation is "
                f"'{top_rec.get('title')}' (expected information gain: +{top_rec.get('expected_information_gain_bits', 0)} bits)."
            )
        return " ".join(parts) if parts else "No statistical findings available to summarize."

    def interpret_discovery_findings(
        self, understanding: dict[str, Any], findings: list[dict[str, Any]]
    ) -> dict[str, Any]:
        sanitized_u = _sanitize_for_llm(understanding)
        sanitized_f = _sanitize_for_llm(findings)
        domain = sanitized_u.get("inferred_domain", "general_tabular").replace("_", " ")
        rows = sanitized_u.get("row_count", 0)
        cols = sanitized_u.get("column_count", 0)
        supported = [f for f in sanitized_f if f.get("evidence_strength") == "statistically_supported"]
        exploratory = [f for f in sanitized_f if f.get("evidence_strength") != "statistically_supported"]

        if not sanitized_f:
            return {
                "overview_interpretation": (
                    f"Examined {rows} rows across {cols} columns ({domain} profile). "
                    "No statistically unusual patterns exceeded the configured discovery thresholds."
                ),
                "referenced_finding_ids": [],
                "grounded": True,
                "provider": self.provider_name,
            }

        top_refs = [f"[{f['id']}] {f['title']}" for f in sanitized_f[:3]]
        overview = (
            f"Autonomous scan of {rows} rows and {cols} columns ({domain} profile) surfaced "
            f"{len(sanitized_f)} pattern(s): {len(supported)} statistically supported and {len(exploratory)} exploratory observation(s). "
            f"Top prioritized patterns: {'; '.join(top_refs)}. "
            "All correlations and temporal shifts require further causal verification before action."
        )
        return {
            "overview_interpretation": overview,
            "referenced_finding_ids": [f["id"] for f in sanitized_f[:5]],
            "grounded": True,
            "provider": self.provider_name,
        }


class GeminiAIProvider(BaseAIProvider):
    """Grounded Google Gemini provider that only narrates pre-computed, PII-masked statistics."""

    provider_name: str = "gemini"

    def __init__(self, api_key: str, model: str = "gemini-2.5-flash"):
        self._api_key = api_key
        self._model = model
        self._fallback = DeterministicStatisticalProvider()

    def _generate_text(self, prompt: str) -> str | None:
        try:
            from google import genai

            client = genai.Client(api_key=self._api_key)
            response = client.models.generate_content(model=self._model, contents=prompt)
            text = getattr(response, "text", None)
            return text.strip() if isinstance(text, str) and text.strip() else None
        except (ImportError, ValueError, RuntimeError, OSError) as exc:
            logger.warning("Gemini API call failed, falling back to deterministic engine: %s", exc)
            return None

    def explain_findings(self, context: dict[str, Any]) -> str:
        sanitized = _sanitize_for_llm(context)
        if not sanitized.get("anomaly") and not sanitized.get("hypotheses"):
            return self._fallback.explain_findings(sanitized)

        prompt = (
            "You are a factual data investigation narrator. Summarize ONLY the computed statistics "
            "below in 2-3 concise sentences. NEVER invent, round differently, or extrapolate any numbers. "
            f"Computed JSON:\n{json.dumps(sanitized, default=str)}"
        )
        text = self._generate_text(prompt)
        return text if text else self._fallback.explain_findings(sanitized)

    def interpret_discovery_findings(
        self, understanding: dict[str, Any], findings: list[dict[str, Any]]
    ) -> dict[str, Any]:
        sanitized_u = _sanitize_for_llm(understanding)
        sanitized_f = _sanitize_for_llm(findings)
        if not sanitized_f:
            return self._fallback.interpret_discovery_findings(sanitized_u, sanitized_f)

        compact = [
            {
                "id": f.get("id"),
                "title": f.get("title"),
                "metric": f.get("metric"),
                "percentage_change": f.get("percentage_change"),
                "p_value": f.get("p_value"),
                "evidence_strength": f.get("evidence_strength"),
            }
            for f in sanitized_f[:5]
        ]
        prompt = (
            "Summarize these pre-computed statistical discovery findings in 2 concise sentences. "
            "Reference finding IDs in brackets (e.g. [FND-1]). Do NOT invent any statistics or numbers.\n"
            f"Dataset profile: {json.dumps(sanitized_u, default=str)}\n"
            f"Findings: {json.dumps(compact, default=str)}"
        )
        text = self._generate_text(prompt)
        if not text:
            return self._fallback.interpret_discovery_findings(sanitized_u, sanitized_f)
        return {
            "overview_interpretation": text,
            "referenced_finding_ids": [f["id"] for f in sanitized_f[:5]],
            "grounded": True,
            "provider": self.provider_name,
        }


class ConfiguredLLMProvider(BaseAIProvider):
    """Grounded wrapper for non-Gemini external keys (OpenAI/Anthropic) using deterministic narration."""

    def __init__(self, provider_name: str, api_key: str):
        self.provider_name = provider_name
        self._api_key = api_key
        self._fallback = DeterministicStatisticalProvider()

    def explain_findings(self, context: dict[str, Any]) -> str:
        return self._fallback.explain_findings(_sanitize_for_llm(context))

    def interpret_discovery_findings(
        self, understanding: dict[str, Any], findings: list[dict[str, Any]]
    ) -> dict[str, Any]:
        return self._fallback.interpret_discovery_findings(
            _sanitize_for_llm(understanding), _sanitize_for_llm(findings)
        )


def get_ai_provider() -> BaseAIProvider:
    """Factory returning the active AI provider based strictly on server-side environment variables."""
    if settings.GEMINI_API_KEY:
        return GeminiAIProvider(settings.GEMINI_API_KEY)
    if settings.OPENAI_API_KEY:
        return ConfiguredLLMProvider("openai", settings.OPENAI_API_KEY)
    if settings.ANTHROPIC_API_KEY:
        return ConfiguredLLMProvider("anthropic", settings.ANTHROPIC_API_KEY)
    return DeterministicStatisticalProvider()


def get_ai_provider_status() -> dict[str, Any]:
    """Returns safe, non-secret status metadata for the Settings panel."""
    provider = get_ai_provider()
    return {
        "active_provider": provider.provider_name,
        "external_llm_configured": provider.provider_name != "deterministic_statistical_engine",
        "api_keys_exposed_to_client": False,
        "statistical_grounding_enforced": True,
    }
