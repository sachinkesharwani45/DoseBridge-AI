# DoseBridge AI — From Chaotic Prescriptions to Verified Care

Built for **PromptWars × In AI Era ("From Chaos to Action – The Gemini Life Bridge")**.

## What It Does
DoseBridge AI converts unstructured prescription photos, medicine strips, and caregiver voice/text notes into **four verified outputs**:
1. **Severity-Ranked Safety Alerts** (Duplicate active ingredients across brands, daily dose ceilings, drug–drug interactions, and red-flag symptom escalations).
2. **Plain-Language Care Summary** (English, Hindi, Tamil, Spanish + one-tap Read Aloud).
3. **Daily Care Checklist** (Morning / Afternoon / Evening / Night; unsafe or illegible medicines are **safety-locked** instead of guessed; verified items export to `.ics`).
4. **Pharmacist / Doctor Clarification Form** (auto-generated questions for any locked or high-risk item, printable & copyable).

## Quick Local Setup & Run

```powershell
cd C:\Users\sachi\.gemini\antigravity\scratch\dosebridge-ai\backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
copy ..\.env.example .env
# Edit .env and set GEMINI_API_KEY
uvicorn app.main:app --reload --port 8080
```

Open `http://127.0.0.1:8080`, click **Load Sample Prescription**, and click **Verify & Structure Care Plan**.

## Run Automated Tests & Linter

```powershell
cd C:\Users\sachi\.gemini\antigravity\scratch\dosebridge-ai\backend
pytest -v
ruff check app tests
```

## Deploy to Google Cloud Run

```bash
gcloud config set project YOUR_PROJECT_ID
gcloud services enable run.googleapis.com cloudbuild.googleapis.com

gcloud builds submit --tag gcr.io/YOUR_PROJECT_ID/dosebridge-ai

gcloud run deploy dosebridge-ai \
  --image gcr.io/YOUR_PROJECT_ID/dosebridge-ai \
  --platform managed \
  --region asia-south1 \
  --allow-unauthenticated \
  --memory 512Mi \
  --cpu 1 \
  --set-env-vars "GEMINI_API_KEY=YOUR_GEMINI_API_KEY"
```
