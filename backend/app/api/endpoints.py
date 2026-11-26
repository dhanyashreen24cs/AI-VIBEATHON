"""Aggregated API router combining all domain route modules."""

import inspect
from collections.abc import Callable
from functools import wraps
from typing import Any

from fastapi import APIRouter

from backend.app.api.dependencies import (
    FindingUpdatePayload,
    InvestigationUpdatePayload,
    WhatIfPayload,
    get_owned_investigation,
)
from backend.app.api.routes_analysis import (
    _execute_discovery_for_investigation,
    _run_discovery_background,
)
from backend.app.api.routes_analysis import discover_anomalies as _discover_anomalies
from backend.app.api.routes_analysis import evaluate_hypotheses as _evaluate_hypotheses
from backend.app.api.routes_analysis import generate_recommendations as _generate_recommendations
from backend.app.api.routes_analysis import get_investigation_charts as _get_investigation_charts
from backend.app.api.routes_analysis import ingest_supplemental_evidence as _ingest_supplemental_evidence
from backend.app.api.routes_analysis import optimize_budget as _optimize_budget
from backend.app.api.routes_analysis import router as analysis_router
from backend.app.api.routes_analysis import run_full_investigation_analysis as _run_full_investigation_analysis
from backend.app.api.routes_analysis import run_what_if_simulation as _run_what_if_simulation
from backend.app.api.routes_analysis import update_finding_status as _update_finding_status
from backend.app.api.routes_auth import login_user, register_user
from backend.app.api.routes_auth import router as auth_router
from backend.app.api.routes_datasets import delete_dataset as _delete_dataset
from backend.app.api.routes_datasets import fuse_investigation_datasets as _fuse_investigation_datasets
from backend.app.api.routes_datasets import preview_dataset as _preview_dataset
from backend.app.api.routes_datasets import router as datasets_router
from backend.app.api.routes_datasets import upload_dataset as _upload_dataset
from backend.app.api.routes_demo import execute_demo_next_step, load_manufacturing_demo
from backend.app.api.routes_demo import router as demo_router
from backend.app.api.routes_investigations import (
    create_investigation,
    list_investigations,
)
from backend.app.api.routes_investigations import delete_investigation as _delete_investigation
from backend.app.api.routes_investigations import get_investigation as _get_investigation
from backend.app.api.routes_investigations import router as investigations_router
from backend.app.api.routes_investigations import update_investigation as _update_investigation
from backend.app.api.routes_reports import get_report as _get_report
from backend.app.api.routes_reports import router as reports_router
from backend.app.api.routes_system import get_platform_settings_status, health_check
from backend.app.api.routes_system import router as system_router

router = APIRouter()
router.include_router(auth_router)
router.include_router(system_router)
router.include_router(investigations_router)
router.include_router(datasets_router)
router.include_router(analysis_router)
router.include_router(reports_router)
router.include_router(demo_router)


def _legacy_inv_call(fn: Callable[..., Any]) -> Callable[..., Any]:
    """Allows legacy direct-call tests to pass inv_id while routes use get_owned_investigation."""
    params = inspect.signature(fn).parameters

    @wraps(fn)
    def wrapper(inv_id: str, *args: Any, **kwargs: Any) -> Any:
        db = kwargs.get("db") if "db" in params else kwargs.pop("db", None)
        current_user = kwargs.pop("current_user", None)
        inv = get_owned_investigation(inv_id=inv_id, db=db, current_user=current_user)
        kwargs["inv"] = inv
        return fn(*args, **kwargs)

    return wrapper


get_investigation = _legacy_inv_call(_get_investigation)
update_investigation = _legacy_inv_call(_update_investigation)
delete_investigation = _legacy_inv_call(_delete_investigation)
upload_dataset = _legacy_inv_call(_upload_dataset)
preview_dataset = _legacy_inv_call(_preview_dataset)
delete_dataset = _legacy_inv_call(_delete_dataset)
fuse_investigation_datasets = _legacy_inv_call(_fuse_investigation_datasets)
run_full_investigation_analysis = _legacy_inv_call(_run_full_investigation_analysis)
discover_anomalies = _legacy_inv_call(_discover_anomalies)
update_finding_status = _legacy_inv_call(_update_finding_status)
evaluate_hypotheses = _legacy_inv_call(_evaluate_hypotheses)
generate_recommendations = _legacy_inv_call(_generate_recommendations)
run_what_if_simulation = _legacy_inv_call(_run_what_if_simulation)
optimize_budget = _legacy_inv_call(_optimize_budget)
get_investigation_charts = _legacy_inv_call(_get_investigation_charts)
ingest_supplemental_evidence = _legacy_inv_call(_ingest_supplemental_evidence)
get_report = _legacy_inv_call(_get_report)

__all__ = [
    "FindingUpdatePayload",
    "InvestigationUpdatePayload",
    "WhatIfPayload",
    "_execute_discovery_for_investigation",
    "_run_discovery_background",
    "create_investigation",
    "delete_dataset",
    "delete_investigation",
    "discover_anomalies",
    "evaluate_hypotheses",
    "execute_demo_next_step",
    "fuse_investigation_datasets",
    "generate_recommendations",
    "get_investigation",
    "get_investigation_charts",
    "get_owned_investigation",
    "get_platform_settings_status",
    "get_report",
    "health_check",
    "ingest_supplemental_evidence",
    "list_investigations",
    "load_manufacturing_demo",
    "login_user",
    "optimize_budget",
    "preview_dataset",
    "register_user",
    "router",
    "run_full_investigation_analysis",
    "run_what_if_simulation",
    "update_finding_status",
    "update_investigation",
    "upload_dataset",
]
