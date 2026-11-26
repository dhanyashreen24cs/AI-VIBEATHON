"""Manufacturing demonstration mode endpoints."""

import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from backend.app.core.config import settings
from backend.app.demo.manufacturing import DEMO_DIR, generate_manufacturing_demo_datasets
from backend.app.engine.anomaly_detection import detect_production_anomalies
from backend.app.engine.data_fusion import fuse_datasets
from backend.app.engine.database import (
    AnomalyRecord,
    DatasetRecord,
    HypothesisRecord,
    Investigation,
    RecommendationRecord,
    get_db,
)
from backend.app.engine.hypothesis_generation import generate_competing_explanations
from backend.app.engine.ingestion import inspect_and_profile_dataset, load_file_into_dataframe
from backend.app.engine.investigation_memory import process_supplemental_evidence, record_history_event
from backend.app.engine.next_best_evidence import generate_evidence_recommendations

router = APIRouter(prefix="/demo", tags=["demo"])
DEMO_ID = "INV-DEMO-MFG-01"


def _seed_demo_datasets(db: Session, demo_files: dict[str, Any]) -> list[str]:
    initial_keys = [
        "production_records",
        "machine_logs",
        "temperature_readings",
        "maintenance_history",
        "energy_consumption",
    ]
    for key in initial_keys:
        path = demo_files[key]
        name = key.replace("_", " ").title()
        profile_res = inspect_and_profile_dataset(path, name)
        db.add(
            DatasetRecord(
                id=f"DS-{key.upper()[:10]}",
                investigation_id=DEMO_ID,
                name=name,
                filename=path.name,
                file_path=str(path),
                format="csv",
                row_count=profile_res["row_count"],
                column_count=profile_res["column_count"],
                quality_score=profile_res["quality_score"],
                schema_info=json.dumps(profile_res["columns_meta"]),
                profiling_info=json.dumps(profile_res),
                is_supplemental=0,
            )
        )
    db.commit()
    return initial_keys


def _fuse_demo_datasets(demo_files: dict[str, Any]) -> tuple[Any, list[dict[str, Any]], list[str]]:
    dfs = {
        name: load_file_into_dataframe(demo_files[key])
        for key, name in [
            ("production_records", "Production Records"),
            ("machine_logs", "Machine Logs"),
            ("temperature_readings", "Temperature Readings"),
            ("maintenance_history", "Maintenance History"),
            ("energy_consumption", "Energy Consumption"),
        ]
    }
    join_specs = [
        {
            "left_dataset": "Production Records",
            "right_dataset": "Machine Logs",
            "left_key": "machine_id",
            "right_key": "machine_id",
            "join_type": "left",
        },
        {
            "left_dataset": "Production Records",
            "right_dataset": "Temperature Readings",
            "left_key": "machine_id",
            "right_key": "machine_id",
            "join_type": "left",
        },
        {
            "left_dataset": "Production Records",
            "right_dataset": "Maintenance History",
            "left_key": "machine_id",
            "right_key": "machine_id",
            "join_type": "left",
        },
        {
            "left_dataset": "Production Records",
            "right_dataset": "Energy Consumption",
            "left_key": "timestamp",
            "right_key": "timestamp",
            "join_type": "left",
        },
    ]
    fused_df, audit, limits = fuse_datasets(dfs, join_specs)
    demo_storage = settings.STORAGE_DIR / DEMO_ID
    demo_storage.mkdir(parents=True, exist_ok=True)
    fused_df.to_csv(demo_storage / "fused_dataset.csv", index=False)
    return fused_df, audit, limits


