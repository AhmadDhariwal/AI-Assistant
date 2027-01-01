"use strict";

const assert = require("node:assert/strict");
const {randomUUID} = require("node:crypto");
const {readFileSync} = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = readFileSync(path.join(__dirname, "../../src/ai_assistant/api/web/chat.js"), "utf8");
const origin = "http://127.0.0.1:8000";

function surface() {
  const listeners = new Map();
  return {
    value: "", textContent: "", hidden: false, disabled: false, checked: false,
    addEventListener(event, listener) {
      const handlers = listeners.get(event) || [];
      handlers.push(listener);
      listeners.set(event, handlers);
    },
    dispatch(event, fields = {}) {
      for (const listener of listeners.get(event) || []) {
        listener({preventDefault() {}, ...fields});
      }
    },
    requestSubmit() { this.dispatch("submit"); },
    children: [],
    setAttribute() {}, focus() {},
    append(...children) { this.children.push(...children); },
    replaceChildren(...children) { this.children = children; },
    querySelector() { return null; },
  };
}

function browserFixture() {
  const elements = new Map();
  const element = (id) => {
    if (!elements.has(id)) elements.set(id, surface());
    return elements.get(id);
  };
  const document = {...surface(), hidden: false, getElementById: element, createElement: surface};
  const window = {...surface(), location: {origin}};
  const timers = new Map();
  const requests = [];
  const copies = [];
  let timer = 0;
  let phase = "starting";
  const view = () => ({
    lease_id: "fixture-lease", phase,
    quiesced: phase === "cancelled",
    preview: phase === "preview" ? "Original synthetic transcript." : null,
  });

  const context = vm.createContext({
    window, document, URL, Headers, crypto: {randomUUID},
    navigator: {clipboard: {async writeText(text) { copies.push(text); }}},
    setTimeout(callback) { timers.set(++timer, callback); return timer; },
    clearTimeout(id) { timers.delete(id); },
    async fetch(url, options) {
      const route = url.pathname;
      const body = options.body ? JSON.parse(options.body) : null;
      requests.push({route, body, headers: options.headers});
      let result;
      if (route.endsWith("/capture")) result = view();
      else if (route.endsWith("/command")) {
        phase = body.action === "finish" ? "transcribing" : "cancelled";
        result = view();
      } else if (route.endsWith("/speak")) {
        phase = "speaking";
        result = view();
      } else if (route.endsWith("/fixture-lease")) result = view();
      else if (route.endsWith("/messages")) {
        result = {turn_id: "turn", conversation_revision: 2, state: "COMPLETED"};
      } else {
        throw Error("Unexpected browser request");
      }
      return {ok: true, status: 200, json: async () => result};
    },
  });
  vm.runInContext(script, context);
  vm.runInContext(`
    bearer = "synthetic-test-bearer";
    selected = "chat";
    detail = {revision: 1};
    mockMode = true;
    voiceMode = "synthetic";
    voiceState = "ready_synthetic";
    inputEnabled = true;
    playbackEnabled = true;
    subscribe = () => {};
    controls();
  `, context);

  return {
    document, window, element, requests, copies, context,
    async flush() { await new Promise((resolve) => setImmediate(resolve)); },
    async poll(nextPhase) {
      phase = nextPhase;
      const [id, callback] = timers.entries().next().value;
      timers.delete(id);
      await callback();
    },
  };
}

test("DeepSeek selection identifies the consent recipient", () => {
  const ui = browserFixture();
  vm.runInContext(`
    liveChatEnabled = true;
    liveProfiles = [{
      profile_key: "deepseek-flash-nonthinking-2026-12",
      provider: "deepseek", model: "deepseek-flash"
    }];
    ui.provider.value = "deepseek-flash-nonthinking-2026-12";
    updateConsentLabel();
  `, ui.context);
  assert.match(ui.element("consent-text").textContent, /DeepSeek \(deepseek-flash\)/);
  assert.equal(ui.requests.length, 0);
});

