"""FastAPI integration tests with mocked Gemini extractor and security checks."""

from __future__ import annotations

import io
from fastapi.testclient import TestClient
from PIL import Image

from app.main import app, get_extractor
from app.schemas import ExtractedMedication, GeminiExtractionResult, TimingSlot


class FakeGeminiExtractor:
    """Deterministic fake Gemini extractor for fast CI/CD testing."""

    async def extract(
        self,
        *,
        image_bytes: bytes | None,
        image_mime: str | None,
        caregiver_text: str,
        target_language: str,
    ) -> GeminiExtractionResult:
        return GeminiExtractionResult(
            plain_summary="Take Dolo 650 after food. Confirm Glimepiride strength with your doctor.",
            language_code=target_language,
            reported_symptoms=["dizziness"] if "dizzy" in caregiver_text.lower() else [],
            medications=[
                ExtractedMedication(
                    brand_name="Dolo 650",
                    dose_mg=650.0,
                    doses_per_day=2.0,
                    timing_slots=[TimingSlot.MORNING, TimingSlot.NIGHT],
                    food_instruction="After food",
                    evidence_quote="Tab Dolo 650 mg 1-0-1",
                    legibility_confidence=0.95,
                ),
                ExtractedMedication(
                    brand_name="Glimepiride",
                    dose_mg=None,
                    doses_per_day=None,
                    timing_slots=[TimingSlot.MORNING],
                    evidence_quote="Tab Glimepiride ?? mg",
                    legibility_confidence=0.40,
                    ambiguity_reason="Strength smudged on prescription.",
                ),
            ],
        )


def _make_png_bytes() -> bytes:
    img = Image.new("RGB", (120, 80), color=(245, 245, 245))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def test_healthz_and_security_headers() -> None:
    client = TestClient(app)
    resp = client.get("/healthz")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert resp.headers["x-content-type-options"] == "nosniff"
    assert resp.headers["x-frame-options"] == "DENY"


def test_analyze_with_mocked_gemini_and_ics_export() -> None:
    app.dependency_overrides[get_extractor] = lambda: FakeGeminiExtractor()
    try:
        client = TestClient(app)
        resp = client.post(
            "/api/analyze",
            data={"caregiver_text": "Mother feels dizzy today", "language": "en"},
            files={"image": ("rx.png", _make_png_bytes(), "image/png")},
        )
        assert resp.status_code == 200
        body = resp.json()
        assert body["overall_trust_status"] == "action_locked"
        assert body["verification_metrics"]["verified_count"] == 1
        assert body["verification_metrics"]["locked_count"] == 1
        assert body["clarification_form"]["clinician_signoff_required"] is True

        # Export ICS should include only verified items
        ics_resp = client.post("/api/export-ics", json={"checklist": body["checklist"]})
        assert ics_resp.status_code == 200
        ics_text = ics_resp.text
        assert "Dolo 650" in ics_text
        assert "Glimepiride" not in ics_text
    finally:
        app.dependency_overrides.clear()


def test_rejects_invalid_image_payload() -> None:
    app.dependency_overrides[get_extractor] = lambda: FakeGeminiExtractor()
    try:
        client = TestClient(app)
        resp = client.post(
            "/api/analyze",
            data={"caregiver_text": "", "language": "en"},
            files={"image": ("evil.png", b"not-a-real-image", "image/png")},
        )
        assert resp.status_code == 415
    finally:
        app.dependency_overrides.clear()


def test_rejects_empty_submission() -> None:
    app.dependency_overrides[get_extractor] = lambda: FakeGeminiExtractor()
    try:
        client = TestClient(app)
        resp = client.post("/api/analyze", data={"caregiver_text": "   ", "language": "en"})
        assert resp.status_code == 400
    finally:
        app.dependency_overrides.clear()


def test_sample_prescription_endpoint_returns_png() -> None:
    client = TestClient(app)
    resp = client.get("/api/sample-prescription.png")
    assert resp.status_code == 200
    assert resp.headers["content-type"] == "image/png"
    assert len(resp.content) > 1000


def test_frontend_static_assets_and_csp_served() -> None:
    client = TestClient(app)
    for path in ("/", "/styles.css", "/app.js"):
        resp = client.get(path)
        assert resp.status_code == 200
        assert "content-security-policy" in resp.headers

