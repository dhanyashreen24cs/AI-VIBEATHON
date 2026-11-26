"""Shared API dependencies, serializers, and request schemas."""

import re
from typing import Any

from fastapi import Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session, selectinload

from backend.app.core.auth import enforce_investigation_access, get_optional_user
from backend.app.engine.database import Investigation, User, get_db

INV_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{3,64}$")


class InvestigationUpdatePayload(BaseModel):
    """Request payload for updating investigation metadata or status."""

    title: str | None = None
    description: str | None = None
    status: str | None = None
    budget_limit: float | None = None
    time_limit_days: int | None = None


class FindingUpdatePayload(BaseModel):
    """Request payload for toggling a finding's investigation flag."""

    marked_for_investigation: bool


class WhatIfPayload(BaseModel):
    """Request payload for linear what-if scenario projection."""

    target_col: str
    predictor_col: str
    delta_pct: float


def user_or_none(current_user: Any) -> User | None:
    """Returns a User instance if authenticated, else None."""
    return current_user if isinstance(current_user, User) else None


def validate_inv_id(inv_id: str) -> str:
    """Validates investigation ID format to prevent injection or path traversal."""
    if not inv_id or not INV_ID_PATTERN.match(inv_id):
        raise HTTPException(status_code=400, detail="Invalid investigation ID format.")
    return inv_id


def get_owned_investigation(
    inv_id: str,
    db: Session = Depends(get_db),
    current_user: Any = Depends(get_optional_user),
) -> Investigation:
    """Validates inv_id, loads Investigation with related collections, and enforces ownership."""
    validate_inv_id(inv_id)
    inv = (
        db.query(Investigation)
        .options(
            selectinload(Investigation.datasets),
            selectinload(Investigation.anomalies),
            selectinload(Investigation.hypotheses),
            selectinload(Investigation.recommendations),
            selectinload(Investigation.history),
        )
        .filter(Investigation.id == inv_id)
        .first()
    )
    if not inv:
        raise HTTPException(status_code=404, detail="Investigation not found")
    enforce_investigation_access(inv, user_or_none(current_user))
    return inv


def serialize_investigation(inv: Investigation) -> dict[str, Any]:
    """Serializes an Investigation ORM row to a plain JSON-safe dictionary."""
    return {
        "id": inv.id,
        "title": inv.title,
        "description": inv.description,
        "status": inv.status or "draft",
        "analysis_stage": inv.analysis_stage or "idle",
        "analysis_error": inv.analysis_error,
        "budget_limit": inv.budget_limit,
        "time_limit_days": inv.time_limit_days,
        "created_at": inv.created_at.isoformat() if inv.created_at else None,
        "updated_at": inv.updated_at.isoformat() if inv.updated_at else None,
    }


def compute_real_progress(inv: Investigation) -> dict[str, Any]:
    """Derives investigation progress strictly from persisted database records."""
    has_datasets = len(inv.datasets) > 0
    has_anomalies = len(inv.anomalies) > 0
    has_hypotheses = len(inv.hypotheses) > 0
    has_recommendations = len(inv.recommendations) > 0
    return {
        "data_quality": "completed" if has_datasets else "pending",
        "pattern_discovery": "completed"
        if has_anomalies
        else ("running" if inv.analysis_stage == "pattern_discovery" else "pending"),
        "explanation_analysis": "completed"
        if has_hypotheses
        else ("running" if inv.analysis_stage == "explanation_analysis" else "pending"),
        "evidence_evaluation": "completed"
        if has_hypotheses
        else ("running" if inv.analysis_stage == "evidence_evaluation" else "pending"),
        "next_steps": "completed"
        if has_recommendations
        else ("running" if inv.analysis_stage == "recommendations" else "pending"),
        "analysis_stage": inv.analysis_stage or "idle",
        "analysis_error": inv.analysis_error,
    }
