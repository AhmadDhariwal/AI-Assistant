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
    setAttribute() {}, focus() {}, append() {}, replaceChildren() {},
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
  let timer = 0;
  let phase = "starting";
  const view = () => ({
    lease_id: "fixture-lease", phase,
    quiesced: phase === "cancelled",
    preview: phase === "preview" ? "Original synthetic transcript." : null,
  });

  const context = vm.createContext({
    window, document, URL, Headers, crypto: {randomUUID},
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
    voiceMode = "synthetic";
    voiceState = "ready_synthetic";
    subscribe = () => {};
    controls();
  `, context);

  return {
    document, window, element, requests, context,
    async flush() { await new Promise((resolve) => setImmediate(resolve)); },
    async poll(nextPhase) {
      phase = nextPhase;
      const [id, callback] = timers.entries().next().value;
      timers.delete(id);
      await callback();
    },
  };
}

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
