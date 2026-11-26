"""Analysis pipeline, discovery, hypothesis evaluation, optimization, and chart endpoints."""

import json
import logging
import uuid
from pathlib import Path
from typing import Any

import pandas as pd
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile
from sqlalchemy.orm import Session

from backend.app.api.dependencies import FindingUpdatePayload, WhatIfPayload, get_owned_investigation
from backend.app.api.routes_datasets import fuse_investigation_datasets
from backend.app.core.config import settings
from backend.app.core.security import read_upload_streaming, validate_file_content, validate_uploaded_file
from backend.app.engine.ai_provider import get_ai_provider
from backend.app.engine.anomaly_detection import extract_timeseries_chart_data
from backend.app.engine.budget_optimizer import optimize_investigation_budget
from backend.app.engine.database import (
    AnomalyRecord,
    DatasetRecord,
    HypothesisRecord,
    Investigation,
    RecommendationRecord,
    SessionLocal,
    get_db,
)
from backend.app.engine.discovery_engine import run_autonomous_discovery
from backend.app.engine.evidence_scoring import compute_uncertainty_metrics
from backend.app.engine.hypothesis_generation import generate_competing_explanations, simulate_what_if_scenario
from backend.app.engine.ingestion import inspect_and_profile_dataset, load_file_into_dataframe
from backend.app.engine.investigation_memory import process_supplemental_evidence, record_history_event
from backend.app.engine.next_best_evidence import generate_evidence_recommendations

logger = logging.getLogger("reverse_ai.analysis")
router = APIRouter(tags=["analysis"])


def _load_investigation_df(inv_id: str, db: Session) -> tuple[pd.DataFrame, str | None]:
    fused_path = settings.STORAGE_DIR / inv_id / "fused_dataset.csv"
    ds = db.query(DatasetRecord).filter(DatasetRecord.investigation_id == inv_id).first()
    if fused_path.exists():
        return pd.read_csv(fused_path), ds.id if ds else None
    if not ds:
        raise HTTPException(status_code=400, detail="No datasets available to inspect.")
    return load_file_into_dataframe(ds.file_path), ds.id


def _execute_discovery_for_investigation(inv: Investigation, db: Session) -> dict[str, Any]:
    df, ds_id = _load_investigation_df(inv.id, db)
    existing_versions = [
        getattr(a, "analysis_version", 1) or 1
        for a in db.query(AnomalyRecord).filter(AnomalyRecord.investigation_id == inv.id).all()
    ]
    next_version = (max(existing_versions) + 1) if existing_versions else 1

    discovery_out = run_autonomous_discovery(df, dataset_id=ds_id, analysis_version=next_version)
    findings = discovery_out["findings"]
    understanding = discovery_out["dataset_understanding"]
    interpretation = get_ai_provider().interpret_discovery_findings(understanding, findings)

    db.query(AnomalyRecord).filter(AnomalyRecord.investigation_id == inv.id).delete()
    saved_records = []
    for f in findings:
        rec = AnomalyRecord(
            id=f"{inv.id}__{f['id']}",
            investigation_id=inv.id,
            dataset_id=ds_id,
            title=f["title"],
            metric=f["metric"],
            baseline_value=f["baseline_value"],
            anomaly_value=f["anomaly_value"],
            percentage_change=f["percentage_change"],
            detected_timestamp=str(f["detected_timestamp"]),
            affected_entities=json.dumps(f.get("affected_entities", [])),
            severity=f["severity"],
            priority=f["priority"],
            priority_score=f["priority_score"],
            p_value=f["p_value"],
            statistical_summary=json.dumps(f.get("measured_values", {})),
            finding_payload=json.dumps(
                {
                    **f,
                    "dataset_understanding": understanding,
                    "interpretation": interpretation,
                    "performance": discovery_out["performance"],
                    "prioritisation_formula": discovery_out["prioritisation_formula"],
                }
            ),
            analysis_version=next_version,
            marked_for_investigation=0,
        )
        db.add(rec)
        saved_records.append(rec)
    db.commit()

    if saved_records:
        record_history_event(
            db=db,
            investigation_id=inv.id,
            event_type="ANOMALY_DISCOVERED",
            title=f"Discovery Scan v{next_version}: {len(saved_records)} Unusual Pattern(s)",
            description=(
                f"{interpretation.get('overview_interpretation', '')} "
                f"(Runtime: {discovery_out['performance']['runtime_ms']} ms, "
                f"Peak memory: {discovery_out['performance']['peak_memory_mb']} MB)."
            ),
            state_snapshot={
                "anomaly_id": saved_records[0].id,
                "analysis_version": next_version,
                "summary": discovery_out["summary"],
                "performance": discovery_out["performance"],
            },
        )

    return {
        "status": "success",
        "analysis_version": next_version,
        "anomalies": findings,
        "findings": findings,
        "summary": discovery_out["summary"],
        "dataset_understanding": understanding,
        "interpretation": interpretation,
        "prioritisation_formula": discovery_out["prioritisation_formula"],
        "performance": discovery_out["performance"],
    }


