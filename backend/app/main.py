"""FastAPI application entrypoint for DoseBridge AI."""

from __future__ import annotations

import io
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageDraw, ImageFont

from app.config import Settings, get_settings
from app.gemini_client import GeminiExtractor, GoogleGeminiExtractor
from app.schemas import ExportIcsRequest, VerifiedCarePlan
from app.security import (
    SecurityHeadersMiddleware,
    SlidingWindowRateLimiter,
    sanitize_and_validate_image,
)
from app.verifier import verify_care_plan

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"

app = FastAPI(
    title="DoseBridge AI",
    version="1.0.0",
    description="From chaotic prescriptions to verified care on Google Cloud Run.",
)

app.add_middleware(SecurityHeadersMiddleware)

_settings = get_settings()
if _settings.allowed_origins:
    origins = [o.strip() for o in _settings.allowed_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )

_rate_limiter = SlidingWindowRateLimiter(
    max_requests=_settings.rate_limit_requests,
    window_seconds=_settings.rate_limit_window_seconds,
)


def get_extractor(settings: Settings = Depends(get_settings)) -> GeminiExtractor:
    """Dependency provider for Gemini extraction (overridable in tests)."""
    return GoogleGeminiExtractor(settings)


def _client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


@app.get("/healthz")
async def healthz(settings: Settings = Depends(get_settings)) -> dict:
    """Readiness & liveness endpoint for Google Cloud Run."""
    return {
        "status": "ok",
        "service": settings.app_name,
        "gemini_configured": bool(settings.gemini_api_key),
    }


@app.post("/api/analyze", response_model=VerifiedCarePlan)
async def analyze_care_inputs(
    request: Request,
    caregiver_text: str = Form(default=""),
    language: str = Form(default="en"),
    image: UploadFile | None = File(default=None),
    settings: Settings = Depends(get_settings),
    extractor: GeminiExtractor = Depends(get_extractor),
) -> VerifiedCarePlan:
    """
    Accept messy multimodal inputs (prescription/strip photo + caregiver text/voice),
    structure them with Gemini, and verify every item before returning actions.
    """
    _rate_limiter.check(_client_ip(request))

    clean_text = caregiver_text.strip()
    if len(clean_text) > settings.max_text_chars:
        raise HTTPException(
            status_code=413,
            detail=f"Text note exceeds maximum {settings.max_text_chars} characters.",
        )

    lang = language.strip().lower()
    if lang not in {"en", "hi", "ta", "es"}:
        lang = "en"

    img_bytes: bytes | None = None
    img_mime: str | None = None
    if image is not None and image.filename:
        raw_bytes = await image.read()
        img_bytes, img_mime = sanitize_and_validate_image(
            raw_bytes, settings.max_upload_bytes
        )

    if img_bytes is None and not clean_text:
        raise HTTPException(
            status_code=400,
            detail="Please upload a prescription/pill-strip photo or enter a caregiver note.",
        )

    try:
        extraction = await extractor.extract(
            image_bytes=img_bytes,
            image_mime=img_mime,
            caregiver_text=clean_text,
            target_language=lang,
        )
    except RuntimeError as exc:
        msg = str(exc)
        status_code = 503 if "GEMINI_API_KEY" in msg else 502
        raise HTTPException(status_code=status_code, detail=msg) from exc

    return verify_care_plan(
        extraction=extraction,
        caregiver_text=clean_text,
        min_legibility_confidence=settings.min_legibility_confidence,
    )