test("changing cloud context selection revokes the pending consent", () => {
  const fixture = browserFixture();
  vm.runInContext(`
    liveChatEnabled = true;
    liveProfiles = [{profile_key: "cloud", provider: "deepseek", model: "deepseek-flash"}];
    ui.provider.value = "cloud";
    ui.includeHistory.checked = true;
    updateConsentLabel();
    ui.consent.checked = true;
  `, fixture.context);
  assert.match(fixture.element("consent-text").textContent, /all completed/);
  fixture.element("include-history").checked = false;
  fixture.element("include-history").dispatch("change");
  assert.equal(fixture.element("cloud-consent").checked, false);
  assert.match(fixture.element("consent-text").textContent, /only this message/);
  assert.equal(fixture.requests.length, 0);
});

test("provider discovery keeps evaluation and blocked capabilities visible", () => {
  const fixture = browserFixture();
  vm.runInContext(`
    applySystemStatus({configured_providers: {}, provider_capabilities: [
      {provider: "direct", model: "fixture", state: "evaluation_only", eligible: true},
      {provider: "ollama", model: "fixture", state: "blocked", eligible: false}
    ]});
  `, fixture.context);
  const lines = fixture.element("capability-status").children.map((item) => item.textContent);
  assert.match(lines[0], /direct.*Evaluation only; not production/);
  assert.match(lines[1], /ollama.*Blocked.*Unavailable/);
});

test("hold/release follows adapter state and confirmation uses the normal chat request", async () => {
  const ui = browserFixture();
  ui.element("voice-mic").dispatch("pointerdown", {button: 0, pointerId: 7});
  await ui.flush();
  assert.equal(ui.element("voice-finish").hidden, true);
  assert.equal(ui.requests[0].body.gesture, true);
  await ui.poll("recording");
  assert.equal(ui.element("voice-status").textContent, "Recording synthetic audio");
  ui.window.dispatch("pointerup", {pointerId: 7});
  await ui.flush();
  assert.equal(ui.requests.at(-1).body.action, "finish");
  await ui.poll("preview");
  assert.equal(ui.element("voice-preview").value, "Original synthetic transcript.");
  assert.equal(ui.requests.some(({route}) => route.endsWith("/messages")), false);
  ui.element("voice-preview").value = "Edited owner text";
  ui.element("voice-confirm").dispatch("click");
  await ui.flush();
  const submitted = ui.requests.find(({route}) => route.endsWith("/messages"));
  assert.deepEqual(submitted.body.text, "Edited owner text");
  assert.equal(submitted.headers.get("X-Voice-Lease"), "fixture-lease");
  assert.ok(submitted.headers.get("Idempotency-Key"));
  assert.equal(ui.element("voice-preview").value, "");
});

async function reachPreview(ui) {
  ui.element("voice-mic").dispatch("pointerdown", {button: 0, pointerId: 7});
  await ui.flush();
  await ui.poll("recording");
  ui.window.dispatch("pointerup", {pointerId: 7});
  await ui.flush();
  await ui.poll("preview");
}

for (const mode of ["auto", "action"]) {
  test(`confirmed voice text is sent in the mode Conversation, also when ${mode} is chosen`, async () => {
    const ui = browserFixture();
    ui.element("mode").value = mode;
    await reachPreview(ui);
    ui.element("voice-preview").value = "/task system_health";
    ui.element("voice-confirm").dispatch("click");
    await ui.flush();
    const submitted = ui.requests.find(({route}) => route.endsWith("/messages"));
    assert.equal(submitted.body.text, "/task system_health");
    assert.equal(submitted.body.mode, "conversation");
    assert.equal(submitted.headers.get("X-Voice-Lease"), "fixture-lease");
    assert.equal(ui.element("mode").value, mode);
  });
}

