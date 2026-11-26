"""Investigation report export endpoints."""

import csv
import io
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from sqlalchemy.orm import Session

from backend.app.api.dependencies import get_owned_investigation
from backend.app.engine.database import Investigation, get_db
from backend.app.engine.reporting import generate_investigation_report

router = APIRouter(tags=["reports"])


@router.get("/investigations/{inv_id}/report")
def get_report(
    format: str = "json",
    inv: Investigation = Depends(get_owned_investigation),
    db: Session = Depends(get_db),
) -> Any:
    """Generates and returns an investigation report in JSON or CSV format."""
    report = generate_investigation_report(db, inv.id)
    if "error" in report:
        raise HTTPException(status_code=404, detail=report["error"])

    if format.lower() == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(
            [
                "Finding_ID",
                "Title",
                "Priority",
                "Priority_Score",
                "Metric",
                "Baseline_Value",
                "Observed_Value",
                "Change_Pct",
                "P_Value",
                "Timestamp",
            ]
        )
        for a in report.get("anomalies_discovered", []):
            writer.writerow(
                [
                    a.get("id"),
                    a.get("title"),
                    a.get("priority"),
                    a.get("priority_score"),
                    a.get("metric"),
                    a.get("baseline_value"),
                    a.get("anomaly_value"),
                    a.get("percentage_change"),
                    a.get("p_value"),
                    a.get("detected_timestamp"),
                ]
            )
        return Response(
            content=buf.getvalue(),
            media_type="text/csv",
            headers={"Content-Disposition": f"attachment; filename=REVERSE_AI_FINDINGS_{inv.id}.csv"},
        )
    return report
