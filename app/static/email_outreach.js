// AI-Powered Personalized Email Outreach UI Controller
(function () {
  const EMAIL_API = "/api/email";
  let emailApiKey = sessionStorage.getItem("dakini_outreach_api_key") || "";
  let activeEmailCampaignId = "";
  let selectedLeadIds = new Set();
  let cachedEmailConfig = null;
  let cachedSenderProfiles = [];
  let cachedEmailCampaigns = [];
  let cachedCampaignMessages = [];

  function esc(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#039;");
  }

  function showBanner(msg, type = "info") {
    const el = document.getElementById("emailOutreachBanner");
    if (!el) return;
    el.style.display = "flex";
    el.className = "status-banner" + (type === "success" ? " success" : type === "error" ? " error" : "");
    el.textContent = msg;
  }

  async function apiFetch(path, options = {}) {
    const headers = {
      "Content-Type": "application/json",
      ...(options.headers || {}),
    };
    if (emailApiKey) {
      headers["X-Outreach-API-Key"] = emailApiKey;
    }
    const resp = await fetch(`${EMAIL_API}${path}`, { ...options, headers });
    if (!resp.ok) {
      let msg = `HTTP ${resp.status}`;
      try {
        const err = await resp.json();
        if (err && err.detail) msg = err.detail;
      } catch {
        // ignore parse error
      }
      throw new Error(msg);
    }
    const ct = resp.headers.get("content-type") || "";
    if (ct.includes("application/json")) return resp.json();
    return resp.text();
  }

  // Workspace & Subtab Navigation
  window.switchMainWorkspace = function (mode) {
    const scraperEl = document.getElementById("scraperWorkspaceSection");
    const outreachEl = document.getElementById("emailOutreachWorkspace");
    const btnScraper = document.getElementById("btnWorkspaceScraper");
    const btnOutreach = document.getElementById("btnWorkspaceOutreach");
    if (mode === "outreach") {
      if (scraperEl) scraperEl.style.display = "none";
      if (outreachEl) outreachEl.style.display = "block";
      if (btnScraper) btnScraper.classList.remove("active");
      if (btnOutreach) btnOutreach.classList.add("active");
      initEmailOutreachView();
    } else {
      if (scraperEl) scraperEl.style.display = "block";
      if (outreachEl) outreachEl.style.display = "none";
      if (btnScraper) btnScraper.classList.add("active");
      if (btnOutreach) btnOutreach.classList.remove("active");
    }
  };

  window.switchOutreachSubtab = function (tab) {
    const panes = {
      setup: ["outreachPaneSetup", "subtabEmailSetup"],
      campaigns: ["outreachPaneCampaigns", "subtabEmailCampaigns"],
      review: ["outreachPaneReview", "subtabEmailReview"],
      queue: ["outreachPaneQueue", "subtabEmailQueue"],
    };
    Object.entries(panes).forEach(([key, [paneId, btnId]]) => {
      const p = document.getElementById(paneId);
      const b = document.getElementById(btnId);
      if (p) p.style.display = key === tab ? "block" : "none";
      if (b) b.classList.toggle("active", key === tab);
    });
    if (tab === "review" && activeEmailCampaignId) {
      loadCampaignMessages(activeEmailCampaignId);
    } else if (tab === "queue") {
      refreshQueueAndAnalytics();
    }
  };

  window.openOutreachForCompany = async function (companyId, city, companyName) {
    window.switchMainWorkspace("outreach");
    window.switchOutreachSubtab("campaigns");
    const cityInput = document.getElementById("leadFilterCity");
    if (cityInput && city) cityInput.value = city;
    if (companyId) {
      selectedLeadIds.add(companyId);
    }
    const nameInput = document.getElementById("ecName");
    if (nameInput && !nameInput.value && companyName) {
      nameInput.value = `Outreach: ${companyName}`;
    }
    await queryEligibleLeads();
    showBanner(`Pre-selected ${companyName || companyId} for personalized email outreach.`, "success");
  };

  // API Key binding
  const apiKeyInput = document.getElementById("emailApiKeyInput");
  const btnSaveKey = document.getElementById("btnSaveEmailApiKey");
  if (apiKeyInput && emailApiKey) apiKeyInput.value = emailApiKey;
  if (btnSaveKey) {
    btnSaveKey.addEventListener("click", () => {
      emailApiKey = (apiKeyInput?.value || "").trim();
      if (emailApiKey) sessionStorage.setItem("dakini_outreach_api_key", emailApiKey);
      else sessionStorage.removeItem("dakini_outreach_api_key");
      showBanner("Outreach API key applied for this browser session.", "success");
      initEmailOutreachView();
    });
  }

  async function loadEmailConfig() {
    try {
      const cfg = await apiFetch("/config");
      cachedEmailConfig = cfg;
      const badge = document.getElementById("emailProviderStatusBadge");
      if (badge) {
        badge.textContent = cfg.configured
          ? `SMTP Ready (${cfg.smtp_host}:${cfg.smtp_port})`
          : "SMTP Unconfigured (Draft/Preview Mode)";
        badge.className = `outreach-badge ${cfg.configured ? "ok" : "warn"}`;
      }
      const details = document.getElementById("emailProviderConfigDetails");
      if (details) {
        details.innerHTML = `
          <div style="display:flex;gap:12px 18px;flex-wrap:wrap;align-items:center;">
            <span><strong>SMTP:</strong> ${cfg.sending_enabled ? `✅ ${esc(cfg.smtp_host)}:${esc(cfg.smtp_port)}` : "⏸ Draft / Preview Mode"}</span>
            <span><strong>From:</strong> ${esc(cfg.sender_email || "Using Sender Profile")}</span>
            <span><strong>Limit:</strong> ${esc(cfg.daily_limit)}/day</span>
            <span><strong>Auth:</strong> ${cfg.api_key_configured ? "🔒 API Key Set" : (cfg.allow_local_unauth ? "🛠 Local Dev" : "🔒 Key Required for Send")}</span>
          </div>
        `;
      }
    } catch (err) {
      const badge = document.getElementById("emailProviderStatusBadge");
      if (badge) {
        badge.textContent = "Config Unavailable";
        badge.className = "outreach-badge err";
      }
      showBanner(`Unable to load email config: ${err.message}`, "error");
    }
  }
  window.refreshEmailOutreachConfig = loadEmailConfig;

  const btnTestConn = document.getElementById("btnTestSmtpConnection");
  if (btnTestConn) {
    btnTestConn.addEventListener("click", async () => {
      const outEl = document.getElementById("emailTestConnectionResult");
      if (outEl) outEl.textContent = "Testing SMTP connection...";
      try {
        const res = await apiFetch("/test-connection", { method: "POST", body: JSON.stringify({}) });
        if (outEl) {
          outEl.innerHTML = res.connected
            ? `<span class="outreach-badge ok">✅ Connected</span> ${esc(res.message)}`
            : `<span class="outreach-badge warn">⚠ Not Connected</span> ${esc(res.message)}`;
        }
      } catch (err) {
        if (outEl) outEl.innerHTML = `<span class="outreach-badge err">✕ Error</span> ${esc(err.message)}`;
      }
    });
  }

  // Sender Profiles
  async function loadSenderProfiles() {
    try {
      const list = await apiFetch("/sender-profiles");
      cachedSenderProfiles = list || [];
      renderSenderProfiles(cachedSenderProfiles);
      populateSenderDropdowns(cachedSenderProfiles);
    } catch (err) {
      console.warn("Sender profiles load warning:", err);
    }
  }

  function populateSenderDropdowns(profiles) {
    ["ecSenderProfileId", "autoRuleSenderId"].forEach((id) => {
      const sel = document.getElementById(id);
      if (!sel) return;
      if (!profiles.length) {
        sel.innerHTML = '<option value="">-- Create a sender profile first --</option>';
        return;
      }
      sel.innerHTML = profiles
        .map((p) => `<option value="${esc(p.profile_id)}" ${p.is_default ? "selected" : ""}>${esc(p.profile_name)} (${esc(p.sender_name)} · ${esc(p.company_name)})</option>`)
        .join("");
    });
  }

  function renderSenderProfiles(profiles) {
    const container = document.getElementById("senderProfilesList");
    if (!container) return;
    if (!profiles.length) {
      container.innerHTML = '<div style="font-size:12px;color:var(--text-subtle);">No sender profiles saved yet. Fill out the form above to configure your offering.</div>';
      return;
    }
    container.innerHTML = profiles
      .map(
        (p) => `
      <div style="border:1px solid var(--border-light);border-radius:8px;padding:10px;margin-bottom:8px;background:var(--surface-subtle);">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;">
          <div>
            <strong>${esc(p.profile_name)}</strong> ${p.is_default ? '<span class="outreach-badge violet">Default</span>' : ""}
            <div style="font-size:12px;color:var(--text-muted);">${esc(p.sender_name)} (${esc(p.designation || "Sender")}) · ${esc(p.sender_email)} · ${esc(p.company_name)}</div>
            <div style="font-size:11.5px;color:var(--text-subtle);margin-top:2px;">Offering: ${esc(p.products_services || p.value_proposition)}</div>
          </div>
          <div style="display:flex;gap:6px;">
            <button type="button" class="btn-action-sm btn-violet-outline" style="padding:4px 8px;font-size:11px;" onclick="editSenderProfile('${esc(p.profile_id)}')">Edit</button>
            <button type="button" class="btn-action-sm btn-violet-outline" style="padding:4px 8px;font-size:11px;color:#dc2626;" onclick="deleteSenderProfile('${esc(p.profile_id)}')">✕</button>
          </div>
        </div>
      </div>`
      )
      .join("");
  }

  window.editSenderProfile = function (profileId) {
    const p = cachedSenderProfiles.find((x) => x.profile_id === profileId);
    if (!p) return;
    document.getElementById("senderProfileId").value = p.profile_id || "";
    document.getElementById("spProfileName").value = p.profile_name || "";
    document.getElementById("spSenderName").value = p.sender_name || "";
    document.getElementById("spSenderEmail").value = p.sender_email || "";
    document.getElementById("spDesignation").value = p.designation || "";
    document.getElementById("spCompanyName").value = p.company_name || "";
    document.getElementById("spCompanyWebsite").value = p.company_website || "";
    document.getElementById("spProductsServices").value = p.products_services || "";
    document.getElementById("spTone").value = p.preferred_tone || "professional";
    document.getElementById("spCompanyDesc").value = p.company_description || "";
    document.getElementById("spUsp").value = p.usp || "";
    document.getElementById("spTargetProfile").value = p.target_customer_profile || "";
    document.getElementById("spValueProp").value = p.value_proposition || "";
    document.getElementById("spSignature").value = p.default_signature || "";
    document.getElementById("spIsDefault").checked = Boolean(p.is_default);
  };

  window.deleteSenderProfile = async function (profileId) {
    if (!confirm("Delete this sender profile?")) return;
    try {
      await apiFetch(`/sender-profiles/${encodeURIComponent(profileId)}`, { method: "DELETE" });
      await loadSenderProfiles();
      showBanner("Sender profile removed.", "success");
    } catch (err) {
      showBanner(`Delete failed: ${err.message}`, "error");
    }
  };

  const spForm = document.getElementById("senderProfileForm");
  if (spForm) {
    spForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = {
        profile_id: document.getElementById("senderProfileId")?.value || null,
        profile_name: document.getElementById("spProfileName")?.value.trim(),
        sender_name: document.getElementById("spSenderName")?.value.trim(),
        sender_email: document.getElementById("spSenderEmail")?.value.trim(),
        designation: document.getElementById("spDesignation")?.value.trim(),
        company_name: document.getElementById("spCompanyName")?.value.trim(),
        company_website: document.getElementById("spCompanyWebsite")?.value.trim(),
        products_services: document.getElementById("spProductsServices")?.value.trim(),
        preferred_tone: document.getElementById("spTone")?.value || "professional",
        company_description: document.getElementById("spCompanyDesc")?.value.trim(),
        usp: document.getElementById("spUsp")?.value.trim(),
        target_customer_profile: document.getElementById("spTargetProfile")?.value.trim(),
        value_proposition: document.getElementById("spValueProp")?.value.trim(),
        default_signature: document.getElementById("spSignature")?.value.trim(),
        is_default: Boolean(document.getElementById("spIsDefault")?.checked),
      };
      try {
        await apiFetch("/sender-profiles", { method: "POST", body: JSON.stringify(payload) });
        document.getElementById("senderProfileId").value = "";
        await loadSenderProfiles();
        showBanner("Sender profile saved successfully.", "success");
      } catch (err) {
        showBanner(`Failed to save sender profile: ${err.message}`, "error");
      }
    });
  }

  // Automation Rules
  const btnToggleAuto = document.getElementById("btnToggleAutomationForm");
  const autoForm = document.getElementById("emailAutomationRuleForm");
  if (btnToggleAuto && autoForm) {
    btnToggleAuto.addEventListener("click", () => {
      autoForm.style.display = autoForm.style.display === "none" ? "block" : "none";
    });
  }
  if (autoForm) {
    autoForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await apiFetch("/automations", {
          method: "POST",
          body: JSON.stringify({
            rule_name: document.getElementById("autoRuleName")?.value.trim(),
            target_city: document.getElementById("autoRuleCity")?.value.trim() || "*",
            target_industry: document.getElementById("autoRuleIndustry")?.value.trim() || "*",
            sender_profile_id: document.getElementById("autoRuleSenderId")?.value,
            approval_mode: document.getElementById("autoRuleApproval")?.value || "manual",
            auto_send_enabled: Boolean(document.getElementById("autoRuleAutoSend")?.checked),
          }),
        });
        autoForm.reset();
        autoForm.style.display = "none";
        await loadAutomationRules();
        showBanner("Post-scrape automation rule saved.", "success");
      } catch (err) {
        showBanner(`Automation rule error: ${err.message}`, "error");
      }
    });
  }

  async function loadAutomationRules() {
    const el = document.getElementById("emailAutomationRulesList");
    if (!el) return;
    try {
      const rules = await apiFetch("/automations");
      if (!rules.length) {
        el.innerHTML = "No automatic post-scrape rules configured (manual campaign mode active).";
        return;
      }
      el.innerHTML = rules
        .map(
          (r) => `
        <div style="padding:6px 8px;border:1px solid var(--border-light);border-radius:6px;margin-bottom:6px;background:var(--surface-subtle);">
          <strong>${esc(r.rule_name)}</strong> · City: <code>${esc(r.target_city)}</code> · Industry: <code>${esc(r.target_industry)}</code> ·
          ${r.auto_send_enabled ? '<span class="outreach-badge warn">Auto-Send ON</span>' : '<span class="outreach-badge ok">Drafts Only</span>'}
        </div>`
        )
        .join("");
    } catch {
      el.innerHTML = "Unable to load automation rules.";
    }
  }

  // Populate Scrape Campaigns for Lead Selection
  async function loadScrapeCampaignOptions() {
    const sel = document.getElementById("leadFilterScrapeCampaign");
    if (!sel) return;
    try {
      const resp = await fetch("/api/runs?limit=50");
      if (!resp.ok) return;
      const runs = await resp.json();
      const prev = sel.value;
      sel.innerHTML =
        '<option value="">All Campaigns / Master Companies DB</option>' +
        runs
          .map((r) => `<option value="${esc(r.run_id)}">${esc(r.city)} · ${esc(r.industry)} (${esc(r.execution_status)} · ${esc(r.run_id)})</option>`)
          .join("");
      if (prev) sel.value = prev;
    } catch {
      // ignore
    }
  }

  // Lead Selection & Eligibility Query
  async function queryEligibleLeads() {
    const params = new URLSearchParams();
    const camp = document.getElementById("leadFilterScrapeCampaign")?.value || "";
    const city = document.getElementById("leadFilterCity")?.value.trim() || "";
    const ind = document.getElementById("leadFilterIndustry")?.value.trim() || "";
    const sz = document.getElementById("leadFilterSize")?.value.trim() || "";
    const minSc = document.getElementById("leadFilterMinScore")?.value || "0";
    const tier = document.getElementById("leadFilterCdeTier")?.value || "";
    const band = document.getElementById("leadFilterPriorityBand")?.value || "";
    const reqEv = Boolean(document.getElementById("leadFilterRequireEvidence")?.checked);
    const reqCde = Boolean(document.getElementById("leadFilterRequireCde")?.checked);

    if (camp) params.set("source_scrape_campaign_id", camp);
    if (city) params.set("city", city);
    if (ind) params.set("industry", ind);
    if (sz) params.set("company_size", sz);
    if (Number(minSc) > 0) params.set("min_lead_quality_score", minSc);
    if (tier) params.set("cde_tier", tier);
    if (band) params.set("priority_band", band);
    params.set("require_email_evidence", String(reqEv));
    params.set("require_cde", String(reqCde));
    params.set("limit", "200");

    try {
      const res = await apiFetch(`/leads/eligible?${params.toString()}`);
      renderEligibleLeads(res);
    } catch (err) {
      showBanner(`Lead eligibility query failed: ${err.message}`, "error");
    }
  }

  function renderEligibleLeads(res) {
    const sumEl = document.getElementById("eligibleLeadsSummary");
    const tblEl = document.getElementById("eligibleLeadsTableContainer");
    if (sumEl) {
      sumEl.innerHTML = `Scanned <strong>${res.total_scanned}</strong> leads: <span class="outreach-badge ok">${res.eligible_count} Eligible</span> <span class="outreach-badge warn">${res.ineligible_count} Excluded</span> (selected: <strong>${selectedLeadIds.size || "all eligible"}</strong>)`;
    }
    if (!tblEl) return;

    const eligibleRows = (res.eligible_leads || [])
      .map((l) => {
        const checked = selectedLeadIds.has(l.company_id) ? "checked" : "";
        return `
        <tr>
          <td><input type="checkbox" class="lead-select-chk" value="${esc(l.company_id)}" ${checked} onchange="toggleSelectedLead('${esc(l.company_id)}', this.checked)" /></td>
          <td><strong>${esc(l.company_name)}</strong><div style="font-size:11px;color:var(--text-subtle);">${esc(l.website)}</div></td>
          <td>${esc(l.email)}<div style="font-size:11px;color:var(--text-muted);">${l.eligibility?.email_evidence_count || 0} evidence link(s)</div></td>
          <td>${esc(l.city)} · ${esc(l.industry_category)}</td>
          <td>Readiness: <strong>${l.lead_quality_score || 0}</strong>${l.cde_score ? ` · CDE: <strong>${Number(l.cde_score).toFixed(0)}</strong> (${esc(l.priority_band || l.cde_tier)})` : ""}</td>
          <td><span class="outreach-badge ok">Eligible</span></td>
        </tr>`;
      })
      .join("");

    const ineligibleRows = (res.ineligible_leads || [])
      .slice(0, 15)
      .map(
        (l) => `
        <tr style="opacity:0.75;">
          <td>—</td>
          <td>${esc(l.company_name)}</td>
          <td>${esc(l.email || "—")}</td>
          <td>${esc(l.city || "—")}</td>
          <td>—</td>
          <td><span class="outreach-badge err">${esc((l.eligibility?.reasons || []).join(", "))}</span></td>
        </tr>`
      )
      .join("");

    if (!eligibleRows && !ineligibleRows) {
      tblEl.innerHTML = '<div style="font-size:12.5px;color:var(--text-subtle);">No leads matched current filter criteria.</div>';
      return;
    }

    tblEl.innerHTML = `
      <div class="table-wrap" style="max-height:280px;overflow-y:auto;">
        <table style="min-width:780px;">
          <thead>
            <tr>
              <th>Select</th>
              <th>Company</th>
              <th>Business Email &amp; Provenance</th>
              <th>City &amp; Industry</th>
              <th>Scores</th>
              <th>Eligibility</th>
            </tr>
          </thead>
          <tbody>${eligibleRows}${ineligibleRows}</tbody>
        </table>
      </div>
    `;
  }

  window.toggleSelectedLead = function (companyId, isChecked) {
    if (isChecked) selectedLeadIds.add(companyId);
    else selectedLeadIds.delete(companyId);
  };

  const btnQueryLeads = document.getElementById("btnQueryEligibleLeads");
  if (btnQueryLeads) btnQueryLeads.addEventListener("click", queryEligibleLeads);

  // Create Campaign + Generate Emails
  const createCampForm = document.getElementById("createEmailCampaignForm");
  if (createCampForm) {
    createCampForm.addEventListener("submit", async (e) => {
      e.preventDefault();
      const senderId = document.getElementById("ecSenderProfileId")?.value || "";
      if (!senderId) {
        showBanner("Please configure and save a Sender Profile in Tab 1 first.", "error");
        window.switchOutreachSubtab("setup");
        return;
      }
      const autoSend = Boolean(document.getElementById("ecAutoSend")?.checked);
      const useLlm = Boolean(document.getElementById("ecUseLlm")?.checked);
      const filters = {
        source_scrape_campaign_id: document.getElementById("leadFilterScrapeCampaign")?.value || "",
        city: document.getElementById("leadFilterCity")?.value.trim() || "",
        industry: document.getElementById("leadFilterIndustry")?.value.trim() || "",
        company_size: document.getElementById("leadFilterSize")?.value.trim() || "",
        min_lead_quality_score: Number(document.getElementById("leadFilterMinScore")?.value || 0),
        allowed_cde_tiers: document.getElementById("leadFilterCdeTier")?.value ? [document.getElementById("leadFilterCdeTier").value] : [],
        allowed_priority_bands: document.getElementById("leadFilterPriorityBand")?.value ? [document.getElementById("leadFilterPriorityBand").value] : [],
        require_email_evidence: Boolean(document.getElementById("leadFilterRequireEvidence")?.checked),
        require_cde: Boolean(document.getElementById("leadFilterRequireCde")?.checked),
      };

      try {
        showBanner("Creating email campaign & generating personalized emails...", "info");
        const created = await apiFetch("/campaigns", {
          method: "POST",
          body: JSON.stringify({
            campaign_name: document.getElementById("ecName")?.value.trim(),
            objective: document.getElementById("ecObjective")?.value.trim(),
            source_scrape_campaign_id: filters.source_scrape_campaign_id,
            sender_profile_id: senderId,
            target_city: filters.city,
            target_industry: filters.industry,
            selected_company_ids: Array.from(selectedLeadIds),
            qualification_filters: filters,
            promoted_offering: document.getElementById("ecPromotedOffering")?.value.trim(),
            value_proposition: document.getElementById("ecValueProp")?.value.trim(),
            email_tone: document.getElementById("ecTone")?.value || "professional",
            call_to_action: document.getElementById("ecCta")?.value.trim(),
            max_recipients: Number(document.getElementById("ecMaxRecipients")?.value || 50),
            daily_sending_limit: Number(document.getElementById("ecDailyLimit")?.value || 25),
            generation_settings: { use_llm: useLlm, include_unsubscribe: true },
            approval_mode: autoSend ? "automatic" : "manual",
            auto_send_enabled: autoSend,
          }),
        });
        activeEmailCampaignId = created.campaign.campaign_id;
        const genRes = await apiFetch(`/campaigns/${encodeURIComponent(activeEmailCampaignId)}/generate`, {
          method: "POST",
          body: JSON.stringify({ use_llm: useLlm }),
        });
        await loadEmailCampaigns();
        await loadCampaignMessages(activeEmailCampaignId);
        window.switchOutreachSubtab("review");
        showBanner(
          `Campaign "${created.campaign.campaign_name}" ready: generated ${genRes.generated_count} personalized email(s) (${genRes.ineligible_count} ineligible excluded).`,
          "success"
        );
      } catch (err) {
        showBanner(`Campaign creation error: ${err.message}`, "error");
      }
    });
  }

  // Email Campaigns List
  async function loadEmailCampaigns() {
    try {
      const list = await apiFetch("/campaigns");
      cachedEmailCampaigns = list || [];
      const hdrCount = document.getElementById("emailHeaderCampaignCount");
      if (hdrCount) hdrCount.textContent = String(cachedEmailCampaigns.length);
      if (!activeEmailCampaignId && cachedEmailCampaigns.length > 0) {
        activeEmailCampaignId = cachedEmailCampaigns[0].campaign_id;
      }
      renderEmailCampaigns(cachedEmailCampaigns);
    } catch (err) {
      console.warn("Load email campaigns error:", err);
    }
  }

  function renderEmailCampaigns(campaigns) {
    const el = document.getElementById("emailCampaignsList");
    if (!el) return;
    if (!campaigns.length) {
      el.innerHTML = '<div style="font-size:12.5px;color:var(--text-subtle);">No email campaigns created yet.</div>';
      return;
    }
    el.innerHTML = campaigns
      .map((c) => {
        const isSel = c.campaign_id === activeEmailCampaignId;
        return `
        <div style="border:1.5px solid ${isSel ? "var(--violet-btn-active)" : "var(--border-light)"};border-radius:10px;padding:12px;margin-bottom:10px;background:${isSel ? "#faf8ff" : "#fff"};">
          <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;">
            <div>
              <strong>${esc(c.campaign_name)}</strong>
              <span class="outreach-badge violet" style="margin-left:6px;">${esc(c.status)}</span>
              <div style="font-size:11.5px;color:var(--text-muted);margin-top:3px;">
                Eligible: ${c.total_eligible_leads || 0} · Generated: ${c.total_generated_emails || 0} · Approved: ${c.total_approved_emails || 0} · Sent (SMTP): ${c.total_sent_emails || 0} · Failed: ${c.total_failed_emails || 0}
              </div>
            </div>
            <div style="display:flex;gap:6px;">
              <button type="button" class="btn-action-sm btn-violet-outline" style="padding:5px 10px;font-size:11.5px;" onclick="selectEmailCampaign('${esc(c.campaign_id)}', 'review')">Preview &amp; Approve</button>
              <button type="button" class="btn-action-sm btn-violet-solid" style="padding:5px 10px;font-size:11.5px;" onclick="selectEmailCampaign('${esc(c.campaign_id)}', 'queue')">Analytics &amp; Queue</button>
            </div>
          </div>
        </div>`;
      })
      .join("");
  }

  window.selectEmailCampaign = async function (campaignId, targetTab = "review") {
    activeEmailCampaignId = campaignId;
    renderEmailCampaigns(cachedEmailCampaigns);
    await loadCampaignMessages(campaignId);
    window.switchOutreachSubtab(targetTab);
  };

  document.getElementById("btnRefreshEmailCampaigns")?.addEventListener("click", loadEmailCampaigns);

  // Preview & Approval Interface
  async function loadCampaignMessages(campaignId) {
    if (!campaignId) return;
    try {
      const camp = cachedEmailCampaigns.find((c) => c.campaign_id === campaignId);
      const titleEl = document.getElementById("reviewCampaignTitle");
      if (titleEl) titleEl.textContent = camp ? `${camp.campaign_name} (${camp.status})` : campaignId;

      const msgs = await apiFetch(`/campaigns/${encodeURIComponent(campaignId)}/messages`);
      cachedCampaignMessages = msgs || [];
      const badge = document.getElementById("emailReviewBadge");
      if (badge) badge.textContent = String(cachedCampaignMessages.length);
      renderCampaignMessages(cachedCampaignMessages);
    } catch (err) {
      showBanner(`Unable to load campaign emails: ${err.message}`, "error");
    }
  }

  function renderCampaignMessages(messages) {
    const container = document.getElementById("emailMessagesReviewContainer");
    if (!container) return;
    if (!messages.length) {
      container.innerHTML = '<div class="status-banner">No emails generated for this campaign yet. Click "✨ Generate Drafts" above.</div>';
      return;
    }

    container.innerHTML = messages
      .map((m) => {
        const ctx = m.personalization_context || {};
        const dm = ctx.decision_maker || {};
        const evRefs = m.evidence_references || [];
        const statusCls = m.email_status === "sent" ? "sent" : m.approval_status === "approved" ? "approved" : m.approval_status === "rejected" ? "rejected" : (m.email_status === "failed" || m.email_status === "ambiguous" ? m.email_status : "");
        const dmLabel = m.recipient_name
          ? `${esc(m.recipient_name)}${m.recipient_role ? " (" + esc(m.recipient_role) + ")" : ""}`
          : "Company-level greeting (no verified unconflicted DM)";
        const evHtml = evRefs
          .slice(0, 4)
          .map(
            (ev) => `<div style="margin-bottom:4px;"><span class="outreach-badge">${esc(ev.source_id || ev.field_name)}</span> ${esc(ev.quote)} ${ev.url ? `<a href="${esc(ev.url)}" target="_blank" rel="noopener">Source ↗</a>` : ""}</div>`
          )
          .join("");

        return `
        <div class="email-preview-card ${statusCls}">
          <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:10px;">
            <div style="display:flex;gap:10px;align-items:flex-start;">
              <input type="checkbox" class="msg-select-chk" value="${esc(m.email_id)}" style="margin-top:4px;width:16px;height:16px;" />
              <div>
                <div style="font-size:15px;font-weight:800;">${esc(m.recipient_company)} — <span style="font-family:var(--font-mono);font-size:13px;">${esc(m.recipient_email)}</span></div>
                <div style="font-size:12px;color:var(--text-muted);margin-top:2px;">
                  Decision Maker: <strong>${dmLabel}</strong> · ${esc(m.company_city || "—")} · ${esc(m.company_industry || "—")}
                </div>
                <div style="display:flex;gap:6px;flex-wrap:wrap;margin-top:5px;">
                  <span class="outreach-badge violet">Approval: ${esc(m.approval_status)}</span>
                  <span class="outreach-badge ${m.email_status === "sent" ? "ok" : m.email_status === "failed" || m.email_status === "ambiguous" ? "err" : "warn"}">Status: ${esc(m.email_status === "sent" ? "accepted_by_smtp" : m.email_status)}</span>
                  <span class="outreach-badge">Readiness: ${m.lead_quality_score || 0}/100</span>
                  ${m.cde_score ? `<span class="outreach-badge ok">CDE: ${Number(m.cde_score).toFixed(0)}/100 (${esc(m.priority_band || m.cde_tier)})</span>` : ""}
                  <span class="outreach-badge">Mode: ${esc(ctx.generation_mode || "template")}</span>
                </div>
              </div>
            </div>
            <div style="display:flex;gap:6px;flex-wrap:wrap;">
              <button type="button" class="btn-action-sm btn-violet-outline" style="padding:5px 9px;font-size:11.5px;" onclick="saveEmailEdit('${esc(m.email_id)}')">💾 Save Edits</button>
              <button type="button" class="btn-action-sm btn-violet-outline" style="padding:5px 9px;font-size:11.5px;" onclick="regenerateEmail('${esc(m.email_id)}')">🔄 Regenerate</button>
              <button type="button" class="btn-action-sm btn-violet-solid" style="padding:5px 9px;font-size:11.5px;" onclick="approveEmail('${esc(m.email_id)}', 'approve')">✅ Approve</button>
              <button type="button" class="btn-action-sm btn-violet-outline" style="padding:5px 9px;font-size:11.5px;color:#dc2626;" onclick="approveEmail('${esc(m.email_id)}', 'reject')">✖ Reject</button>
            </div>
          </div>

          <div class="form-group" style="margin-bottom:8px;">
            <label class="form-label" style="font-size:12px;">Subject Line</label>
            <input id="subj-${esc(m.email_id)}" class="form-input" style="padding:8px 10px;font-size:13px;font-weight:700;" value="${esc(m.subject)}" />
          </div>
          <div class="form-group" style="margin-bottom:10px;">
            <label class="form-label" style="font-size:12px;">Email Body</label>
            <textarea id="body-${esc(m.email_id)}" class="outreach-textarea">${esc(m.body_text)}</textarea>
          </div>

          <div style="background:var(--surface-subtle);border:1px solid var(--border-light);border-radius:8px;padding:10px;font-size:12px;">
            <div><strong>Personalization Note:</strong> ${esc(ctx.personalization_explanation || "Generated from verified business profile.")}</div>
            ${evHtml ? `<details style="margin-top:6px;"><summary style="cursor:pointer;font-weight:700;color:var(--text-muted);">📎 Supporting Evidence (${evRefs.length}) ▾</summary><div style="margin-top:6px;">${evHtml}</div></details>` : ""}
            ${m.last_error ? `<div style="margin-top:6px;color:#b91c1c;"><strong>Last Error / Note:</strong> ${esc(m.last_error)}</div>` : ""}
          </div>
        </div>`;
      })
      .join("");
  }

  function getSelectedEmailIds() {
    return Array.from(document.querySelectorAll(".msg-select-chk:checked")).map((el) => el.value);
  }

  window.saveEmailEdit = async function (emailId) {
    const subj = document.getElementById(`subj-${emailId}`)?.value || "";
    const body = document.getElementById(`body-${emailId}`)?.value || "";
    try {
      await apiFetch(`/messages/${encodeURIComponent(emailId)}`, {
        method: "PUT",
        body: JSON.stringify({ subject: subj, body_text: body }),
      });
      await loadCampaignMessages(activeEmailCampaignId);
      showBanner("Email draft updated.", "success");
    } catch (err) {
      showBanner(`Edit failed: ${err.message}`, "error");
    }
  };

  window.regenerateEmail = async function (emailId) {
    try {
      await apiFetch(`/messages/${encodeURIComponent(emailId)}/regenerate`, { method: "POST" });
      await loadCampaignMessages(activeEmailCampaignId);
      showBanner("Email regenerated from latest research & evidence.", "success");
    } catch (err) {
      showBanner(`Regenerate failed: ${err.message}`, "error");
    }
  };

  window.approveEmail = async function (emailId, action) {
    try {
      await apiFetch(`/messages/${encodeURIComponent(emailId)}/approve`, {
        method: "POST",
        body: JSON.stringify({ action }),
      });
      await loadEmailCampaigns();
      await loadCampaignMessages(activeEmailCampaignId);
      showBanner(`Email ${action === "approve" ? "approved" : "rejected"}.`, "success");
    } catch (err) {
      showBanner(`Approval update failed: ${err.message}`, "error");
    }
  };

  document.getElementById("btnGenerateMoreDrafts")?.addEventListener("click", async () => {
    if (!activeEmailCampaignId) return;
    try {
      const res = await apiFetch(`/campaigns/${encodeURIComponent(activeEmailCampaignId)}/generate`, {
        method: "POST",
        body: JSON.stringify({}),
      });
      await loadEmailCampaigns();
      await loadCampaignMessages(activeEmailCampaignId);
      showBanner(`Generated ${res.generated_count} email draft(s).`, "success");
    } catch (err) {
      showBanner(`Generate failed: ${err.message}`, "error");
    }
  });

  document.getElementById("btnApproveSelectedEmails")?.addEventListener("click", async () => {
    if (!activeEmailCampaignId) return;
    const ids = getSelectedEmailIds();
    if (!ids.length) return showBanner("Select at least one email checkbox first.", "error");
    try {
      const res = await apiFetch(`/campaigns/${encodeURIComponent(activeEmailCampaignId)}/approve`, {
        method: "POST",
        body: JSON.stringify({ action: "approve", email_ids: ids }),
      });
      await loadEmailCampaigns();
      await loadCampaignMessages(activeEmailCampaignId);
      showBanner(`Approved ${res.updated_count} selected email(s).`, "success");
    } catch (err) {
      showBanner(`Approve selected failed: ${err.message}`, "error");
    }
  });

  document.getElementById("btnApproveAllEmails")?.addEventListener("click", async () => {
    if (!activeEmailCampaignId) return;
    try {
      const res = await apiFetch(`/campaigns/${encodeURIComponent(activeEmailCampaignId)}/approve`, {
        method: "POST",
        body: JSON.stringify({ action: "approve" }),
      });
      await loadEmailCampaigns();
      await loadCampaignMessages(activeEmailCampaignId);
      showBanner(`Approved ${res.updated_count} email(s).`, "success");
    } catch (err) {
      showBanner(`Approve all failed: ${err.message}`, "error");
    }
  });

  async function sendCampaignEmails(onlySelected) {
    if (!activeEmailCampaignId) return;
    const ids = onlySelected ? getSelectedEmailIds() : [];
    if (onlySelected && !ids.length) {
      return showBanner("Select at least one approved email checkbox first.", "error");
    }
    try {
      const res = await apiFetch(`/campaigns/${encodeURIComponent(activeEmailCampaignId)}/send`, {
        method: "POST",
        body: JSON.stringify({ email_ids: ids, process_async: true }),
      });
      await loadEmailCampaigns();
      await loadCampaignMessages(activeEmailCampaignId);
      await refreshQueueAndAnalytics();
      showBanner(`Queued ${res.queued_count} approved email(s) for asynchronous delivery.`, "success");
    } catch (err) {
      showBanner(`Send blocked: ${err.message}`, "error");
    }
  }

  document.getElementById("btnSendSelectedEmails")?.addEventListener("click", () => sendCampaignEmails(true));
  document.getElementById("btnSendAllApprovedEmails")?.addEventListener("click", () => sendCampaignEmails(false));

  // Queue, Analytics, Logs, Suppressions, Followups
  async function refreshQueueAndAnalytics() {
    await Promise.all([loadAnalytics(), loadEmailLogs(), loadSuppressions(), loadFollowups()]);
  }

  async function loadAnalytics() {
    const grid = document.getElementById("emailAnalyticsGrid");
    const exportLink = document.getElementById("linkExportCampaignCsv");
    if (!activeEmailCampaignId) {
      if (grid) grid.innerHTML = '<div style="font-size:12.5px;color:var(--text-subtle);">Select a campaign to inspect analytics.</div>';
      if (exportLink) exportLink.style.display = "none";
      return;
    }
    try {
      const a = await apiFetch(`/campaigns/${encodeURIComponent(activeEmailCampaignId)}/analytics`);
      if (exportLink) {
        exportLink.href = `${EMAIL_API}/campaigns/${encodeURIComponent(activeEmailCampaignId)}/export`;
        exportLink.style.display = "inline-flex";
      }
      const noteEl = document.getElementById("analyticsDeliveryNote");
      if (noteEl && a.delivery_semantics_note) noteEl.textContent = a.delivery_semantics_note;
      if (grid) {
        const cards = [
          ["Selected Leads", a.total_leads_selected],
          ["Eligible Recipients", a.eligible_recipients],
          ["Generated", a.emails_generated],
          ["Awaiting Approval", a.emails_awaiting_approval],
          ["Queued", a.emails_queued],
          ["Accepted by SMTP", a.emails_accepted_by_smtp],
          ["Failed", a.emails_failed],
          ["Ambiguous", a.emails_ambiguous],
          ["Suppressed", a.emails_suppressed],
          ["Retry Attempts", a.retry_attempts],
        ];
        grid.innerHTML = cards
          .map(
            ([label, val]) => `
          <div class="stat-pill-card">
            <div class="label">${esc(label)}</div>
            <div class="val">${esc(val)}</div>
          </div>`
          )
          .join("");
      }
    } catch (err) {
      console.warn("Analytics error:", err);
    }
  }

  async function loadEmailLogs() {
    const el = document.getElementById("emailActivityLogsContainer");
    if (!el) return;
    try {
      const qs = activeEmailCampaignId ? `?campaign_id=${encodeURIComponent(activeEmailCampaignId)}&limit=100` : "?limit=100";
      const logs = await apiFetch(`/logs${qs}`);
      if (!logs.length) {
        el.innerHTML = '<div style="color:var(--text-subtle);">No email outreach activity logged yet.</div>';
        return;
      }
      el.innerHTML = logs
        .map(
          (l) => `
        <div style="border-bottom:1px solid var(--border-light);padding:6px 0;">
          <span style="font-family:var(--font-mono);color:var(--text-subtle);">${esc((l.created_at || "").slice(11, 19))}</span>
          <strong style="margin-left:6px;">${esc(l.event_type)}</strong>
          ${l.recipient_email ? `<span style="margin-left:6px;color:var(--text-muted);">${esc(l.recipient_email)}</span>` : ""}
          <div style="font-size:11px;color:var(--text-subtle);">${esc(JSON.stringify(l.details || {}))}</div>
        </div>`
        )
        .join("");
    } catch {
      el.innerHTML = "Unable to load logs.";
    }
  }

  async function loadSuppressions() {
    const el = document.getElementById("suppressionsListContainer");
    if (!el) return;
    try {
      const list = await apiFetch("/suppressions");
      if (!list.length) {
        el.innerHTML = '<div style="color:var(--text-subtle);">No suppressed addresses.</div>';
        return;
      }
      el.innerHTML = list
        .map(
          (s) => `
        <div style="display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--border-light);padding:4px 0;">
          <span><strong>${esc(s.email_address)}</strong> (${esc(s.reason)} · ${esc(s.source)})</span>
          <button type="button" class="btn-action-sm btn-violet-outline" style="flex:none;padding:2px 6px;font-size:10.5px;" onclick="removeSuppressedEmail('${esc(s.email_address)}')">Remove</button>
        </div>`
        )
        .join("");
    } catch {
      el.innerHTML = "Unable to load suppressions.";
    }
  }

  window.removeSuppressedEmail = async function (addr) {
    try {
      await apiFetch(`/suppressions/${encodeURIComponent(addr)}`, { method: "DELETE" });
      await loadSuppressions();
      showBanner(`Removed ${addr} from suppression list.`, "success");
    } catch (err) {
      showBanner(`Error: ${err.message}`, "error");
    }
  };

  document.getElementById("addSuppressionForm")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    try {
      await apiFetch("/suppressions", {
        method: "POST",
        body: JSON.stringify({
          email_address: document.getElementById("suppEmailInput")?.value.trim(),
          reason: document.getElementById("suppReasonInput")?.value.trim() || "manual_opt_out",
          source: "dashboard",
        }),
      });
      document.getElementById("suppEmailInput").value = "";
      await loadSuppressions();
      showBanner("Email permanently added to suppression list.", "success");
    } catch (err) {
      showBanner(`Suppression error: ${err.message}`, "error");
    }
  });

  async function loadFollowups() {
    const el = document.getElementById("emailFollowupsContainer");
    if (!el) return;
    try {
      const qs = activeEmailCampaignId ? `?campaign_id=${encodeURIComponent(activeEmailCampaignId)}` : "";
      const list = await apiFetch(`/followups${qs}`);
      if (!list.length) {
        el.innerHTML = '<div style="color:var(--text-subtle);">No follow-ups scheduled. Follow-ups always require reply check &amp; approval.</div>';
        return;
      }
      el.innerHTML = list
        .map(
          (f) => `
        <div style="display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid var(--border-light);padding:5px 0;gap:6px;flex-wrap:wrap;">
          <span><strong>${esc(f.recipient_email)}</strong> · Step ${f.step_number} · <span class="outreach-badge">${esc(f.status)}</span></span>
          <div style="display:flex;gap:4px;">
            <button type="button" class="btn-action-sm btn-violet-outline" style="padding:2px 6px;font-size:10.5px;" onclick="prepareFollowupDraft('${esc(f.followup_id)}')">Draft</button>
            <button type="button" class="btn-action-sm btn-violet-outline" style="padding:2px 6px;font-size:10.5px;" onclick="markFollowupReply('${esc(f.followup_id)}')">Reply Detected</button>
          </div>
        </div>`
        )
        .join("");
    } catch {
      el.innerHTML = "Unable to load follow-ups.";
    }
  }

  window.prepareFollowupDraft = async function (fid) {
    try {
      await apiFetch(`/followups/${encodeURIComponent(fid)}/prepare`, { method: "POST" });
      await loadFollowups();
      await loadCampaignMessages(activeEmailCampaignId);
      showBanner("Follow-up draft prepared for manual review & approval.", "success");
    } catch (err) {
      showBanner(`Follow-up draft error: ${err.message}`, "error");
    }
  };

  window.markFollowupReply = async function (fid) {
    try {
      await apiFetch(`/followups/${encodeURIComponent(fid)}/reply-detected`, {
        method: "POST",
        body: JSON.stringify({ detection_source: "dashboard_operator" }),
      });
      await loadFollowups();
      showBanner("Follow-up cancelled because a reply was recorded.", "success");
    } catch (err) {
      showBanner(`Reply update error: ${err.message}`, "error");
    }
  };

  document.getElementById("btnScheduleFollowups")?.addEventListener("click", async () => {
    if (!activeEmailCampaignId) return;
    try {
      const res = await apiFetch(`/campaigns/${encodeURIComponent(activeEmailCampaignId)}/followups/schedule`, {
        method: "POST",
        body: JSON.stringify({ delay_days: 3, step_number: 1 }),
      });
      await loadFollowups();
      showBanner(`Scheduled ${res.scheduled_count} review-gated follow-up(s).`, "success");
    } catch (err) {
      showBanner(`Schedule follow-ups failed: ${err.message}`, "error");
    }
  });

  document.getElementById("btnPauseEmailCampaign")?.addEventListener("click", async () => {
    if (!activeEmailCampaignId) return;
    try {
      await apiFetch(`/campaigns/${encodeURIComponent(activeEmailCampaignId)}/pause`, { method: "POST" });
      await loadEmailCampaigns();
      await refreshQueueAndAnalytics();
      showBanner("Campaign paused.", "success");
    } catch (err) {
      showBanner(`Pause failed: ${err.message}`, "error");
    }
  });

  document.getElementById("btnResumeEmailCampaign")?.addEventListener("click", async () => {
    if (!activeEmailCampaignId) return;
    try {
      await apiFetch(`/campaigns/${encodeURIComponent(activeEmailCampaignId)}/resume`, { method: "POST" });
      await loadEmailCampaigns();
      await refreshQueueAndAnalytics();
      showBanner("Campaign resumed.", "success");
    } catch (err) {
      showBanner(`Resume failed: ${err.message}`, "error");
    }
  });

  document.getElementById("btnCancelEmailCampaign")?.addEventListener("click", async () => {
    if (!activeEmailCampaignId || !confirm("Cancel this email campaign and stop unsent emails?")) return;
    try {
      await apiFetch(`/campaigns/${encodeURIComponent(activeEmailCampaignId)}/cancel`, { method: "POST" });
      await loadEmailCampaigns();
      await refreshQueueAndAnalytics();
      showBanner("Campaign cancelled.", "success");
    } catch (err) {
      showBanner(`Cancel failed: ${err.message}`, "error");
    }
  });

  document.getElementById("btnQueueProcessNow")?.addEventListener("click", async () => {
    try {
      const res = await apiFetch("/worker/process", { method: "POST" });
      await loadEmailCampaigns();
      await refreshQueueAndAnalytics();
      if (activeEmailCampaignId) await loadCampaignMessages(activeEmailCampaignId);
      showBanner(`Processed ${res.processed_count} queued email(s).`, "success");
    } catch (err) {
      showBanner(`Queue process error: ${err.message}`, "error");
    }
  });

  document.getElementById("btnRefreshEmailLogs")?.addEventListener("click", refreshQueueAndAnalytics);

  async function initEmailOutreachView() {
    await Promise.all([
      loadEmailConfig(),
      loadSenderProfiles(),
      loadAutomationRules(),
      loadScrapeCampaignOptions(),
      loadEmailCampaigns(),
    ]);
    await queryEligibleLeads();
    await refreshQueueAndAnalytics();
  }

  window.fillSampleSenderProfile = function () {
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
    set("spProfileName", "Dakini B2B Growth Team");
    set("spSenderName", "Ananya Rao");
    set("spSenderEmail", "ananya@dakinigrowth.in");
    set("spDesignation", "Head of Partnerships");
    set("spCompanyName", "Dakini Growth Systems");
    set("spCompanyWebsite", "https://dakinigrowth.in");
    set("spProductsServices", "AI lead qualification, deep account research briefs, and CRM workflow automation");
    set("spTone", "consultative");
    set("spCompanyDesc", "Dakini Growth Systems helps B2B service firms automate verified account research and CRM enrichment before outreach.");
    set("spUsp", "Maps verified business contacts and public website evidence in minutes without manual research");
    set("spTargetProfile", "Mid-size B2B digital marketing agencies in India");
    set("spValueProp", "Help agency sales teams spend less time researching prospect accounts before discovery calls.");
    set("spSignature", "Ananya Rao\nHead of Partnerships, Dakini Growth Systems\nhttps://dakinigrowth.in");
    showBanner("Sample sender profile filled — review and click Save Sender Profile.", "success");
  };

  window.fillSampleCampaign = function () {
    const set = (id, v) => { const el = document.getElementById(id); if (el) el.value = v; };
    set("ecName", "Agency Discovery — Q4 Outreach");
    set("ecTone", "consultative");
    set("ecMaxRecipients", "25");
    set("ecDailyLimit", "20");
    set("ecPromotedOffering", "AI prospect research & CRM lead enrichment workflow");
    set("ecObjective", "Start relevant partnership conversations with qualified digital agencies.");
    set("ecValueProp", "Cut manual account research time so teams enter first calls with verified service context.");
    set("ecCta", "Would you be open to a quick 15-minute walkthrough next week?");
    showBanner("Sample campaign fields filled — pick leads above and click Create Campaign.", "success");
  };

  // Handle deep links like /?section=outreach&company_id=... or /?section=outreach&subtab=...
  const urlParams = new URLSearchParams(window.location.search);
  if (urlParams.get("section") === "outreach") {
    const cid = urlParams.get("company_id") || "";
    const city = urlParams.get("city") || "";
    const cname = urlParams.get("company") || "";
    const subtab = urlParams.get("subtab") || "";
    if (cid || cname) {
      window.openOutreachForCompany(cid, city, cname);
    } else {
      window.switchMainWorkspace("outreach");
      if (subtab) window.switchOutreachSubtab(subtab);
    }
  } else {
    // Load campaign count badge quietly on initial page load
    apiFetch("/campaigns")
      .then((list) => {
        const hdrCount = document.getElementById("emailHeaderCampaignCount");
        if (hdrCount && Array.isArray(list)) hdrCount.textContent = String(list.length);
      })
      .catch(() => {});
  }
})();
