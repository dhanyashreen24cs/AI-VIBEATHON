# REVERSE AI 2.0

> **Discover. Investigate. Prove.**

An autonomous data investigation platform that ingests fragmented operational datasets, detects statistically verified anomalies, evaluates competing causal explanations, and ranks the highest-information-gain next evidence to collect.

---

## Problem Statement

When a metric suddenly drops (factory output, sales, uptime), teams usually have fragmented data across several systems and a pile of plausible-sounding guesses. Dashboards show *what* changed, not *why*, and LLM summaries tend to sound confident without being verifiable. Analysts then lose days chasing the wrong cause, often fooled by confounders and misleading correlations.

---

## Solution Overview

REVERSE AI 2.0 is an end-to-end, evidence-first investigation workflow:

1. **Ingests & Profiles** messy multi-format datasets (CSV, XLSX, JSON, TXT) with streaming size checks, magic-byte validation, and PII detection/masking.
2. **Fuses Fragmented Tables** by automatically discovering join keys and auditing row/column coverage.
3. **Discovers Anomalies** using univariate Z-score/IQR, Isolation Forest, time-series change-point detection, Benjamini-Hochberg FDR correction, and weighted prioritisation.
4. **Tests Competing Explanations** with Welch's t-test, Cohen's d, 95% confidence intervals, and confounder-controlled regression—plus optional grounded Gemini narration.
5. **Recommends Next-Best Evidence** using Shannon entropy and expected information gain per dollar/day, with constrained budget optimization.
6. **Learns in a Closed Loop** when supplemental evidence arrives, re-scoring hypotheses and preserving full audit history.

---

## Requirements → Implementation Mapping

| Requirement | Feature | Implementation File(s) |
|---|---|---|
| Multi-format dataset ingestion & validation | Streaming upload, magic-byte/zip-bomb checks, CSV/XLSX/JSON/TXT parsing | `backend/app/core/security.py`, `backend/app/engine/ingestion.py` |
| PII protection | Automated PII detection and redaction on samples and LLM payloads | `backend/app/core/security.py`, `backend/app/engine/profiling.py` |
| Fragmented dataset fusion | Auto join-key discovery & audited multi-table merge | `backend/app/engine/data_fusion.py`, `backend/app/api/routes_datasets.py` |
| Autonomous anomaly discovery | Outliers, time-series shifts, FDR correction, prioritisation | `backend/app/engine/discovery_engine.py`, `discovery_outliers.py`, `discovery_patterns.py` |
| Competing causal explanations | Statistical hypothesis testing, effect sizes, confounder checks | `backend/app/engine/hypothesis_generation.py`, `hypothesis_testing.py` |
| Grounded AI narration | Gemini SDK provider with deterministic fallback (no invented stats) | `backend/app/engine/ai_provider.py` |
| Next-best-evidence & budget optimization | Entropy-based info gain & constrained optimizer | `backend/app/engine/next_best_evidence.py`, `budget_optimizer.py` |
| Closed-loop investigation memory | Supplemental evidence ingestion & audit trail | `backend/app/engine/investigation_memory.py`, `reporting.py` |
| Ownership & auth | PyJWT + scrypt auth, `get_owned_investigation` IDOR guard | `backend/app/core/auth.py`, `backend/app/api/dependencies.py` |
| Accessible multilingual UI | WCAG 2.2 AA React UI with 13 languages & light/dark themes | `frontend/src/App.jsx`, `frontend/src/context/I18nContext.jsx` |

---

## Architecture

```mermaid
flowchart LR
    UI["React + Vite Frontend<br/>(WCAG 2.2 AA, 13 Languages)"] -->|HTTPS / REST| API["FastAPI API Layer<br/>(PyJWT Auth, Rate Limiter, Security Headers)"]
    API --> ING["Ingestion & Data Fusion<br/>(CSV/XLSX/JSON/TXT, PII Masking)"]
    API --> DISC["Discovery Engine<br/>(SciPy, IsolationForest, BH FDR)"]
    API --> HYP["Hypothesis & Evidence Engine<br/>(t-test, Cohen's d, Entropy, Budget)"]
    HYP --> AI["AI Provider<br/>(Gemini API / Deterministic Fallback)"]
    API --> DB[("SQLite / SQLAlchemy<br/>+ Local Storage")]
```