test("spoken text never comes back into the box as typed text after a failed reply", async () => {
  const ui = browserFixture();
  ui.element("mode").value = "auto";
  vm.runInContext(`subscribe = (...args) => { globalThis.subscribed = args; };`, ui.context);
  await reachPreview(ui);
  ui.element("voice-preview").value = "/task system_health";
  ui.element("voice-confirm").dispatch("click");
  await ui.flush();
  const subscribed = vm.runInContext("globalThis.subscribed", ui.context);
  assert.equal(subscribed[2], "");
  assert.equal(ui.element("message").value, "");
  // A typed message keeps its retry draft.
  ui.element("message").value = "typed words";
  ui.element("message").dispatch("input");
  ui.element("composer").requestSubmit();
  await ui.flush();
  assert.equal(vm.runInContext("globalThis.subscribed", ui.context)[2], "typed words");
});

test("spoken /task text is not treated as an offline task draft", async () => {
  const ui = browserFixture();
  ui.element("mode").value = "auto";
  await reachPreview(ui);
  ui.element("message").value = "/task system_health";
  assert.equal(vm.runInContext("isOfflineTaskDraft()", ui.context), true);
  vm.runInContext(`voiceDraft = {...voiceLease, text: "/task system_health"};`, ui.context);
  assert.equal(vm.runInContext("isOfflineTaskDraft()", ui.context), false);
});

test("voice text left in the message box is emptied when the recording ends, also if changed", async () => {
  const ui = browserFixture();
  ui.element("mode").value = "auto";
  await reachPreview(ui);
  vm.runInContext(`
    voiceDraft = {...voiceLease, text: "/task system_health"};
    ui.input.value = "/task system_health changed";
    leaveVoice(false);
  `, ui.context);
  assert.equal(ui.element("message").value, "");
  assert.equal(ui.requests.some(({route}) => route.endsWith("/messages")), false);
});

test("voice text is never used outside the chat workflow", async () => {
  const ui = browserFixture();
  await reachPreview(ui);
  ui.element("interaction-mode").value = "workspace";
  ui.element("voice-preview").value = "/task system_health";
  ui.element("voice-confirm").dispatch("click");
  await ui.flush();
  assert.equal(ui.requests.some(({route}) => !route.includes("/voice/")), false);
  assert.equal(ui.element("message").value, "");
});

test("voice text already in the box is discarded if the workflow changes before sending", async () => {
  const ui = browserFixture();
  await reachPreview(ui);
  vm.runInContext(`
    voiceDraft = {...voiceLease, text: "/task system_health"};
    ui.input.value = "/task system_health";
  `, ui.context);
  ui.element("interaction-mode").value = "research";
  ui.element("composer").requestSubmit();
  await ui.flush();
  assert.equal(ui.requests.some(({route}) => !route.includes("/voice/")), false);
  assert.equal(ui.requests.at(-1).body.action, "discard");
  assert.equal(ui.element("message").value, "");
});

test("composer respects IME and Enter modifiers and posts only once", async () => {
  const ui = browserFixture();
  const input = ui.element("message");
  input.value = "First line\nSecond line\nThird line";
  input.dispatch("input");
  assert.equal(input.rows, 3);
  input.dispatch("compositionstart");
  input.dispatch("keydown", {key: "Enter"});
  input.dispatch("compositionend");
  input.dispatch("keydown", {key: "Enter", shiftKey: true});
  await ui.flush();
  assert.equal(ui.requests.length, 0);
  input.dispatch("keydown", {key: "Enter", keyCode: 229});
  assert.equal(ui.requests.length, 0);
  input.dispatch("keydown", {key: "Enter"});
  input.dispatch("keydown", {key: "Enter"});
  await ui.flush();
  assert.equal(ui.requests.length, 1);
  assert.equal(ui.requests[0].body.text, "First line\nSecond line\nThird line");
});

