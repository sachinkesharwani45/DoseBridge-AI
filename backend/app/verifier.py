"""Pure deterministic clinical & grounding verification engine (zero network calls)."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from app.schemas import (
    ChecklistItem,
    ClarificationForm,
    ClarificationItem,
    ExtractedMedication,
    GeminiExtractionResult,
    SafetyAlert,
    VerificationMetrics,
    VerifiedCarePlan,
)

RULES_PATH = Path(__file__).resolve().parent / "data" / "drugs_rules.json"

DISCLAIMER_TEXT = (
    "DoseBridge AI is a patient comprehension and medication safety pre-check tool, "
    "not a substitute for a licensed doctor or pharmacist. Never start, stop, or change "
    "prescribed doses based solely on automated output."
)


@lru_cache
def load_rules() -> dict:
    """Load bundled pharmacopeia, brand-to-salt, interaction, and escalation rules."""
    with RULES_PATH.open("r", encoding="utf-8") as fh:
        return json.load(fh)


def _normalize_text(value: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\s+]", " ", value.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def resolve_medication_salts(
    med: ExtractedMedication, rules: dict
) -> list[tuple[str, float | None]]:
    """
    Resolve an extracted medication to canonical (salt_key, component_mg) pairs.
    Returns an empty list if unrecognized in the bundled pharmacopeia.
    """
    brand_aliases: dict = rules.get("brand_aliases", {})
    salt_synonyms: dict = rules.get("salt_synonyms", {})

    norm_brand = _normalize_text(med.brand_name)
    # Prefer longest matching alias (e.g. "dolo 650" before "dolo")
    sorted_aliases = sorted(brand_aliases.keys(), key=len, reverse=True)
    for alias in sorted_aliases:
        pattern = rf"(^|\s){re.escape(alias)}(\s|$)"
        if re.search(pattern, norm_brand):
            entries = brand_aliases[alias]
            resolved: list[tuple[str, float | None]] = []
            for idx, entry in enumerate(entries):
                salt_key = entry["salt"]
                # For single-salt drugs, trust extracted dose_mg if present; for combos use component default_mg
                if len(entries) == 1 and med.dose_mg is not None and med.dose_mg > 0:
                    comp_mg = med.dose_mg
                else:
                    comp_mg = float(entry.get("default_mg")) if entry.get("default_mg") else None
                resolved.append((salt_key, comp_mg))
            return resolved

    # Fallback: resolve from active_salt string (supports "+" or "/" separated combos)
    if med.active_salt:
        parts = re.split(r"[+/,&]", med.active_salt)
        resolved = []
        for part in parts:
            norm_part = _normalize_text(part)
            for syn, canonical in salt_synonyms.items():
                if syn in norm_part:
                    comp_mg = med.dose_mg if len(parts) == 1 else None
                    resolved.append((canonical, comp_mg))
                    break
        if resolved:
            return resolved

    # Final fallback: check if salt name itself appears in brand_name
    for syn, canonical in salt_synonyms.items():
        if re.search(rf"(^|\s){re.escape(syn)}(\s|$)", norm_brand):
            return [(canonical, med.dose_mg)]

    return []


def verify_care_plan(
    extraction: GeminiExtractionResult,
    caregiver_text: str = "",
    min_legibility_confidence: float = 0.80,
) -> VerifiedCarePlan:
    """
    Run the deterministic 3-gate verification pipeline on Gemini's structured extraction:
      Gate 1: Grounding & legibility confidence check
      Gate 2: Brand-to-salt resolution, duplicate active ingredient & daily dose limit check
      Gate 3: Drug-drug interaction & red-flag symptom escalation check
    """
    rules = load_rules()
    salts_db: dict = rules.get("salts", {})
    interactions_db: list[dict] = rules.get("interactions", [])
    escalations_db: list[dict] = rules.get("symptom_escalations", [])

    alerts: list[SafetyAlert] = []
    clarifications: list[ClarificationItem] = []
    lock_reasons: dict[int, list[str]] = defaultdict(list)
    resolved_per_med: dict[int, list[tuple[str, float | None]]] = {}
    salt_occurrences: dict[str, list[tuple[int, str, float, float]]] = defaultdict(list)

    alert_counter = 0

    def add_alert(
        severity: str,
        code: str,
        title: str,
        message: str,
        affected: list[str],
        evidence: str = "",
    ) -> None:
        nonlocal alert_counter
        alert_counter += 1
        alerts.append(
            SafetyAlert(
                id=f"alert-{alert_counter}",
                severity=severity,  # type: ignore[arg-type]
                code=code,
                title=title,
                message=message,
                affected_medications=affected,
                evidence=evidence,
            )
        )

    # ------------------------------------------------------------------
    # Gate 1: Grounding & Legibility Gate + Gate 2a: Salt Resolution
    # ------------------------------------------------------------------
    for idx, med in enumerate(extraction.medications):
        if not med.evidence_quote.strip():
            lock_reasons[idx].append("No grounding evidence found in input.")

        if med.legibility_confidence < min_legibility_confidence:
            reason = (
                med.ambiguity_reason
                or f"Low reading confidence ({med.legibility_confidence:.0%})."
            )
            lock_reasons[idx].append(reason)

        if med.dose_mg is None or med.dose_mg <= 0:
            lock_reasons[idx].append("Dosage strength (mg) is missing or unclear.")

        if med.doses_per_day is None or med.doses_per_day <= 0:
            lock_reasons[idx].append("Daily frequency is missing or unclear.")

        salts = resolve_medication_salts(med, rules)
        resolved_per_med[idx] = salts

        if not salts:
            add_alert(
                severity="info",
                code="UNCATALOGED_DRUG",
                title=f"Not in Local Drug Formulary: {med.brand_name}",
                message=(
                    f"'{med.brand_name}' is not in DoseBridge's local verification table. "
                    "Automated duplicate-salt and interaction checks could not cover this item."
                ),
                affected=[med.brand_name],
                evidence=med.evidence_quote,
            )
        else:
            freq = med.doses_per_day if (med.doses_per_day and med.doses_per_day > 0) else 0.0
            for salt_key, single_mg in salts:
                if single_mg is not None and single_mg > 0:
                    salt_info = salts_db.get(salt_key, {})
                    max_single = salt_info.get("max_single_mg")
                    if max_single and single_mg > max_single:
                        lock_reasons[idx].append(
                            f"Single dose ({single_mg:g} mg) exceeds safe single limit ({max_single} mg) for {salt_info.get('canonical_name', salt_key)}."
                        )
                        add_alert(
                            severity="critical",
                            code="MAX_SINGLE_DOSE_EXCEEDED",
                            title=f"Unsafe Single Dose: {med.brand_name}",
                            message=(
                                f"Extracted single dose of {salt_info.get('canonical_name', salt_key)} "
                                f"is {single_mg:g} mg, exceeding the {max_single} mg limit."
                            ),
                            affected=[med.brand_name],
                            evidence=med.evidence_quote,
                        )
                    daily_mg = single_mg * freq
                    salt_occurrences[salt_key].append((idx, med.brand_name, daily_mg, single_mg))

    # ------------------------------------------------------------------
    # Gate 2b: Duplicate Active Ingredient & Total Daily Dose Ceiling
    # ------------------------------------------------------------------
    for salt_key, occs in salt_occurrences.items():
        salt_info = salts_db.get(salt_key, {})
        canonical = salt_info.get("canonical_name", salt_key.title())
        max_daily = salt_info.get("max_daily_mg")
        total_daily_mg = sum(item[2] for item in occs)
        affected_names = list(dict.fromkeys(item[1] for item in occs))

        if len(occs) >= 2:
            over_limit = bool(max_daily and total_daily_mg > max_daily)
            near_limit = bool(max_daily and total_daily_mg >= 0.75 * max_daily)
            severity = "critical" if (over_limit or near_limit) else "warning"
            add_alert(
                severity=severity,
                code="DUPLICATE_ACTIVE_INGREDIENT",
                title=f"Hidden Duplicate Ingredient: {canonical}",
                message=(
                    f"{' and '.join(affected_names)} both contain {canonical}. "
                    + (
                        f"Combined estimated intake is {total_daily_mg:g} mg/day "
                        f"(safe adult ceiling: {max_daily} mg/day)."
                        if total_daily_mg > 0 and max_daily
                        else "Confirm with a pharmacist before taking together."
                    )
                ),
                affected=affected_names,
                evidence=f"Matched {len(occs)} medications containing {canonical}.",
            )
            if over_limit:
                for med_idx, *_ in occs:
                    lock_reasons[med_idx].append(
                        f"Combined {canonical} total ({total_daily_mg:g} mg/day) exceeds {max_daily} mg/day ceiling."
                    )
        elif max_daily and total_daily_mg > max_daily:
            add_alert(
                severity="critical",
                code="MAX_DAILY_DOSE_EXCEEDED",
                title=f"Daily Dose Limit Exceeded: {canonical}",
                message=(
                    f"{affected_names[0]} totals {total_daily_mg:g} mg/day of {canonical}, "
                    f"exceeding the {max_daily} mg/day adult ceiling."
                ),
                affected=affected_names,
                evidence=f"Calculated {total_daily_mg:g} mg/day vs limit {max_daily} mg/day.",
            )
            for med_idx, *_ in occs:
                lock_reasons[med_idx].append(
                    f"Estimated {total_daily_mg:g} mg/day exceeds {max_daily} mg/day ceiling."
                )

    # ------------------------------------------------------------------
    # Gate 3a: Pairwise Drug-Drug & Class-Class Interactions
    # ------------------------------------------------------------------
    med_profiles: list[tuple[int, str, str, str]] = []
    for idx, med in enumerate(extraction.medications):
        for salt_key, _ in resolved_per_med.get(idx, []):
            drug_class = salts_db.get(salt_key, {}).get("drug_class", "")
            med_profiles.append((idx, med.brand_name, salt_key, drug_class))

    seen_interaction_keys: set[tuple[str, str, str]] = set()
    for i in range(len(med_profiles)):
        for j in range(i + 1, len(med_profiles)):
            idx_a, name_a, salt_a, class_a = med_profiles[i]
            idx_b, name_b, salt_b, class_b = med_profiles[j]
            if idx_a == idx_b:
                continue
            tokens_a = {salt_a, class_a}
            tokens_b = {salt_b, class_b}

            for rule in interactions_db:
                pair = rule["salts_or_classes"]
                if len(pair) != 2:
                    continue
                p0, p1 = pair[0], pair[1]
                matched = (p0 in tokens_a and p1 in tokens_b) or (
                    p1 in tokens_a and p0 in tokens_b
                )
                if matched:
                    dedup_key = (
                        min(name_a, name_b),
                        max(name_a, name_b),
                        rule["title"],
                    )
                    if dedup_key in seen_interaction_keys:
                        continue
                    seen_interaction_keys.add(dedup_key)

                    sev = rule.get("severity", "warning")
                    add_alert(
                        severity=sev,
                        code="DRUG_INTERACTION",
                        title=rule["title"],
                        message=f"{name_a} + {name_b}: {rule['advice']}",
                        affected=[name_a, name_b],
                        evidence=f"Class/salt pair matched ({p0} + {p1}).",
                    )
                    if sev == "critical":
                        lock_reasons[idx_a].append(f"Critical interaction with {name_b}: {rule['title']}")
                        lock_reasons[idx_b].append(f"Critical interaction with {name_a}: {rule['title']}")

    # ------------------------------------------------------------------
    # Gate 3b: Symptom & Red-Flag Escalation Check
    # ------------------------------------------------------------------
    combined_symptom_text = _normalize_text(
        " ".join(extraction.reported_symptoms) + " " + caregiver_text
    )
    active_classes = {prof[3] for prof in med_profiles if prof[3]}
    active_med_names = [m.brand_name for m in extraction.medications]

    for esc in escalations_db:
        keywords = esc.get("keywords", [])
        matched_kw = [kw for kw in keywords if kw in combined_symptom_text]
        if not matched_kw:
            continue
        trigger_classes = set(esc.get("trigger_classes", []))
        if "*" in trigger_classes or (active_classes & trigger_classes):
            add_alert(
                severity=esc.get("severity", "critical"),
                code="SYMPTOM_ESCALATION",
                title=esc["title"],
                message=esc["advice"],
                affected=active_med_names,
                evidence=f"Reported symptom signal: '{matched_kw[0]}'.",
            )

    # ------------------------------------------------------------------
    # Gate 4: Build Verified/Locked Checklist & Clarification Form
    # ------------------------------------------------------------------
    checklist: list[ChecklistItem] = []
    verified_count = 0
    locked_count = 0

    for idx, med in enumerate(extraction.medications):
        reasons = list(dict.fromkeys(lock_reasons.get(idx, [])))
        is_locked = len(reasons) > 0
        if is_locked:
            locked_count += 1
            status = "locked_needs_confirm"
            lock_reason = " | ".join(reasons)
            clarifications.append(
                ClarificationItem(
                    medication_name=med.brand_name,
                    issue=lock_reason,
                    question_for_clinician=(
                        f"Please verify the exact strength, daily schedule, and safety of "
                        f"'{med.brand_name}' ({lock_reason})."
                    ),
                )
            )
        else:
            verified_count += 1
            status = "verified"
            lock_reason = None

        salts_display = [
            salts_db.get(s, {}).get("canonical_name", s.title())
            for s, _ in resolved_per_med.get(idx, [])
        ]
        if not salts_display and med.active_salt:
            salts_display = [med.active_salt]

        dose_str = f"{med.dose_mg:g} mg" if med.dose_mg else "Dose unclear"
        freq_str = (
            f"{med.doses_per_day:g}x/day"
            if med.doses_per_day
            else "Frequency unclear"
        )
        dose_display = f"{dose_str} — {freq_str}"

        checklist.append(
            ChecklistItem(
                id=f"med-{idx + 1}",
                brand_name=med.brand_name,
                resolved_salts=salts_display,
                dose_display=dose_display,
                timing_slots=med.timing_slots,
                food_instruction=med.food_instruction,
                duration_days=med.duration_days,
                verification_status=status,  # type: ignore[arg-type]
                lock_reason=lock_reason,
                evidence_quote=med.evidence_quote,
                legibility_confidence=med.legibility_confidence,
            )
        )

    # Also add clarification questions for critical alerts on non-locked meds
    existing_clarified_names = {c.medication_name for c in clarifications}
    for alert in alerts:
        if alert.severity == "critical":
            target = ", ".join(alert.affected_medications) or "Care Plan"
            if target not in existing_clarified_names:
                clarifications.append(
                    ClarificationItem(
                        medication_name=target,
                        issue=alert.title,
                        question_for_clinician=f"Regarding {target}: {alert.message}",
                    )
                )

    if len(extraction.medications) == 0:
        add_alert(
            severity="info",
            code="NO_MEDICATIONS_EXTRACTED",
            title="No Specific Medications Detected",
            message=(
                "No clear medication names were extracted from the provided image or note. "
                "Try uploading a clearer well-lit photo or typing the medicine names."
            ),
            affected=[],
            evidence="",
        )

    critical_count = sum(1 for a in alerts if a.severity == "critical")
    warning_count = sum(1 for a in alerts if a.severity == "warning")

    # Sort alerts: critical -> warning -> info
    severity_rank = {"critical": 0, "warning": 1, "info": 2}
    alerts.sort(key=lambda a: severity_rank.get(a.severity, 3))

    if locked_count > 0 or critical_count > 0:
        trust_status = "action_locked"
    elif warning_count > 0 or len(extraction.medications) == 0:
        trust_status = "caution_required"
    else:
        trust_status = "verified"

    metrics = VerificationMetrics(
        total_medications=len(extraction.medications),
        verified_count=verified_count,
        locked_count=locked_count,
        critical_alerts=critical_count,
        warning_alerts=warning_count,
        checks_executed=[
            "Grounding & OCR Confidence Gate",
            "Brand-to-Salt Formulary Resolution",
            "Duplicate Active Ingredient & Daily Ceiling",
            "Pairwise Drug-Drug Interaction Check",
            "Red-Flag Symptom Escalation Check",
        ],
    )

    clarification_form = ClarificationForm(
        clinician_signoff_required=(locked_count > 0 or critical_count > 0),
        reported_symptoms=extraction.reported_symptoms,
        items=clarifications,
    )

    return VerifiedCarePlan(
        summary=extraction.plain_summary,
        language=extraction.language_code,
        overall_trust_status=trust_status,  # type: ignore[arg-type]
        verification_metrics=metrics,
        checklist=checklist,
        alerts=alerts,
        clarification_form=clarification_form,
        disclaimer=DISCLAIMER_TEXT,
        generated_at_utc=datetime.now(timezone.utc).isoformat(),
    )
