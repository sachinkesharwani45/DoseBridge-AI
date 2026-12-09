(() => {
  "use strict";

  const form = document.getElementById("analyze-form");
  const imageInput = document.getElementById("rx-image");
  const dropZone = document.getElementById("drop-zone");
  const dropPlaceholder = document.getElementById("drop-placeholder");
  const previewWrap = document.getElementById("preview-wrap");
  const imagePreview = document.getElementById("image-preview");
  const clearImageBtn = document.getElementById("clear-image-btn");
  const caregiverText = document.getElementById("caregiver-text");
  const languageSelect = document.getElementById("language-select");
  const submitBtn = document.getElementById("submit-btn");
  const loadSampleBtn = document.getElementById("load-sample-btn");
  const voiceBtn = document.getElementById("voice-btn");
  const voiceStatus = document.getElementById("voice-status");
  const errorBanner = document.getElementById("error-banner");

  const emptyState = document.getElementById("empty-state");
  const loadingState = document.getElementById("loading-state");
  const resultsPanel = document.getElementById("results-panel");

  const trustPill = document.getElementById("trust-pill");
  const trustTitle = document.getElementById("trust-title");
  const metricsRow = document.getElementById("metrics-row");
  const checksList = document.getElementById("checks-list");
  const alertsContainer = document.getElementById("alerts-container");
  const summaryText = document.getElementById("summary-text");
  const checklistContainer = document.getElementById("checklist-container");
  const clarificationContainer = document.getElementById("clarification-container");
  const disclaimerText = document.getElementById("disclaimer-text");

  const toggleLargePrint = document.getElementById("toggle-large-print");
  const toggleContrast = document.getElementById("toggle-contrast");
  const readAloudBtn = document.getElementById("read-aloud-btn");
  const exportIcsBtn = document.getElementById("export-ics-btn");
  const copyFormBtn = document.getElementById("copy-form-btn");
  const printFormBtn = document.getElementById("print-form-btn");

  let selectedImageBlob = null;
  let lastCarePlan = null;
  let recognition = null;

  const SLOT_LABELS = {
    morning: "🌅 Morning",
    afternoon: "☀️ Afternoon",
    evening: "🌇 Evening",
    night: "🌙 Night",
    as_needed: "⏱️ As Needed",
  };

  // Liquid Glass Specular Pointer Tracking
  const prefersReducedMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
  if (!prefersReducedMotion) {
    document.addEventListener("pointermove", (e) => {
      const card = e.target?.closest?.(".glass-card");
      if (!card) return;
      const rect = card.getBoundingClientRect();
      const x = ((e.clientX - rect.left) / rect.width) * 100;
      const y = ((e.clientY - rect.top) / rect.height) * 100;
      card.style.setProperty("--mx", `${x.toFixed(1)}%`);
      card.style.setProperty("--my", `${y.toFixed(1)}%`);
    });
  }

  function animateCounter(el, targetValue) {
    if (prefersReducedMotion || targetValue <= 0) {
      el.textContent = String(targetValue);
      return;
    }
    const start = performance.now();
    const duration = 420;
    function step(now) {
      const progress = Math.min((now - start) / duration, 1);
      const eased = 1 - Math.pow(1 - progress, 3);
      el.textContent = String(Math.round(targetValue * eased));
      if (progress < 1) {
        requestAnimationFrame(step);
      }
    }
    requestAnimationFrame(step);
  }

  function showError(msg) {
    errorBanner.textContent = msg;
    errorBanner.classList.remove("hidden");
  }

  function clearError() {
    errorBanner.textContent = "";
    errorBanner.classList.add("hidden");
  }

  // Accessibility toggles
  toggleLargePrint.addEventListener("click", () => {
    const active = document.documentElement.classList.toggle("large-print");
    toggleLargePrint.setAttribute("aria-pressed", String(active));
  });

  toggleContrast.addEventListener("click", () => {
    const active = document.documentElement.classList.toggle("high-contrast");
    toggleContrast.setAttribute("aria-pressed", String(active));
  });

  // Client-side image resize/compression before upload (max 1280px JPEG)
  async function compressImage(fileOrBlob) {
    const bitmap = await createImageBitmap(fileOrBlob);
    const maxDim = 1280;
    let width = bitmap.width;
    let height = bitmap.height;
    if (width > maxDim || height > maxDim) {
      const ratio = Math.min(maxDim / width, maxDim / height);
      width = Math.round(width * ratio);
      height = Math.round(height * ratio);
    }
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(bitmap, 0, 0, width, height);
    bitmap.close();
    return new Promise((resolve) => {
      canvas.toBlob((blob) => resolve(blob || fileOrBlob), "image/jpeg", 0.88);
    });
  }

  async function setPreviewFromBlob(fileOrBlob) {
    clearError();
    try {
      const compressed = await compressImage(fileOrBlob);
      selectedImageBlob = compressed;
      const url = URL.createObjectURL(compressed);
      imagePreview.src = url;
      dropPlaceholder.classList.add("hidden");
      previewWrap.classList.remove("hidden");
    } catch {
      showError("Could not read the selected image. Please choose a valid JPEG, PNG, or WEBP file.");
    }
  }

  function clearSelectedImage() {
    selectedImageBlob = null;
    imageInput.value = "";
    imagePreview.removeAttribute("src");
    previewWrap.classList.add("hidden");
    dropPlaceholder.classList.remove("hidden");
  }

  dropZone.addEventListener("click", (e) => {
    if (e.target !== clearImageBtn) {
      imageInput.click();
    }
  });

  dropZone.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      imageInput.click();
    }
  });

  dropZone.addEventListener("dragover", (e) => {
    e.preventDefault();
    dropZone.classList.add("drag-over");
  });

  dropZone.addEventListener("dragleave", () => {
    dropZone.classList.remove("drag-over");
  });

  dropZone.addEventListener("drop", (e) => {
    e.preventDefault();
    dropZone.classList.remove("drag-over");
    const file = e.dataTransfer?.files?.[0];
    if (file) {
      setPreviewFromBlob(file);
    }
  });

  imageInput.addEventListener("change", () => {
    const file = imageInput.files?.[0];
    if (file) {
      setPreviewFromBlob(file);
    }
  });

  clearImageBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    clearSelectedImage();
  });

  // Load one-click sample chaotic prescription for demos
  loadSampleBtn.addEventListener("click", async () => {
    clearError();
    try {
      const resp = await fetch("/api/sample-prescription.png");
      if (!resp.ok) throw new Error("Failed to load sample image.");
      const blob = await resp.blob();
      await setPreviewFromBlob(blob);
      caregiverText.value =
        "My mother (68) took her morning pill and now feels dizzy. Can she take Dolo and Combiflam tonight? The 4th line looks smudged.";
    } catch {
      showError("Unable to load sample prescription.");
    }
  });

  // Web Speech API Voice Input
  voiceBtn.addEventListener("click", () => {
    const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
    if (!SpeechRec) {
      voiceStatus.textContent = "Voice input is not supported in this browser. Please type your note.";
      return;
    }
    if (recognition) {
      recognition.stop();
      return;
    }
    recognition = new SpeechRec();
    recognition.lang = languageSelect.value === "hi" ? "hi-IN" : "en-IN";
    recognition.interimResults = false;
    recognition.maxAlternatives = 1;

    voiceBtn.setAttribute("aria-pressed", "true");
    voiceStatus.textContent = "Listening... speak clearly now.";

    recognition.onresult = (event) => {
      const transcript = event.results?.[0]?.[0]?.transcript || "";
      if (transcript) {
        caregiverText.value = caregiverText.value
          ? `${caregiverText.value.trim()} ${transcript}`
          : transcript;
        voiceStatus.textContent = "Voice note captured.";
      }
    };
    recognition.onerror = () => {
      voiceStatus.textContent = "Could not capture voice audio. Please try again or type.";
    };
    recognition.onend = () => {
      voiceBtn.setAttribute("aria-pressed", "false");
      recognition = null;
    };
    recognition.start();
  });

  // Render verified outputs safely (using textContent, never raw innerHTML of model data)
  function renderCarePlan(plan) {
    lastCarePlan = plan;
    resultsPanel.classList.remove("hidden", "results-animate");
    void resultsPanel.offsetWidth; // trigger crisp staggered entrance animation
    resultsPanel.classList.add("results-animate");

    // 1. Trust Banner
    trustPill.className = "trust-pill";
    if (plan.overall_trust_status === "verified") {
      trustPill.classList.add("trust-verified");
      trustPill.textContent = "ALL ITEMS VERIFIED";
      trustTitle.textContent = "Ready for Caregiver Use";
    } else if (plan.overall_trust_status === "caution_required") {
      trustPill.classList.add("trust-caution");
      trustPill.textContent = "CAUTION REQUIRED";
      trustTitle.textContent = "Review Warnings Before Proceeding";
    } else {
      trustPill.classList.add("trust-locked");
      trustPill.textContent = "ACTION LOCKED — VERIFY WITH CLINICIAN";
      trustTitle.textContent = "Safety Gate Blocked Unverified Items";
    }

    const m = plan.verification_metrics;
    metricsRow.replaceChildren();
    const metricItems = [
      [m.total_medications, "Medications Found"],
      [m.verified_count, "Verified & Unlocked"],
      [m.locked_count, "Safety-Locked"],
      [m.critical_alerts + m.warning_alerts, "Safety Alerts"],
    ];
    for (const [val, lbl] of metricItems) {
      const box = document.createElement("div");
      box.className = "metric-box";
      const valEl = document.createElement("span");
      valEl.className = "metric-value";
      animateCounter(valEl, val);
      const lblEl = document.createElement("span");
      lblEl.className = "metric-label";
      lblEl.textContent = lbl;
      box.append(valEl, lblEl);
      metricsRow.appendChild(box);
    }

    checksList.replaceChildren();
    for (const chk of m.checks_executed) {
      const li = document.createElement("li");
      li.textContent = `✓ ${chk}`;
      checksList.appendChild(li);
    }

    // 2. Alerts
    alertsContainer.replaceChildren();
    if (plan.alerts.length === 0) {
      const okBox = document.createElement("div");
      okBox.className = "alert alert-info";
      okBox.textContent = "✓ No duplicate salts, overdose ceilings, or drug interactions detected.";
      alertsContainer.appendChild(okBox);
    } else {
      for (const alert of plan.alerts) {
        const box = document.createElement("div");
        box.className = `alert alert-${alert.severity}`;
        const sevLabel =
          alert.severity === "critical"
            ? "CRITICAL ALERT"
            : alert.severity === "warning"
            ? "WARNING"
            : "INFO";

        const titleEl = document.createElement("p");
        titleEl.className = "alert-title";
        titleEl.textContent = `[${sevLabel}] ${alert.title}`;

        const msgEl = document.createElement("p");
        msgEl.textContent = alert.message;

        box.append(titleEl, msgEl);
        if (alert.evidence) {
          const evEl = document.createElement("p");
          evEl.className = "alert-evidence";
          evEl.textContent = `Evidence: ${alert.evidence}`;
          box.appendChild(evEl);
        }
        alertsContainer.appendChild(box);
      }
    }

    // 3. Summary
    summaryText.textContent = plan.summary;

    // 4. Checklist
    checklistContainer.replaceChildren();
    if (plan.checklist.length === 0) {
      const emptyMsg = document.createElement("p");
      emptyMsg.className = "muted";
      emptyMsg.textContent = "No medication items were extracted.";
      checklistContainer.appendChild(emptyMsg);
    } else {
      for (const item of plan.checklist) {
        const locked = item.verification_status !== "verified";
        const card = document.createElement("div");
        card.className = locked ? "med-item med-locked" : "med-item";

        const top = document.createElement("div");
        top.className = "med-top";

        const label = document.createElement("label");
        label.className = "med-check-label";
        const cb = document.createElement("input");
        cb.type = "checkbox";
        cb.disabled = locked;
        if (!locked) {
          cb.addEventListener("change", () => {
            card.classList.toggle("med-checked", cb.checked);
          });
        }
        const nameSpan = document.createElement("span");
        nameSpan.textContent = `${item.brand_name} (${item.dose_display})`;
        label.append(cb, nameSpan);

        const badge = document.createElement("span");
        badge.className = locked ? "badge badge-locked" : "badge badge-verified";
        badge.textContent = locked ? "🔒 LOCKED — CONFIRM" : "✓ VERIFIED";

        top.append(label, badge);
        card.appendChild(top);

        const meta = document.createElement("p");
        meta.className = "muted";
        const saltsText = item.resolved_salts.length ? item.resolved_salts.join(" + ") : "Unmapped salt";
        meta.textContent = `Active salt: ${saltsText} • ${item.food_instruction} • Confidence: ${Math.round(
          item.legibility_confidence * 100
        )}%`;
        card.appendChild(meta);

        if (item.timing_slots?.length) {
          const slotWrap = document.createElement("div");
          slotWrap.className = "slot-tags";
          for (const slot of item.timing_slots) {
            const tag = document.createElement("span");
            tag.className = "slot-tag";
            tag.textContent = SLOT_LABELS[slot] || slot;
            slotWrap.appendChild(tag);
          }
          card.appendChild(slotWrap);
        }

        if (locked && item.lock_reason) {
          const reason = document.createElement("p");
          reason.className = "alert-title";
          reason.textContent = `Why locked: ${item.lock_reason}`;
          card.appendChild(reason);
        }

        if (item.evidence_quote) {
          const ev = document.createElement("p");
          ev.className = "muted";
          ev.textContent = `Source quote: "${item.evidence_quote}"`;
          card.appendChild(ev);
        }

        checklistContainer.appendChild(card);
      }
    }

    // 5. Clarification Form
    clarificationContainer.replaceChildren();
    const cf = plan.clarification_form;
    if (!cf.items.length) {
      const okP = document.createElement("p");
      okP.className = "muted";
      okP.textContent = "No open clarification questions for the doctor or pharmacist.";
      clarificationContainer.appendChild(okP);
    } else {
      const intro = document.createElement("p");
      intro.textContent = cf.clinician_signoff_required
        ? "Clinician / pharmacist confirmation is required for the items below before taking them:"
        : "Optional questions to confirm at your next visit:";
      clarificationContainer.appendChild(intro);

      for (const q of cf.items) {
        const div = document.createElement("div");
        div.className = "clarification-item";
        const h = document.createElement("p");
        h.className = "alert-title";
        h.textContent = `${q.medication_name} — ${q.issue}`;
        const body = document.createElement("p");
        body.textContent = q.question_for_clinician;
        div.append(h, body);
        clarificationContainer.appendChild(div);
      }
    }

    disclaimerText.textContent = plan.disclaimer;
  }

  // Submit form to /api/analyze
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    clearError();

    const note = caregiverText.value.trim();
    if (!selectedImageBlob && !note) {
      showError("Please upload a prescription/pill photo or enter a caregiver note.");
      return;
    }

    const fd = new FormData();
    fd.append("caregiver_text", note);
    fd.append("language", languageSelect.value);
    if (selectedImageBlob) {
      fd.append("image", selectedImageBlob, "prescription.jpg");
    }

    submitBtn.disabled = true;
    emptyState.classList.add("hidden");
    resultsPanel.classList.add("hidden");
    loadingState.classList.remove("hidden");

    try {
      const resp = await fetch("/api/analyze", { method: "POST", body: fd });
      const data = await resp.json();
      if (!resp.ok) {
        throw new Error(data.detail || "Verification failed. Please try again.");
      }
      renderCarePlan(data);
    } catch (err) {
      emptyState.classList.remove("hidden");
      showError(err.message || "Network error while analyzing.");
    } finally {
      loadingState.classList.add("hidden");
      submitBtn.disabled = false;
    }
  });

  // Read Aloud (Speech Synthesis)
  readAloudBtn.addEventListener("click", () => {
    if (!window.speechSynthesis || !lastCarePlan) return;
    if (window.speechSynthesis.speaking) {
      window.speechSynthesis.cancel();
      readAloudBtn.setAttribute("aria-pressed", "false");
      return;
    }
    const alertSpeech = lastCarePlan.alerts
      .slice(0, 3)
      .map((a) => `${a.severity} alert: ${a.title}. ${a.message}`)
      .join(" ");
    const fullSpeech = `${lastCarePlan.summary}. ${alertSpeech}`;
    const utter = new SpeechSynthesisUtterance(fullSpeech);
    utter.onend = () => readAloudBtn.setAttribute("aria-pressed", "false");
    readAloudBtn.setAttribute("aria-pressed", "true");
    window.speechSynthesis.speak(utter);
  });

  // Export ICS for verified items only
  exportIcsBtn.addEventListener("click", async () => {
    if (!lastCarePlan) return;
    clearError();
    try {
      const resp = await fetch("/api/export-ics", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ checklist: lastCarePlan.checklist }),
      });
      if (!resp.ok) {
        const err = await resp.json();
        throw new Error(err.detail || "No verified items available to export.");
      }
      const blob = await resp.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = "dosebridge-verified-schedule.ics";
      document.body.appendChild(a);
      a.click();
      a.remove();
      URL.revokeObjectURL(url);
    } catch (err) {
      showError(err.message);
    }
  });

  // Copy & Print Clarification Form
  copyFormBtn.addEventListener("click", async () => {
    if (!lastCarePlan?.clarification_form?.items?.length) return;
    const text = lastCarePlan.clarification_form.items
      .map((item, idx) => `${idx + 1}. ${item.medication_name}: ${item.question_for_clinician}`)
      .join("\n");
    try {
      await navigator.clipboard.writeText(text);
      copyFormBtn.textContent = "Copied!";
      setTimeout(() => {
        copyFormBtn.textContent = "Copy Questions";
      }, 1800);
    } catch {
      showError("Clipboard access denied.");
    }
  });

  printFormBtn.addEventListener("click", () => {
    window.print();
  });
})();
