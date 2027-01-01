"use strict";

const element = (id) => document.getElementById(id);
const canonicalOrigin = "http://127.0.0.1:8000";
const pairingForm = element("pair-form");
const ui = {
  pairing: element("pairing"), chat: element("chat"), list: element("conversations"),
  transcript: element("transcript"), newChat: element("new-chat"), title: element("title"),
  model: element("model"), connection: element("connection"), notice: element("notice"),
  input: element("message"), send: element("send"), stop: element("stop"),
  revoke: element("revoke"), mode: element("mode"), activity: element("activity"),
  updates: element("updates"), providerField: element("provider-field"),
  provider: element("provider"), consentRow: element("consent-row"),
  consent: element("cloud-consent"), consentText: element("consent-text"),
  includeHistory: element("include-history"),
  interactionMode: element("interaction-mode"),
  chatModeField: element("chat-mode-field"),
  workspacePanel: element("workspace-panel"),
  workspaceSubpath: element("workspace-subpath"),
  researchPanel: element("research-panel"),
  researchOrigins: element("research-origins"),
  researchDomains: element("research-domains"),
  researchMaxPages: element("research-max-pages"),
  researchVerifyBtn: element("research-verify-btn"),
  researchPreview: element("research-preview"),
  researchConsent: element("research-consent"),
  budgetSummary: element("budget-summary"),
  tavilySummary: element("tavily-summary"),
  emergencyStop: element("emergency-stop"),
  emergencyReset: element("emergency-reset"),
  stopBanner: element("stop-banner"),
  sourcesPanel: element("sources-panel"),
  sourcesList: element("sources-list"),
  synthesisPanel: element("synthesis-panel"),
  synthesisProvider: element("synthesis-provider"),
  synthesisQuestion: element("synthesis-question"),
  synthesisPreview: element("synthesis-preview"),
  synthesisConsentRow: element("synthesis-consent-row"),
  synthesisConsent: element("synthesis-consent"),
  synthesisConsentText: element("synthesis-consent-text"),
  synthesisSubmit: element("synthesis-submit"),
};
let bearer = null;
let selected = null;
let detail = null;
let stream = null;
let initializing = false;
let switching = false;
let creatingChat = false;
let posting = false;
let stopping = false;
let selecting = 0;
let pendingMessage = null;
let activityRequest = 0;
let activityTimer = null;
let liveChatEnabled = false;
let liveProfiles = [];
let localChatEnabled = false;
let localProfiles = [];
let modelSelectionInitialized = false;
let explicitModelSelection = false;
let localModeRequested = false;
let cloudModeRequested = false;
let mockMode = false;
let composing = false;
let budgetStatus = "disabled";
let voiceMode = "disabled";
let inputEnabled = false;
let playbackEnabled = false;
let voiceState = "disabled_by_config";
let voiceReason = "";
let voiceMissingDependencies = [];
let voiceUnenrolledArtifacts = [];
let voiceLease = null;
let voiceStarting = false;
let voiceReleased = false;
let voiceClock = null;
let voiceTicket = 0;
let voiceDraft = null;
let voicePointer = null;
let voiceAvailabilityTimer = null;
let stopActive = false;
let stopGeneration = 0;
let stopBusy = false;
let workspaceRetrievalEnabled = true;
let publicResearchConfigured = false;
let tavilyAccount = null;
let verifyingTavily = false;
let researching = false;
let selectionTicket = 0;
let selectionTimer = 0;
let synthesizing = false;
let activeEvidence = null;
let activeRequestAbort = null;
let lastBudget = {
  settled_micro_usd: 0, held_micro_usd: 0, available_micro_usd: 27_000_000,
  ceiling_micro_usd: 27_000_000, safety_reserve_micro_usd: 3_000_000,
};

if (window.location.origin !== canonicalOrigin) {
  pairingForm.hidden = true;
  element("canonical-origin").hidden = false;
  ui.connection.textContent = "Open the pairing address";
}