@router.post("/load-manufacturing")
def load_manufacturing_demo(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Sets up the complete end-to-end manufacturing demonstration scenario."""
    demo_files = generate_manufacturing_demo_datasets(force_regenerate=True)
    existing = db.query(Investigation).filter(Investigation.id == DEMO_ID).first()
    if existing:
        db.delete(existing)
        db.commit()

    inv = Investigation(
        id=DEMO_ID,
        title="Autonomous Investigation: Plant-Wide Production Output Decline",
        description=(
            "Investigation into an unexplained ~18.5% drop in manufacturing output. "
            "Fragmented evidence from machine telemetry, maintenance records, temperature sensors, "
            "and electrical power feeds are fused to isolate root causes."
        ),
        budget_limit=8000.0,
        time_limit_days=10,
    )
    db.add(inv)
    db.commit()

    initial_keys = _seed_demo_datasets(db, demo_files)
    record_history_event(
        db=db,
        investigation_id=DEMO_ID,
        event_type="DEMO_INITIALIZED",
        title="Manufacturing Demonstration Initialized",
        description="Ingested 5 fragmented operational datasets comprising 1,600+ multi-variate observations across 4 production machines.",
    )

    fused_df, audit, limits = _fuse_demo_datasets(demo_files)
    record_history_event(
        db=db,
        investigation_id=DEMO_ID,
        event_type="DATASETS_FUSED",
        title="Multi-Source Data Fusion Complete",
        description=f"Fused telemetry, production quotas, and temperature series into {len(fused_df)} unified records.",
        state_snapshot={"audit": audit, "limitations": limits},
    )

    anomalies = detect_production_anomalies(fused_df, metric_col="output_units")
    top_anom = None
    for a in anomalies:
        anom_rec = AnomalyRecord(
            id=f"ANOM-{uuid.uuid4().hex[:6].upper()}",
            investigation_id=DEMO_ID,
            title=a["title"],
            metric=a["metric"],
            baseline_value=a["baseline_value"],
            anomaly_value=a["anomaly_value"],
            percentage_change=a["percentage_change"],
            detected_timestamp=str(a["detected_timestamp"]),
            affected_entities=json.dumps(a["affected_entities"]),
            severity=a["severity"],
            p_value=a["p_value"],
            statistical_summary=json.dumps(a["statistical_summary"]),
        )
        db.add(anom_rec)
        if not top_anom:
            top_anom = anom_rec
    db.commit()

    if top_anom:
        record_history_event(
            db=db,
            investigation_id=DEMO_ID,
            event_type="ANOMALY_DISCOVERED",
            title=f"Discovered: {top_anom.title}",
            description=f"Detected statistically verified shift in production output (p = {top_anom.p_value:.6f}, {top_anom.percentage_change:+.1f}% drop on Machine M-03).",
        )

    hypotheses = generate_competing_explanations(
        fused_df, {"metric": "output_units", "title": top_anom.title if top_anom else "Output Drop"}
    )
    for h in hypotheses:
        db.add(
            HypothesisRecord(
                id=f"{DEMO_ID}__{h['id']}",
                investigation_id=DEMO_ID,
                anomaly_id=top_anom.id if top_anom else None,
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

    recs = generate_evidence_recommendations(hypotheses)
    for r in recs:
        db.add(
            RecommendationRecord(
                id=f"{DEMO_ID}__{r['id']}",
                investigation_id=DEMO_ID,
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
    inv.status = "completed"
    inv.analysis_stage = "completed"
    db.commit()

    record_history_event(
        db=db,
        investigation_id=DEMO_ID,
        event_type="RECOMMENDATION_FORMULATED",
        title="Next-Best Evidence Identified",
        description=f"Recommended targeted coolant flow telemetry (Expected Info Gain: {recs[0]['expected_information_gain_bits']} bits).",
    )
    return {
        "status": "success",
        "demo_investigation_id": DEMO_ID,
        "is_simulated": True,
        "simulation_disclosure": "Demo Mode uses synthetic manufacturing datasets with planted patterns; all statistical tests and discoveries are computed live.",
        "datasets_loaded": len(initial_keys),
        "fused_records": len(fused_df),
        "anomalies_detected": len(anomalies),
        "hypotheses_evaluated": len(hypotheses),
        "recommendations_formulated": len(recs),
        "message": "Simulated manufacturing demo loaded successfully. All statistical tests were computed live.",
    }


@router.post("/execute-next-step")
def execute_demo_next_step(db: Session = Depends(get_db)) -> dict[str, Any]:
    """Ingests simulated targeted coolant flow evidence and runs closed-loop re-evaluation."""
    inv = db.query(Investigation).filter(Investigation.id == DEMO_ID).first()
    if not inv:
        raise HTTPException(status_code=404, detail="Demo scenario not initialized. Please load demo first.")

    coolant_file = DEMO_DIR / "targeted_coolant_flow_and_temp.csv"
    if not coolant_file.exists():
        generate_manufacturing_demo_datasets(force_regenerate=True)

    profile_res = inspect_and_profile_dataset(
        coolant_file, "Targeted Coolant Flow & Valve Pressure Evidence (Simulated)"
    )
    new_df = load_file_into_dataframe(coolant_file)

    record = (
        db.query(DatasetRecord)
        .filter(DatasetRecord.id == "DS-COOLANT-SUPP", DatasetRecord.investigation_id == DEMO_ID)
        .first()
    )
    if not record:
        record = DatasetRecord(
            id="DS-COOLANT-SUPP",
            investigation_id=DEMO_ID,
            name="Targeted Coolant Flow & Valve Pressure Evidence (Simulated)",
            filename=coolant_file.name,
            file_path=str(coolant_file),
            format="csv",
            row_count=profile_res["row_count"],
            column_count=profile_res["column_count"],
            quality_score=profile_res["quality_score"],
            schema_info=json.dumps(profile_res["columns_meta"]),
            profiling_info=json.dumps(profile_res),
            is_supplemental=1,
        )
        db.add(record)
        db.commit()
        db.refresh(record)

    update_result = process_supplemental_evidence(db, DEMO_ID, record, new_df, is_simulated=True)
    return {
        "status": "success",
        "is_simulated": True,
        "simulation_disclosure": "Supplemental coolant flow telemetry is simulated demo evidence; statistical re-evaluation was computed live.",
        "message": "Simulated supplemental evidence ingested and evaluated.",
        "closed_loop_update": update_result,
    }
