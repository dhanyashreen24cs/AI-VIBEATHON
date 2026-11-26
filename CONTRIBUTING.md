# Contributing to REVERSE AI 2.0

Thank you for contributing to REVERSE AI 2.0!

## Development Setup

### Backend
```bash
python -m venv .venv
.venv\Scripts\activate  # or source .venv/bin/activate
pip install -r backend/requirements-dev.txt
python run.py
```

### Frontend
```bash
cd frontend
npm install
npm run dev
```

## Code Quality Checks

Run these checks before opening a pull request:

```bash
# Backend lint, formatting, and tests
ruff check .
ruff format --check .
pytest

# Frontend lint, tests, and build
cd frontend
npm run lint
npm test
npm run build
```

## Architecture & Conventions
- Keep API routes thin in `backend/app/api/routes_*.py` and enforce ownership with `get_owned_investigation`.
- Keep statistical and ML logic in `backend/app/engine/`; never fabricate statistics in LLM prompts or responses.
- Keep modules focused (< 400 lines) and add unit/integration tests for new behavior.
- Ensure all UI changes meet WCAG 2.2 AA accessibility standards (keyboard navigation, ARIA, contrast, `vitest-axe` zero violations).