test("health check leaves the draft intact and unified mode requires explicit model selection", async () => {
  const ui = browserFixture();
  vm.runInContext(`
    applySystemStatus({
      configured_providers: {}, explicit_model_selection: true,
      live_chat_enabled: true,
      live_chat_profiles: [{profile_key: "cloud", provider: "openai", model: "fixture-model"}],
      local_models: [{model: "candidate-tag", candidate: true, state: "installed_unqualified"}],
    });
  `, ui.context);
  assert.equal(ui.element("provider").value, "");
  assert.equal(ui.element("local-models").hidden, false);
  ui.element("message").value = "Keep this draft";
  ui.element("mode").value = "conversation";
  ui.element("mode").dispatch("change");
  assert.equal(ui.element("send").disabled, true);
  assert.match(ui.element("mode-description").textContent, /without starting actions/);
  ui.element("system-health").dispatch("click");
  await ui.flush();
  assert.deepEqual(ui.requests[0].body, {
    text: "/task system_health", expected_revision: 1, mode: "auto",
  });
  assert.equal(ui.element("message").value, "Keep this draft");
});

test("unqualified provider stays visible with an explanation and Send disabled", () => {
  const ui = browserFixture();
  vm.runInContext(`
    applySystemStatus({configured_providers: {},
      local_provider_requested: true, local_chat_enabled: false,
      local_models: [{model: "installed-tag", candidate: false, state: "installed_unqualified"}],
    });
  `, ui.context);
  ui.element("message").value = "A message";
  ui.element("message").dispatch("input");
  assert.equal(ui.element("provider-field").hidden, false);
  assert.equal(ui.element("send").disabled, true);
  assert.match(ui.element("provider-help").textContent, /requires approved runtime qualification/);
  const [group] = ui.element("provider").children.filter((item) => item.label === "Local");
  assert.equal(group.children[0].disabled, true);
  assert.match(group.children[0].textContent, /installed-tag/);
  assert.equal(ui.element("system-health").disabled, false);
});

test("completed responses can be copied as plain text after an explicit click", async () => {
  const ui = browserFixture();
  vm.runInContext(`
    bubble("assistant", "<script>ordinary text</script>", "complete", "ollama · fixture-model");
    bubble("assistant", "partial", "interrupted");
  `, ui.context);
  const [complete, interrupted] = ui.element("transcript").children;
  assert.equal(interrupted.children.length, 2);
  assert.deepEqual(ui.copies, []);
  complete.children[2].dispatch("click");
  await ui.flush();
  assert.deepEqual(ui.copies, ["<script>ordinary text</script>"]);
});

test("spoken replies start from a saved turn and stop in their own scope", async () => {
  const ui = browserFixture();
  ui.element("voice-spoken").checked = true;
  await vm.runInContext('playReply("chat", "saved-turn")', ui.context);
  assert.equal(ui.requests[0].body.turn_id, "saved-turn");
  assert.equal(ui.element("voice-stop").hidden, false);
  ui.element("voice-stop").dispatch("click");
  await ui.flush();
  assert.equal(ui.requests.at(-1).body.action, "stop_speaking");
  assert.equal(ui.element("voice-stop").hidden, true);
});

test("disabled voice cannot initiate a capture and reports accurate capability states", async () => {
  const ui = browserFixture();
  for (const [state, expectedText] of [
    ["disabled_by_config", "disabled by configuration"],
    ["missing_dependency", "Missing: comtypes"],
    ["artifacts_not_enrolled", "Unenrolled: whisper.cpp"],
    ["pending_hardware_qualification", "VOICE-02 hardware qualification"],
    ["agent_unavailable", "unavailable or quarantined"],
    ["ready_qualified", "qualified and authorized"],
  ]) {
    vm.runInContext(
      `applyVoiceAvailability({mode: "disabled", state: "${state}", reason: "", missing_dependencies: ["comtypes"], unenrolled_artifacts: ["whisper.cpp"]}); controls();`,
      ui.context,
    );
    assert.equal(ui.element("voice-mic").disabled, true);
    assert.equal(ui.element("voice-spoken").disabled, true);
    assert.ok(ui.element("voice-status").textContent.toLowerCase().includes(expectedText.toLowerCase()));
  }
  vm.runInContext('voiceMode = "synthetic"; voiceState = "ready_synthetic";', ui.context);
  vm.runInContext(
    'window.location.origin = "http://wrong.example"; applyVoiceAvailability({mode: "synthetic", state: "ready_synthetic"}); controls();',
    ui.context,
  );
  assert.equal(ui.element("voice-mic").disabled, true);
  assert.equal(ui.element("voice-status").textContent.includes("unsupported"), true);
  ui.element("voice-mic").dispatch("pointerdown", {button: 0, pointerId: 1});
  await ui.flush();
  assert.equal(ui.requests.length, 0);
});

