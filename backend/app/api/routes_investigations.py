"""Investigation CRUD endpoints."""

import json
import shutil
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Form, HTTPException, Query
from sqlalchemy.orm import Session, selectinload

from backend.app.api.dependencies import (
    InvestigationUpdatePayload,
    compute_real_progress,
    get_owned_investigation,
    serialize_investigation,
    user_or_none,
)
from backend.app.core.auth import get_optional_user
from backend.app.core.config import settings
from backend.app.engine.database import Investigation, get_db
from backend.app.engine.investigation_memory import record_history_event

router = APIRouter(tags=["investigations"])


def _serialize_dataset(d: Any) -> dict[str, Any]:
    return {
        "id": d.id,
        "name": d.name,
        "filename": d.filename,
        "format": d.format,
        "row_count": d.row_count,
        "column_count": d.column_count,
        "quality_score": d.quality_score,
        "schema_info": json.loads(d.schema_info or "{}"),
        "profiling_info": json.loads(d.profiling_info or "{}"),
        "is_supplemental": bool(d.is_supplemental),
        "created_at": d.created_at,
    }


def _serialize_anomaly(a: Any) -> dict[str, Any]:
    return {
        "id": a.id,
        "dataset_id": a.dataset_id,
        "title": a.title,
        "metric": a.metric,
        "baseline_value": a.baseline_value,
        "anomaly_value": a.anomaly_value,
        "percentage_change": a.percentage_change,
        "severity": a.severity,
        "priority": getattr(a, "priority", None) or "medium",
        "priority_score": getattr(a, "priority_score", None) or 50.0,
        "p_value": a.p_value,
        "affected_entities": json.loads(a.affected_entities or "[]"),
        "statistical_summary": json.loads(a.statistical_summary or "{}"),
        "finding_payload": json.loads(getattr(a, "finding_payload", None) or "{}"),
        "analysis_version": getattr(a, "analysis_version", None) or 1,
        "marked_for_investigation": bool(getattr(a, "marked_for_investigation", 0)),
        "detected_timestamp": a.detected_timestamp,
        "created_at": a.created_at,
    }


def _serialize_hypothesis(h: Any) -> dict[str, Any]:
    return {
        "id": h.id,
        "title": h.title,
        "description": h.description,
        "category": h.category,
        "status": h.status,
        "strength_score": h.strength_score,
        "effect_size": h.effect_size,
        "confidence_interval": json.loads(h.confidence_interval or "[]"),
        "p_value": h.p_value,
        "supporting_evidence": json.loads(h.supporting_evidence or "[]"),
        "contradicting_evidence": json.loads(h.contradicting_evidence or "[]"),
        "missing_evidence": json.loads(h.missing_evidence or "[]"),
        "limitations": json.loads(h.limitations or "[]"),
        "statistical_tests": json.loads(h.statistical_tests or "{}"),
    }


def _serialize_recommendation(r: Any) -> dict[str, Any]:
    return {
        "id": r.id,
        "title": r.title,
        "target_hypotheses": json.loads(r.target_hypotheses or "[]"),
        "what_to_collect": r.what_to_collect,
        "why_needed": r.why_needed,
        "distinguishing_logic": r.distinguishing_logic,
        "expected_information_gain_bits": r.expected_information_gain,
        "expected_uncertainty_reduction_pct": r.expected_uncertainty_reduction,
        "required_sample_size": r.required_sample_size,
        "estimated_cost_usd": r.estimated_cost,
        "estimated_duration_days": r.estimated_duration_days,
        "feasibility_score": r.feasibility_score,
        "limitations": json.loads(r.limitations or "[]"),
        "status": r.status,
    }


@router.post("/investigations")
def create_investigation(
    title: str = Form(...),
    description: str | None = Form(None),
    budget_limit: float = Form(10000.0),
    time_limit_days: int = Form(14),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_optional_user),
) -> dict[str, Any]:
    """Creates a new investigation in draft status."""
    user_obj = user_or_none(current_user)
    clean_title = (title or "").strip()
    if len(clean_title) < 2:
        raise HTTPException(status_code=400, detail="Investigation name must be at least 2 characters.")
    if len(clean_title) > 200:
        raise HTTPException(status_code=400, detail="Investigation name must be 200 characters or fewer.")
    if budget_limit < 0 or time_limit_days < 1:
        raise HTTPException(status_code=400, detail="Budget and time limit must be positive values.")

    inv_id = f"INV-{uuid.uuid4().hex[:8].upper()}"
    inv = Investigation(
        id=inv_id,
        owner_id=user_obj.id if user_obj else None,
        title=clean_title,
        description=(description or "").strip() or None,
        status="draft",
        analysis_stage="idle",
        budget_limit=budget_limit,
        time_limit_days=time_limit_days,
    )
    db.add(inv)
    db.commit()
    db.refresh(inv)

    record_history_event(
        db=db,
        investigation_id=inv_id,
        event_type="INVESTIGATION_CREATED",
        title="Investigation Created",
        description=f"Investigation '{clean_title}' created in Draft status.",
    )
    db.refresh(inv)
    return {"status": "success", "investigation": serialize_investigation(inv)}