def _run_discovery_background(inv_id: str) -> None:
    db = SessionLocal()
    try:
        inv = db.query(Investigation).filter(Investigation.id == inv_id).first()
        if not inv:
            return
        _execute_discovery_for_investigation(inv, db)
        inv = db.query(Investigation).filter(Investigation.id == inv_id).first()
        if inv:
            inv.status = "completed" if len(inv.hypotheses) > 0 else "ready"
            inv.analysis_stage = "completed" if len(inv.hypotheses) > 0 else "pattern_discovery"
            inv.analysis_error = None
            db.commit()
    except (ValueError, KeyError, OSError, RuntimeError) as exc:
        logger.exception("Background discovery failed for %s: %s", inv_id, exc)
        db.rollback()
        inv = db.query(Investigation).filter(Investigation.id == inv_id).first()
        if inv:
            inv.status = "failed"
            inv.analysis_stage = "failed"
            inv.analysis_error = str(exc)
            db.commit()
    finally:
        db.close()


def _run_full_pipeline_sync(inv: Investigation, db: Session) -> dict[str, Any]:
    if len(inv.datasets) > 1:
        fuse_investigation_datasets(inv=inv, db=db)

    inv.analysis_stage = "pattern_discovery"
    db.commit()
    disc_res = _execute_discovery_for_investigation(inv, db)

    inv.analysis_stage = "explanation_analysis"
    db.commit()
    hyp_res = evaluate_hypotheses(inv=inv, db=db)

    inv.analysis_stage = "recommendations"
    db.commit()
    rec_res = generate_recommendations(inv=inv, db=db)

    inv.status = "completed"
    inv.analysis_stage = "completed"
    inv.analysis_error = None
    db.commit()
    return {
        "status": "success",
        "investigation_id": inv.id,
        "investigation_status": inv.status,
        "anomalies_count": len(disc_res.get("anomalies", [])),
        "hypotheses_count": len(hyp_res.get("hypotheses", [])),
        "recommendations_count": len(rec_res.get("recommendations", [])),
    }


def _run_full_analysis_background(inv_id: str) -> None:
    db = SessionLocal()
    try:
        inv = db.query(Investigation).filter(Investigation.id == inv_id).first()
        if inv:
            _run_full_pipeline_sync(inv, db)
    except (ValueError, KeyError, OSError, RuntimeError, HTTPException) as exc:
        logger.exception("Background full analysis failed for %s: %s", inv_id, exc)
        db.rollback()
        failed_inv = db.query(Investigation).filter(Investigation.id == inv_id).first()
        if failed_inv:
            failed_inv.status = "failed"
            failed_inv.analysis_stage = "failed"
            failed_inv.analysis_error = str(getattr(exc, "detail", exc))
            db.commit()
    finally:
        db.close()