test("direct local evaluation profile renders evaluation-only label and submits without cloud consent", async () => {
  const ui = browserFixture();
  vm.runInContext(`
    applySystemStatus({
      configured_providers: {direct: true},
      local_provider_requested: true,
      local_chat_enabled: true,
      local_chat_profiles: [{
        profile_key: "direct-qwen2.5-1.5b-instruct-q4_K_M",
        provider: "direct",
        model: "qwen2.5:1.5b-instruct-q4_K_M",
        evaluation_only: true,
      }],
      local_models: [{model: "qwen2.5:1.5b-instruct-q4_K_M", candidate: false, state: "evaluation_ready"}],
    });
  `, ui.context);
  assert.equal(ui.element("consent-row").hidden, true);
  assert.match(ui.element("model").textContent, /Local evaluation \(unqualified\)/);
  const [group] = ui.element("provider").children.filter((item) => item.label === "Local");
  assert.match(group.children[0].textContent, /evaluation only/);
  const statusItems = ui.element("local-model-status").children.map((item) => item.textContent);
  assert.ok(statusItems.some((line) => line.includes("Evaluation ready")));
  ui.element("message").value = "Direct LPAC test prompt";
  ui.element("message").dispatch("input");
  assert.equal(ui.element("send").disabled, false);
  ui.element("composer").requestSubmit();
  await ui.flush();
  const submitted = ui.requests.find(({route}) => route.endsWith("/messages"));
  assert.equal(submitted.body.provider_profile, "direct-qwen2.5-1.5b-instruct-q4_K_M");
  assert.equal(submitted.body.consent_id, undefined);
});

test("input-only local voice keeps microphone enabled while playback stays disabled", () => {
  const ui = browserFixture();
  ui.element("voice-spoken").checked = true;
  vm.runInContext(`
    applyVoiceAvailability({
      mode: "local",
      state: "ready_qualified",
      input_enabled: true,
      playback_enabled: false,
      input_state: "ready_qualified",
      playback_state: "disabled_by_config",
      reason: "Local voice input is ready. Playback is disabled.",
    });
    controls();
  `, ui.context);
  assert.equal(ui.element("voice-mic").disabled, false);
  assert.equal(ui.element("voice-spoken").disabled, true);
  assert.equal(ui.element("voice-spoken").checked, false);
  assert.match(ui.element("voice-status").textContent, /input is ready/i);
});

