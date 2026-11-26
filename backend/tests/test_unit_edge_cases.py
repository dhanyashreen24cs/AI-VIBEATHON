"""Unit tests for PII masking, config validation, and engine edge cases."""

import pandas as pd
import pytest
from pydantic import ValidationError

from backend.app.core.config import Settings
from backend.app.core.security import detect_pii, mask_pii
from backend.app.engine.anomaly_detection import detect_production_anomalies
from backend.app.engine.budget_optimizer import optimize_investigation_budget
from backend.app.engine.data_fusion import fuse_datasets
from backend.app.engine.discovery_engine import run_autonomous_discovery
from backend.app.engine.discovery_understanding import understand_dataset
from backend.app.engine.evidence_scoring import compute_uncertainty_metrics
from backend.app.engine.hypothesis_generation import generate_competing_explanations
from backend.app.engine.next_best_evidence import generate_evidence_recommendations
from backend.app.engine.profiling import compute_numeric_distribution_profile, mask_dataframe_pii


def test_pii_detection_and_masking():
    sample = "Contact alice@example.com or 555-123-4567, SSN 123-45-6789, CC 4111-2222-3333-4444"
    found = detect_pii(sample)
    assert "emails" in found
    assert "phones" in found
    assert "ssns" in found
    assert "credit_cards" in found

    masked = mask_pii(sample)
    assert "alice@example.com" not in masked
    assert "123-45-6789" not in masked
    assert "[REDACTED_EMAIL]" in masked
    assert "[REDACTED_SSN]" in masked

    df = pd.DataFrame({"notes": ["email bob@corp.com", "ok"], "val": [1, 2]})
    masked_df, report = mask_dataframe_pii(df)
    assert report["pii_detected"] is True
    assert "[REDACTED_EMAIL]" in masked_df["notes"].iloc[0]


def test_config_production_validation():
    # Production without SECRET_KEY must fail
    with pytest.raises(ValidationError):
        Settings(ENV="production", _env_file=None)

    # Production with short SECRET_KEY must fail
    with pytest.raises(ValidationError):
        Settings(ENV="production", SECRET_KEY="too-short", _env_file=None)

    # Production with 32+ char SECRET_KEY succeeds and defaults REQUIRE_AUTH=True
    prod_cfg = Settings(ENV="production", SECRET_KEY="x" * 32, _env_file=None)
    assert prod_cfg.REQUIRE_AUTH is True

    # Development defaults REQUIRE_AUTH=False
    dev_cfg = Settings(ENV="development", _env_file=None)
    assert dev_cfg.REQUIRE_AUTH is False


@pytest.mark.parametrize(
    "df",
    [
        pd.DataFrame(),
        pd.DataFrame({"a": [None, None, None], "b": [float("nan"), float("nan"), float("nan")]}),
        pd.DataFrame({"a": [42.0], "b": ["single"]}),
    ],
)
def test_engine_edge_cases_empty_nan_single_row(df: pd.DataFrame):
    understanding = understand_dataset(df)
    assert understanding["row_count"] == len(df)

    discovery = run_autonomous_discovery(df)
    assert isinstance(discovery["findings"], list)

    hyps = generate_competing_explanations(df, {"metric": "a", "title": "Edge"})
    assert isinstance(hyps, list)

    dist = compute_numeric_distribution_profile(df)
    assert isinstance(dist, dict)

    anoms = detect_production_anomalies(df)
    assert isinstance(anoms, list)


def test_scoring_optimizer_and_fusion_edge_cases():
    unc = compute_uncertainty_metrics([])
    assert unc["entropy_bits"] == 0.0

    recs = generate_evidence_recommendations([])
    assert recs == []

    opt = optimize_investigation_budget([], max_budget_usd=1000.0, max_time_days=5)
    assert opt["selected_investigations"] == []

    fused, audit, limits = fuse_datasets({}, [])
    assert fused.empty
    assert audit == []
    assert isinstance(limits, list)


def test_gemini_ai_provider_grounded_and_fallback(monkeypatch: pytest.MonkeyPatch):
    from backend.app.engine.ai_provider import GeminiAIProvider

    provider = GeminiAIProvider(api_key="fake-key")
    # Mock _generate_text to simulate Gemini response
    monkeypatch.setattr(provider, "_generate_text", lambda prompt: "Grounded summary of computed stats.")
    out = provider.explain_findings(
        {
            "anomaly": {"metric": "output_units", "percentage_change": -18.5, "p_value": 0.0001},
            "hypotheses": [{"title": "Coolant Valve", "strength_score": 0.9, "effect_size": 1.2}],
        }
    )
    assert out == "Grounded summary of computed stats."

    # Fallback when _generate_text returns None
    monkeypatch.setattr(provider, "_generate_text", lambda prompt: None)
    fallback = provider.explain_findings(
        {"anomaly": {"metric": "output_units", "percentage_change": -18.5, "p_value": 0.0001}}
    )
    assert "output_units" in fallback