@router.post("/investigations/{inv_id}/run-analysis")
def run_full_investigation_analysis(
    background: bool = Form(False),
    background_tasks: BackgroundTasks = None,
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Executes the full investigation pipeline (fuse -> discover -> hypotheses -> recommendations)."""
    if inv.status == "processing":
        raise HTTPException(status_code=409, detail="Analysis is already running for this investigation.")
    if len(inv.datasets) == 0:
        raise HTTPException(status_code=400, detail="Upload at least one dataset before running analysis.")

    inv.status = "processing"
    inv.analysis_stage = "quality_check"
    inv.analysis_error = None
    db.commit()

    if background and background_tasks is not None:
        background_tasks.add_task(_run_full_analysis_background, inv.id)
        return {"status": "processing", "investigation_id": inv.id, "investigation_status": "processing"}

    try:
        return _run_full_pipeline_sync(inv, db)
    except HTTPException:
        db.rollback()
        failed_inv = db.query(Investigation).filter(Investigation.id == inv.id).first()
        if failed_inv:
            failed_inv.status = "failed"
            failed_inv.analysis_stage = "failed"
            db.commit()
        raise
    except (ValueError, KeyError, OSError, RuntimeError) as exc:
        db.rollback()
        logger.exception("Full analysis failed for %s: %s", inv.id, exc)
        failed_inv = db.query(Investigation).filter(Investigation.id == inv.id).first()
        if failed_inv:
            failed_inv.status = "failed"
            failed_inv.analysis_stage = "failed"
            failed_inv.analysis_error = str(exc)
            db.commit()
        raise HTTPException(status_code=500, detail=f"Analysis failed: {exc}") from exc


@router.post("/investigations/{inv_id}/discover")
def discover_anomalies(
    metric_col: str | None = Form(None),
    background: bool = Form(False),
    background_tasks: BackgroundTasks = None,
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Runs autonomous pattern discovery synchronously or as a background job."""
    _ = metric_col
    if len(inv.datasets) == 0:
        raise HTTPException(status_code=400, detail="No datasets available to inspect.")

    if background and background_tasks is not None:
        if inv.status == "processing":
            raise HTTPException(status_code=409, detail="Discovery scan is already running for this investigation.")
        inv.status = "processing"
        inv.analysis_stage = "pattern_discovery"
        inv.analysis_error = None
        db.commit()
        background_tasks.add_task(_run_discovery_background, inv.id)
        return {"status": "processing", "investigation_id": inv.id}

    return _execute_discovery_for_investigation(inv, db)


@router.patch("/investigations/{inv_id}/findings/{finding_id}")
def update_finding_status(
    finding_id: str,
    payload: FindingUpdatePayload,
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Marks or unmarks an unusual pattern for further investigation."""
    rec = (
        db.query(AnomalyRecord).filter(AnomalyRecord.id == finding_id, AnomalyRecord.investigation_id == inv.id).first()
    )
    if not rec:
        raise HTTPException(status_code=404, detail="Finding not found")

    rec.marked_for_investigation = 1 if payload.marked_for_investigation else 0
    db.commit()
    return {
        "status": "success",
        "finding_id": rec.id,
        "marked_for_investigation": bool(rec.marked_for_investigation),
    }


@router.post("/investigations/{inv_id}/hypotheses/evaluate")
def evaluate_hypotheses(
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Generates and statistically tests competing explanations for the investigation."""
    top_anomaly = db.query(AnomalyRecord).filter(AnomalyRecord.investigation_id == inv.id).first()
    anom_dict = {
        "metric": top_anomaly.metric if top_anomaly else "output_units",
        "title": top_anomaly.title if top_anomaly else "Unexplained Output Shift",
    }
    df, _ = _load_investigation_df(inv.id, db)
    hypotheses = generate_competing_explanations(df, anom_dict)

    db.query(HypothesisRecord).filter(HypothesisRecord.investigation_id == inv.id).delete()
    for h in hypotheses:
        db.add(
            HypothesisRecord(
                id=f"{inv.id}__{h['id']}",
                investigation_id=inv.id,
                anomaly_id=top_anomaly.id if top_anomaly else None,
                title=h["title"],
                description=h["description"],
                category=h["category"],
                status=h["status"],
                strength_score=h["strength_score"],
                supporting_evidence=json.dumps(h["supporting_evidence"]),
                contradicting_evidence=json.dumps(h["contradicting_evidence"]),
                missing_evidence=json.dumps(h["missing_evidence"]),
                statistical_tests=json.dumps(h["statistical_tests"]),
                effect_size=h.get("effect_size"),
                confidence_interval=json.dumps(h.get("confidence_interval", [])),
                p_value=h.get("p_value"),
                limitations=json.dumps(h.get("limitations", [])),
            )
        )
    db.commit()

    record_history_event(
        db=db,
        investigation_id=inv.id,
        event_type="HYPOTHESES_EVALUATED",
        title="Competing Explanations Formulated & Tested",
        description=f"Generated and statistically evaluated {len(hypotheses)} competing causal hypotheses.",
        state_snapshot={
            "hypotheses_count": len(hypotheses),
            "lead_hypothesis": hypotheses[0]["title"] if hypotheses else None,
        },
    )
    return {"status": "success", "hypotheses": hypotheses}


@router.post("/investigations/{inv_id}/recommendations/generate")
def generate_recommendations(
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Generates next-best-evidence recommendations ranked by expected information gain."""
    hypotheses_records = db.query(HypothesisRecord).filter(HypothesisRecord.investigation_id == inv.id).all()
    hypotheses = [
        {"id": h.id.split("__", 1)[-1], "title": h.title, "strength_score": h.strength_score, "category": h.category}
        for h in hypotheses_records
    ]
    recs = generate_evidence_recommendations(hypotheses)

    db.query(RecommendationRecord).filter(RecommendationRecord.investigation_id == inv.id).delete()
    for r in recs:
        db.add(
            RecommendationRecord(
                id=f"{inv.id}__{r['id']}",
                investigation_id=inv.id,
                title=r["title"],
                target_hypotheses=json.dumps(r["target_hypotheses"]),
                what_to_collect=r["what_to_collect"],
                why_needed=r["why_needed"],
                distinguishing_logic=json.dumps(r["distinguishing_logic"]),
                expected_information_gain=r["expected_information_gain_bits"],
                expected_uncertainty_reduction=r["expected_uncertainty_reduction_pct"],
                required_sample_size=r["required_sample_size"],
                estimated_cost=r["estimated_cost_usd"],
                estimated_duration_days=r["estimated_duration_days"],
                feasibility_score=r["feasibility_score"],
                limitations=json.dumps(r["limitations"]),
                status=r["status"],
            )
        )
    db.commit()

    if recs:
        top = recs[0]
        cost_str = (
            f"${top['estimated_cost_usd']:,.2f}" if top.get("estimated_cost_usd") is not None else "Cost not provided"
        )
        dur_str = (
            f"{top['estimated_duration_days']} days"
            if top.get("estimated_duration_days") is not None
            else "Duration not provided"
        )
        record_history_event(
            db=db,
            investigation_id=inv.id,
            event_type="RECOMMENDATION_FORMULATED",
            title=f"Next-Best Evidence Recommended: {top['title']}",
            description=(
                f"Formulated optimal next investigation: '{top['title']}'. "
                f"Expected Info Gain: {top['expected_information_gain_bits']} bits "
                f"({top['expected_uncertainty_reduction_pct']}% uncertainty reduction). {cost_str}, {dur_str}."
            ),
            state_snapshot={"recommendation_id": top["id"], "info_gain": top["expected_information_gain_bits"]},
        )
    return {"status": "success", "recommendations": recs}


@router.post("/investigations/{inv_id}/what-if")
def run_what_if_simulation(
    payload: WhatIfPayload,
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Runs a non-destructive linear what-if projection on the investigation's dataset."""
    df, _ = _load_investigation_df(inv.id, db)
    try:
        result = simulate_what_if_scenario(df, payload.target_col, payload.predictor_col, payload.delta_pct)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "success", "simulation": result}


@router.post("/investigations/{inv_id}/budget/optimize")
def optimize_budget(
    max_budget: float = Form(5000.0),
    max_days: int = Form(7),
    max_observations: int = Form(500),
    max_parallel_experiments: int = Form(3),
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Optimizes evidence collection recommendations within budget and time constraints."""
    recs_records = db.query(RecommendationRecord).filter(RecommendationRecord.investigation_id == inv.id).all()
    recs = [
        {
            "id": r.id,
            "title": r.title,
            "expected_information_gain_bits": r.expected_information_gain,
            "expected_uncertainty_reduction_pct": r.expected_uncertainty_reduction,
            "required_sample_size": r.required_sample_size,
            "estimated_cost_usd": r.estimated_cost,
            "estimated_duration_days": r.estimated_duration_days,
            "feasibility_score": r.feasibility_score,
        }
        for r in recs_records
    ]
    optimization_result = optimize_investigation_budget(
        recs,
        max_budget_usd=max_budget,
        max_time_days=max_days,
        max_observations=max_observations,
        max_parallel_experiments=max_parallel_experiments,
    )
    return {"status": "success", "optimization": optimization_result}


@router.get("/investigations/{inv_id}/charts")
def get_investigation_charts(inv: Investigation = Depends(get_owned_investigation)) -> dict[str, Any]:
    """Returns computed chart series, uncertainty metrics, and grounded narrative explanation."""
    fused_path = settings.STORAGE_DIR / inv.id / "fused_dataset.csv"
    df = pd.DataFrame()
    if fused_path.exists():
        df = pd.read_csv(fused_path)
    elif inv.datasets:
        df = load_file_into_dataframe(inv.datasets[0].file_path)

    top_anom = inv.anomalies[0] if inv.anomalies else None
    metric_col = top_anom.metric if top_anom else None
    ts_data = (
        extract_timeseries_chart_data(df, metric_col=metric_col)
        if not df.empty
        else {"daily_series": [], "entities": [], "metric": None}
    )

    hyps = sorted(inv.hypotheses, key=lambda h: h.strength_score or 0.0, reverse=True)
    uncertainty = compute_uncertainty_metrics([h.strength_score or 0.1 for h in hyps])
    provider = get_ai_provider()
    narrative = provider.explain_findings(
        {
            "anomaly": {
                "metric": top_anom.metric,
                "percentage_change": top_anom.percentage_change,
                "p_value": top_anom.p_value,
            }
            if top_anom
            else {},
            "hypotheses": [
                {"title": h.title, "strength_score": h.strength_score, "effect_size": h.effect_size or 0.0}
                for h in hyps
            ],
            "top_recommendation": {
                "title": inv.recommendations[0].title,
                "expected_information_gain_bits": inv.recommendations[0].expected_information_gain,
            }
            if inv.recommendations
            else {},
        }
    )
    return {
        "timeseries": ts_data,
        "uncertainty": uncertainty,
        "narrative": narrative,
        "ai_provider": provider.provider_name,
        "is_simulated": inv.id == "INV-DEMO-MFG-01",
    }


@router.post("/investigations/{inv_id}/evidence/supplement")
def ingest_supplemental_evidence(
    file: UploadFile = File(...),
    dataset_name: str = Form("Targeted Coolant Flow & Valve Pressure Evidence"),
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Ingests supplemental evidence and runs closed-loop hypothesis re-evaluation."""
    clean_filename = validate_uploaded_file(file)
    content = read_upload_streaming(file)
    validate_file_content(content, clean_filename, getattr(file, "content_type", None))

    inv_storage = settings.STORAGE_DIR / inv.id
    inv_storage.mkdir(parents=True, exist_ok=True)
    file_path = inv_storage / f"supplemental_{clean_filename}"
    with open(file_path, "wb") as buffer:
        buffer.write(content)

    try:
        profile_res = inspect_and_profile_dataset(file_path, dataset_name)
        new_df = load_file_into_dataframe(file_path)
    except (ValueError, KeyError, OSError, UnicodeDecodeError) as exc:
        if file_path.exists():
            file_path.unlink()
        raise HTTPException(status_code=400, detail=f"Failed to parse supplemental dataset: {exc}") from exc

    record = DatasetRecord(
        id=f"DS-SUPP-{uuid.uuid4().hex[:6].upper()}",
        investigation_id=inv.id,
        name=dataset_name,
        filename=clean_filename,
        file_path=str(file_path),
        format=Path(clean_filename).suffix.lstrip(".").lower(),
        row_count=profile_res["row_count"],
        column_count=profile_res["column_count"],
        quality_score=profile_res["quality_score"],
        schema_info=json.dumps(profile_res["columns_meta"]),
        profiling_info=json.dumps(profile_res),
        is_supplemental=1,
    )
    db.add(record)
    if inv.status == "draft":
        inv.status = "ready"
        inv.analysis_stage = "quality_check"
    db.commit()
    db.refresh(record)

    update_result = process_supplemental_evidence(db, inv.id, record, new_df)
    return {"status": "success", "closed_loop_update": update_result}
