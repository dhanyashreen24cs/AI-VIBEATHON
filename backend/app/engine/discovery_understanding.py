import math
from typing import Any

import pandas as pd

PRIORITISATION_FORMULA_DOC = (
    "priority_score = 35 * S_sig + 25 * S_mag + 20 * S_reach + 10 * S_rel + 10 * S_rec "
    "(0-100 scale). S_sig = 1 - min(1, q_value / 0.05) for FDR-tested findings (0.4 for exploratory); "
    "S_mag = normalized effect size or % deviation; S_reach = min(1, 2 * affected_rows / total_rows); "
    "S_rel = completeness of affected variables; S_rec = corroboration factor."
)


def _safe_float(val: Any, digits: int = 4) -> float | None:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, digits)
    except (TypeError, ValueError):
        return None


def _is_id_column(col_name: str, series: pd.Series) -> bool:
    lower = col_name.lower()
    if any(k in lower for k in ("_id", "uuid", "index")) or lower == "id":
        return True
    n = len(series.dropna())
    if n > 20 and not pd.api.types.is_float_dtype(series) and series.nunique() == n:
        return True
    return False


def _infer_dataset_domain(columns: list[str]) -> tuple[str, str]:
    joined = " ".join(c.lower() for c in columns)
    domain_signals = [
        (
            "manufacturing",
            ["machine", "spindle", "coolant", "output_units", "defect", "scrap", "downtime", "maintenance"],
        ),
        (
            "financial_transactions",
            ["amount", "transaction", "debit", "credit", "invoice", "balance", "payment", "currency"],
        ),
        (
            "sensor_readings",
            ["sensor", "temperature", "pressure", "vibration", "voltage", "humidity", "rpm", "telemetry"],
        ),
        ("sales_records", ["revenue", "order", "sales", "discount", "sku", "product", "quantity", "margin"]),
        ("operational_logs", ["latency", "error", "status_code", "endpoint", "request", "duration_ms", "host"]),
        ("customer_activity", ["customer", "user_id", "session", "churn", "signup", "retention", "click"]),
    ]
    best_domain = "general_tabular"
    best_hits = 0
    for domain, keywords in domain_signals:
        hits = sum(1 for kw in keywords if kw in joined)
        if hits > best_hits:
            best_hits = hits
            best_domain = domain
    confidence = "high" if best_hits >= 3 else "moderate" if best_hits >= 2 else "low"
    if best_hits == 0:
        best_domain = "general_tabular"
    return best_domain, confidence


def understand_dataset(df: pd.DataFrame, metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    """Examines dataset structure, column types, missingness, and domain context."""
    total_rows, total_cols = df.shape
    numeric_cols: list[str] = []
    constant_cols: list[str] = []
    categorical_cols: list[str] = []
    datetime_cols: list[str] = []
    identifier_cols: list[str] = []
    missing_pct_by_col: dict[str, float] = {}

    for col in df.columns:
        series = df[col]
        missing_pct = round(float(series.isna().mean() * 100), 2) if total_rows > 0 else 0.0
        missing_pct_by_col[col] = missing_pct
        non_null = series.dropna()

        if len(non_null) == 0:
            constant_cols.append(col)
            continue

        # Check datetime
        is_dt = pd.api.types.is_datetime64_any_dtype(series)
        if not is_dt and series.dtype == "object":
            sample = non_null.astype(str).head(15)
            col_lower = col.lower()
            if any(k in col_lower for k in ("time", "date", "timestamp", "created", "day", "hour")):
                parsed = pd.to_datetime(sample, errors="coerce")
                if parsed.notna().mean() >= 0.7:
                    is_dt = True
        if is_dt:
            datetime_cols.append(col)
            continue

        if _is_id_column(col, series):
            identifier_cols.append(col)
            continue

        if pd.api.types.is_numeric_dtype(series) and not pd.api.types.is_bool_dtype(series):
            if non_null.nunique() <= 1:
                constant_cols.append(col)
            else:
                numeric_cols.append(col)
        else:
            if non_null.nunique() <= 1:
                constant_cols.append(col)
            else:
                categorical_cols.append(col)

    domain, domain_conf = _infer_dataset_domain(list(df.columns))
    high_missing_cols = [c for c, pct in missing_pct_by_col.items() if pct >= 15.0]

    return {
        "row_count": int(total_rows),
        "column_count": int(total_cols),
        "inferred_domain": domain,
        "domain_confidence": domain_conf,
        "numeric_columns": numeric_cols,
        "categorical_columns": categorical_cols,
        "datetime_columns": datetime_cols,
        "identifier_columns": identifier_cols,
        "constant_columns": constant_cols,
        "missing_pct_by_column": missing_pct_by_col,
        "high_missing_columns": high_missing_cols,
    }


def _make_finding(
    finding_id: str,
    title: str,
    explanation: str,
    affected_variables: list[str],
    measured_values: dict[str, Any],
    relevant_scope: str,
    statistical_method: str,
    supporting_evidence: list[str],
    limitations: list[str],
    why_it_matters: str,
    suggested_next_step: str,
    metric: str,
    baseline_value: float | None,
    observed_value: float | None,
    percentage_change: float | None,
    detected_timestamp: str,
    p_value: float | None,
    effect_size: float | None,
    confidence_interval: list[float] | None,
    evidence_strength: str,
    affected_records: int,
    corroborated: bool = False,
    chart_data: dict[str, Any] | None = None,
    affected_entities: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    return {
        "id": finding_id,
        "title": title,
        "explanation": explanation,
        "affected_variables": affected_variables,
        "measured_values": measured_values,
        "relevant_scope": relevant_scope,
        "statistical_method": statistical_method,
        "supporting_evidence": supporting_evidence,
        "limitations": limitations,
        "why_it_matters": why_it_matters,
        "suggested_next_step": suggested_next_step,
        "metric": metric,
        "baseline_value": _safe_float(baseline_value, 4),
        "anomaly_value": _safe_float(observed_value, 4),
        "percentage_change": _safe_float(percentage_change, 2),
        "detected_timestamp": detected_timestamp,
        "p_value": _safe_float(p_value, 6) if p_value is not None else None,
        "q_value": None,
        "effect_size": _safe_float(effect_size, 4),
        "confidence_interval": confidence_interval or [],
        "evidence_strength": evidence_strength,  # "statistically_supported" | "exploratory"
        "affected_records": int(affected_records),
        "corroborated": corroborated,
        "chart_data": chart_data or {},
        "affected_entities": affected_entities or [],
    }