test("direct unified mode recovers cleanly after Stop Generation and never renders Ollama error for direct statuses", async () => {
  const ui = browserFixture();
  let revision = 1;
  let activeTurn = null;
  const sentPrompts = [];

  vm.runInContext(`
    applySystemStatus({
      configured_providers: {direct: true},
      explicit_model_selection: true,
      local_provider_requested: true,
      local_chat_enabled: true,
      local_chat_profiles: [{
        profile_key: "direct-qwen3-0.6b-q4_K_M",
        provider: "direct",
        model: "qwen3:0.6b-q4_K_M",
        evaluation_only: true,
      }],
      local_models: [{model: "qwen3:0.6b-q4_K_M", candidate: true, state: "evaluation_ready"}],
    });
    ui.provider.value = "direct-qwen3-0.6b-q4_K_M";
    controls();
  `, ui.context);

  // Check statusText mappings directly: all direct_* keys exist and none contain "Ollama".
  const directCheck = vm.runInContext(`
    Object.entries(statusText).filter(([k]) => k.startsWith("direct_"))
  `, ui.context);
  assert.ok(directCheck.length >= 8);
  for (const [key, msg] of directCheck) {
    assert.equal(/ollama/i.test(msg), false, `${key} mentioned Ollama`);
  }

  // Simulate stop followed by two subsequent submits cleanly unlocking composer.
  ui.context.fetch = async (url, options = {}) => {
    const route = url.pathname;
    const body = options.body ? JSON.parse(options.body) : null;
    if (route === "/api/v1/conversations/chat") {
      return {
        ok: true,
        status: 200,
        json: async () => ({
          id: "chat",
          title: "Recovery",
          revision,
          messages: [],
          active_turn: activeTurn,
        }),
      };
    }
    if (route.endsWith("/messages")) {
      sentPrompts.push(body.text);
      revision += 1;
      const state = sentPrompts.length === 1 ? "QUEUED" : "COMPLETED";
      activeTurn = state === "QUEUED" ? {turn_id: "turn-1", state: "QUEUED", events_path: "/events/1"} : null;
      return {
        ok: true,
        status: 202,
        json: async () => ({
          turn_id: `turn-${sentPrompts.length}`,
          conversation_revision: revision,
          state,
          events_path: `/events/${sentPrompts.length}`,
        }),
      };
    }
    if (route.endsWith("/stop")) {
      revision += 1;
      activeTurn = null;
      return {
        ok: true,
        status: 202,
        json: async () => ({turn_id: body.turn_id, state: "INTERRUPTED", conversation_revision: revision}),
      };
    }
    throw Error("Unexpected route: " + route);
  };

  ui.element("message").value = "First prompt to stop";
  ui.element("message").dispatch("input");
  ui.element("composer").requestSubmit();
  await ui.flush();
  assert.equal(ui.element("stop").hidden, false);

  // Rapid consecutive clicks on Stop trigger only one in-flight stop and unlock composer afterwards.
  ui.element("stop").dispatch("click");
  ui.element("stop").dispatch("click");
  await ui.flush();
  await ui.flush();
  assert.equal(ui.element("stop").hidden, true);
  assert.equal(ui.element("send").disabled, true);
  assert.equal(ui.element("notice").textContent, "Generation stopped.");

  // Send two follow-up prompts cleanly after Stop.
  for (const nextPrompt of ["Follow-up 1", "Follow-up 2"]) {
    ui.element("message").value = nextPrompt;
    ui.element("message").dispatch("input");
    assert.equal(ui.element("send").disabled, false);
    ui.element("composer").requestSubmit();
    await ui.flush();
  }
  assert.deepEqual(sentPrompts, ["First prompt to stop", "Follow-up 1", "Follow-up 2"]);
});

