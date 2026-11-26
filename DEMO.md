# REVERSE AI 2.0 — Demo & Deployment Script

## 3-Click Manufacturing Demo Walkthrough

1. **Launch & Open**: Start the server (`python run.py` or Docker) and open `http://localhost:8000`.
2. **Click 1 — Run Manufacturing Demo**: On the **Overview** page, click **Run Manufacturing Demo**.
   - **Before**: 5 fragmented operational datasets (Production Records, Machine Logs, Temperature Readings, Maintenance History, Energy Consumption) are fused automatically.
   - The system detects an **~18.5% production output decline**, where power draw and RPM appear correlated with temperature.
   - Competing explanations are scored statistically, and **Next-Best Evidence** flags missing coolant flow telemetry (highest expected information gain per dollar/day).
3. **Click 2 — Prove Root Cause (Next Evidence)**: Click **Prove Root Cause (Next Evidence)** at the top of the investigation workspace.
   - **After**: Targeted coolant flow telemetry (`p < 0.0001`) is ingested in a closed loop, confirming a **sticking coolant valve on Machine M-03** and ruling out power-grid and workload confounders.

---

## Deploying to Google Cloud Run

```bash
# 1. Build and push container image to Google Artifact Registry / GCR
gcloud builds submit --tag gcr.io/YOUR_PROJECT_ID/reverse-ai

# 2. Deploy to Cloud Run
gcloud run deploy reverse-ai \
  --image gcr.io/YOUR_PROJECT_ID/reverse-ai \
  --platform managed \
  --region us-central1 \
  --allow-unauthenticated \
  --port 8000 \
  --set-env-vars "REVERSE_AI_ENV=production,REVERSE_AI_REQUIRE_AUTH=true,REVERSE_AI_TRUSTED_PROXY=true" \
  --set-secrets "REVERSE_AI_SECRET_KEY=reverse-ai-secret-key:latest,GEMINI_API_KEY=gemini-api-key:latest"
```