function notice(message) { ui.notice.textContent = message; }
function hasDraft() { return ui.input.value.trim().length > 0; }
function workflowMode() {
  return ui.interactionMode?.value || "chat";
}
function formatUsd(microUsd, decimals = 6) {
  return "$" + ((Number(microUsd) || 0) / 1_000_000).toFixed(decimals);
}
function parseCsv(value) {
  return String(value || "").split(",").map((item) => item.trim()).filter(Boolean);
}
function parseOrigins() {
  return parseCsv(ui.researchOrigins?.value).filter((origin) => origin.startsWith("https://"));
}
function parseDomains() {
  return parseCsv(ui.researchDomains?.value).map((d) => d.toLowerCase());
}
function updateBudgetSummary(status) {
  if (status) {
    lastBudget = {
      settled_micro_usd: Number(status.settled_micro_usd || 0),
      held_micro_usd: Number(status.held_micro_usd || 0),
      available_micro_usd: Number(status.available_micro_usd ?? 27_000_000),
      ceiling_micro_usd: Number(status.ceiling_micro_usd ?? 27_000_000),
      safety_reserve_micro_usd: Number(status.safety_reserve_micro_usd ?? 3_000_000),
    };
  }
  if (!ui.budgetSummary) return;
  ui.budgetSummary.textContent =
    "Settled " + formatUsd(lastBudget.settled_micro_usd) +
    " · Held " + formatUsd(lastBudget.held_micro_usd) +
    " · Remaining " + formatUsd(lastBudget.available_micro_usd) +
    " / " + formatUsd(lastBudget.ceiling_micro_usd, 2) +
    " · Reserve " + formatUsd(lastBudget.safety_reserve_micro_usd, 2);
}
function updateTavilySummary() {
  if (!ui.tavilySummary) return;
  if (!tavilyAccount) {
    ui.tavilySummary.textContent = publicResearchConfigured
      ? "Tavily: not verified (click Verify Tavily Free Tier)"
      : "Tavily: not configured";
    return;
  }
  const paygo = Number(tavilyAccount.paygo_limit || 0) === 0 && Number(tavilyAccount.paygo_usage || 0) === 0
    ? "PAYG off ($0.00)" : "PAYG ENABLED (BLOCKED)";
  const eligibility = tavilyAccount.free_tier_eligible ? "eligible" : "BLOCKED";
  ui.tavilySummary.textContent =
    "Tavily: " + tavilyAccount.plan + " · " +
    tavilyAccount.plan_usage + "/" + tavilyAccount.plan_limit + " used (" +
    tavilyAccount.remaining_credits + " remaining) · " + paygo + " · " + eligibility;
}
function updateResearchPreview() {
  if (!ui.researchPreview) return;
  const query = ui.input.value.trim() || "(enter a research query above)";
  const origins = parseOrigins();
  const domains = parseDomains();
  const pages = Number(ui.researchMaxPages?.value ?? 1);
  const httpsCap = pages === 0 ? 0 : Math.min(3, pages + 1);
  const accountLine = !tavilyAccount
    ? "Account status: Not verified — click Verify Tavily Free Tier first."
    : tavilyAccount.free_tier_eligible
      ? "Account status: Verified " + tavilyAccount.plan + " (" + tavilyAccount.remaining_credits + " free credits left, PAYG off)."
      : "Account status: BLOCKED — " + (tavilyAccount.ineligible_reason || "Free Researcher tier required.");
  ui.researchPreview.textContent = [
    "Proposed query: " + query,
    "Authorized HTTPS origins: " + (origins.length ? origins.join(", ") : "(none — enter https:// origins)"),
    "Domain filter: " + (domains.length ? domains.join(", ") : "(all domains within search)"),
    "Bounds: 1 basic Tavily credit ($0.00) · max " + pages + " page fetch(es) (" + httpsCap + " HTTPS req incl. redirects) · 0 retries · 60s deadline",
    "Context selection: Minimized search query only (no chat history sent to Tavily or fetched origins).",
    accountLine,
  ].join("\n");
}
function clearCitations() {
  activeEvidence = null;
  if (ui.synthesisConsent) ui.synthesisConsent.checked = false;
  if (ui.synthesisPanel) ui.synthesisPanel.hidden = true;
  if (!ui.sourcesList || !ui.sourcesPanel) return;
  ui.sourcesList.replaceChildren();
  ui.sourcesPanel.hidden = true;
}
function safeTextNode(str) {
  return typeof document.createTextNode === "function"
    ? document.createTextNode(String(str))
    : textNode("span", String(str));
}
function appendInlineMarkdown(parent, text) {
  const src = String(text || "");
  let i = 0;
  let plain = "";
  const flushPlain = () => {
    if (plain) {
      parent.append(safeTextNode(plain));
      plain = "";
    }
  };
  while (i < src.length) {
    if (src.startsWith("`", i)) {
      const end = src.indexOf("`", i + 1);
      if (end > i + 1) {
        flushPlain();
        parent.append(textNode("code", src.slice(i + 1, end)));
        i = end + 1;
        continue;
      }
    }
    if (src.startsWith("**", i)) {
      const end = src.indexOf("**", i + 2);
      if (end > i + 2) {
        flushPlain();
        parent.append(textNode("strong", src.slice(i + 2, end)));
        i = end + 2;
        continue;
      }
    }
    plain += src[i++];
  }
  flushPlain();
}
function renderFormattedText(container, text) {
  container.replaceChildren();
  const lines = String(text || "").replaceAll("\r\n", "\n").split("\n");
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (line.trimStart().startsWith("```")) {
      const codeLines = [];
      i++;
      while (i < lines.length && !lines[i].trimStart().startsWith("```")) {
        codeLines.push(lines[i]);
        i++;
      }
      if (i < lines.length) i++;
      const pre = document.createElement("pre");
      pre.append(textNode("code", codeLines.join("\n")));
      container.append(pre);
      continue;
    }
    if (/^\s*[-*]\s+/.test(line)) {
      const ul = document.createElement("ul");
      while (i < lines.length && /^\s*[-*]\s+/.test(lines[i])) {
        const li = document.createElement("li");
        appendInlineMarkdown(li, lines[i].replace(/^\s*[-*]\s+/, ""));
        ul.append(li);
        i++;
      }
      container.append(ul);
      continue;
    }
    if (/^\s*\d+[.)]\s+/.test(line)) {
      const ol = document.createElement("ol");
      while (i < lines.length && /^\s*\d+[.)]\s+/.test(lines[i])) {
        const li = document.createElement("li");
        appendInlineMarkdown(li, lines[i].replace(/^\s*\d+[.)]\s+/, ""));
        ol.append(li);
        i++;
      }
      container.append(ol);
      continue;
    }
    if (!line.trim()) {
      i++;
      continue;
    }
    const paraLines = [];
    while (
      i < lines.length &&
      lines[i].trim() &&
      !lines[i].trimStart().startsWith("```") &&
      !/^\s*[-*]\s+/.test(lines[i]) &&
      !/^\s*\d+[.)]\s+/.test(lines[i])
    ) {
      paraLines.push(lines[i]);
      i++;
    }
    const p = document.createElement("p");
    paraLines.forEach((pLine, idx) => {
      if (idx > 0) p.append(document.createElement("br"));
      appendInlineMarkdown(p, pLine);
    });
    container.append(p);
  }
}
function synthesisCandidates() {
  const list = [];
  if (liveChatEnabled) {
    for (const p of liveProfiles) {
      list.push({...p, isCloud: true, groupLabel: "Cloud"});
    }
  }
  if (localChatEnabled) {
    for (const p of localProfiles) {
      list.push({...p, isCloud: false, groupLabel: "Local"});
    }
  }
  list.push({
    profile_key: "mock",
    provider: "mock",
    model: "fixture",
    label: "Offline mock · $0.00",
    isCloud: false,
    max_reservation_micro_usd: 0,
  });
  return list;
}
function selectedSynthesisProfile() {
  const key = ui.synthesisProvider?.value;
  return synthesisCandidates().find((entry) => entry.profile_key === key) || null;
}
// The server chooses the sources, as in a workflow, until the owner changes the selection.
function chooseSources(delayMs = 0) {
  const evidence = activeEvidence;
  const ticket = ++selectionTicket;
  clearTimeout(selectionTimer);
  if (!evidence?.automatic) return;
  const profile = selectedSynthesisProfile();
  const question = ui.synthesisQuestion?.value?.trim() || "";
  evidence.selecting = Boolean(profile && question);
  if (!evidence.selecting) return;
  selectionTimer = setTimeout(async () => {
    let ids = [];
    try {
      const chosen = await post(
        "/api/v1/conversations/" + encodeURIComponent(evidence.conversationId) +
          "/research/synthesize/selection",
        {evidence_id: evidence.evidenceId, profile_key: profile.profile_key, question},
      );
      ids = chosen.citation_ids;
      if (!ids.length && ticket === selectionTicket) notice("No source fits this model. Choose a larger model.");
    } catch (error) {
      if (ticket === selectionTicket) reportError(error);
    }
    if (ticket !== selectionTicket || activeEvidence !== evidence) return;
    evidence.selecting = false;
    evidence.selectedIds = new Set(ids);
    for (const box of ui.sourcesList.querySelectorAll(".evidence-select")) {
      box.checked = evidence.selectedIds.has(box.value);
    }
    if (ui.synthesisConsent) ui.synthesisConsent.checked = false;
    updateSynthesisControls();
  }, delayMs);
}
function updateSynthesisControls() {
  if (!ui.synthesisPanel) return;
  if (!activeEvidence || !Array.isArray(activeEvidence.citations) || !activeEvidence.citations.length) {
    ui.synthesisPanel.hidden = true;
    return;
  }
  ui.synthesisPanel.hidden = false;
  const profile = selectedSynthesisProfile();
  const isCloud = Boolean(profile?.isCloud);
  const question = ui.synthesisQuestion?.value?.trim() || "";
  const chosen = activeEvidence.citations.filter((c) => activeEvidence.selectedIds.has(c.citation_id));
  const totalChars = chosen.reduce((sum, c) => sum + String(c.excerpt || "").length, 0);
  if (ui.synthesisConsentRow) ui.synthesisConsentRow.hidden = !isCloud;
  if (ui.synthesisConsent) {
    ui.synthesisConsent.disabled = !isCloud || stopActive || synthesizing || activeEvidence.selecting ||
      !chosen.length || !question;
  }
  if (ui.synthesisProvider) ui.synthesisProvider.disabled = stopActive || synthesizing;
  if (ui.synthesisQuestion) ui.synthesisQuestion.disabled = stopActive || synthesizing;
  const vendor = profile?.provider === "openai" ? "OpenAI"
    : profile?.provider === "gemini" ? "Gemini"
    : profile?.provider === "deepseek" ? "DeepSeek"
    : profile?.provider || "None";
  if (ui.synthesisConsentText) {
    ui.synthesisConsentText.textContent = isCloud && profile
      ? "Allow sending the synthesis question and " + chosen.length + " selected verified excerpt(s) (" +
        chosen.map((c) => c.citation_id).join(", ") + ") to " + vendor + " (" + profile.model + ")."
      : "";
  }
  if (ui.synthesisPreview) {
    const costLine = isCloud && profile
      ? "Max reservation bound: " + formatUsd(profile.max_reservation_micro_usd || 250_000) +
        " · 0 retries · no fallback · separate cloud consent required"
      : "Estimated cost: $0.00 (local/offline · no cloud egress)";
    ui.synthesisPreview.textContent = [
      "Destination: " + (profile ? vendor + " (" + profile.model + ")" : "(choose model)"),
      "Selected evidence: " + (chosen.length
        ? chosen.map((c) => "[" + c.citation_id + "] " + c.origin).join(", ")
        : "(select at least one verified source above)"),
      "Verified evidence size: " + totalChars + " chars (no prior chat history attached; data-only trust).",
      costLine,
    ].join("\n");
  }
  if (ui.synthesisSubmit) {
    ui.synthesisSubmit.disabled = stopActive || synthesizing || activeEvidence.selecting || !profile || !chosen.length || !question ||
      (isCloud && (!ui.synthesisConsent || !ui.synthesisConsent.checked));
    ui.synthesisSubmit.textContent = synthesizing ? "Generating…" : "Generate grounded answer";
  }
}
function populateSynthesisProviders() {
  if (!ui.synthesisProvider) return;
  const prev = ui.synthesisProvider.value;
  const options = synthesisCandidates();
  ui.synthesisProvider.replaceChildren();
  for (const item of options) {
    const opt = textNode("option", item.label || (item.provider + " · " + item.model));
    opt.value = item.profile_key;
    ui.synthesisProvider.append(opt);
  }
  if (options.some((o) => o.profile_key === prev)) {
    ui.synthesisProvider.value = prev;
  } else {
    ui.synthesisProvider.value = options[0]?.profile_key || "mock";
  }
}
function renderCitations(citations = [], fetchedPages = [], evidenceContext = null) {
  if (!ui.sourcesList || !ui.sourcesPanel) return;
  ui.sourcesList.replaceChildren();
  const hasItems = (Array.isArray(citations) && citations.length > 0) ||
    (Array.isArray(fetchedPages) && fetchedPages.length > 0);
  if (!hasItems) {
    activeEvidence = null;
    if (ui.synthesisPanel) ui.synthesisPanel.hidden = true;
    ui.sourcesPanel.hidden = true;
    return;
  }
  if (evidenceContext && evidenceContext.evidenceId && Array.isArray(citations) && citations.length > 0) {
    activeEvidence = {
      evidenceId: evidenceContext.evidenceId,
      conversationId: evidenceContext.conversationId || selected,
      query: evidenceContext.query || "",
      citations: [...citations],
      automatic: !evidenceContext.answered,
      selecting: false,
      selectedIds: new Set(evidenceContext.answered ? citations.map((c) => c.citation_id) : []),
    };
    if (ui.synthesisQuestion) ui.synthesisQuestion.value = activeEvidence.query;
    if (ui.synthesisConsent) ui.synthesisConsent.checked = false;
    populateSynthesisProviders();
    chooseSources();
  } else if (!evidenceContext) {
    activeEvidence = null;
  }
  for (const cite of citations || []) {
    const card = document.createElement("article");
    card.className = "source-card";
    if (activeEvidence) {
      const label = document.createElement("label");
      label.className = "source-header";
      const box = document.createElement("input");
      box.type = "checkbox";
      box.className = "evidence-select";
      box.value = cite.citation_id;
      box.checked = activeEvidence.selectedIds.has(cite.citation_id);
      box.addEventListener("change", () => {
        if (!activeEvidence) return;
        activeEvidence.automatic = activeEvidence.selecting = false;
        selectionTicket += 1;
        if (box.checked) activeEvidence.selectedIds.add(cite.citation_id);
        else activeEvidence.selectedIds.delete(cite.citation_id);
        if (ui.synthesisConsent) ui.synthesisConsent.checked = false;
        updateSynthesisControls();
      });
      label.append(box);
      label.append(textNode("strong", "[" + cite.citation_id + "] " + cite.trust));
      card.append(label);
    } else {
      card.append(textNode("strong", "[" + cite.citation_id + "] " + cite.trust));
    }
    const originText = String(cite.source_url || cite.origin || "");
    if (originText.startsWith("https://")) {
      const link = textNode("a", originText);
      link.setAttribute("href", originText);
      link.setAttribute("target", "_blank");
      link.setAttribute("rel", "noopener noreferrer");
      card.append(link);
    } else {
      card.append(textNode("small", originText));
    }
    const shownText = String(cite.preview || cite.excerpt || "");
    card.append(textNode("p", shownText));
    if (cite.excerpt && cite.preview && cite.excerpt.length > cite.preview.length) {
      const details = document.createElement("details");
      details.append(textNode("summary", "Full verified excerpt"));
      details.append(textNode("p", String(cite.excerpt)));
      card.append(details);
    }
    const metaParts = ["SHA-256 " + String(cite.content_sha256 || "").slice(0, 12)];
    if (cite.excerpt_sha256) metaParts.push("excerpt " + String(cite.excerpt_sha256).slice(0, 12));
    if (cite.line_start) metaParts.push("lines " + cite.line_start + "-" + (cite.line_end || cite.line_start));
    if (cite.retrieved_at) metaParts.push(String(cite.retrieved_at).replace("T", " ").slice(0, 19) + "Z");
    card.append(textNode("small", metaParts.join(" · ")));
    ui.sourcesList.append(card);
  }
  for (const page of fetchedPages || []) {
    const card = document.createElement("article");
    card.className = "source-card";
    card.append(textNode("strong", "Fetched HTTPS page · " + (page.title || page.origin)));
    const urlText = String(page.final_url || page.url || "");
    if (urlText.startsWith("https://")) {
      const link = textNode("a", urlText);
      link.setAttribute("href", urlText);
      link.setAttribute("target", "_blank");
      link.setAttribute("rel", "noopener noreferrer");
      card.append(link);
    }
    card.append(textNode("small",
      page.transferred_bytes + " bytes · " + page.content_type +
      " · SHA-256 " + String(page.content_sha256 || "").slice(0, 12)));
    ui.sourcesList.append(card);
  }
  ui.sourcesPanel.hidden = false;
  updateSynthesisControls();
}
// Confirmed voice text waits in the message box until it is sent or the recording ends.
function voiceTextActive() {
  return Boolean(voiceDraft && voiceDraft.conversation === selected);
}
function isOfflineTaskDraft() {
  return workflowMode() === "chat" && ui.mode.value !== "conversation" && !voiceTextActive() &&
    ui.input.value.startsWith("/task ");
}
function activeProfiles() {
  return [...(localChatEnabled ? localProfiles : []), ...(liveChatEnabled ? liveProfiles : [])];
}
function selectedProfile() {
  return activeProfiles().find((entry) => entry.profile_key === ui.provider.value) || null;
}
function isLocalProvider(provider) {
  return provider === "ollama" || provider === "direct";
}
function requiresCloudConsent() {
  return workflowMode() === "chat" && liveChatEnabled && !isLocalProvider(selectedProfile()?.provider) &&
    Boolean(selectedProfile()) && !isOfflineTaskDraft();
}
function updateModelHeader() {
  if (isLocalProvider(selectedProfile()?.provider)) {
    const profile = selectedProfile();
    const tag = profile.evaluation_only ? "Local evaluation (unqualified)" : "Local";
    ui.model.textContent = profile.model + " · " + tag;
    return;
  }
  if (liveChatEnabled) {
    const profile = selectedProfile();
    if (!profile) {
      ui.model.textContent = activeProfiles().length
        ? "Choose a model for this turn" : "No approved model available";
      return;
    }
    const vendor = profile.provider === "openai" ? "OpenAI"
      : profile.provider === "gemini" ? "Gemini"
      : profile.provider === "deepseek" ? "DeepSeek" : profile.provider;
    const suffix = budgetStatus === "exhausted" ? " · Budget exhausted"
      : budgetStatus === "warning" ? " · Budget warning" : " · Live";
    ui.model.textContent = (profile.label || (vendor + " · " + profile.model)) + suffix;
    return;
  }
  if (localChatEnabled) {
    const profile = selectedProfile();
    ui.model.textContent = profile
      ? profile.label + " · Local"
      : "Choose a local model for this turn";
  }
}
function updateConsentLabel() {
  const profile = selectedProfile();
  if (!profile || isLocalProvider(profile.provider)) {
    ui.consentText.textContent = "No approved live provider is configured.";
    return;
  }
  const vendor = profile.provider === "openai" ? "OpenAI"
    : profile.provider === "gemini" ? "Gemini"
    : profile.provider === "deepseek" ? "DeepSeek" : profile.provider;
  ui.consentText.textContent =
    (ui.includeHistory.checked ? "Allow sending this message and all completed conversation messages to "
      : "Allow sending only this message to ") +
    vendor + " (" + profile.model + ").";
}
function applySystemStatus(status) {
  budgetStatus = status.budget_status || "disabled";
  stopActive = Boolean(status.stop_active);
  stopGeneration = Number(status.stop_generation || 0);
  workspaceRetrievalEnabled = status.workspace_retrieval_enabled !== false;
  publicResearchConfigured = Boolean(status.public_research_configured);
  if (status.tavily_account) tavilyAccount = status.tavily_account;
  updateBudgetSummary(status);
  updateTavilySummary();
  if (ui.stopBanner) ui.stopBanner.hidden = !stopActive;
  if (ui.emergencyReset) ui.emergencyReset.hidden = !stopActive;
  liveChatEnabled = Boolean(status.live_chat_enabled);
  localChatEnabled = Boolean(status.local_chat_enabled);
  liveProfiles = Array.isArray(status.live_chat_profiles) ? status.live_chat_profiles : [];
  localProfiles = Array.isArray(status.local_chat_profiles) ? status.local_chat_profiles : [];
  explicitModelSelection = Boolean(status.explicit_model_selection);
  const models = Array.isArray(status.local_models) ? status.local_models : [];
  localModeRequested = Boolean(status.local_provider_requested) || models.length > 0 || localChatEnabled;
  cloudModeRequested = Boolean(status.cloud_provider_requested) || liveChatEnabled;
  mockMode = Boolean(status.configured_providers?.mock);
  const catalog = element("local-model-status");
  catalog.replaceChildren();
  const states = {ready: "Ready", fixture: "Offline fixture",
    evaluation_ready: "Evaluation ready (LPAC · unqualified)",
    unavailable: "Temporarily unavailable", installed_unqualified: "Installed, qualification pending",
    not_observed: "Installation not verified"};
  for (const model of models) {
    catalog.append(textNode("li", (model.provider || "Local") + " · " + model.model + " · " +
      (model.candidate ? "Candidate · " : "") + (states[model.state] || "Unavailable")));
  }
  if (status.local_service === "unavailable") {
    catalog.append(textNode("li", "Ollama service unavailable."));
  } else if (status.local_service === "reachable") {
    catalog.append(textNode("li", "Ollama service reachable."));
  }
  element("local-models").hidden = !localModeRequested;
  const capabilities = Array.isArray(status.provider_capabilities) ? status.provider_capabilities : [];
  const readiness = element("capability-status");
  readiness.replaceChildren();
  const capabilityStates = {detected: "Detected; qualification pending", configured: "Configured",
    evaluation_only: "Evaluation only; not production", blocked: "Blocked",
    commissioned: "Commissioned"};
  for (const capability of capabilities) {
    readiness.append(textNode("li", capability.provider + " · " + capability.model + " · " +
      (capabilityStates[capability.state] || "Blocked") +
      (capability.eligible ? " · Available for selection" : " · Unavailable")));
  }
  element("provider-capabilities").hidden = capabilities.length === 0;
  const profiles = activeProfiles();
  const previous = ui.provider.value;
  ui.provider.replaceChildren();
  if (explicitModelSelection || profiles.length === 0) {
    const placeholder = textNode("option", "Choose a model");
    placeholder.value = "";
    placeholder.disabled = true;
    ui.provider.append(placeholder);
  }
  for (const [label, group, requested] of [
    ["Local", localProfiles, localModeRequested],
    ["Cloud", liveProfiles, cloudModeRequested],
  ]) {
    if (!requested) continue;
    const optgroup = document.createElement("optgroup");
    optgroup.label = label;
    for (const profile of group) {
      const option = document.createElement("option");
      option.value = profile.profile_key;
      option.textContent = profile.model + " · " + profile.provider +
        (profile.evaluation_only ? " · evaluation only" : "");
      optgroup.append(option);
    }
    if (label === "Local") {
      for (const model of models.filter((entry) => !group.some((profile) => profile.model === entry.model))) {
        const option = textNode("option", model.model + " · " + (states[model.state] || "Unavailable"));
        option.disabled = true;
        option.value = "unavailable:" + model.model;
        optgroup.append(option);
      }
    }
    if (!group.length && (label === "Cloud" || !models.length)) {
      const unavailable = textNode("option", label === "Cloud"
        ? "Cloud unavailable · no authorized profile" : "Local unavailable · qualification required");
      unavailable.disabled = true;
      optgroup.append(unavailable);
    }
    ui.provider.append(optgroup);
  }
  if (modelSelectionInitialized && profiles.some((profile) => profile.profile_key === previous)) {
    ui.provider.value = previous;
  } else if (explicitModelSelection || modelSelectionInitialized) {
    ui.provider.value = "";
  } else if (profiles.length > 0) {
    ui.provider.value = profiles[0].profile_key;
  }
  modelSelectionInitialized = true;
  if (liveChatEnabled) {
    updateModelHeader();
    updateConsentLabel();
  } else if (localChatEnabled) {
    updateModelHeader();
  } else {
    ui.model.textContent = localModeRequested ? "Local inference · qualification required"
      : status.configured_providers.mock
      ? "Offline fixture"
      : "Offline · no active model";
  }
  controls();
}
function canCompose() {
  return Boolean(bearer) && !initializing && !switching && !posting && !stopping && !researching && !synthesizing && !detail?.active_turn;
}
function controls() {
  const wMode = workflowMode();
  const isChat = wMode === "chat";
  const isWorkspace = wMode === "workspace";
  const isResearch = wMode === "research";
  const needConsent = requiresCloudConsent();
  const readyOrigins = parseOrigins();
  const tavilyEligible = Boolean(tavilyAccount?.free_tier_eligible);
  if (ui.workspacePanel) ui.workspacePanel.hidden = !isWorkspace;
  if (ui.researchPanel) ui.researchPanel.hidden = !isResearch;
  if (ui.chatModeField) ui.chatModeField.hidden = !isChat;
  ui.providerField.hidden = !isChat || (!localModeRequested && !cloudModeRequested);
  ui.provider.disabled = !canCompose() || stopActive;
  ui.consentRow.hidden = !needConsent;
  ui.consent.disabled = !canCompose() || stopActive || !selectedProfile();
  ui.includeHistory.disabled = !canCompose() || stopActive;
  ui.input.disabled = !bearer || initializing || switching || posting || researching;
  if (ui.interactionMode) ui.interactionMode.disabled = !canCompose();
  if (ui.workspaceSubpath) ui.workspaceSubpath.disabled = !canCompose() || stopActive;
  if (ui.researchOrigins) ui.researchOrigins.disabled = !canCompose() || stopActive;
  if (ui.researchDomains) ui.researchDomains.disabled = !canCompose() || stopActive;
  if (ui.researchMaxPages) ui.researchMaxPages.disabled = !canCompose() || stopActive;
  if (ui.researchVerifyBtn) {
    ui.researchVerifyBtn.disabled = !canCompose() || stopActive || !publicResearchConfigured || verifyingTavily;
    ui.researchVerifyBtn.textContent = verifyingTavily ? "Verifying…" : "Verify Tavily Free Tier";
  }
  if (ui.researchConsent) {
    ui.researchConsent.disabled = !isResearch || !canCompose() || stopActive ||
      !publicResearchConfigured || !hasDraft() || readyOrigins.length === 0 || !tavilyEligible;
  }
  if (isResearch) updateResearchPreview();
  if (activeEvidence) updateSynthesisControls();
  if (ui.emergencyStop) ui.emergencyStop.disabled = !bearer || stopActive || stopBusy;
  if (ui.emergencyReset) {
    ui.emergencyReset.hidden = !bearer || !stopActive;
    ui.emergencyReset.disabled = !bearer || !stopActive || stopBusy;
  }
  if (ui.stopBanner) ui.stopBanner.hidden = !bearer || !stopActive;

  if (stopActive) {
    ui.send.disabled = true;
  } else if (isWorkspace) {
    ui.send.disabled = !canCompose() || !hasDraft() || !workspaceRetrievalEnabled;
  } else if (isResearch) {
    ui.send.disabled = !canCompose() || !hasDraft() || !ui.researchConsent ||
      ui.researchConsent.disabled || !ui.researchConsent.checked;
  } else {
    ui.send.disabled = !canCompose() || !hasDraft() ||
      (needConsent && (!selectedProfile() || !ui.consent.checked)) ||
      (!isOfflineTaskDraft() && !selectedProfile() && !mockMode);
  }
  const help = element("provider-help");
  help.textContent = stopActive
    ? "Emergency Stop is active. Reset Stop explicitly to resume."
    : isWorkspace
      ? "Offline lexical retrieval over approved UTF-8 workspace files ($0.00, mock synthesis)."
      : isResearch
        ? (!publicResearchConfigured ? "Tavily API key is not configured in this runtime."
          : !tavilyAccount ? "Click Verify Tavily Free Tier to confirm free Researcher plan and PAYG off."
          : !tavilyEligible ? "Public research blocked: " + (tavilyAccount.ineligible_reason || "free tier required.")
          : readyOrigins.length === 0 ? "Enter at least one exact https:// origin."
          : "Confirm single-use Tavily free-tier authorization to enable Send ($0.00).")
        : ui.providerField.hidden && mockMode ? "Synthetic development mode. Responses use a local fixture."
        : selectedProfile()?.provider === "direct" ? "Offline evaluation uses completed turns in this chat. Oversized context requires a new conversation."
        : selectedProfile() ? (needConsent ? "Confirm cloud consent for this message to enable Send." : "")
        : localModeRequested ? "Select a ready model to send. Local inference requires approved runtime qualification."
        : cloudModeRequested ? "Select an authorized cloud profile and confirm consent to send."
        : "No chat provider is active. Use system health or start an appropriate chat mode.";
  element("system-health").disabled = !canCompose() || stopActive;
  element("mode-description").textContent = {
    auto: "Auto runs exact offline commands or uses the selected model.",
    conversation: "Conversation sends text to the selected model without starting actions.",
    action: "Action requests a task through the existing policy and approval checks.",
  }[ui.mode.value] || "";
  ui.newChat.disabled = !bearer || initializing || creatingChat || posting || researching;
  ui.stop.hidden = !detail?.active_turn;
  ui.stop.disabled = !bearer || stopping || detail?.active_turn?.state === "STOP_REQUESTED";
  element("generation-status").textContent = stopping || detail?.active_turn?.state === "STOP_REQUESTED"
    ? "Stopping generation…" : researching ? "Running retrieval/research…"
    : detail?.active_turn ? "Generating…" : posting ? "Sending…" : "";
  ui.input.rows = Math.min(7, Math.max(2, ui.input.value.split("\n").length));
  voiceControls();
}
function disconnectStream() {
  stream?.abort();
  stream = null;
}
function clearActivity() {
  activityRequest++;
  clearTimeout(activityTimer);
  ui.activity.hidden = true;
}
function unpair() {
  leaveVoice();
  voiceMode = "disabled";
  clearTimeout(voiceAvailabilityTimer);
  voiceState = "disabled_by_config";
  voiceReason = "";
  voiceMissingDependencies = [];
  voiceUnenrolledArtifacts = [];
  element("voice-spoken").checked = false;
  bearer = null;
  selected = null;
  detail = null;
  initializing = false;
  switching = false;
  creatingChat = false;
  posting = false;
  stopping = false;
  pendingMessage = null;
  liveChatEnabled = false;
  liveProfiles = [];
  localChatEnabled = false;
  localProfiles = [];
  explicitModelSelection = false;
  localModeRequested = false;
  cloudModeRequested = false;
  mockMode = false;
  modelSelectionInitialized = false;
  budgetStatus = "disabled";
  stopActive = false;
  stopGeneration = 0;
  stopBusy = false;
  workspaceRetrievalEnabled = true;
  publicResearchConfigured = false;
  tavilyAccount = null;
  verifyingTavily = false;
  researching = false;
  synthesizing = false;
  activeEvidence = null;
  activeRequestAbort?.abort();
  activeRequestAbort = null;
  if (ui.researchConsent) ui.researchConsent.checked = false;
  if (ui.interactionMode) ui.interactionMode.value = "chat";
  clearCitations();
  updateTavilySummary();
  ui.provider.replaceChildren();
  ui.consent.checked = false;
  disconnectStream();
  clearActivity();
  ui.pairing.hidden = false;
  ui.chat.hidden = true;
  ui.revoke.hidden = true;
  ui.list.replaceChildren();
  ui.transcript.replaceChildren();
  ui.updates.replaceChildren();
  ui.input.value = "";
  ui.title.textContent = "New conversation";
  ui.model.textContent = "Offline";
  ui.connection.textContent = "Not paired";
  controls();
}
async function api(path, options = {}) {
  const url = new URL(path, window.location.origin);
  if (window.location.origin !== canonicalOrigin || url.origin !== canonicalOrigin) {
    throw new Error("Open http://127.0.0.1:8000/ to use browser chat.");
  }
  const headers = new Headers(options.headers);
  headers.set("X-Assistant-Client", "local-chat");
  if (bearer) headers.set("Authorization", "Bearer " + bearer);
  if (options.body !== undefined) headers.set("Content-Type", "application/json");
  const response = await fetch(url, {
    ...options, headers, mode: "same-origin", credentials: "omit", cache: "no-store",
    redirect: "error",
  });
  if (!response.ok) {
    const wasPaired = Boolean(bearer);
    if (response.status === 401 && wasPaired) unpair();
    const problem = await response.json().catch(() => null);
    const message = response.status === 401 && wasPaired
      ? "Your session expired. Pair this browser again."
      : (problem?.error?.message || "The request could not be completed.");
    const error = new Error(message);
    error.status = response.status;
    error.code = problem?.error?.code;
    throw error;
  }
  if (options.events) return response;
  return response.status === 204 ? null : response.json();
}
function post(path, payload, headers) {
  return api(path, {method: "POST", body: JSON.stringify(payload), headers});
}
function textNode(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}
function bubble(role, text, disposition = "complete", attribution = "") {
  const item = document.createElement("article");
  item.className = role === "user" ? "user" : "assistant";
  const name = role === "user" ? "You" : role === "status" ? "Status" : "Assistant";
  const parts = [name];
  if (role === "assistant" && attribution) parts.push(attribution);
  if (disposition === "interrupted") parts.push("interrupted");
  item.append(textNode("strong", parts.join(" · ")));
  const useMarkdown = role === "assistant" && disposition === "complete" && text;
  const content = useMarkdown ? document.createElement("div") : textNode("p", text);
  if (useMarkdown) {
    content.className = "message-body";
    renderFormattedText(content, text);
  }
  item.append(content);
  if (role === "assistant" && disposition === "complete" && text) {
    const copy = textNode("button", "Copy response", "copy-response");
    copy.type = "button";
    copy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(text);
        notice("Response copied.");
      } catch {
        notice("Clipboard unavailable. Select the response text to copy it.");
      }
    });
    item.append(copy);
  }
  ui.transcript.append(item);
  return content;
}
function render() {
  ui.transcript.replaceChildren();
  if (!detail) {
    ui.title.textContent = "New conversation";
    ui.transcript.append(textNode("p", "Create a conversation to get started.", "empty"));
  } else {
    ui.title.textContent = detail.title || "Untitled conversation";
    for (const message of detail.messages) {
      const attribution = [message.provider, message.model].filter(Boolean).join(" · ");
      bubble(message.role, message.content, message.disposition, attribution);
      if (!liveChatEnabled && !localChatEnabled && !localModeRequested && message.provider) {
        ui.model.textContent = attribution;
      }
    }
    if (!detail.messages.length) {
      ui.transcript.append(textNode("p", "Send a message to start the conversation.", "empty"));
    }
  }
  controls();
}
async function listChats() {
  const page = await api("/api/v1/conversations");
  ui.list.replaceChildren();
  for (const chat of page.items) {
    const button = textNode("button", chat.title || "Untitled conversation");
    button.type = "button";
    button.setAttribute("aria-current", String(chat.id === selected));
    button.addEventListener("click", () => selectChat(chat.id).catch(reportError));
    ui.list.append(button);
  }
  return page;
}
async function refresh(id) {
  const base = "/api/v1/conversations/" + encodeURIComponent(id);
  let current = await api(base);
  const messages = [...current.messages];
  while (current.messages.length === 100) {
    const last = current.messages.at(-1).sequence;
    current = await api(base + "?after=" + encodeURIComponent(last));
    messages.push(...current.messages);
  }
  if (selected !== id || !bearer) return null;
  detail = {...current, messages};
  render();
  const taskId = messages.findLast((message) => message.linked_task_id)?.linked_task_id;
  if (taskId) refreshActivity(taskId).catch(reportError);
  return detail;
}
async function selectChat(id) {
  leaveVoice();
  const ticket = ++selecting;
  disconnectStream();
  selected = id;
  detail = null;
  pendingMessage = null;
  ui.consent.checked = false;
  if (ui.researchConsent) ui.researchConsent.checked = false;
  clearCitations();
  switching = true;
  clearActivity();
  controls();
  notice("Loading conversation…");
  try {
    const current = await refresh(id);
    if (ticket !== selecting || current === null) return;
    await listChats();
    notice("");
    if (current.active_turn) subscribe(current.active_turn);
  } finally {
    if (ticket === selecting) {
      switching = false;
      controls();
    }
  }
}
function reportError(error) {
  if (error.code === "STOP_ACTIVE") return notice("Emergency Stop is active. Generation is disabled.");
  if (error.name !== "AbortError") notice(error.message);
}

