// UI Controller for .env & Runtime API Configuration Modal
(function () {
  const SETTINGS_API = "/api/settings";
  let lastEnvState = null;

  function esc(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  function getStoredApiKey() {
    return (sessionStorage.getItem("dakini_outreach_api_key") || "").trim();
  }

  function showEnvBanner(msg, type = "info") {
    const el = document.getElementById("envSettingsBanner");
    if (!el) return;
    el.style.display = "flex";
    el.className = "status-banner" + (type === "success" ? " success" : type === "error" ? " error" : "");
    el.textContent = msg;
  }

  function hideEnvBanner() {
    const el = document.getElementById("envSettingsBanner");
    if (el) el.style.display = "none";
  }

  async function settingsFetch(path, options = {}) {
    const headers = {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    };
    const key = getStoredApiKey();
    if (key) {
      headers["X-Outreach-API-Key"] = key;
    }
    const resp = await fetch(`${SETTINGS_API}${path}`, { ...options, headers });
    if (!resp.ok) {
      let msg = `HTTP ${resp.status}`;
      try {
        const err = await resp.json();
        if (err && err.detail) msg = err.detail;
      } catch {
        // ignore JSON parse failure
      }
      const error = new Error(msg);
      error.status = resp.status;
      throw error;
    }
    return resp.json();
  }

  function updateHeaderBadge(statusData) {
    const btn = document.getElementById("btnHeaderEnvSettings");
    const txt = document.getElementById("hdrGeminiStatusText");
    if (!txt) return;
    if (!statusData) {
      txt.textContent = "Locked";
      if (btn) btn.style.background = "#fffbeb";
      return;
    }
    if (statusData.gemini_configured) {
      txt.textContent = "Gemini Ready";
      if (btn) {
        btn.style.background = "#ecfdf5";
        btn.style.borderColor = "#a7f3d0";
        btn.style.color = "#065f46";
      }
    } else {
      txt.textContent = "Setup Required";
      if (btn) {
        btn.style.background = "#fffbeb";
        btn.style.borderColor = "#fde68a";
        btn.style.color = "#92400e";
      }
    }
  }

  function populateFormFromStatus(data) {
    lastEnvState = data;
    updateHeaderBadge(data);
    const fields = (data && data.fields) || {};

    const geminiBadge = document.getElementById("envGeminiKeyStatusBadge");
    if (geminiBadge) {
      const g = fields.GEMINI_API_KEY;
      if (g && g.configured) {
        geminiBadge.className = "outreach-badge ok";
        geminiBadge.textContent = `Configured (${g.key_format || "Key"} · ${g.masked_preview || "••••"})`;
      } else {
        geminiBadge.className = "outreach-badge warn";
        geminiBadge.textContent = "Not Configured (Deterministic fallback active)";
      }
    }

    document.querySelectorAll("#envSettingsForm [data-env-key]").forEach((el) => {
      const key = el.getAttribute("data-env-key");
      const meta = fields[key];
      if (!meta) return;
      const isSecret = el.getAttribute("data-secret") === "true";
      if (isSecret) {
        el.value = "";
        el.type = "password";
        el.placeholder = meta.configured
          ? `Configured (${meta.masked_preview || "••••"}) — leave blank to keep`
          : (meta.description || "Not set — paste secret value");
      } else {
        el.value = meta.value !== undefined && meta.value !== null ? String(meta.value) : "";
      }
    });

    document.querySelectorAll("#envSettingsForm [data-clear-key]").forEach((cb) => {
      cb.checked = false;
    });
  }

  async function loadEnvStatus(quiet = false) {
    const authBar = document.getElementById("envModalAuthBar");
    try {
      const data = await settingsFetch("/env");
      if (authBar) authBar.style.display = "none";
      populateFormFromStatus(data);
      return data;
    } catch (err) {
      updateHeaderBadge(null);
      if (err.status === 401 && authBar) {
        authBar.style.display = "block";
      }
      if (!quiet) {
        showEnvBanner(`Unable to load .env configuration: ${err.message}`, "error");
      }
      return null;
    }
  }

  window.switchEnvModalTab = function (tab) {
    const map = {
      ai: ["envPaneAi", "envTabAi"],
      email: ["envPaneEmail", "envTabEmail"],
      scraper: ["envPaneScraper", "envTabScraper"],
    };
    Object.entries(map).forEach(([k, [paneId, btnId]]) => {
      const p = document.getElementById(paneId);
      const b = document.getElementById(btnId);
      if (p) p.style.display = k === tab ? "block" : "none";
      if (b) b.classList.toggle("active", k === tab);
    });
  };

  window.openEnvSettingsModal = async function (tab = "ai") {
    const modal = document.getElementById("envSettingsModal");
    if (!modal) return;
    hideEnvBanner();
    const resEl = document.getElementById("envGeminiTestResult");
    if (resEl) resEl.innerHTML = "";
    window.switchEnvModalTab(tab || "ai");
    modal.style.display = "flex";
    await loadEnvStatus(false);
  };

  window.closeEnvSettingsModal = function () {
    const modal = document.getElementById("envSettingsModal");
    if (modal) modal.style.display = "none";
  };

  window.applySmtpPreset = function (preset) {
    const host = document.getElementById("env_SMTP_HOST");
    const port = document.getElementById("env_SMTP_PORT");
    const sec = document.getElementById("env_SMTP_SECURITY");
    if (preset === "gmail") {
      if (host) host.value = "smtp.gmail.com";
      if (port) port.value = "587";
      if (sec) sec.value = "starttls";
      showEnvBanner("Applied Gmail STARTTLS (smtp.gmail.com:587). Use your 16-char Google App Password.", "info");
    } else if (preset === "outlook") {
      if (host) host.value = "smtp.office365.com";
      if (port) port.value = "587";
      if (sec) sec.value = "starttls";
      showEnvBanner("Applied Microsoft 365 STARTTLS (smtp.office365.com:587).", "info");
    }
  };

  // Backdrop & Escape closing
  const modalBackdrop = document.getElementById("envSettingsModal");
  if (modalBackdrop) {
    modalBackdrop.addEventListener("click", (e) => {
      if (e.target === modalBackdrop) window.closeEnvSettingsModal();
    });
  }
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") window.closeEnvSettingsModal();
  });

  // Toggle secret input visibility
  document.querySelectorAll(".env-toggle-vis").forEach((btn) => {
    btn.addEventListener("click", () => {
      const targetId = btn.getAttribute("data-target");
      const inp = targetId ? document.getElementById(targetId) : null;
      if (!inp) return;
      inp.type = inp.type === "password" ? "text" : "password";
    });
  });

  // Unlock button when EMAIL_OUTREACH_API_KEY is active
  document.getElementById("btnApplyEnvAdminKey")?.addEventListener("click", async () => {
    const val = (document.getElementById("envModalAdminKeyInput")?.value || "").trim();
    if (val) sessionStorage.setItem("dakini_outreach_api_key", val);
    else sessionStorage.removeItem("dakini_outreach_api_key");
    const emailInp = document.getElementById("emailApiKeyInput");
    if (emailInp) emailInp.value = val;
    hideEnvBanner();
    await loadEnvStatus(false);
  });

  // Test Gemini Key live
  document.getElementById("btnTestGeminiKey")?.addEventListener("click", async () => {
    const resEl = document.getElementById("envGeminiTestResult");
    const keyVal = (document.getElementById("env_GEMINI_API_KEY")?.value || "").trim();
    const modelVal = (document.getElementById("env_GEMINI_MODEL")?.value || "").trim();
    if (resEl) resEl.innerHTML = '<span class="outreach-badge warn">Testing Gemini API...</span>';
    try {
      const payload = { model: modelVal || null };
      if (keyVal) payload.api_key = keyVal;
      const res = await settingsFetch("/test-gemini", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      if (resEl) {
        if (res.connected) {
          resEl.innerHTML = `<span class="outreach-badge ok">✅ Connected</span> ${esc(res.message)}`;
        } else {
          resEl.innerHTML = `<span class="outreach-badge err">✕ Not Connected</span> ${esc(res.message)} ${res.error ? `(${esc(res.error)})` : ""}`;
        }
      }
    } catch (err) {
      if (resEl) resEl.innerHTML = `<span class="outreach-badge err">✕ Error</span> ${esc(err.message)}`;
    }
  });

  // Reload from .env on disk
  document.getElementById("btnReloadEnvFromDisk")?.addEventListener("click", async () => {
    try {
      const res = await settingsFetch("/reload", { method: "POST" });
      populateFormFromStatus(res);
      if (typeof window.refreshEmailOutreachConfig === "function") {
        window.refreshEmailOutreachConfig();
      }
      showEnvBanner("Reloaded settings cleanly from .env on disk.", "success");
    } catch (err) {
      showEnvBanner(`Reload failed: ${err.message}`, "error");
    }
  });

  // Save changes to .env and apply live
  document.getElementById("envSettingsForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const saveBtn = document.getElementById("btnSaveEnvSettings");
    if (saveBtn) saveBtn.disabled = true;
    try {
      const updates = {};
      const clearKeys = [];
      document.querySelectorAll("#envSettingsForm [data-clear-key]").forEach((cb) => {
        if (cb.checked) {
          const k = cb.getAttribute("data-clear-key");
          if (k) clearKeys.push(k);
        }
      });

      document.querySelectorAll("#envSettingsForm [data-env-key]").forEach((el) => {
        const key = el.getAttribute("data-env-key");
        if (!key || clearKeys.includes(key)) return;
        const isSecret = el.getAttribute("data-secret") === "true";
        const val = (el.value || "").trim();
        if (isSecret && !val) {
          return; // Keep existing secret untouched
        }
        updates[key] = val;
      });

      const res = await settingsFetch("/env", {
        method: "PUT",
        body: JSON.stringify({ updates, clear_keys: clearKeys }),
      });

      // Keep browser session outreach API key synced if operator just set or cleared it
      if (updates.EMAIL_OUTREACH_API_KEY) {
        sessionStorage.setItem("dakini_outreach_api_key", updates.EMAIL_OUTREACH_API_KEY);
        const emailInp = document.getElementById("emailApiKeyInput");
        if (emailInp) emailInp.value = updates.EMAIL_OUTREACH_API_KEY;
      } else if (clearKeys.includes("EMAIL_OUTREACH_API_KEY")) {
        sessionStorage.removeItem("dakini_outreach_api_key");
      }

      populateFormFromStatus(res);
      if (typeof window.refreshEmailOutreachConfig === "function") {
        window.refreshEmailOutreachConfig();
      }
      const warnSuffix = (res.warnings && res.warnings.length) ? ` Notice: ${res.warnings.join("; ")}` : "";
      showEnvBanner(
        `Saved ${(res.updated_keys || []).length} setting(s) to ${res.env_file_name || ".env"} & applied live.${warnSuffix}`,
        "success"
      );
    } catch (err) {
      showEnvBanner(`Save failed: ${err.message}`, "error");
    } finally {
      if (saveBtn) saveBtn.disabled = false;
    }
  });

  // Initial quiet load + deep-link support (/?section=env or /?section=settings)
  const params = new URLSearchParams(window.location.search);
  const sec = params.get("section");
  if (sec === "env" || sec === "settings") {
    window.openEnvSettingsModal(params.get("tab") || "ai");
  } else {
    loadEnvStatus(true);
  }
})();