test("workflow mode switching, budget summary, Tavily consent gating and safe citations", async () => {
  const ui = browserFixture();
  vm.runInContext(`
    applySystemStatus({
      configured_providers: {mock: true},
      settled_micro_usd: 965,
      held_micro_usd: 0,
      available_micro_usd: 26999035,
      ceiling_micro_usd: 27000000,
      safety_reserve_micro_usd: 3000000,
      stop_active: false,
      stop_generation: 2,
      workspace_retrieval_enabled: true,
      public_research_configured: true,
    });
  `, ui.context);
  assert.match(ui.element("budget-summary").textContent, /\$0\.000965/);
  assert.match(ui.element("budget-summary").textContent, /\$26\.999035 \/ \$27\.00/);
  assert.match(ui.element("budget-summary").textContent, /Reserve \$3\.00/);
  assert.equal(ui.element("stop-banner").hidden, true);
  assert.equal(ui.element("emergency-reset").hidden, true);

  // Switch to workspace retrieval mode.
  ui.element("interaction-mode").value = "workspace";
  ui.element("interaction-mode").dispatch("change");
  assert.equal(ui.element("workspace-panel").hidden, false);
  assert.equal(ui.element("research-panel").hidden, true);
  ui.element("message").value = "WAL mode";
  ui.element("message").dispatch("input");
  assert.equal(ui.element("send").disabled, false);

  // Switch to public research mode: unverified Tavily blocks consent and Send.
  ui.element("interaction-mode").value = "research";
  ui.element("interaction-mode").dispatch("change");
  ui.element("research-origins").value = "https://docs.python.org, https://peps.python.org";
  ui.element("message").value = "PEP 695";
  ui.element("message").dispatch("input");
  assert.equal(ui.element("research-consent").disabled, true);
  assert.equal(ui.element("send").disabled, true);

  // Once free tier verified, consent must be explicitly checked to enable Send.
  vm.runInContext(`
    tavilyAccount = {
      verified: true, plan: "Researcher", plan_usage: 5, plan_limit: 1000,
      remaining_credits: 995, paygo_usage: 0, paygo_limit: 0, free_tier_eligible: true,
    };
    updateTavilySummary();
    controls();
  `, ui.context);
  assert.match(ui.element("tavily-summary").textContent, /Researcher.*995 remaining.*PAYG off/);
  assert.equal(ui.element("research-consent").disabled, false);
  assert.equal(ui.element("send").disabled, true);
  ui.element("research-consent").checked = true;
  ui.element("research-consent").dispatch("change");
  assert.equal(ui.element("send").disabled, false);

  // Editing query revokes consent immediately.
  ui.element("message").value = "PEP 695 edited";
  ui.element("message").dispatch("input");
  assert.equal(ui.element("research-consent").checked, false);
  assert.equal(ui.element("send").disabled, true);

  // Safe citations: only https:// gets a hyperlink; javascript: stays plain text.
  vm.runInContext(`
    renderCitations([
      {citation_id: "src-1", trust: "external_search", origin: "https://docs.python.org/3/", excerpt: "<img src=x>", content_sha256: "abcdef0123456789"},
      {citation_id: "src-2", trust: "external_search", origin: "javascript:alert(1)", excerpt: "blocked", content_sha256: "1234567890abcdef"},
    ], []);
  `, ui.context);
  assert.equal(ui.element("sources-panel").hidden, false);
  assert.equal(ui.element("sources-list").children.length, 2);
  assert.equal(ui.element("sources-list").children[0].children[1].textContent, "https://docs.python.org/3/");
  assert.equal(ui.element("sources-list").children[1].children[1].textContent, "javascript:alert(1)");

  // Emergency Stop active disables Send and shows explicit Reset Stop button.
  vm.runInContext(`
    applySystemStatus({
      configured_providers: {mock: true},
      settled_micro_usd: 965, held_micro_usd: 0, available_micro_usd: 26999035,
      stop_active: true, stop_generation: 3,
      workspace_retrieval_enabled: true, public_research_configured: true,
    });
  `, ui.context);
  assert.equal(ui.element("stop-banner").hidden, false);
  assert.equal(ui.element("emergency-reset").hidden, false);
  assert.equal(ui.element("emergency-stop").disabled, true);
  assert.equal(ui.element("send").disabled, true);
});

test("safe DOM markdown formatting renders bold, code, lists without XSS", () => {
  const ui = browserFixture();
  const container = surface();
  ui.context.testContainer = container;
  vm.runInContext(`
    renderFormattedText(
      testContainer,
      "Intro **PEP 695** with \`def max[T]\`\\n\\n- First **item**\\n- <img src=x onerror=alert(1)>\\n\\n\`\`\`\\nclass Stack[T]: pass\\n\`\`\`"
    );
  `, ui.context);
  // Expect <p>, <ul>, <pre>
  assert.equal(container.children.length, 3);
  assert.equal(container.children[0].children.some((n) => n.textContent === "PEP 695"), true);
  assert.equal(container.children[0].children.some((n) => n.textContent === "def max[T]"), true);
  assert.equal(container.children[1].children.length, 2);
  // Raw HTML tag stays plain text, never an element.
  const secondLiText = container.children[1].children[1].children.map((n) => n.textContent).join("");
  assert.equal(secondLiText, "<img src=x onerror=alert(1)>");
  assert.equal(container.children[2].children[0].textContent, "class Stack[T]: pass");
});

