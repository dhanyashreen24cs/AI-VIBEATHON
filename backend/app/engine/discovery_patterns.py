"""Correlation, distribution, and segment difference detectors."""

import math
from typing import Any

import numpy as np
import pandas as pd
from scipy import stats

from backend.app.engine.discovery_understanding import _make_finding


def detect_correlations_and_relationships(df: pd.DataFrame, understanding: dict[str, Any]) -> list[dict[str, Any]]:
    """Finds strong positive and negative pairwise correlations with Fisher-z CIs when sample size >= 20."""
    findings: list[dict[str, Any]] = []
    num_cols = understanding["numeric_columns"][:10]
    if len(num_cols) < 2:
        return findings

    for i in range(len(num_cols)):
        for j in range(i + 1, len(num_cols)):
            c1, c2 = num_cols[i], num_cols[j]
            pair_df = df[[c1, c2]].dropna()
            n = len(pair_df)
            if n < 15:
                continue
            if pair_df[c1].std() == 0 or pair_df[c2].std() == 0:
                continue

            r, p_val = stats.pearsonr(pair_df[c1], pair_df[c2])
            if np.isnan(r) or p_val >= 0.05 or abs(r) < 0.7:
                continue

            rho, _ = stats.spearmanr(pair_df[c1], pair_df[c2])
            direction = "positive" if r > 0 else "negative"

            # Fisher-z 95% CI only when n >= 20
            ci: list[float] = []
            if n >= 20 and abs(r) < 0.9999:
                z = np.arctanh(r)
                se = 1.0 / math.sqrt(n - 3)
                ci = [round(float(np.tanh(z - 1.96 * se)), 4), round(float(np.tanh(z + 1.96 * se)), 4)]

            # Sample up to 40 real points for scatter chart
            stride = max(1, n // 40)
            scatter_series = [
                {"x": round(float(pair_df[c1].iloc[k]), 3), "y": round(float(pair_df[c2].iloc[k]), 3)}
                for k in range(0, n, stride)
            ]

            findings.append(
                _make_finding(
                    finding_id=f"FIND-CORR-{c1.upper()[:8]}-{c2.upper()[:8]}",
                    title=f"Strong {direction} relationship between {c1.replace('_', ' ')} and {c2.replace('_', ' ')}",
                    explanation=(
                        f"'{c1}' and '{c2}' move strongly in {'the same' if r > 0 else 'opposite'} direction "
                        f"(Pearson r = {r:.3f}, Spearman rho = {rho:.3f}, n = {n}). Correlation does not prove causation."
                    ),
                    affected_variables=[c1, c2],
                    measured_values={
                        "pearson_r": round(float(r), 4),
                        "r_squared": round(float(r**2), 4),
                        "spearman_rho": round(float(rho), 4),
                        "sample_size": n,
                    },
                    relevant_scope=f"Pairwise across {n} complete rows",
                    statistical_method="Pearson & Spearman Correlation with Fisher-z 95% CI",
                    supporting_evidence=[
                        f"Pearson r={r:.3f} (R²={r**2:.3f}), Spearman rho={rho:.3f} across n={n} rows.",
                    ],
                    limitations=[
                        "Correlation measures co-variation only; it does not establish cause and effect.",
                        "Confounding variables or shared time trends may drive both metrics.",
                    ],
                    why_it_matters=f"Changes in '{c1}' are strongly associated with changes in '{c2}', making this pair valuable for deeper investigation.",
                    suggested_next_step=f"Test whether '{c1}' and '{c2}' remain correlated when controlling for time or segment.",
                    metric=f"{c1} vs {c2}",
                    baseline_value=0.0,
                    observed_value=round(float(r), 4),
                    percentage_change=round(float((r**2) * 100), 2),
                    detected_timestamp="Dataset-wide",
                    p_value=float(p_val),
                    effect_size=abs(float(r)),
                    confidence_interval=ci,
                    evidence_strength="statistically_supported",
                    affected_records=n,
                    chart_data={
                        "type": "scatter",
                        "xKey": "x",
                        "yKey": "y",
                        "xLabel": c1,
                        "yLabel": c2,
                        "series": scatter_series,
                    },
                )
            )

    return findings


def detect_distribution_patterns(df: pd.DataFrame, understanding: dict[str, Any]) -> list[dict[str, Any]]:
    """Detects heavy skewness, bimodality, and rare/imbalanced categories."""
    findings: list[dict[str, Any]] = []

    for col in understanding["numeric_columns"][:6]:
        series = df[col].dropna()
        n = len(series)
        if n < 20:
            continue
        skew = float(series.skew())
        kurt = float(series.kurt())  # excess kurtosis
        # Bimodality coefficient
        bc = (skew**2 + 1.0) / (kurt + 3.0) if (kurt + 3.0) > 0 else 0.0

        if abs(skew) >= 1.5:
            counts, edges = np.histogram(series, bins=8)
            chart_series = [
                {"bucket": f"{round(edges[i], 1)}–{round(edges[i + 1], 1)}", "count": int(counts[i])}
                for i in range(len(counts))
            ]
            findings.append(
                _make_finding(
                    finding_id=f"FIND-DIST-SKEW-{col.upper()[:12]}",
                    title=f"Heavily {'right' if skew > 0 else 'left'}-skewed distribution in {col.replace('_', ' ')}",
                    explanation=(
                        f"'{col}' is strongly asymmetric (skewness = {skew:.2f}, median = {series.median():.2f} "
                        f"vs mean = {series.mean():.2f}), suggesting a long tail of extreme values."
                    ),
                    affected_variables=[col],
                    measured_values={
                        "skewness": round(skew, 3),
                        "mean": round(float(series.mean()), 3),
                        "median": round(float(series.median()), 3),
                        "sample_size": n,
                    },
                    relevant_scope=f"Distribution across {n} rows",
                    statistical_method="Sample Skewness & Mean-Median Divergence",
                    supporting_evidence=[
                        f"Skewness={skew:.2f}; Mean={series.mean():.2f}, Median={series.median():.2f}."
                    ],
                    limitations=[
                        "Skewed distributions violate normality assumptions; non-parametric tests are preferred."
                    ],
                    why_it_matters=f"Heavy skewness in '{col}' means averages alone can be misleading.",
                    suggested_next_step=f"Use median/IQR summaries for '{col}' and inspect the tail values.",
                    metric=col,
                    baseline_value=float(series.median()),
                    observed_value=float(series.mean()),
                    percentage_change=(
                        (float(series.mean()) - float(series.median())) / max(abs(float(series.median())), 1e-6)
                    )
                    * 100,
                    detected_timestamp="Dataset-wide",
                    p_value=None,
                    effect_size=abs(skew),
                    confidence_interval=[],
                    evidence_strength="exploratory",
                    affected_records=n,
                    chart_data={"type": "bar", "xKey": "bucket", "yKey": "count", "series": chart_series},
                )
            )
        elif n >= 30 and bc > 0.555:
            counts, edges = np.histogram(series, bins=10)
            chart_series = [
                {"bucket": f"{round(edges[i], 1)}–{round(edges[i + 1], 1)}", "count": int(counts[i])}
                for i in range(len(counts))
            ]
            findings.append(
                _make_finding(
                    finding_id=f"FIND-DIST-BIMOD-{col.upper()[:12]}",
                    title=f"Multiple clusters / bimodal pattern in {col.replace('_', ' ')}",
                    explanation=(
                        f"'{col}' exhibits a bimodality coefficient of {bc:.3f} (> 0.555), indicating the data may come "
                        f"from two or more distinct operating regimes or subpopulations."
                    ),
                    affected_variables=[col],
                    measured_values={"bimodality_coefficient": round(bc, 4), "sample_size": n},
                    relevant_scope=f"Distribution across {n} rows",
                    statistical_method="Sarle's Bimodality Coefficient (BC > 0.555)",
                    supporting_evidence=[f"BC={bc:.3f} across n={n} observations."],
                    limitations=["BC > 0.555 is an exploratory indicator of multimodality, not a formal cluster test."],
                    why_it_matters=f"Multiple modes in '{col}' often correspond to distinct shifts, equipment states, or customer tiers.",
                    suggested_next_step=f"Group '{col}' by categorical columns or time periods to see what separates the clusters.",
                    metric=col,
                    baseline_value=float(series.median()),
                    observed_value=round(bc, 3),
                    percentage_change=None,
                    detected_timestamp="Dataset-wide",
                    p_value=None,
                    effect_size=bc,
                    confidence_interval=[],
                    evidence_strength="exploratory",
                    affected_records=n,
                    chart_data={"type": "bar", "xKey": "bucket", "yKey": "count", "series": chart_series},
                )
            )

    # Rare / imbalanced categories
    for col in understanding["categorical_columns"][:5]:
        series = df[col].dropna().astype(str)
        n = len(series)
        if n < 20:
            continue
        vc = series.value_counts()
        if len(vc) < 2:
            continue
        top_pct = float(vc.iloc[0] / n * 100)
        rare = vc[(vc / n) < 0.02]
        if top_pct >= 85.0 or len(rare) > 0:
            chart_series = [{"category": str(k), "count": int(v)} for k, v in vc.head(8).items()]
            findings.append(
                _make_finding(
                    finding_id=f"FIND-CAT-IMBAL-{col.upper()[:12]}",
                    title=f"Imbalanced or rare categories in {col.replace('_', ' ')}",
                    explanation=(
                        f"In '{col}', '{vc.index[0]}' accounts for {top_pct:.1f}% of records"
                        + (f" and {len(rare)} rare category(ies) appear in <2% of rows." if len(rare) > 0 else ".")
                    ),
                    affected_variables=[col],
                    measured_values={
                        "dominant_category": str(vc.index[0]),
                        "dominant_pct": round(top_pct, 2),
                        "rare_category_count": int(len(rare)),
                        "unique_categories": int(len(vc)),
                    },
                    relevant_scope=f"Categorical breakdown ({n} rows)",
                    statistical_method="Category Frequency & Imbalance Analysis",
                    supporting_evidence=[f"Top category '{vc.index[0]}'={vc.iloc[0]}/{n} ({top_pct:.1f}%)."],
                    limitations=["Category imbalance may reflect normal domain mix rather than a data error."],
                    why_it_matters="Severely imbalanced groups reduce statistical power when comparing rare segments.",
                    suggested_next_step=f"Check whether rare categories in '{col}' represent exceptions, faults, or data-entry typos.",
                    metric=col,
                    baseline_value=round(100.0 / len(vc), 2),
                    observed_value=round(top_pct, 2),
                    percentage_change=None,
                    detected_timestamp="Dataset-wide",
                    p_value=None,
                    effect_size=None,
                    confidence_interval=[],
                    evidence_strength="exploratory",
                    affected_records=int(vc.iloc[0]),
                    chart_data={"type": "bar", "xKey": "category", "yKey": "count", "series": chart_series},
                )
            )

    return findings


def detect_segment_differences(df: pd.DataFrame, understanding: dict[str, Any]) -> list[dict[str, Any]]:
    """Compares numeric metrics across valid categorical segments using Kruskal-Wallis H-test."""
    findings: list[dict[str, Any]] = []
    cat_cols = understanding["categorical_columns"]
    num_cols = understanding["numeric_columns"]
    if not cat_cols or not num_cols:
        return findings

    for cat in cat_cols[:4]:
        vc = df[cat].dropna().value_counts()
        valid_groups = vc[vc >= 5].index.tolist()
        if not (2 <= len(valid_groups) <= 12):
            continue

        for num in num_cols[:4]:
            sub = df[df[cat].isin(valid_groups)][[cat, num]].dropna()
            groups = [grp[num].to_numpy(dtype=float) for _, grp in sub.groupby(cat) if len(grp) >= 5]
            if len(groups) < 2:
                continue
            if all(np.std(g) == 0 for g in groups):
                continue

            h_stat, p_val = stats.kruskal(*groups)
            if np.isnan(h_stat) or p_val >= 0.05:
                continue

            total_n = sum(len(g) for g in groups)
            epsilon_sq = max(0.0, (float(h_stat) - len(groups) + 1) / max(1, total_n - len(groups)))
            if epsilon_sq < 0.06:  # Require at least moderate effect size
                continue

            seg_means = sub.groupby(cat)[num].agg(["mean", "count"]).sort_values("mean")
            overall_mean = float(sub[num].mean())
            low_seg = str(seg_means.index[0])
            high_seg = str(seg_means.index[-1])
            low_mean = float(seg_means["mean"].iloc[0])
            high_mean = float(seg_means["mean"].iloc[-1])

            chart_series = [
                {"segment": str(idx), "mean": round(float(row["mean"]), 3), "count": int(row["count"])}
                for idx, row in seg_means.iterrows()
            ]

            findings.append(
                _make_finding(
                    finding_id=f"FIND-SEG-{cat.upper()[:8]}-{num.upper()[:8]}",
                    title=f"Significant {num.replace('_', ' ')} differences across {cat.replace('_', ' ')} segments",
                    explanation=(
                        f"'{num}' varies significantly across '{cat}' groups (Kruskal-Wallis H = {h_stat:.2f}, "
                        f"effect size ε² = {epsilon_sq:.3f}). Lowest segment '{low_seg}' averages {low_mean:.2f} "
                        f"vs highest '{high_seg}' at {high_mean:.2f}."
                    ),
                    affected_variables=[cat, num],
                    measured_values={
                        "kruskal_h": round(float(h_stat), 4),
                        "epsilon_squared": round(float(epsilon_sq), 4),
                        "overall_mean": round(overall_mean, 3),
                        "lowest_segment": low_seg,
                        "lowest_mean": round(low_mean, 3),
                        "highest_segment": high_seg,
                        "highest_mean": round(high_mean, 3),
                    },
                    relevant_scope=f"Across {len(groups)} segments of '{cat}' (n={total_n})",
                    statistical_method="Kruskal-Wallis H-Test (non-parametric multi-group comparison)",
                    supporting_evidence=[
                        f"H={h_stat:.2f}, ε²={epsilon_sq:.3f} across {len(groups)} groups (each n >= 5).",
                        f"'{low_seg}' mean={low_mean:.2f} vs '{high_seg}' mean={high_mean:.2f}.",
                    ],
                    limitations=[
                        "Group sizes may be unequal; Kruskal-Wallis ranks observations without assuming normality.",
                        "Segment differences may be confounded by time or other variables.",
                    ],
                    why_it_matters=f"Disparities across '{cat}' pinpoint which specific segments are driving variation in '{num}'.",
                    suggested_next_step=f"Investigate what distinguishes '{low_seg}' from '{high_seg}' in '{cat}'.",
                    metric=num,
                    baseline_value=overall_mean,
                    observed_value=low_mean,
                    percentage_change=((low_mean - overall_mean) / max(abs(overall_mean), 1e-6)) * 100,
                    detected_timestamp="Segment-wide",
                    p_value=float(p_val),
                    effect_size=epsilon_sq,
                    confidence_interval=[],
                    evidence_strength="statistically_supported",
                    affected_records=int(seg_means["count"].iloc[0]),
                    chart_data={"type": "bar", "xKey": "segment", "yKey": "mean", "series": chart_series},
                )
            )

    return findings
