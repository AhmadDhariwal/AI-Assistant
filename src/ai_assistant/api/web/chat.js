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
  updates: element("updates"),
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

if (window.location.origin !== canonicalOrigin) {
  pairingForm.hidden = true;
  element("canonical-origin").hidden = false;
  ui.connection.textContent = "Open the pairing address";
}

function notice(message) { ui.notice.textContent = message; }
function hasDraft() { return ui.input.value.trim().length > 0; }
function canCompose() {
  return Boolean(bearer) && !initializing && !switching && !posting && !detail?.active_turn;
}
function controls() {
  ui.input.disabled = !bearer || initializing || switching || posting;
  ui.send.disabled = !canCompose() || !hasDraft();
  ui.newChat.disabled = !bearer || initializing || creatingChat || posting;
  ui.stop.hidden = !detail?.active_turn;
  ui.stop.disabled = !bearer || stopping || detail?.active_turn?.state === "STOP_REQUESTED";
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
  bearer = null;
  selected = null;
  detail = null;
  initializing = false;
  switching = false;
  creatingChat = false;
  posting = false;
  stopping = false;
  pendingMessage = null;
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
function bubble(role, text, disposition = "complete") {
  const item = document.createElement("article");
  item.className = role === "user" ? "user" : "assistant";
  const name = role === "user" ? "You" : role === "status" ? "Status" : "Assistant";
  item.append(textNode("strong", disposition === "interrupted" ? name + " · interrupted" : name));
  const content = textNode("p", text);
  item.append(content);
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
      bubble(message.role, message.content, message.disposition);
      if (message.provider) ui.model.textContent = [message.provider, message.model]
        .filter(Boolean).join(" · ");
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
  const ticket = ++selecting;
  disconnectStream();
  selected = id;
  detail = null;
  pendingMessage = null;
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
function subscribe(turn) {
  disconnectStream();
  const controller = new AbortController();
  stream = controller;
  const id = selected;
  let cursor = null;
  let output = null;
  let terminal = false;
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
            output ??= bubble("assistant", "");
            output.textContent += payload.text;
          }
          if (payload.status === "stop_requested") stopped = true;
          if (payload.status && statusText[payload.status]) notice(statusText[payload.status]);
          if (event.event === "approval_required" || payload.task_id) {
            refreshActivity(payload.task_id).catch(reportError);
          }
          if (event.event === "done" || event.event === "error") terminal = true;
        });
        if (controller.signal.aborted || selected !== id) return;
        if (terminal) {
          await refresh(id);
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
    ui.model.textContent = status.configured_providers.mock ? "Offline fixture" : "Offline · no active model";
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
ui.input.addEventListener("input", controls);
ui.input.addEventListener("keydown", (event) => {
  if (
    event.key === "Enter" &&
    !event.shiftKey &&
    !event.isComposing &&
    !event.ctrlKey &&
    !event.altKey &&
    !event.metaKey
  ) {
    event.preventDefault();
    if (!ui.send.disabled) element("composer").requestSubmit();
  }
});
element("composer").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!canCompose() || !hasDraft()) return;
  const text = ui.input.value;
  const mode = ui.mode.value;
  posting = true;
  controls();
  try {
    if (!detail) {
      const chat = await post("/api/v1/conversations", {});
      await selectChat(chat.id);
      if (!detail) return;
    }
    const id = selected;
    if (!pendingMessage || pendingMessage.id !== id || pendingMessage.body.text !== text
        || pendingMessage.body.mode !== mode) {
      pendingMessage = {id, key: crypto.randomUUID(), body: {text, expected_revision: detail.revision, mode}};
    }
    const pending = pendingMessage;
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
    setTimeout(() => exposeActiveTurn().catch(reportError), 150);
    const turn = await post("/api/v1/conversations/" + encodeURIComponent(id) + "/messages",
      pending.body, {"Idempotency-Key": pending.key});
    pendingMessage = null;
    if (selected === id && bearer) {
      detail = {...detail, revision: turn.conversation_revision};
      if (["COMPLETED", "FAILED", "INTERRUPTED"].includes(turn.state)) detail.active_turn = null;
      ui.input.value = "";
      if (turn.linked_task_id) refreshActivity(turn.linked_task_id).catch(reportError);
      if (turn.state === "COMPLETED") {
        ui.transcript.querySelector(".empty")?.remove();
        bubble("user", text);
        subscribe(turn);
      } else {
        const current = await refresh(id);
        if (current) subscribe(turn);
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
});
ui.stop.addEventListener("click", async () => {
  if (!detail?.active_turn || stopping) return;
  const id = selected;
  const turn = detail.active_turn;
  stopping = true;
  controls();
  try {
    await post("/api/v1/conversations/" + encodeURIComponent(id) + "/stop", {turn_id: turn.turn_id});
    pendingMessage = null;
    if (selected === id && bearer) {
      disconnectStream();
      await refresh(id);
      notice(detail?.active_turn ? "Stopping generation…" : "Generation stopped.");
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
