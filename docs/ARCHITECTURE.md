# Architecture Overview

REVERSE AI 2.0 is a two-tier investigation platform built with a **FastAPI** backend and a **React + Vite** frontend.

## Backend (`backend/app/`)
- **`core/`**: Typed `pydantic-settings` configuration (`config.py`), PyJWT + scrypt authentication (`auth.py`), and upload/PII security (`security.py`).
- **`api/`**: Domain-split FastAPI routers (`routes_investigations.py`, `routes_datasets.py`, `routes_analysis.py`, `routes_reports.py`, `routes_demo.py`, `routes_auth.py`, `routes_system.py`) aggregated in `endpoints.py`, sharing `get_owned_investigation` in `dependencies.py`.
- **`engine/`**:
  - `ingestion.py` & `profiling.py`: Format parsing (CSV/XLSX/JSON/TXT), quality scoring, and PII masking.
  - `data_fusion.py`: Join-key discovery and multi-table fusion.
  - `discovery_understanding.py`, `discovery_outliers.py`, `discovery_patterns.py`, `discovery_engine.py`: Statistical anomaly detection, Benjamini-Hochberg FDR correction, and weighted prioritisation.
  - `hypothesis_generation.py`, `hypothesis_testing.py`, `evidence_scoring.py`: Competing explanations, Welch's t-test, Cohen's d, confounder attenuation, and Shannon entropy uncertainty.
  - `next_best_evidence.py`, `budget_optimizer.py`, `investigation_memory.py`: Information-gain ranking, constrained budget optimization, and closed-loop re-evaluation.
  - `ai_provider.py`: Grounded Gemini narration with deterministic fallback.
  - `database.py` & `reporting.py`: SQLAlchemy ORM models and JSON/CSV audit-grade reporting.

## Frontend (`frontend/src/`)
- Lazy-loaded tab views (`Overview`, `Investigations`, `DataSources`, `Reports`, `Settings`, `Help`) with `I18nContext` (13 languages, lazy-loaded Indian language JSON) and `ThemeContext` (light/dark/system).
