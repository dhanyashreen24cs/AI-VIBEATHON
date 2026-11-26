"""Univariate and time-series anomaly detectors."""

import math
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats
from sklearn.ensemble import IsolationForest

from backend.app.engine.discovery_understanding import _make_finding


def detect_statistical_outliers(df: pd.DataFrame, understanding: dict[str, Any]) -> list[dict[str, Any]]:
    """Univariate (Z-score / Modified Z-score / IQR) and multivariate (Isolation Forest) outlier detection."""
    findings: list[dict[str, Any]] = []
    numeric_cols = understanding["numeric_columns"]

    for col in numeric_cols:
        series = df[col].dropna()
        n = len(series)
        if n < 12:
            continue

        skew = float(series.skew()) if n >= 3 else 0.0
        median = float(series.median())
        mean = float(series.mean())
        std = float(series.std(ddof=1))

        # Choose method based on skewness
        if abs(skew) <= 1.0 and std > 0:
            z_scores = np.abs((series - mean) / std)
            outlier_mask = z_scores > 3.0
            method = "Standard Z-Score (|z| > 3.0)"
            threshold_desc = "|z| > 3.0"
        else:
            mad = float(np.median(np.abs(series - median)))
            if mad > 0:
                mod_z = 0.6745 * np.abs(series - median) / mad
                outlier_mask = mod_z > 3.5
                method = "Modified Z-Score via MAD (|Mz| > 3.5)"
                threshold_desc = "|Mz| > 3.5"
            else:
                q1, q3 = float(series.quantile(0.25)), float(series.quantile(0.75))
                iqr = q3 - q1
                if iqr <= 0:
                    continue
                outlier_mask = (series < q1 - 1.5 * iqr) | (series > q3 + 1.5 * iqr)
                method = "Tukey IQR Fences (1.5 × IQR)"
                threshold_desc = "outside [Q1 - 1.5*IQR, Q3 + 1.5*IQR]"

        outlier_vals = series[outlier_mask]
        outlier_count = int(len(outlier_vals))
        if outlier_count == 0:
            continue

        outlier_pct = round((outlier_count / n) * 100, 2)
        # Only surface if meaningful (< 25% of data, otherwise it's heavy-tailed rather than isolated outliers)
        if outlier_pct > 25.0:
            continue

        extreme_val = float(outlier_vals.iloc[int(np.argmax(np.abs(outlier_vals - median)))])
        pct_from_median = ((extreme_val - median) / max(abs(median), 1e-6)) * 100

        # Build histogram/bucket chart from actual values
        counts, edges = np.histogram(series, bins=min(10, max(5, int(np.sqrt(n)))))
        chart_series = [
            {"bucket": f"{round(edges[i], 2)}–{round(edges[i + 1], 2)}", "count": int(counts[i])}
            for i in range(len(counts))
        ]

        findings.append(
            _make_finding(
                finding_id=f"FIND-OUTLIER-{col.upper()[:16]}",
                title=f"Unusual extreme values detected in {col.replace('_', ' ')}",
                explanation=(
                    f"{outlier_count} record(s) ({outlier_pct}% of valid rows) in '{col}' fall outside "
                    f"the expected range ({threshold_desc}). Most extreme value observed: {round(extreme_val, 3)} "
                    f"vs median {round(median, 3)}."
                ),
                affected_variables=[col],
                measured_values={
                    "outlier_count": outlier_count,
                    "outlier_pct": outlier_pct,
                    "median": round(median, 4),
                    "mean": round(mean, 4),
                    "std": round(std, 4),
                    "most_extreme_value": round(extreme_val, 4),
                    "sample_size": n,
                },
                relevant_scope=f"Across {n} valid observations of '{col}'",
                statistical_method=method,
                supporting_evidence=[
                    f"{outlier_count} of {n} records exceeded {threshold_desc}.",
                    f"Median={round(median, 3)}, Mean={round(mean, 3)}, Min={round(float(series.min()), 3)}, Max={round(float(series.max()), 3)}.",
                ],
                limitations=[
                    "Statistical outliers are unusual values, not automatically data-entry errors.",
                    "Univariate detection does not account for interacting variables.",
                ],
                why_it_matters=f"Extreme values in '{col}' can reflect rare operational events, genuine anomalies, or measurement spikes.",
                suggested_next_step=f"Inspect the {outlier_count} flagged records in '{col}' alongside timestamps and entity/segment labels.",
                metric=col,
                baseline_value=median,
                observed_value=extreme_val,
                percentage_change=pct_from_median,
                detected_timestamp="Multiple records",
                p_value=None,
                effect_size=abs(extreme_val - median) / max(std, 1e-6),
                confidence_interval=[],
                evidence_strength="exploratory",
                affected_records=outlier_count,
                chart_data={"type": "bar", "xKey": "bucket", "yKey": "count", "series": chart_series},
            )
        )

    # Multivariate Isolation Forest
    if len(numeric_cols) >= 2:
        clean_num = df[numeric_cols].dropna()
        if len(clean_num) >= 25:
            iso = IsolationForest(contamination=0.05, random_state=42)
            preds = iso.fit_predict(clean_num)
            flagged = int(np.sum(preds == -1))
            if flagged > 0:
                pct = round((flagged / len(clean_num)) * 100, 2)
                findings.append(
                    _make_finding(
                        finding_id="FIND-MV-ISOLATION",
                        title="Unusual multi-variable combinations detected",
                        explanation=(
                            f"Isolation Forest identified {flagged} record(s) ({pct}% of {len(clean_num)} complete rows) "
                            f"whose combined values across {len(numeric_cols)} numerical variables deviate from normal clusters."
                        ),
                        affected_variables=numeric_cols[:6],
                        measured_values={
                            "flagged_records": flagged,
                            "evaluated_rows": len(clean_num),
                            "flagged_pct": pct,
                            "features_used": len(numeric_cols),
                        },
                        relevant_scope=f"Joint feature space ({', '.join(numeric_cols[:4])})",
                        statistical_method="Isolation Forest (contamination=0.05, random_state=42)",
                        supporting_evidence=[
                            f"{flagged} rows isolated with shorter average tree path lengths across {len(numeric_cols)} variables.",
                        ],
                        limitations=[
                            "Isolation Forest is an exploratory unsupervised method; it does not produce p-values.",
                            "Contamination parameter sets an upper sensitivity target of 5%.",
                        ],
                        why_it_matters="Records can look normal in each column individually while exhibiting an unusual combination across variables.",
                        suggested_next_step="Filter the flagged rows and compare their categorical/time attributes against normal clusters.",
                        metric="multivariate_profile",
                        baseline_value=0.0,
                        observed_value=float(flagged),
                        percentage_change=pct,
                        detected_timestamp="Multiple records",
                        p_value=None,
                        effect_size=None,
                        confidence_interval=[],
                        evidence_strength="exploratory",
                        affected_records=flagged,
                    )
                )

    return findings