---

## Tech Stack

- **Backend**: Python 3.12, FastAPI, Uvicorn, Pydantic Settings, SQLAlchemy, PyJWT, Pandas, NumPy, SciPy, scikit-learn, openpyxl, google-genai
- **Frontend**: React 18, Vite 6, Tailwind CSS, Recharts, Lucide React
- **Tooling**: Ruff, ESLint, Prettier, Pytest (`pytest-cov`), Vitest, `vitest-axe`

---

## Setup & Run

### Backend
```bash
python -m venv .venv
.venv\Scripts\activate   # Windows (or source .venv/bin/activate on Linux/macOS)
pip install -r backend/requirements-dev.txt
python run.py
```
Open `http://localhost:8000` (API docs at `http://localhost:8000/docs`).

### Frontend (Development)
```bash
cd frontend
npm install
npm run dev
```

### Docker
```bash
docker build -t reverse-ai .
docker run -p 8000:8000 -e REVERSE_AI_ENV=production -e REVERSE_AI_SECRET_KEY="<32+-char-secret>" reverse-ai
```

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `REVERSE_AI_ENV` | `development` | `development` or `production` |
| `REVERSE_AI_DEBUG` | `false` | Enable debug mode & `/docs` in production |
| `REVERSE_AI_SECRET_KEY` | Random in dev | Required (>= 32 chars) in production |
| `REVERSE_AI_REQUIRE_AUTH` | `false` (dev) / `true` (prod) | Require JWT bearer auth on API endpoints |
| `REVERSE_AI_RATE_LIMIT` | `120` | General write/compute requests per min per IP |
| `REVERSE_AI_AUTH_RATE_LIMIT` | `5` | Auth requests per min per IP |
| `REVERSE_AI_TRUSTED_PROXY` | `false` | Trust `X-Forwarded-For` header when behind a proxy |
| `GEMINI_API_KEY` | Unset | Optional Google Gemini API key for grounded narration |

---

## Testing

- **Backend**: `pytest` (44 baseline tests; expanded with API/unit/coverage gates in Phase 4)
- **Frontend**: `cd frontend && npm test`

```bash
ruff check . && ruff format --check .
pytest
cd frontend && npm run lint && npm test && npm run build
```

---

## Security, Accessibility, Responsible AI & Limitations

- **Security**: PyJWT (`HS256`), `scrypt` password hashing, `get_owned_investigation` ownership checks on every `{inv_id}` route, streaming upload size limits, magic-byte & zip-bomb checks, PII masking, rate limiting, and strict security headers.
- **Accessibility**: Built toward WCAG 2.2 AA with semantic landmarks, keyboard-navigable tabs and modals with focus trapping, `aria-live` status updates, high-contrast light/dark themes, and automated `vitest-axe` checks.
- **Responsible AI**: Statistical metrics are always computed deterministically by SciPy/scikit-learn. LLMs (optional Gemini) only narrate pre-computed, PII-redacted summaries and never invent statistics.
- **Limitations**: Single-node SQLite default storage; linear what-if projections assume local linearity; causal claims from observational data require experimental verification via the recommended next-best evidence.

---

## Demo Walkthrough

1. Open `http://localhost:8000`.
2. Click **Run Manufacturing Demo** on the Overview page (`POST /api/demo/load-manufacturing`).
3. **Before**: Observe the ~18.5% production output decline across 5 fused datasets, where power draw and RPM initially look suspicious.
4. Click **Prove Root Cause (Next Evidence)** (`POST /api/demo/execute-next-step`).
5. **After**: Targeted coolant flow telemetry (`p < 0.0001`) isolates a sticking coolant valve on Machine `M-03` and rules out power/workload confounders.