const statusText = {
  accepted: "Message accepted.", started: "Generating…", unavailable: "Offline · waiting for a generator.",
  planning_complete: "Planning complete.", waiting_approval: "Approval required.",
  waiting_input: "Task needs your input.", waiting_agent: "Task is waiting.",
  verified: "Task verified.", failed: "The operation failed.", completed: "Response complete.",
  stop_requested: "Stopping generation…", interrupted: "Generation stopped.",
  verifying: "Verifying the task result.", cancelling: "Task cancellation requested.",
  cancelled: "Task cancelled.", uncertain: "The task outcome is uncertain.",
  budget_exhausted: "Monthly operational budget ceiling reached.",
  egress_denied: "Message blocked by privacy and egress policy.",
  provider_auth_failed: "Provider authentication failed. Check your local .env credentials.",
  provider_error: "Provider request failed. No automatic retry or fallback occurred.",
  billing_uncertain: "Provider billing is uncertain; reservation hold retained.",
  timeout: "Provider request timed out before completion.",
  response_redacted: "Provider response was withheld by safety and secret checks.",
  incomplete_response: "Provider response reached the configured safety or output limit.",
  local_unavailable: "Local Ollama service is unavailable on 127.0.0.1:11434. No cloud fallback occurred.",
  inference_busy: "Another model is generating. Wait or stop that generation before retrying.",
  local_busy: "Local Ollama runtime is busy with another turn.",
  local_quarantined: "Local Ollama runtime was quarantined by isolation checks.",
  local_error: "Local Ollama inference failed. No cloud fallback occurred.",
  direct_failed: "Direct llama.cpp worker failed. No cloud fallback occurred.",
  direct_missing: "The selected local model is missing or has changed.",
  direct_unqualified: "The direct worker or model is not qualified for this session.",
  direct_context_limit: "Local context limit exceeded. Shorten the message or start a new chat.",
  direct_recovery_failed: "Local session recovery failed. Start a new conversation.",
  direct_revoked: "Local generation authorization expired or was revoked.",
  direct_busy: "Local generation is busy. Wait for the active turn to finish.",
  direct_timeout: "The direct worker timed out. No cloud fallback occurred.",
  direct_quarantined: "Direct worker cleanup could not be verified; local runtime quarantined.",
};
async function refreshActivity(taskId) {
  const request = ++activityRequest;
  const chatId = selected;
  clearTimeout(activityTimer);
  let task = null;
  if (taskId) task = await api("/api/v1/tasks/" + encodeURIComponent(taskId));
  const suffix = taskId ? "&task_id=" + encodeURIComponent(taskId) : "";
  const approvals = await api("/api/v1/approvals?status=PENDING" + suffix);
  if (!bearer || selected !== chatId || request !== activityRequest) return;
  ui.updates.replaceChildren();
  if (task) {
    ui.updates.append(textNode("p", "Task " + task.status.toLowerCase().replaceAll("_", " ")));
    const terminal = ["SUCCEEDED", "FAILED", "BLOCKED", "CANCELLED", "UNKNOWN_OUTCOME"];
    if (!terminal.includes(task.status)) {
      activityTimer = setTimeout(() => refreshActivity(taskId).catch(reportError), 1200);
      const cancel = textNode("button", "Cancel task");
      cancel.type = "button";
      cancel.disabled = task.status === "CANCEL_REQUESTED";
      cancel.addEventListener("click", async () => {
        cancel.disabled = true;
        try {
          await post("/api/v1/tasks/" + encodeURIComponent(taskId) + "/cancel", {});
          await refreshActivity(taskId);
        } catch (error) {
          reportError(error);
          cancel.disabled = false;
        }
      });
      ui.updates.append(cancel);
    }
  }
  for (const approval of approvals.items) {
    const row = document.createElement("div");
    row.append(textNode("p", approval.tool_id + " v" + approval.tool_version + " · " + approval.risk));
    row.append(textNode("pre", JSON.stringify(approval.reviewed_args, null, 2)));
    row.append(textNode("p", "Expires " + new Date(approval.expires_at).toLocaleString()));
    row.append(textNode("p", "Fingerprint " + approval.fingerprint));
    for (const decision of ["approve", "reject"]) {
      const button = textNode("button", decision === "approve" ? "Approve" : "Reject");
      button.type = "button";
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          await post("/api/v1/approvals/" + encodeURIComponent(approval.approval_id) + "/decision", {
            decision, fingerprint: approval.fingerprint, expected_version: approval.version,
          });
          await refreshActivity(approval.task_id);
        } catch (error) {
          reportError(error);
          button.disabled = false;
        }
      });
      row.append(button);
    }
    ui.updates.append(row);
  }
  ui.activity.hidden = !task && !approvals.items.length;
}
async function readEvents(response, onFrame) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    for (;;) {
      const {value, done} = await reader.read();
      if (done) return;
      buffer += decoder.decode(value, {stream: true});
      let boundary;
      while ((boundary = buffer.indexOf("\n\n")) >= 0) {
        const frame = buffer.slice(0, boundary);
        buffer = buffer.slice(boundary + 2);
        const event = Object.create(null);
        for (const line of frame.split("\n")) {
          const split = line.indexOf(": ");
          if (split > 0) event[line.slice(0, split)] = line.slice(split + 2);
        }
        if (event.event && event.data) onFrame(event, JSON.parse(event.data));
      }
    }
  } finally {
    reader.releaseLock();
  }
}
function subscribe(turn, attribution = "", retryDraft = "") {
  disconnectStream();
  const controller = new AbortController();
  stream = controller;
  const id = selected;
  let cursor = null;
  let output = null;
  let terminal = false;
  let doneReply = false;
  let stopped = turn.state === "STOP_REQUESTED";
  async function consume() {
    for (let attempt = 0; attempt < 3 && !controller.signal.aborted && bearer; attempt++) {
      try {
        const headers = cursor === null ? {} : {"Last-Event-ID": cursor};
        const response = await api(turn.events_path, {
          headers, events: true, signal: controller.signal,
        });
        ui.connection.textContent = "Connected";
        await readEvents(response, (event, payload) => {
          if (controller.signal.aborted || selected !== id) return;
          if (event.id && /^[0-9]+$/.test(event.id)) cursor = event.id;
          if (event.event === "text_delta" && !stopped && typeof payload.text === "string") {
            output ??= bubble("assistant", "", "complete", attribution);
            output.textContent += payload.text;
          }
          if (["stop_requested", "interrupted"].includes(payload.status)) stopped = true;
          if (payload.status && statusText[payload.status]) notice(statusText[payload.status]);
          if (event.event === "approval_required" || payload.task_id) {
            refreshActivity(payload.task_id).catch(reportError);
          }
          if (event.event === "done" || event.event === "error") {
            terminal = true;
            doneReply = event.event === "done" && payload.status === "completed";
          }
        });
        if (controller.signal.aborted || selected !== id) return;
        if (terminal) {
          await refresh(id);
          if (!doneReply && !stopped && retryDraft && selected === id && !ui.input.value) {
            ui.input.value = retryDraft;
            controls();
          }
          if (!stopped && doneReply && !turn.linked_task_id) playReply(id, turn.turn_id).catch(voiceProblem);
          if ((liveChatEnabled || localChatEnabled) && bearer) {
            api("/api/v1/system/status").then(applySystemStatus).catch(() => {});
          }
          return;
        }
      } catch (error) {
        if (controller.signal.aborted || !bearer) return;
        if (error.code === "STREAM_RESYNC_REQUIRED") {
          const current = await refresh(id);
          if (!current?.active_turn) return;
          cursor = null;
          output = null;
        } else if (error.status && error.status < 500) {
          throw error;
        }
      }
      ui.connection.textContent = "Disconnected";
      notice("Reconnecting to the saved conversation…");
      await new Promise((resolve) => setTimeout(resolve, 500 * (attempt + 1)));
    }
    if (!controller.signal.aborted && selected === id) notice("Select the conversation to reconnect.");
  }
  consume().catch(reportError);
}

pairingForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  const code = element("code");
  const value = code.value.trim();
  code.value = "";
  notice("Pairing…");
  try {
    const session = await post("/api/v1/auth/session", {code: value});
    bearer = session.token;
    initializing = true;
    ui.pairing.hidden = true;
    ui.chat.hidden = false;
    ui.revoke.hidden = false;
    ui.connection.textContent = "Connected";
    controls();
    const status = await api("/api/v1/system/status");
    applySystemStatus(status);
    await refreshVoiceAvailability();
    element("voice-status").textContent = "";
    const page = await listChats();
    if (page.items.length > 0) {
      await selectChat(page.items[0].id);
    } else {
      const chat = await post("/api/v1/conversations", {});
      await selectChat(chat.id);
    }
    notice("");
  } catch (error) {
    reportError(error);
  } finally {
    initializing = false;
    controls();
    if (bearer && !ui.input.disabled) ui.input.focus();
  }
});
ui.newChat.addEventListener("click", async () => {
  if (!bearer || creatingChat || posting) return;
  creatingChat = true;
  controls();
  try {
    const chat = await post("/api/v1/conversations", {});
    await selectChat(chat.id);
    if (bearer && !ui.input.disabled) ui.input.focus();
  } catch (error) {
    reportError(error);
  } finally {
    creatingChat = false;
    controls();
  }
});
ui.input.addEventListener("input", () => {
  if (ui.researchConsent) ui.researchConsent.checked = false;
  controls();
});
ui.mode.addEventListener("change", controls);
ui.consent.addEventListener("change", controls);
if (ui.interactionMode) {
  ui.interactionMode.addEventListener("change", () => {
    ui.consent.checked = false;
    if (ui.researchConsent) ui.researchConsent.checked = false;
    pendingMessage = null;
    controls();
  });
}
for (const field of [ui.researchOrigins, ui.researchDomains, ui.researchMaxPages]) {
  if (!field) continue;
  field.addEventListener("input", () => {
    if (ui.researchConsent) ui.researchConsent.checked = false;
    controls();
  });
  field.addEventListener("change", () => {
    if (ui.researchConsent) ui.researchConsent.checked = false;
    controls();
  });
}
if (ui.researchConsent) ui.researchConsent.addEventListener("change", controls);
if (ui.synthesisProvider) {
  ui.synthesisProvider.addEventListener("change", () => {
    if (ui.synthesisConsent) ui.synthesisConsent.checked = false;
    chooseSources();
    updateSynthesisControls();
  });
}
if (ui.synthesisQuestion) {
  ui.synthesisQuestion.addEventListener("input", () => {
    if (ui.synthesisConsent) ui.synthesisConsent.checked = false;
    chooseSources(300);
    updateSynthesisControls();
  });
}
if (ui.synthesisConsent) ui.synthesisConsent.addEventListener("change", updateSynthesisControls);
if (ui.synthesisSubmit) {
  ui.synthesisSubmit.addEventListener("click", () => {
    submitResearchSynthesis().catch(reportError);
  });
}
if (ui.researchVerifyBtn) {
  ui.researchVerifyBtn.addEventListener("click", async () => {
    if (!bearer || stopActive || verifyingTavily) return;
    verifyingTavily = true;
    controls();
    notice("Checking Tavily Researcher Free Tier account status…");
    try {
      const account = await post("/api/v1/research/verify-account", {});
      tavilyAccount = account;
      updateTavilySummary();
      updateResearchPreview();
      notice(account.free_tier_eligible
        ? "Tavily free tier verified (" + account.remaining_credits + " credits remaining, PAYG off)."
        : "Tavily account ineligible: " + (account.ineligible_reason || "Free Researcher tier required."));
    } catch (error) {
      reportError(error);
    } finally {
      verifyingTavily = false;
      controls();
    }
  });
}
if (ui.emergencyStop) {
  ui.emergencyStop.addEventListener("click", async () => {
    if (!bearer || stopActive || stopBusy) return;
    stopBusy = true;
    controls();
    try {
      activeRequestAbort?.abort();
      clearCitations();
      const result = await post("/api/v1/system/emergency-stop", {action: "activate"});
      stopActive = Boolean(result.stop_active);
      stopGeneration = Number(result.stop_generation || stopGeneration);
      if (bearer) {
        const status = await api("/api/v1/system/status").catch(() => null);
        if (status) applySystemStatus(status);
      }
      notice("Emergency Stop activated. Reset Stop explicitly when ready to resume.");
    } catch (error) {
      reportError(error);
    } finally {
      stopBusy = false;
      controls();
    }
  });
}
if (ui.emergencyReset) {
  ui.emergencyReset.addEventListener("click", async () => {
    if (!bearer || !stopActive || stopBusy) return;
    stopBusy = true;
    controls();
    try {
      const result = await post("/api/v1/system/emergency-stop", {
        action: "reset",
        expected_generation: stopGeneration,
      });
      stopActive = Boolean(result.stop_active);
      stopGeneration = Number(result.stop_generation || 0);
      if (bearer) {
        const status = await api("/api/v1/system/status").catch(() => null);
        if (status) applySystemStatus(status);
      }
      notice("Emergency Stop reset.");
    } catch (error) {
      reportError(error);
    } finally {
      stopBusy = false;
      controls();
    }
  });
}
ui.includeHistory.addEventListener("change", () => {
  ui.consent.checked = false;
  pendingMessage = null;
  updateConsentLabel();
  controls();
});
ui.provider.addEventListener("change", () => {
  ui.consent.checked = false;
  pendingMessage = null;
  updateModelHeader();
  if (liveChatEnabled) updateConsentLabel();
  controls();
});
ui.input.addEventListener("compositionstart", () => { composing = true; });
ui.input.addEventListener("compositionend", () => { composing = false; });
ui.input.addEventListener("keydown", (event) => {
  if (
    event.key === "Enter" &&
    !event.shiftKey &&
    !event.isComposing &&
    !composing &&
    event.keyCode !== 229 &&
    !event.repeat &&
    !event.ctrlKey &&
    !event.altKey &&
    !event.metaKey
  ) {
    event.preventDefault();
    if (!ui.send.disabled) element("composer").requestSubmit();
  }
});
async function submitWorkspaceRetrieval() {
  const query = ui.input.value.trim();
  const subpath = ui.workspaceSubpath?.value?.trim() || null;
  researching = true;
  const controller = new AbortController();
  activeRequestAbort = controller;
  controls();
  notice("Searching approved workspace documents…");
  try {
    if (!detail) {
      const chat = await post("/api/v1/conversations", {});
      await selectChat(chat.id);
      if (!detail) return;
    }
    const id = selected;
    const payload = {
      query,
      expected_revision: detail.revision,
      ...(subpath ? {subpath} : {}),
      max_results: 4,
    };
    const result = await api("/api/v1/conversations/" + encodeURIComponent(id) + "/retrieve", {
      method: "POST", body: JSON.stringify(payload), signal: controller.signal,
    });
    if (selected === id && bearer) {
      ui.input.value = "";
      renderCitations(
        result.citations,
        [],
        result.evidence_id
          ? {evidenceId: result.evidence_id, conversationId: id, query}
          : null,
      );
      await refresh(id);
      notice(result.status === "answered"
        ? "Workspace retrieval complete (" + result.citations.length + " source(s), $0.00)."
        : result.text);
    }
  } catch (error) {
    reportError(error);
    if (selected && bearer) await refresh(selected).catch(() => {});
  } finally {
    if (activeRequestAbort === controller) activeRequestAbort = null;
    researching = false;
    controls();
  }
}
async function submitPublicResearch() {
  const query = ui.input.value.trim();
  const origins = parseOrigins();
  const domains = parseDomains();
  const maxPages = Number(ui.researchMaxPages?.value ?? 1);
  const maxHttps = maxPages === 0 ? 0 : Math.min(3, maxPages + 1);
  if (!origins.length || !ui.researchConsent?.checked) return;
  researching = true;
  const controller = new AbortController();
  activeRequestAbort = controller;
  controls();
  notice("Authorizing single-use Tavily free-tier search…");
  try {
    if (!detail) {
      const chat = await post("/api/v1/conversations", {});
      await selectChat(chat.id);
      if (!detail) return;
    }
    const id = selected;
    const auth = await api("/api/v1/conversations/" + encodeURIComponent(id) + "/research/authorize", {
      method: "POST",
      body: JSON.stringify({
        query,
        expected_revision: detail.revision,
        allowed_domains: domains,
        allowed_origins: origins,
        max_search_results: 3,
        max_pages_to_fetch: maxPages,
        max_https_requests: maxHttps,
        confirmed: true,
      }),
      signal: controller.signal,
    });
    notice("Running bounded Tavily search and static HTTPS retrieval…");
    const result = await api("/api/v1/conversations/" + encodeURIComponent(id) + "/research", {
      method: "POST",
      body: JSON.stringify({
        approval_ref: auth.approval_ref,
        binding_digest: auth.binding_digest,
        query: auth.query,
        expected_revision: detail.revision,
        allowed_domains: auth.allowed_domains,
        allowed_origins: origins,
        max_search_results: 3,
        max_pages_to_fetch: maxPages,
      }),
      signal: controller.signal,
    });
    if (result.tavily_account) {
      tavilyAccount = result.tavily_account;
      updateTavilySummary();
    }
    if (selected === id && bearer) {
      ui.input.value = "";
      renderCitations(
        result.citations,
        result.fetched_pages,
        result.evidence_id
          ? {evidenceId: result.evidence_id, conversationId: id, query}
          : null,
      );
      await refresh(id);
      api("/api/v1/system/status").then(applySystemStatus).catch(() => {});
      notice("Research complete: " + result.citations.length + " source(s), " +
        result.credits_consumed + " free credit(s), " +
        result.https_requests_used + " HTTPS req, $0.00 spend." +
        (result.evidence_id ? " Review verified sources below to synthesize a grounded answer." : ""));
    }
  } catch (error) {
    reportError(error);
    if (selected && bearer) await refresh(selected).catch(() => {});
  } finally {
    if (ui.researchConsent) ui.researchConsent.checked = false;
    if (activeRequestAbort === controller) activeRequestAbort = null;
    researching = false;
    controls();
  }
}
async function submitResearchSynthesis() {
  if (!activeEvidence || !bearer || stopActive || synthesizing || !detail) return;
  const profile = selectedSynthesisProfile();
  const question = ui.synthesisQuestion?.value?.trim() || "";
  const citationIds = activeEvidence.citations
    .filter((c) => activeEvidence.selectedIds.has(c.citation_id))
    .map((c) => c.citation_id);
  if (activeEvidence.selecting || !profile || !question || !citationIds.length) return;
  if (profile.isCloud && !ui.synthesisConsent?.checked) return;
  const id = selected;
  const evidenceSnapshot = activeEvidence;
  synthesizing = true;
  const controller = new AbortController();
  activeRequestAbort = controller;
  controls();
  updateSynthesisControls();
  try {
    let payload = {
      evidence_id: evidenceSnapshot.evidenceId,
      citation_ids: citationIds,
      question,
      expected_revision: detail.revision,
      provider_profile: profile.profile_key,
    };
    if (profile.isCloud) {
      notice("Requesting exact context-bound cloud synthesis consent…");
      const consent = await api(
        "/api/v1/conversations/" + encodeURIComponent(id) + "/research/synthesize/consent",
        {
          method: "POST",
          body: JSON.stringify({
            evidence_id: evidenceSnapshot.evidenceId,
            citation_ids: citationIds,
            profile_key: profile.profile_key,
            question,
            expected_revision: detail.revision,
            confirmed: true,
          }),
          signal: controller.signal,
        },
      );
      payload = {
        ...payload,
        consent_id: consent.consent_id,
        synthesis_digest: consent.synthesis_digest,
      };
    }
    notice("Generating grounded answer with " + profile.provider + " (" + profile.model + ")…");
    const result = await api(
      "/api/v1/conversations/" + encodeURIComponent(id) + "/research/synthesize",
      {method: "POST", body: JSON.stringify(payload), signal: controller.signal},
    );
    if (selected === id && bearer) {
      await refresh(id);
      api("/api/v1/system/status").then(applySystemStatus).catch(() => {});
      if (result.citations?.length) {
        renderCitations(
          result.citations,
          [],
          {
            evidenceId: evidenceSnapshot.evidenceId,
            conversationId: id,
            query: question,
            answered: true,
          },
        );
      }
      notice("Grounded answer complete (" + (result.provider || profile.provider) + " · " +
        (result.model || profile.model) + ", " + (result.citations?.length || 0) + " source(s)).");
    }
  } catch (error) {
    reportError(error);
    if (selected && bearer) await refresh(selected).catch(() => {});
  } finally {
    if (ui.synthesisConsent) ui.synthesisConsent.checked = false;
    if (activeRequestAbort === controller) activeRequestAbort = null;
    synthesizing = false;
    controls();
    updateSynthesisControls();
  }
}
async function submitMessage(event, health = false) {
  event.preventDefault();
  if (!health && voiceTextActive() && workflowMode() !== "chat") {
    leaveVoice();
    notice("Voice text is used only in Chat. It was discarded.");
    return;
  }
  if (!health && workflowMode() === "workspace") {
    if (!canCompose() || !hasDraft() || ui.send.disabled) return;
    return submitWorkspaceRetrieval();
  }
  if (!health && workflowMode() === "research") {
    if (!canCompose() || !hasDraft() || ui.send.disabled) return;
    return submitPublicResearch();
  }
  if (!canCompose() || (!health && (!hasDraft() || ui.send.disabled))) return;
  const needConsent = !health && requiresCloudConsent();
  const useLocalProfile = !health && localChatEnabled && isLocalProvider(selectedProfile()?.provider) &&
    !isOfflineTaskDraft();
  const profile = (needConsent || useLocalProfile) ? selectedProfile() : null;
  if (needConsent && (!profile || !ui.consent.checked)) return;
  if (useLocalProfile && !profile) return;
  const text = health ? "/task system_health" : ui.input.value;
  // Spoken text is only ever chat, never an offline task or an action, and never comes back as typed text.
  const spoken = !health && voiceTextActive() ? voiceDraft : null;
  const mode = health ? "auto" : spoken ? "conversation" : ui.mode.value;
  const attribution = profile ? [profile.provider, profile.model].join(" · ") : "";
  posting = true;
  controls();
  try {
    if (!detail) {
      const chat = await post("/api/v1/conversations", {});
      await selectChat(chat.id);
      if (!detail) return;
    }
    const id = selected;
    const profileKey = profile ? profile.profile_key : null;
    if (!pendingMessage || pendingMessage.id !== id || pendingMessage.body.text !== text
        || pendingMessage.body.mode !== mode
        || pendingMessage.profileKey !== profileKey
        || pendingMessage.includeHistory !== ui.includeHistory.checked) {
      pendingMessage = {
        id,
        profileKey,
        includeHistory: ui.includeHistory.checked,
        key: crypto.randomUUID(),
        body: {text, expected_revision: detail.revision, mode},
      };
    }
    const pending = pendingMessage;
    let payload = pending.body;
    if (profile && needConsent) {
      const consent = await post(
        "/api/v1/conversations/" + encodeURIComponent(id) + "/consent",
        {
          profile_key: profile.profile_key,
          text,
          expected_revision: detail.revision,
          confirmed: true,
          include_history: ui.includeHistory.checked,
        },
      );
      payload = {
        ...pending.body,
        expected_revision: detail.revision,
        provider_profile: profile.profile_key,
        consent_id: consent.consent_id,
        consent_digest: consent.context_digest,
        include_history: ui.includeHistory.checked,
      };
    } else if (profile && useLocalProfile) {
      payload = {
        ...pending.body,
        expected_revision: detail.revision,
        provider_profile: profile.profile_key,
      };
    }
    async function exposeActiveTurn() {
      if (!posting || pendingMessage !== pending || selected !== id || !bearer) return;
      const current = await api("/api/v1/conversations/" + encodeURIComponent(id));
      if (!posting || pendingMessage !== pending || selected !== id || !bearer) return;
      if (current.active_turn) {
        detail = {...detail, active_turn: current.active_turn};
        controls();
      } else {
        setTimeout(() => exposeActiveTurn().catch(reportError), 200);
      }
    }
    if (spoken && (voiceDraft?.lease_id !== spoken.lease_id || selected !== spoken.conversation)) {
      notice("The recording ended before sending. Nothing was sent.");
      pendingMessage = null;
      return;
    }
    setTimeout(() => exposeActiveTurn().catch(reportError), 150);
    const turn = await post("/api/v1/conversations/" + encodeURIComponent(id) + "/messages",
      payload, {"Idempotency-Key": pending.key,
        ...(spoken ? {"X-Voice-Lease": spoken.lease_id} : {})});
    if (spoken) leaveVoice(false);
    pendingMessage = null;
    if (selected === id && bearer) {
      detail = {...detail, revision: turn.conversation_revision};
      if (["COMPLETED", "FAILED", "INTERRUPTED"].includes(turn.state)) detail.active_turn = null;
      if (!health && !["FAILED", "INTERRUPTED"].includes(turn.state)) {
        ui.input.value = "";
        ui.consent.checked = false;
      }
      if (turn.linked_task_id) refreshActivity(turn.linked_task_id).catch(reportError);
      if (!stopping && turn.state === "COMPLETED") {
        ui.transcript.querySelector(".empty")?.remove();
        bubble("user", text);
        subscribe(turn, attribution, health || spoken ? "" : text);
      } else if (!stopping) {
        const current = await refresh(id);
        if (current && !stopping) {
          if (
            current.active_turn ||
            (!["COMPLETED", "FAILED", "INTERRUPTED"].includes(turn.state) &&
              current.messages.at(-1)?.role === "user")
          ) {
            subscribe(turn, attribution, health || spoken ? "" : text);
          } else {
            if (turn.state === "FAILED") notice(spoken ? "Generation failed." : "Generation failed. Your draft is available.");
            else if (turn.state === "INTERRUPTED") notice("Generation stopped.");
            else notice("Response complete.");
            if (turn.state === "COMPLETED" && !turn.linked_task_id) playReply(id, turn.turn_id).catch(voiceProblem);
          }
        }
      }
    }
  } catch (error) {
    reportError(error);
    if (error.status && error.status >= 400 && error.status < 500 && error.status !== 429) {
      pendingMessage = null;
    }
    if (error.status === 409 && selected && bearer) await refresh(selected).catch(reportError);
  } finally {
    posting = false;
    controls();
    if (bearer && !ui.input.disabled) ui.input.focus();
  }
}
element("composer").addEventListener("submit", submitMessage);
element("system-health").addEventListener("click", (event) => submitMessage(event, true));