def detect_timeseries_patterns(df: pd.DataFrame, understanding: dict[str, Any]) -> list[dict[str, Any]]:
    """Detects change points, trends, variance shifts, and missing intervals in time-indexed data."""
    findings: list[dict[str, Any]] = []
    if not understanding["datetime_columns"]:
        return findings

    time_col = understanding["datetime_columns"][0]
    parsed_time = pd.to_datetime(df[time_col], errors="coerce")
    valid_df = df.copy()
    valid_df["_parsed_ts"] = parsed_time
    valid_df = valid_df.dropna(subset=["_parsed_ts"]).sort_values("_parsed_ts")

    if len(valid_df) < 12:
        return findings

    # 1. Missing time interval check
    deltas = valid_df["_parsed_ts"].diff().dropna()
    positive_deltas = deltas[deltas > pd.Timedelta(0)]
    if len(positive_deltas) >= 5:
        median_delta = positive_deltas.median()
        gap_threshold = median_delta * 2.5
        gaps = positive_deltas[positive_deltas > gap_threshold]
        if len(gaps) > 0 and median_delta > pd.Timedelta(0):
            max_gap = gaps.max()
            gap_idx = gaps.idxmax()
            gap_time = str(valid_df.loc[gap_idx, "_parsed_ts"])
            findings.append(
                _make_finding(
                    finding_id="FIND-TS-GAPS",
                    title=f"Missing time intervals detected in '{time_col}'",
                    explanation=(
                        f"Detected {len(gaps)} time gap(s) exceeding 2.5× the typical sampling interval "
                        f"({median_delta}). Largest gap was {max_gap} ending at {gap_time}."
                    ),
                    affected_variables=[time_col],
                    measured_values={
                        "gap_count": int(len(gaps)),
                        "typical_interval_sec": round(median_delta.total_seconds(), 2),
                        "largest_gap_sec": round(max_gap.total_seconds(), 2),
                    },
                    relevant_scope=f"{valid_df['_parsed_ts'].iloc[0]} to {valid_df['_parsed_ts'].iloc[-1]}",
                    statistical_method="Median Sampling Interval Gap Detection (> 2.5 × median Δt)",
                    supporting_evidence=[
                        f"Typical interval: {median_delta}; {len(gaps)} interval(s) exceeded {gap_threshold}.",
                    ],
                    limitations=["Gaps may reflect scheduled downtime, non-working hours, or telemetry outages."],
                    why_it_matters="Missing time intervals can distort rolling averages and mask events that occurred during blind spots.",
                    suggested_next_step="Verify whether the largest gap corresponds to planned shutdowns or missing logs.",
                    metric=time_col,
                    baseline_value=median_delta.total_seconds(),
                    observed_value=max_gap.total_seconds(),
                    percentage_change=(
                        (max_gap.total_seconds() - median_delta.total_seconds())
                        / max(median_delta.total_seconds(), 1.0)
                    )
                    * 100,
                    detected_timestamp=gap_time,
                    p_value=None,
                    effect_size=None,
                    confidence_interval=[],
                    evidence_strength="exploratory",
                    affected_records=int(len(gaps)),
                )
            )

    # 2. Change-point, trend, and variance shift per numeric column
    entity_col = understanding["categorical_columns"][0] if understanding["categorical_columns"] else None

    for col in understanding["numeric_columns"][:6]:
        sub = valid_df[["_parsed_ts", col] + ([entity_col] if entity_col else [])].dropna(subset=[col])
        n = len(sub)
        if n < 12:
            continue

        # Change-point scan (25%..75%)
        best_stat = 0.0
        best_p = 1.0
        best_idx = n // 2
        step = max(1, n // 20)
        vals = sub[col].to_numpy(dtype=float)

        for idx in range(int(n * 0.25), int(n * 0.75), step):
            pre, post = vals[:idx], vals[idx:]
            if len(pre) >= 6 and len(post) >= 6 and (np.std(pre) > 0 or np.std(post) > 0):
                t_res = stats.ttest_ind(pre, post, equal_var=False)
                if not np.isnan(t_res.statistic) and abs(t_res.statistic) > abs(best_stat):
                    best_stat = float(t_res.statistic)
                    best_p = float(t_res.pvalue)
                    best_idx = idx

        pre_w = vals[:best_idx]
        post_w = vals[best_idx:]
        pre_mean = float(np.mean(pre_w))
        post_mean = float(np.mean(post_w))
        pct_change = ((post_mean - pre_mean) / max(abs(pre_mean), 1e-6)) * 100
        pooled_sd = (
            math.sqrt((np.var(pre_w, ddof=1) + np.var(post_w, ddof=1)) / 2.0)
            if (len(pre_w) > 1 and len(post_w) > 1)
            else 0.0
        )
        cohens_d = (post_mean - pre_mean) / max(pooled_sd, 1e-6) if pooled_sd > 0 else 0.0

        if best_p < 0.05 and abs(pct_change) >= 5.0:
            split_ts = str(sub["_parsed_ts"].iloc[best_idx])
            direction = "decreased" if pct_change < 0 else "increased"

            # Affected segment breakdown if available
            affected_entities = []
            if entity_col:
                for ent, grp in sub.groupby(entity_col):
                    if grp[entity_col].nunique() == 0:
                        continue
                    g_pre = grp[grp["_parsed_ts"] < sub["_parsed_ts"].iloc[best_idx]][col]
                    g_post = grp[grp["_parsed_ts"] >= sub["_parsed_ts"].iloc[best_idx]][col]
                    if len(g_pre) >= 3 and len(g_post) >= 3:
                        g_pct = ((g_post.mean() - g_pre.mean()) / max(abs(g_pre.mean()), 1e-6)) * 100
                        if abs(g_pct) >= 5.0:
                            affected_entities.append(
                                {
                                    "entity": str(ent),
                                    "pre_mean": round(float(g_pre.mean()), 2),
                                    "post_mean": round(float(g_post.mean()), 2),
                                    "drop_pct": round(float(g_pct), 2),
                                }
                            )

            # Downsampled real series for chart (max 30 points)
            stride = max(1, n // 30)
            chart_series = [
                {
                    "time": str(sub["_parsed_ts"].iloc[i])[:16],
                    "value": round(float(vals[i]), 3),
                }
                for i in range(0, n, stride)
            ]

            findings.append(
                _make_finding(
                    finding_id=f"FIND-TS-SHIFT-{col.upper()[:14]}",
                    title=f"{col.replace('_', ' ').title()} {direction} after {split_ts[:10]}",
                    explanation=(
                        f"{col.replace('_', ' ').title()} {direction} by {abs(pct_change):.1f}% "
                        f"(from {pre_mean:.2f} to {post_mean:.2f}) starting around {split_ts}."
                    ),
                    affected_variables=[col, time_col],
                    measured_values={
                        "baseline_mean": round(pre_mean, 4),
                        "post_shift_mean": round(post_mean, 4),
                        "percentage_change": round(pct_change, 2),
                        "t_statistic": round(best_stat, 4),
                        "pre_sample_size": len(pre_w),
                        "post_sample_size": len(post_w),
                    },
                    relevant_scope=f"Before vs after {split_ts}",
                    statistical_method="Change-Point Scan + Welch's Two-Sample t-test (unequal variance)",
                    supporting_evidence=[
                        f"Pre-shift mean={pre_mean:.2f} (n={len(pre_w)}, sd={np.std(pre_w, ddof=1):.2f}) vs Post-shift mean={post_mean:.2f} (n={len(post_w)}, sd={np.std(post_w, ddof=1):.2f}).",
                        f"Welch t={best_stat:.3f}, Cohen's d={cohens_d:.3f}.",
                    ],
                    limitations=[
                        "Change-point scan tests candidate splits and requires multiple-testing awareness.",
                        "Temporal shift alone does not prove which factor caused the change.",
                    ],
                    why_it_matters=f"A sustained shift in '{col}' indicates a structural change in behavior rather than isolated noise.",
                    suggested_next_step=f"Compare segments and covariates before and after {split_ts[:10]} to isolate what changed.",
                    metric=col,
                    baseline_value=pre_mean,
                    observed_value=post_mean,
                    percentage_change=pct_change,
                    detected_timestamp=split_ts,
                    p_value=best_p,
                    effect_size=abs(cohens_d),
                    confidence_interval=[],
                    evidence_strength="statistically_supported",
                    affected_records=len(post_w),
                    corroborated=len(affected_entities) > 0,
                    chart_data={"type": "line", "xKey": "time", "yKey": "value", "series": chart_series},
                    affected_entities=affected_entities,
                )
            )

        # Spearman monotonic trend over time
        time_ord = np.arange(n, dtype=float)
        if np.std(vals) > 0:
            rho, trend_p = stats.spearmanr(time_ord, vals)
            if not np.isnan(rho) and trend_p < 0.05 and abs(rho) >= 0.35:
                slope, _, _, _, _ = stats.linregress(time_ord, vals)
                trend_dir = "upward" if rho > 0 else "downward"
                stride = max(1, n // 30)
                chart_series = [
                    {"time": str(sub["_parsed_ts"].iloc[i])[:16], "value": round(float(vals[i]), 3)}
                    for i in range(0, n, stride)
                ]
                findings.append(
                    _make_finding(
                        finding_id=f"FIND-TS-TREND-{col.upper()[:14]}",
                        title=f"Consistent {trend_dir} trend in {col.replace('_', ' ')}",
                        explanation=(
                            f"'{col}' shows a statistically significant {trend_dir} monotonic trend over time "
                            f"(Spearman rho = {rho:.3f} across {n} observations)."
                        ),
                        affected_variables=[col, time_col],
                        measured_values={
                            "spearman_rho": round(float(rho), 4),
                            "linear_slope_per_step": round(float(slope), 5),
                            "sample_size": n,
                        },
                        relevant_scope=f"{sub['_parsed_ts'].iloc[0]} to {sub['_parsed_ts'].iloc[-1]}",
                        statistical_method="Spearman Rank Correlation over Time Index",
                        supporting_evidence=[
                            f"Spearman rho={rho:.3f} across {n} time-ordered records.",
                        ],
                        limitations=[
                            "Monotonic trend summarizes overall direction and may combine step changes with gradual drift."
                        ],
                        why_it_matters=f"Persistent drift in '{col}' can indicate wear, gradual growth, or accumulating bias.",
                        suggested_next_step=f"Check whether the {trend_dir} trend in '{col}' is uniform across all segments.",
                        metric=col,
                        baseline_value=float(vals[0]),
                        observed_value=float(vals[-1]),
                        percentage_change=((vals[-1] - vals[0]) / max(abs(vals[0]), 1e-6)) * 100,
                        detected_timestamp=str(sub["_parsed_ts"].iloc[-1]),
                        p_value=float(trend_p),
                        effect_size=abs(float(rho)),
                        confidence_interval=[],
                        evidence_strength="statistically_supported",
                        affected_records=n,
                        chart_data={"type": "line", "xKey": "time", "yKey": "value", "series": chart_series},
                    )
                )

    return findings