@app.post("/api/export-ics")
async def export_calendar(payload: ExportIcsRequest) -> Response:
    """Export ONLY verified checklist items to an .ics calendar file."""
    verified_items = [
        item for item in payload.checklist if item.verification_status == "verified"
    ]
    if not verified_items:
        return JSONResponse(
            status_code=400,
            content={
                "detail": "No verified medications available to export. Locked items require clinician confirmation first."
            },
        )

    slot_hours = {
        "morning": (8, 0),
        "afternoon": (13, 0),
        "evening": (18, 0),
        "night": (21, 0),
        "as_needed": (10, 0),
    }

    now_utc = datetime.now(timezone.utc)
    tomorrow = (now_utc + timedelta(days=1)).date()
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//DoseBridge AI//Verified Medication Schedule//EN",
        "CALSCALE:GREGORIAN",
    ]

    for item in verified_items:
        slots = item.timing_slots or []
        if not slots:
            continue
        for slot in slots:
            hour, minute = slot_hours.get(slot.value, (9, 0))
            start_dt = datetime(
                tomorrow.year, tomorrow.month, tomorrow.day, hour, minute, tzinfo=timezone.utc
            )
            end_dt = start_dt + timedelta(minutes=15)
            uid = f"{item.id}-{slot.value}@dosebridge.local"
            salts_note = ", ".join(item.resolved_salts) or "See label"
            lines.extend(
                [
                    "BEGIN:VEVENT",
                    f"UID:{uid}",
                    f"DTSTAMP:{now_utc.strftime('%Y%m%dT%H%M%SZ')}",
                    f"DTSTART:{start_dt.strftime('%Y%m%dT%H%M%SZ')}",
                    f"DTEND:{end_dt.strftime('%Y%m%dT%H%M%SZ')}",
                    f"SUMMARY:Take {item.brand_name} ({item.dose_display})",
                    f"DESCRIPTION:Verified by DoseBridge AI. Active salt: {salts_note}. {item.food_instruction}.",
                    "END:VEVENT",
                ]
            )

    lines.append("END:VCALENDAR")
    ics_body = "\r\n".join(lines) + "\r\n"
    return Response(
        content=ics_body,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="dosebridge-verified-schedule.ics"'},
    )


@app.get("/api/sample-prescription.png")
async def sample_prescription_image() -> Response:
    """
    Generate a realistic sample handwritten-style prescription image on the fly
    containing a duplicate-salt trap, a BP med, and an illegible dosage line for live demos.
    """
    img = Image.new("RGB", (960, 620), color=(250, 248, 240))
    draw = ImageDraw.Draw(img)
    try:
        header_font = ImageFont.load_default(size=22)
        body_font = ImageFont.load_default(size=18)
    except TypeError:
        header_font = ImageFont.load_default()
        body_font = ImageFont.load_default()

    # Clinic header
    draw.rectangle([20, 20, 940, 110], outline=(35, 65, 110), width=2)
    draw.text((40, 34), "CITY CARE CLINIC - OUTPATIENT PRESCRIPTION", fill=(25, 50, 95), font=header_font)
    draw.text((40, 68), "Patient: Mrs. Sharma (Age 68)  |  Date: 09-Dec-2026  |  BP: 138/86", fill=(60, 60, 60), font=body_font)

    # Prescription body
    draw.text((45, 132), "Rx:", fill=(20, 40, 80), font=header_font)
    lines = [
        (55, 178, "1) Tab Dolo 650 mg   1-1-1 x 5 days   (after food)  [Fever]", (25, 25, 35)),
        (55, 238, "2) Tab Combiflam (Ibuprofen 400 + Paracetamol 325)  1-0-1  x 3d", (25, 25, 35)),
        (55, 298, "3) Tab Amlong 5 mg   1-0-0   daily morning   [BP]", (25, 25, 35)),
        (55, 358, "4) Tab Glimepiride ?? mg  1-0-?  before breakfast [smudged]", (110, 40, 40)),
    ]
    for x, y, text, color in lines:
        draw.text((x, y), text, fill=color, font=body_font)

    # Simulated ink smudge over line 4's dose/frequency
    draw.ellipse([235, 352, 295, 386], fill=(95, 95, 105))
    draw.ellipse([325, 354, 375, 384], fill=(105, 105, 115))

    draw.line([(40, 445), (920, 445)], fill=(180, 180, 180), width=1)
    draw.text((45, 472), "Dr. R. Verma  |  Reg No: 48291  |  Review if dizziness persists", fill=(70, 70, 70), font=body_font)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")


if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR), html=True), name="frontend")