function detectBrowserVoiceSupport() {
  return (
    window.location?.origin === canonicalOrigin &&
    typeof fetch === "function" &&
    typeof window.addEventListener === "function"
  );
}
function applyVoiceAvailability(availability) {
  if (!voiceLease && !voiceStarting) element("voice-status").textContent = "";
  if (!detectBrowserVoiceSupport()) {
    inputEnabled = false;
    playbackEnabled = false;
    voiceMode = "disabled";
    voiceState = "unsupported_browser";
    voiceReason = "Voice unsupported in this browser context.";
    voiceMissingDependencies = [];
    voiceUnenrolledArtifacts = [];
    element("voice-spoken").checked = false;
    return;
  }
  inputEnabled =
    availability?.input_enabled === true ||
    availability?.mode === "synthetic" ||
    (availability?.mode === "local" && availability?.state === "ready_qualified");
  playbackEnabled = availability?.playback_enabled === true || availability?.mode === "synthetic";
  if (!playbackEnabled) element("voice-spoken").checked = false;
  voiceMode = ["synthetic", "local"].includes(availability?.mode) ? availability.mode : "disabled";
  voiceState =
    availability?.state ||
    (voiceMode === "synthetic" ? "ready_synthetic" : "disabled_by_config");
  voiceReason = typeof availability?.reason === "string" ? availability.reason : "";
  voiceMissingDependencies = Array.isArray(availability?.missing_dependencies)
    ? availability.missing_dependencies
    : [];
  voiceUnenrolledArtifacts = Array.isArray(availability?.unenrolled_artifacts)
    ? availability.unenrolled_artifacts
    : [];
}
const voiceUnavailableLabels = {
  disabled_by_config: "Voice disabled by configuration (ALLOW_LOCAL_VOICE=false).",
  missing_dependency: "Voice unavailable: missing required local speech dependency.",
  artifacts_not_enrolled: "Voice unavailable: local speech artifacts are installed but not enrolled.",
  pending_hardware_qualification: "Voice pending VOICE-02 hardware qualification.",
  unsupported_browser: "Voice unsupported in this browser context.",
  agent_unavailable: "Local voice agent is unavailable or quarantined.",
  ready_qualified: "Voice qualified and authorized for local runtime.",
};
function voiceUrl(id) {
  return "/api/v1/conversations/" + encodeURIComponent(id) + "/voice";
}
function voiceReady() {
  return detectBrowserVoiceSupport() &&
    inputEnabled &&
    ((voiceMode === "synthetic" && voiceState === "ready_synthetic") ||
      (voiceMode === "local" && voiceState === "ready_qualified"));
}
async function refreshVoiceAvailability() {
  const session = bearer;
  const availability = await api("/api/v1/voice");
  if (bearer !== session) return;
  applyVoiceAvailability(availability);
  clearTimeout(voiceAvailabilityTimer);
  if (voiceMode === "local" ||
      ["agent_unavailable", "pending_hardware_qualification"].includes(voiceState)) {
    voiceAvailabilityTimer = setTimeout(() => {
      if (bearer === session) refreshVoiceAvailability().catch(reportError);
    }, 3000);
  }
}
function voiceControls() {
  const phase = voiceLease?.phase;
  const mic = element("voice-mic");
  const voiceInteractive = voiceReady();
  element("voice").hidden = !bearer;
  mic.disabled = !voiceInteractive || !selected || !canCompose() ||
    (voicePointer === null && (voiceStarting || Boolean(voiceLease)));
  mic.setAttribute("aria-pressed", String(phase === "recording"));
  element("voice-spoken").disabled = !voiceInteractive || !playbackEnabled;
  element("voice-finish").hidden = phase !== "recording";
  element("voice-cancel").hidden = !["starting", "recording", "finishing", "transcribing"].includes(phase);
  element("voice-cancel").textContent = phase === "transcribing" ? "Cancel transcription" : "Cancel capture";
  element("voice-stop").hidden = phase !== "speaking";
  element("voice-review").hidden = phase !== "preview";
  element("voice-confirm").disabled = !canCompose() || Boolean(voiceDraft) || workflowMode() !== "chat" ||
    (!mockMode && !selectedProfile()) || (requiresCloudConsent() && !ui.consent.checked);
  const details = element("voice-details");
  details.hidden = voiceInteractive;
  element("voice-requirements").textContent = [
    voiceMissingDependencies.length ? "Missing: " + voiceMissingDependencies.join(", ") + "." : "",
    voiceUnenrolledArtifacts.length ? "Enrollment pending: " + voiceUnenrolledArtifacts.join(", ") + "." : "",
    "Device use and spoken replies require local enrollment, VOICE-02 and explicit enablement.",
  ].filter(Boolean).join(" ");
  if (!voiceInteractive) {
    let fallback = voiceUnavailableLabels[voiceState] || "Voice disabled by configuration.";
    if (voiceReason && voiceState !== "unsupported_browser") fallback = voiceReason;
    else if (voiceState === "missing_dependency" && voiceMissingDependencies.length > 0) {
      fallback += " Missing: " + voiceMissingDependencies.join(", ") + ".";
    } else if (voiceState === "artifacts_not_enrolled" && voiceUnenrolledArtifacts.length > 0) {
      fallback += " Unenrolled: " + voiceUnenrolledArtifacts.join(", ") + ".";
    }
    element("voice-status").textContent = fallback;
  } else if (!phase && !voiceStarting && !element("voice-status").textContent) {
    element("voice-status").textContent =
      voiceReason ||
      (voiceMode === "local"
        ? (playbackEnabled ? "Local voice ready." : "Local microphone input ready. Playback is disabled.")
        : "Synthetic voice demo · device access is disabled.");
  }
}
function voiceProblem(error) {
  leaveVoice(false);
  element("voice-status").textContent = error.status === 401 ? "Pair again to use voice." : "Voice unavailable or expired.";
}
function updateVoice(state, id) {
  const previous = voiceLease?.phase;
  voiceLease = {...state, conversation: id};
  const labels = voiceMode === "local" ? {
    starting: "Starting microphone…", recording: "Recording locally", finishing: "Closing capture…",
    transcribing: "Transcribing locally…", preview: "Review the transcript.",
    speaking: "Speaking locally…", completed: "Playback complete.", cancelled: "Voice cancelled.",
    failed: "Voice failed.",
  } : {starting: "Starting synthetic capture…", recording: "Recording synthetic audio",
    finishing: "Closing synthetic capture…", transcribing: "Transcribing synthetic audio…",
    preview: "Review the synthetic transcript.", speaking: "Synthetic playback…",
    completed: "Synthetic playback complete.", cancelled: "Voice cancelled.", failed: "Voice failed."};
  element("voice-status").textContent = state.phase === "cancelled" && !state.quiesced
    ? "Stopping voice…" : labels[state.phase] || voiceReason;
  if (state.phase === "preview" && previous !== "preview") element("voice-preview").value = state.preview || "";
  if (["completed", "failed", "submitted"].includes(state.phase) ||
      (state.phase === "cancelled" && state.quiesced)) {
    leaveVoice(false);
  } else {
    clearTimeout(voiceClock);
    const ticket = voiceTicket;
    voiceClock = setTimeout(async () => {
      try {
        const next = await api(voiceUrl(id) + "/" + state.lease_id);
        if (ticket !== voiceTicket || selected !== id || voiceLease?.lease_id !== state.lease_id) return;
        updateVoice(next, id);
        if (next.phase === "recording" && voiceReleased) await voiceCommand("finish");
      } catch (error) {
        if (ticket === voiceTicket) voiceProblem(error);
      }
    }, 250);
  }
  voiceControls();
}
function leaveVoice(send = true) {
  const previous = voiceLease;
  voiceTicket++;
  clearTimeout(voiceClock);
  voiceStarting = false;
  voiceReleased = false;
  voicePointer = null;
  if (voiceDraft) ui.input.value = "";
  voiceDraft = null;
  voiceLease = null;
  element("voice-preview").value = "";
  if (send && bearer && previous) {
    const action = previous.phase === "preview" ? "discard" : previous.phase === "speaking" ? "stop_speaking"
      : previous.phase === "transcribing" ? "cancel_transcription" : "cancel_capture";
    post(voiceUrl(previous.conversation) + "/" + previous.lease_id + "/command", {action}).catch(() => {});
  }
  voiceControls();
}
async function beginVoice() {
  if (element("voice-mic").disabled || voiceStarting || voiceLease) return;
  const id = selected;
  const ticket = ++voiceTicket;
  voiceStarting = true;
  voiceReleased = false;
  voiceControls();
  try {
    const state = await post(voiceUrl(id) + "/capture", {gesture: true});
    if (ticket !== voiceTicket || selected !== id || document.hidden) {
      if (bearer) post(voiceUrl(id) + "/" + state.lease_id + "/command", {action: "cancel_capture"}).catch(() => {});
      return;
    }
    updateVoice(state, id);
  } catch (error) {
    if (ticket === voiceTicket) voiceProblem(error);
  } finally {
    if (ticket === voiceTicket) voiceStarting = false;
    voiceControls();
  }
}
async function voiceCommand(action) {
  const previous = voiceLease;
  if (!previous) return;
  const ticket = ++voiceTicket;
  clearTimeout(voiceClock);
  if (action === "finish") voiceReleased = false;
  try {
    const next = await post(voiceUrl(previous.conversation) + "/" + previous.lease_id + "/command", {action});
    if (ticket === voiceTicket) updateVoice(next, previous.conversation);
  } catch (error) {
    if (ticket === voiceTicket) voiceProblem(error);
  }
}
async function playReply(id, turnId) {
  if (!voiceReady() || selected !== id || !bearer || document.hidden || voiceLease ||
      voiceStarting || !element("voice-spoken").checked) return;
  const ticket = ++voiceTicket;
  const state = await post(voiceUrl(id) + "/speak", {turn_id: turnId});
  if (ticket === voiceTicket && selected === id && !document.hidden) updateVoice(state, id);
  else if (bearer) post(voiceUrl(id) + "/" + state.lease_id + "/command", {action: "stop_speaking"}).catch(() => {});
}
element("voice-mic").addEventListener("pointerdown", (event) => {
  if (event.button !== 0 || element("voice-mic").disabled || voiceStarting || voiceLease) return;
  voicePointer = event.pointerId;
  if (event.isTrusted) event.currentTarget.setPointerCapture(event.pointerId);
  beginVoice();
});
window.addEventListener("pointerup", (event) => {
  if (event.pointerId !== voicePointer) return;
  voicePointer = null;
  voiceReleased = true;
  if (voiceLease?.phase === "recording") voiceCommand("finish");
  voiceControls();
});
window.addEventListener("pointercancel", (event) => { if (event.pointerId === voicePointer) leaveVoice(); });
element("voice-mic").addEventListener("click", (event) => { if (event.detail === 0) beginVoice(); });
element("voice-finish").addEventListener("click", () => voiceCommand("finish"));
element("voice-cancel").addEventListener("click", () => voiceCommand(
  voiceLease?.phase === "transcribing" ? "cancel_transcription" : "cancel_capture"));