test("grounded synthesis panel enforces separate cloud consent and revokes on edits", () => {
  const ui = browserFixture();
  vm.runInContext(`
    liveChatEnabled = true;
    liveProfiles = [{
      profile_key: "deepseek-flash-nonthinking-2026-12",
      provider: "deepseek", model: "deepseek-flash",
      label: "DeepSeek · deepseek-flash",
      max_reservation_micro_usd: 1229
    }];
    renderCitations(
      [{
        citation_id: "src-1",
        trust: "external_public_browser",
        origin: "https://peps.python.org/pep-0695/",
        source_url: "https://peps.python.org/pep-0695/",
        excerpt: "PEP 695 defines def max[T](args: Iterable[T]) -> T in Python 3.12.",
        preview: "PEP 695 defines def max[T](args: Iterable[T]) -> T in Python 3.12.",
        content_sha256: "abcdef0123456789abcdef0123456789abcdef0123456789abcdef0123456789",
        excerpt_sha256: "1234567890abcdef1234567890abcdef1234567890abcdef1234567890abcdef"
      }],
      [],
      {evidenceId: "ev-1", conversationId: "chat", query: "PEP 695 syntax"}
    );
  `, ui.context);
  assert.equal(ui.element("synthesis-panel").hidden, false);
  assert.equal(ui.element("synthesis-consent-row").hidden, false);
  assert.equal(ui.element("synthesis-submit").disabled, true);
  assert.match(ui.element("synthesis-consent-text").textContent, /DeepSeek \(deepseek-flash\)/);
  assert.match(ui.element("synthesis-consent-text").textContent, /src-1/);

  ui.element("synthesis-consent").checked = true;
  ui.element("synthesis-consent").dispatch("change");
  assert.equal(ui.element("synthesis-submit").disabled, false);

  // Editing question immediately revokes synthesis consent.
  ui.element("synthesis-question").value = "Changed question";
  ui.element("synthesis-question").dispatch("input");
  assert.equal(ui.element("synthesis-consent").checked, false);
  assert.equal(ui.element("synthesis-submit").disabled, true);

  // Switching to offline mock hides cloud consent and enables Generate directly.
  ui.element("synthesis-provider").value = "mock";
  ui.element("synthesis-provider").dispatch("change");
  assert.equal(ui.element("synthesis-consent-row").hidden, true);
  assert.equal(ui.element("synthesis-submit").disabled, false);
});

test("pairing form marks ready and enables controls only on canonical origin", () => {
  function runWithOrigin(pageOrigin) {
    const elements = new Map();
    const attrs = new Map();
    const element = (id) => {
      if (!elements.has(id)) {
        const s = surface();
        s.disabled = id === "code" || id === "pair-submit";
        s.setAttribute = (k, v) => attrs.set(`${id}:${k}`, v);
        elements.set(id, s);
      }
      return elements.get(id);
    };
    const document = {...surface(), hidden: false, getElementById: element, createElement: surface};
    const window = {...surface(), location: {origin: pageOrigin}};
    const ctx = vm.createContext({
      window, document, URL, Headers, crypto: {randomUUID},
      navigator: {clipboard: {async writeText() {}}},
      setTimeout() { return 1; }, clearTimeout() {},
      async fetch() { throw Error("no fetch expected"); },
    });
    vm.runInContext(script, ctx);
    return {element, attrs};
  }

  const canonical = runWithOrigin(origin);
  assert.equal(canonical.attrs.get("pair-form:data-ready"), "true");
  assert.equal(canonical.element("code").disabled, false);
  assert.equal(canonical.element("pair-submit").disabled, false);
  assert.equal(canonical.element("pair-form").hidden, false);

  const nonCanonical = runWithOrigin("http://localhost:8000");
  assert.equal(nonCanonical.attrs.get("pair-form:data-ready"), "true");
  assert.equal(nonCanonical.element("code").disabled, true);
  assert.equal(nonCanonical.element("pair-submit").disabled, true);
  assert.equal(nonCanonical.element("pair-form").hidden, true);
});