@router.get("/investigations")
def list_investigations(
    search: str | None = Query(None),
    status: str | None = Query(None),
    sort_by: str = Query("updated_at"),
    sort_order: str = Query("desc"),
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_optional_user),
) -> dict[str, Any]:
    """Lists investigations owned by the caller (plus demo) with optional search and status filters."""
    user_obj = user_or_none(current_user)
    query = db.query(Investigation).options(
        selectinload(Investigation.datasets),
        selectinload(Investigation.anomalies),
        selectinload(Investigation.hypotheses),
        selectinload(Investigation.recommendations),
    )
    if user_obj is not None:
        query = query.filter((Investigation.owner_id == user_obj.id) | (Investigation.id == "INV-DEMO-MFG-01"))
    if status and status.lower() != "all":
        query = query.filter(Investigation.status == status.lower())

    sort_col = Investigation.created_at if sort_by == "created_at" else Investigation.updated_at
    query = query.order_by(sort_col.asc() if sort_order == "asc" else sort_col.desc())

    invs = query.all()
    search_lower = (search or "").strip().lower()
    results = []
    for inv in invs:
        if search_lower and search_lower not in f"{inv.id} {inv.title} {inv.description or ''}".lower():
            continue
        results.append(
            {
                "id": inv.id,
                "title": inv.title,
                "description": inv.description,
                "status": inv.status,
                "analysis_stage": inv.analysis_stage or "idle",
                "analysis_error": inv.analysis_error,
                "dataset_count": len(inv.datasets),
                "anomaly_count": len(inv.anomalies),
                "hypothesis_count": len(inv.hypotheses),
                "recommendation_count": len(inv.recommendations),
                "created_at": inv.created_at,
                "updated_at": inv.updated_at,
            }
        )
    return {"investigations": results}


@router.get("/investigations/{inv_id}")
def get_investigation(inv: Investigation = Depends(get_owned_investigation)) -> dict[str, Any]:
    """Returns full investigation details including datasets, anomalies, hypotheses, recommendations, and history."""
    sorted_anomalies = sorted(inv.anomalies, key=lambda x: getattr(x, "priority_score", None) or 0.0, reverse=True)
    sorted_history = sorted(inv.history, key=lambda x: x.step_number)
    return {
        "investigation": serialize_investigation(inv),
        "progress": compute_real_progress(inv),
        "datasets": [_serialize_dataset(d) for d in inv.datasets],
        "anomalies": [_serialize_anomaly(a) for a in sorted_anomalies],
        "hypotheses": [_serialize_hypothesis(h) for h in inv.hypotheses],
        "recommendations": [_serialize_recommendation(r) for r in inv.recommendations],
        "history": [
            {
                "id": h.id,
                "step_number": h.step_number,
                "event_type": h.event_type,
                "title": h.title,
                "description": h.description,
                "snapshot": json.loads(h.snapshot or "{}"),
                "created_at": h.created_at,
            }
            for h in sorted_history
        ],
    }


def _apply_status_transition(inv: Investigation, target_status: str) -> str:
    if target_status not in {"draft", "ready", "archived", "completed"}:
        raise HTTPException(status_code=400, detail=f"Cannot manually transition status to '{target_status}'.")
    if inv.status == "processing":
        raise HTTPException(status_code=409, detail="Cannot change status while analysis is currently processing.")
    if target_status == "completed" and len(inv.hypotheses) == 0:
        raise HTTPException(status_code=400, detail="Cannot mark completed without actual analysis results.")
    if inv.status == "archived" and target_status != "archived":
        if len(inv.hypotheses) > 0:
            return "completed"
        return "ready" if len(inv.datasets) > 0 else "draft"
    return target_status


@router.patch("/investigations/{inv_id}")
def update_investigation(
    payload: InvestigationUpdatePayload,
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Renames, edits description, or archives/restores an investigation with state validation."""
    changes: list[str] = []
    if payload.title is not None:
        clean_title = payload.title.strip()
        if len(clean_title) < 2:
            raise HTTPException(status_code=400, detail="Investigation name must be at least 2 characters.")
        if len(clean_title) > 200:
            raise HTTPException(status_code=400, detail="Investigation name must be 200 characters or fewer.")
        if clean_title != inv.title:
            changes.append(f"Renamed from '{inv.title}' to '{clean_title}'")
            inv.title = clean_title

    if payload.description is not None:
        clean_desc = payload.description.strip() or None
        if clean_desc != inv.description:
            changes.append("Updated description")
            inv.description = clean_desc

    if payload.budget_limit is not None:
        if payload.budget_limit < 0:
            raise HTTPException(status_code=400, detail="Budget limit must be non-negative.")
        inv.budget_limit = payload.budget_limit

    if payload.time_limit_days is not None:
        if payload.time_limit_days < 1:
            raise HTTPException(status_code=400, detail="Time limit must be at least 1 day.")
        inv.time_limit_days = payload.time_limit_days

    if payload.status is not None:
        target_status = _apply_status_transition(inv, payload.status.strip().lower())
        if target_status != inv.status:
            changes.append(f"Status changed from '{inv.status}' to '{target_status}'")
            inv.status = target_status

    db.commit()
    db.refresh(inv)
    if changes:
        record_history_event(
            db=db,
            investigation_id=inv.id,
            event_type="INVESTIGATION_UPDATED",
            title="Investigation Updated",
            description="; ".join(changes),
        )
        db.refresh(inv)
    return {"status": "success", "investigation": serialize_investigation(inv)}


@router.delete("/investigations/{inv_id}")
def delete_investigation(
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Permanently deletes an investigation, its child DB records, and its uploaded dataset directory."""
    if inv.status == "processing":
        raise HTTPException(status_code=409, detail="Cannot delete an investigation while analysis is running.")
    inv_id = inv.id
    db.delete(inv)
    db.commit()

    inv_storage = (settings.STORAGE_DIR / inv_id).resolve()
    if inv_storage.exists() and settings.STORAGE_DIR.resolve() in inv_storage.parents:
        shutil.rmtree(inv_storage, ignore_errors=True)
    return {"status": "success", "deleted_id": inv_id}