element("voice-stop").addEventListener("click", () => voiceCommand("stop_speaking"));
element("voice-spoken").addEventListener("change", () => {
  if (!element("voice-spoken").checked && voiceLease?.phase === "speaking") voiceCommand("stop_speaking");
});
element("voice-discard").addEventListener("click", () => voiceCommand("discard"));
element("voice-confirm").addEventListener("click", () => {
  const text = element("voice-preview").value.trim();
  if (!text || voiceLease?.phase !== "preview" || !canCompose() || workflowMode() !== "chat") return;
  voiceDraft = {...voiceLease, text};
  ui.input.value = text;
  ui.consent.checked = false;
  controls();
  if (!ui.send.disabled) element("composer").requestSubmit();
  else ui.input.focus();
});
document.addEventListener("visibilitychange", () => { if (document.hidden) leaveVoice(); });
window.addEventListener("pagehide", () => leaveVoice());
ui.stop.addEventListener("click", async () => {
  if (!detail?.active_turn || stopping) return;
  const id = selected;
  const turn = detail.active_turn;
  stopping = true;
  controls();
  try {
    const result = await post("/api/v1/conversations/" + encodeURIComponent(id) + "/stop", {turn_id: turn.turn_id});
    pendingMessage = null;
    if (selected === id && bearer) {
      disconnectStream();
      let current = await refresh(id);
      // Keep the composer locked until the durable revision reflects worker shutdown.
      for (let i = 0; i < 20 && current?.active_turn?.turn_id === turn.turn_id; i++) {
        await new Promise(resolve => setTimeout(resolve, 150));
        if (selected !== id || !bearer) return;
        current = await refresh(id);
      }
      if (!current) return;
      if (current.active_turn) {
        notice("Stopping generation…");
        subscribe(current.active_turn);
      } else {
        notice(result.state === "COMPLETED" ? "Response completed before Stop." :
          result.state === "FAILED" ? "Generation failed." : "Generation stopped.");
      }
    }
  } catch (error) {
    reportError(error);
  } finally {
    stopping = false;
    controls();
  }
});
ui.revoke.addEventListener("click", async () => {
  try { await post("/api/v1/auth/session/revoke", {}); }
  catch (error) { reportError(error); }
  finally { unpair(); }
});
element("text-size").addEventListener("change", (event) => {
  ui.transcript.classList.toggle("large", event.target.value === "large");
});
window.addEventListener("pagehide", () => {
  disconnectStream();
  clearActivity();
});
if (window.location.origin === canonicalOrigin) {
  const codeInput = element("code");
  const pairSubmit = element("pair-submit");
  if (codeInput) codeInput.disabled = false;
  if (pairSubmit) pairSubmit.disabled = false;
}
if (pairingForm && typeof pairingForm.setAttribute === "function") {
  pairingForm.setAttribute("data-ready", "true");
}
if (document.body && typeof document.body.setAttribute === "function") {
  document.body.setAttribute("data-app-ready", "true");
}
