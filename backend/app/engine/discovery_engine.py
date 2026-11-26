"""Autonomous pattern discovery orchestrator, FDR correction, and prioritisation."""

import time
import tracemalloc
from typing import Any

import pandas as pd

from backend.app.engine.discovery_outliers import detect_statistical_outliers, detect_timeseries_patterns
from backend.app.engine.discovery_patterns import (
    detect_correlations_and_relationships,
    detect_distribution_patterns,
    detect_segment_differences,
)
from backend.app.engine.discovery_understanding import PRIORITISATION_FORMULA_DOC, understand_dataset


def apply_benjamini_hochberg(findings: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Applies Benjamini-Hochberg FDR correction across all p-value-tested findings."""
    tested = [(idx, f["p_value"]) for idx, f in enumerate(findings) if f.get("p_value") is not None]
    m = len(tested)
    if m == 0:
        return findings

    tested.sort(key=lambda x: x[1])
    q_values = [0.0] * m
    running_min = 1.0
    for rank_minus_1 in range(m - 1, -1, -1):
        rank = rank_minus_1 + 1
        p = tested[rank_minus_1][1]
        bh = min(1.0, (p * m) / rank)
        running_min = min(running_min, bh)
        q_values[rank_minus_1] = round(running_min, 6)

    for pos, (orig_idx, _) in enumerate(tested):
        q = q_values[pos]
        findings[orig_idx]["q_value"] = q
        if q >= 0.05:
            findings[orig_idx]["evidence_strength"] = "exploratory"
            findings[orig_idx]["limitations"].append(
                f"After Benjamini-Hochberg FDR correction (m={m} tests), q={q} >= 0.05; treated as exploratory."
            )

    return findings


def prioritize_findings(
    findings: list[dict[str, Any]],
    total_rows: int,
    missing_pct_by_col: dict[str, float],
) -> list[dict[str, Any]]:
    """Ranks findings using the documented weighted prioritisation formula."""
    for f in findings:
        q = f.get("q_value")
        if q is not None and f["evidence_strength"] == "statistically_supported":
            s_sig = max(0.0, 1.0 - min(1.0, q / 0.05))
        else:
            s_sig = 0.4

        eff = f.get("effect_size")
        pct = f.get("percentage_change")
        if eff is not None:
            s_mag = min(1.0, abs(float(eff)) / 1.5)
        elif pct is not None:
            s_mag = min(1.0, abs(float(pct)) / 50.0)
        else:
            s_mag = 0.35

        reach_ratio = (f.get("affected_records", 0) / max(1, total_rows)) * 2.0
        s_reach = min(1.0, reach_ratio)

        cols = [c for c in f.get("affected_variables", []) if c in missing_pct_by_col]
        avg_missing = sum(missing_pct_by_col[c] for c in cols) / max(1, len(cols)) if cols else 0.0
        s_rel = max(0.0, 1.0 - (avg_missing / 100.0))

        s_rec = 1.0 if f.get("corroborated") else 0.5

        score = round(35 * s_sig + 25 * s_mag + 20 * s_reach + 10 * s_rel + 10 * s_rec, 1)
        f["priority_score"] = score

        if score >= 65.0 and f["evidence_strength"] == "statistically_supported":
            f["priority"] = "high"
            f["severity"] = "HIGH"
        elif score >= 40.0:
            f["priority"] = "medium"
            f["severity"] = "MEDIUM"
        else:
            f["priority"] = "low"
            f["severity"] = "LOW"

    findings.sort(key=lambda x: x["priority_score"], reverse=True)
    return findings


def run_autonomous_discovery(
    df: pd.DataFrame,
    dataset_id: str | None = None,
    metadata: dict[str, Any] | None = None,
    analysis_version: int = 1,
) -> dict[str, Any]:
    """
    Runs the full Step 5 Autonomous Discovery Engine on a DataFrame,
    tracking runtime and peak memory usage.
    """
    tracemalloc.start()
    t0 = time.perf_counter()

    understanding = understand_dataset(df, metadata=metadata)
    if df.empty or len(df) < 3:
        current, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
        return {
            "dataset_understanding": understanding,
            "findings": [],
            "summary": {
                "total_findings": 0,
                "high_priority": 0,
                "medium_priority": 0,
                "low_priority": 0,
                "statistically_supported": 0,
                "exploratory": 0,
            },
            "prioritisation_formula": PRIORITISATION_FORMULA_DOC,
            "performance": {
                "runtime_ms": round((time.perf_counter() - t0) * 1000, 2),
                "peak_memory_mb": round(peak / (1024 * 1024), 3),
            },
        }

    raw_findings: list[dict[str, Any]] = []
    raw_findings.extend(detect_timeseries_patterns(df, understanding))
    raw_findings.extend(detect_segment_differences(df, understanding))
    raw_findings.extend(detect_correlations_and_relationships(df, understanding))
    raw_findings.extend(detect_statistical_outliers(df, understanding))
    raw_findings.extend(detect_distribution_patterns(df, understanding))

    corrected = apply_benjamini_hochberg(raw_findings)
    ranked = prioritize_findings(corrected, len(df), understanding["missing_pct_by_column"])

    for f in ranked:
        f["dataset_id"] = dataset_id
        f["analysis_version"] = analysis_version

    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    _, peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    summary = {
        "total_findings": len(ranked),
        "high_priority": sum(1 for f in ranked if f["priority"] == "high"),
        "medium_priority": sum(1 for f in ranked if f["priority"] == "medium"),
        "low_priority": sum(1 for f in ranked if f["priority"] == "low"),
        "statistically_supported": sum(1 for f in ranked if f["evidence_strength"] == "statistically_supported"),
        "exploratory": sum(1 for f in ranked if f["evidence_strength"] == "exploratory"),
    }

    return {
        "dataset_understanding": understanding,
        "findings": ranked,
        "summary": summary,
        "prioritisation_formula": PRIORITISATION_FORMULA_DOC,
        "performance": {
            "runtime_ms": elapsed_ms,
            "peak_memory_mb": round(peak / (1024 * 1024), 3),
        },
    }
