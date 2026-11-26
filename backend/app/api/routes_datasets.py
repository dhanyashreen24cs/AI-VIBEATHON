"""Dataset upload, preview, deletion, and multi-source fusion endpoints."""

import json
import logging
import uuid
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from sqlalchemy.orm import Session

from backend.app.api.dependencies import get_owned_investigation
from backend.app.core.config import settings
from backend.app.core.security import read_upload_streaming, validate_file_content, validate_uploaded_file
from backend.app.engine.data_fusion import fuse_datasets, identify_candidate_join_keys
from backend.app.engine.database import DatasetRecord, Investigation, get_db
from backend.app.engine.ingestion import inspect_and_profile_dataset, load_file_into_dataframe
from backend.app.engine.investigation_memory import process_supplemental_evidence, record_history_event
from backend.app.engine.profiling import mask_dataframe_pii

logger = logging.getLogger("reverse_ai.datasets")
router = APIRouter(tags=["datasets"])


@router.post("/investigations/{inv_id}/datasets/upload")
def upload_dataset(
    file: UploadFile = File(...),
    dataset_name: str | None = Form(None),
    is_supplemental: bool = Form(False),
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Validates, stores, profiles, and registers an uploaded dataset."""
    clean_filename = validate_uploaded_file(file)
    content = read_upload_streaming(file)
    validate_file_content(content, clean_filename, getattr(file, "content_type", None))
    name = dataset_name or Path(clean_filename).stem.replace("_", " ").title()

    inv_storage = settings.STORAGE_DIR / inv.id
    inv_storage.mkdir(parents=True, exist_ok=True)
    file_path = inv_storage / f"{uuid.uuid4().hex[:6]}_{clean_filename}"
    with open(file_path, "wb") as buffer:
        buffer.write(content)

    try:
        profile_res = inspect_and_profile_dataset(file_path, name)
    except (ValueError, KeyError, OSError, UnicodeDecodeError) as exc:
        if file_path.exists():
            file_path.unlink()
        logger.warning("Dataset parsing failed for %s: %s", clean_filename, exc)
        raise HTTPException(status_code=400, detail=f"Failed to parse and profile dataset: {exc}") from exc

    dataset_id = f"DS-{uuid.uuid4().hex[:8].upper()}"
    record = DatasetRecord(
        id=dataset_id,
        investigation_id=inv.id,
        name=name,
        filename=clean_filename,
        file_path=str(file_path),
        format=Path(clean_filename).suffix.lstrip(".").lower(),
        row_count=profile_res["row_count"],
        column_count=profile_res["column_count"],
        quality_score=profile_res["quality_score"],
        schema_info=json.dumps(profile_res["columns_meta"]),
        profiling_info=json.dumps(profile_res),
        is_supplemental=1 if is_supplemental else 0,
    )
    db.add(record)
    if inv.status == "draft":
        inv.status = "ready"
        inv.analysis_stage = "quality_check"
    db.commit()
    db.refresh(record)

    record_history_event(
        db=db,
        investigation_id=inv.id,
        event_type="DATASET_INGESTED",
        title=f"Dataset Ingested: {name}",
        description=(
            f"Ingested '{clean_filename}' ({profile_res['row_count']} rows, "
            f"{profile_res['column_count']} cols). Quality score: {profile_res['quality_score']}%."
        ),
        state_snapshot={"dataset_id": dataset_id, "quality_score": profile_res["quality_score"]},
    )

    closed_loop_res = None
    if is_supplemental:
        new_df = load_file_into_dataframe(file_path)
        closed_loop_res = process_supplemental_evidence(db, inv.id, record, new_df)

    return {
        "status": "success",
        "dataset_id": dataset_id,
        "profile": profile_res,
        "closed_loop_update": closed_loop_res,
    }


@router.get("/investigations/{inv_id}/datasets/{ds_id}/preview")
def preview_dataset(
    ds_id: str,
    limit: int = Query(50, ge=1, le=500),
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Returns a bounded preview of rows and cached profiling metadata for a dataset."""
    ds = db.query(DatasetRecord).filter(DatasetRecord.id == ds_id, DatasetRecord.investigation_id == inv.id).first()
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")

    df = load_file_into_dataframe(ds.file_path, nrows=limit)
    masked_df, pii_scan = mask_dataframe_pii(df)
    preview_rows = masked_df.head(limit).fillna("").to_dict(orient="records")
    profiling = json.loads(ds.profiling_info or "{}")
    return {
        "dataset_id": ds.id,
        "name": ds.name,
        "total_rows": ds.row_count or len(df),
        "total_columns": ds.column_count or len(df.columns),
        "columns": list(masked_df.columns),
        "preview_rows": preview_rows,
        "profiling": profiling,
        "pii_masked_in_preview": pii_scan.get("pii_detected", False),
    }


@router.delete("/investigations/{inv_id}/datasets/{ds_id}")
def delete_dataset(
    ds_id: str,
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Removes an uploaded dataset from an investigation and deletes its stored file."""
    ds = db.query(DatasetRecord).filter(DatasetRecord.id == ds_id, DatasetRecord.investigation_id == inv.id).first()
    if not ds:
        raise HTTPException(status_code=404, detail="Dataset not found")

    ds_name = ds.name
    stored_path = Path(ds.file_path).resolve()
    db.delete(ds)
    db.flush()

    remaining = db.query(DatasetRecord).filter(DatasetRecord.investigation_id == inv.id).count()
    if remaining == 0 and inv.status == "ready":
        inv.status = "draft"
        inv.analysis_stage = "idle"
    db.commit()

    if stored_path.exists() and settings.STORAGE_DIR.resolve() in stored_path.parents:
        try:
            stored_path.unlink()
        except OSError as exc:
            logger.warning("Could not delete dataset file %s: %s", stored_path, exc)

    record_history_event(
        db=db,
        investigation_id=inv.id,
        event_type="DATASET_REMOVED",
        title=f"Dataset Removed: {ds_name}",
        description=f"Removed dataset '{ds_name}' ({ds_id}) from investigation.",
    )
    return {"status": "success", "deleted_dataset_id": ds_id}


@router.post("/investigations/{inv_id}/fuse")
def fuse_investigation_datasets(
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    """Auto-detects join keys and fuses multiple datasets into a unified snapshot."""
    datasets = db.query(DatasetRecord).filter(DatasetRecord.investigation_id == inv.id).all()
    if not datasets:
        raise HTTPException(status_code=400, detail="No datasets available in this investigation.")

    dfs = {d.name: load_file_into_dataframe(d.file_path) for d in datasets}
    metas = {d.name: json.loads(d.profiling_info or "{}") for d in datasets}

    join_candidates = []
    names = list(dfs.keys())
    for i in range(len(names)):
        for j in range(i + 1, len(names)):
            cands = identify_candidate_join_keys(dfs[names[i]], dfs[names[j]], metas[names[i]], metas[names[j]])
            for c in cands:
                join_candidates.append({"left_dataset": names[i], "right_dataset": names[j], **c})

    join_candidates.sort(key=lambda x: x["compatibility_score"], reverse=True)
    connected = []
    seen_pairs: set[tuple[str, str]] = set()
    for cand in join_candidates:
        pair_key = tuple(sorted([cand["left_dataset"], cand["right_dataset"]]))
        if pair_key not in seen_pairs and cand["compatibility_score"] >= 30.0:
            connected.append({**cand, "join_type": "left"})
            seen_pairs.add(pair_key)

    fused_df, audit_trail, limitations = fuse_datasets(dfs, connected)
    inv_storage = settings.STORAGE_DIR / inv.id
    inv_storage.mkdir(parents=True, exist_ok=True)
    fused_df.to_csv(inv_storage / "fused_dataset.csv", index=False)

    record_history_event(
        db=db,
        investigation_id=inv.id,
        event_type="DATASETS_FUSED",
        title="Fragmented Evidence Fused",
        description=(
            f"Fused {len(dfs)} datasets into {len(fused_df)} unified records across {len(fused_df.columns)} dimensions."
        ),
        state_snapshot={"audit_trail": audit_trail, "limitations": limitations},
    )
    return {
        "status": "success",
        "fused_rows": len(fused_df),
        "fused_columns": len(fused_df.columns),
        "columns": list(fused_df.columns),
        "join_candidates": join_candidates,
        "audit_trail": audit_trail,
        "limitations": limitations,
    }
