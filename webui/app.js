"use strict";

const KEY_STORAGE = "euiccbridge_api_key";
const DEVICE_STORAGE = "euiccbridge_selected_device";

let apiKey = localStorage.getItem(KEY_STORAGE) || "";
let devices = [];
let selectedDevice = localStorage.getItem(DEVICE_STORAGE) || "";

// ---- API wrapper ----------------------------------------------------

async function api(path, options = {}) {
  const headers = Object.assign({}, options.headers, { Authorization: `Bearer ${apiKey}` });
  if (options.body && !headers["Content-Type"]) headers["Content-Type"] = "application/json";
  const response = await fetch(`/api${path}`, Object.assign({}, options, { headers }));
  if (response.status === 401) {
    apiKey = "";
    localStorage.removeItem(KEY_STORAGE);
    promptForKey();
    throw new Error("unauthorized -- API key cleared, please re-enter it");
  }
  const body = await response.json();
  return { status: response.status, body };
}

function post(path, jsonBody) {
  return api(path, { method: "POST", body: JSON.stringify(jsonBody || {}) });
}

function withDevice(path) {
  if (!selectedDevice) return path;
  const sep = path.includes("?") ? "&" : "?";
  return `${path}${sep}device=${encodeURIComponent(selectedDevice)}`;
}

// ---- API key prompt ---------------------------------------------------

function promptForKey() {
  document.getElementById("key-modal").classList.remove("hidden");
}

function submitKey() {
  const input = document.getElementById("key-input");
  const value = input.value.trim();
  if (!value) return;
  apiKey = value;
  localStorage.setItem(KEY_STORAGE, value);
  document.getElementById("key-modal").classList.add("hidden");
  input.value = "";
  boot();
}

// ---- Device selector ----------------------------------------------------

async function loadDevices() {
  const { body } = await api("/devices");
  devices = body.devices || [];
  const select = document.getElementById("device-select");
  select.innerHTML = "";
  const anyOpt = document.createElement("option");
  anyOpt.value = "";
  anyOpt.textContent = devices.length > 1 ? "(select a device)" : "(auto)";
  select.appendChild(anyOpt);
  for (const d of devices) {
    const opt = document.createElement("option");
    opt.value = d.label;
    opt.textContent = `${d.label}${d.serial ? " (" + d.serial + ")" : ""}`;
    select.appendChild(opt);
  }
  if (selectedDevice && devices.some((d) => d.label === selectedDevice)) {
    select.value = selectedDevice;
  } else {
    selectedDevice = "";
  }
}

function onDeviceChange() {
  selectedDevice = document.getElementById("device-select").value;
  localStorage.setItem(DEVICE_STORAGE, selectedDevice);
  renderCurrentTab();
}

// ---- Tabs ----------------------------------------------------

const TABS = ["status", "sms", "esim", "diagnostics"];

function currentTab() {
  const hash = location.hash.replace("#", "");
  return TABS.includes(hash) ? hash : "status";
}

function renderCurrentTab() {
  for (const tab of TABS) {
    document.getElementById(`tab-${tab}`).classList.toggle("hidden", tab !== currentTab());
    document.getElementById(`nav-${tab}`).classList.toggle("active", tab === currentTab());
  }
  const renderers = { status: renderStatus, sms: renderSms, esim: renderEsim, diagnostics: renderDiagnostics };
  renderers[currentTab()]();
}

window.addEventListener("hashchange", renderCurrentTab);

// ---- Status tab ----------------------------------------------------

async function renderStatus() {
  const el = document.getElementById("status-content");
  el.textContent = "Loading...";
  try {
    const targets = selectedDevice ? [selectedDevice] : devices.length ? devices.map((d) => d.label) : [""];
    const parts = [];
    for (const label of targets) {
      const path = label ? `/device/status?device=${encodeURIComponent(label)}` : "/device/status";
      const { body } = await api(path);
      parts.push(`<h3>${label || "device"}</h3><pre>${escapeHtml(JSON.stringify(body, null, 2))}</pre>`);
    }
    el.innerHTML = parts.join("") || "<p>No devices found.</p>";
  } catch (err) {
    el.textContent = `Error: ${err.message}`;
  }
}

// ---- SMS tab ----------------------------------------------------
// Default: read local SQLite only (sync=false). Modem access is explicit
// via "Sync from modem" so opening the SMS tab never contends with eSIM.

let smsReveal = false;
let smsSinceId = null;

async function renderSms() {
  renderAllowlist();
  const listEl = document.getElementById("sms-list");
  listEl.textContent = "Loading...";
  try {
    // DB-only: no device lock, no AT/QMI. Background entrypoint sync still
    // fills the store; this path only displays what is already stored.
    let path = withDevice("/sms?sync=false");
    path += smsReveal ? "&reveal=true" : "&reveal=false";
    if (smsSinceId != null) path += `&since_id=${smsSinceId}`;
    const { body } = await api(path);
    const messages = body.messages || [];
    if (messages.length) smsSinceId = Math.max(...messages.map((m) => m.id), smsSinceId || 0);
    listEl.innerHTML = messages.length
      ? messages
          .map(
            (m) => `<div class="sms-row"><span class="sms-meta">#${m.id} ${m.direction} ${m.timestamp || ""} ${
              m.device_label || ""
            }</span><span class="sms-num">${escapeHtml(m.number)}</span><div class="sms-text">${escapeHtml(m.text)}</div></div>`
          )
          .join("")
      : "<p>No messages in local store. Click <b>Sync from modem</b> to pull.</p>";
  } catch (err) {
    listEl.textContent = `Error: ${err.message}`;
  }
}

function toggleSmsReveal() {
  smsReveal = document.getElementById("sms-reveal").checked;
  renderSms();
}

async function syncSmsFromModem() {
  const statusEl = document.getElementById("sms-sync-status");
  const btn = document.getElementById("sms-sync-btn");
  statusEl.textContent = "Syncing from modem...";
  btn.disabled = true;
  try {
    const { body } = await post(withDevice("/sms/sync"), {});
    statusEl.textContent = body.skipped
      ? `Skipped: ${body.reason || "device busy"} (retry shortly)`
      : JSON.stringify(body);
    await renderSms();
  } catch (err) {
    statusEl.textContent = `Sync error: ${err.message}`;
  } finally {
    btn.disabled = false;
  }
}

async function sendSms() {
  const number = document.getElementById("sms-to").value.trim();
  const text = document.getElementById("sms-text").value;
  const confirmSend = document.getElementById("sms-confirm").checked;
  const resultEl = document.getElementById("sms-send-result");
  if (!number || !text) {
    resultEl.textContent = "Number and text are required.";
    return;
  }
  if (!confirmSend) {
    resultEl.textContent = "Check \"confirm\" to actually send.";
    return;
  }
  resultEl.textContent = "Sending...";
  const { body } = await post(withDevice("/sms/send"), { number, text, confirm: true });
  resultEl.textContent = JSON.stringify(body);
  if (body.ok) {
    document.getElementById("sms-text").value = "";
    document.getElementById("sms-confirm").checked = false;
    // Re-read DB only; send already wrote the outbound row if stored.
    renderSms();
  }
}

async function renderAllowlist() {
  const el = document.getElementById("allowlist-content");
  const { body } = await api("/sms/allowlist");
  const numbers = body.sms_allowed_numbers || [];
  el.innerHTML = numbers.length
    ? numbers
        .map((n) => `<span class="chip">${escapeHtml(n)} <button data-num="${escapeHtml(n)}" class="remove-allowlist">x</button></span>`)
        .join("")
    : "<p>No numbers allowlisted.</p>";
  el.querySelectorAll(".remove-allowlist").forEach((btn) =>
    btn.addEventListener("click", async () => {
      await post("/sms/allowlist/remove", { number: btn.dataset.num });
      renderAllowlist();
    })
  );
}

async function addAllowlistNumber() {
  const input = document.getElementById("allowlist-input");
  const number = input.value.trim();
  if (!number) return;
  await post("/sms/allowlist/add", { number });
  input.value = "";
  renderAllowlist();
}

// ---- eSIM tab ----------------------------------------------------

let esimReveal = false;

function showRecoveryPanel(body) {
  const el = document.getElementById("esim-recovery");
  if (!el) return;
  const recovery = body && body.recovery;
  if (!recovery || recovery.suggested !== "cfun_reset") {
    el.classList.add("hidden");
    el.innerHTML = "";
    return;
  }
  el.classList.remove("hidden");
  el.innerHTML = `
    <p><b>Suggested recovery:</b> ${escapeHtml(recovery.hint || "CFUN radio reset")}</p>
    <p class="note">CLI: <code>${escapeHtml(recovery.cli || "")}</code></p>
    <button id="esim-cfun-btn" class="danger">Run CFUN radio reset now</button>
  `;
  const btn = document.getElementById("esim-cfun-btn");
  if (btn) btn.addEventListener("click", () => runCfunReset("esim-recovery"));
}

async function renderEsim() {
  const infoEl = document.getElementById("esim-info");
  const profilesEl = document.getElementById("esim-profiles");
  infoEl.textContent = "Loading...";
  profilesEl.textContent = "Loading...";
  showRecoveryPanel(null);
  try {
    const revealParam = esimReveal ? "reveal=true" : "reveal=false";
    const { body: info } = await api(withDevice(`/esim/info?${revealParam}`));
    infoEl.innerHTML = `<pre>${escapeHtml(JSON.stringify(info, null, 2))}</pre>`;
    if (info && info.ok === false) showRecoveryPanel(info);

    const { body: list } = await api(withDevice(`/esim/profiles?${revealParam}`));
    if (list && list.ok === false) {
      showRecoveryPanel(list);
      profilesEl.innerHTML = `<pre>${escapeHtml(JSON.stringify(list, null, 2))}</pre>`;
      return;
    }
    const profiles = list.profiles || [];
    profilesEl.innerHTML = profiles.length
      ? profiles
          .map(
            (p) => `<div class="esim-row">
        <div><b>${escapeHtml(p.iccid || "")}</b> ${
              (p.state === "enabled" || p.enabled) ? "(enabled)" : ""
            } ${escapeHtml(p.provider || p.provider_name || "")}</div>
        <div class="esim-actions">
          <button data-action="enable" data-iccid="${escapeHtml(p.iccid)}">Enable</button>
          <button data-action="disable" data-iccid="${escapeHtml(p.iccid)}">Disable</button>
          <button data-action="switch" data-iccid="${escapeHtml(p.iccid)}">Switch</button>
          <button data-action="delete" data-iccid="${escapeHtml(p.iccid)}" class="danger">Delete</button>
        </div>
      </div>`
          )
          .join("")
      : "<p>No profiles.</p>";
    profilesEl.querySelectorAll("button[data-action]").forEach((btn) => btn.addEventListener("click", onEsimAction));
  } catch (err) {
    infoEl.textContent = `Error: ${err.message}`;
  }
}

function toggleEsimReveal() {
  esimReveal = document.getElementById("esim-reveal").checked;
  renderEsim();
}

async function onEsimAction(ev) {
  const action = ev.target.dataset.action;
  const iccid = ev.target.dataset.iccid;
  if (!confirm(`${action} profile ${iccid}?`)) return;
  const body = { iccid, confirm: true };
  if (action === "delete" && confirm("Also force-delete even if this is the active profile?")) {
    body.force = true;
  }
  const { body: result } = await post(withDevice(`/esim/${action}`), body);
  if (result && result.ok === false) showRecoveryPanel(result);
  alert(JSON.stringify(result));
  renderEsim();
}

async function downloadEsim() {
  const code = document.getElementById("esim-activation-code").value.trim();
  const resultEl = document.getElementById("esim-download-result");
  if (!code) return;
  resultEl.textContent = "Downloading -- this can take several minutes, please wait...";
  const { body } = await post(withDevice("/esim/download"), { activation_code: code, confirm: true });
  resultEl.textContent = JSON.stringify(body);
  if (body && body.ok === false) showRecoveryPanel(body);
  if (body.ok) {
    document.getElementById("esim-activation-code").value = "";
    renderEsim();
  }
}

// ---- Diagnostics tab ----------------------------------------------------

async function runDoctor() {
  const el = document.getElementById("doctor-result");
  el.textContent = "Running...";
  const { body } = await api(withDevice("/doctor"));
  el.textContent = JSON.stringify(body, null, 2);
}

async function runDataDiagnose() {
  const apn = document.getElementById("diagnose-apn").value.trim();
  const el = document.getElementById("diagnose-result");
  el.textContent = "Running...";
  let path = withDevice("/data/diagnose");
  if (apn) path += (path.includes("?") ? "&" : "?") + `apn=${encodeURIComponent(apn)}`;
  const { body } = await api(path);
  el.textContent = JSON.stringify(body, null, 2);
}

async function runConnectivityTest() {
  const iface = document.getElementById("connectivity-interface").value.trim();
  const el = document.getElementById("connectivity-result");
  if (!iface) {
    el.textContent = "Interface name required.";
    return;
  }
  el.textContent = "Testing...";
  const { body } = await post("/data/test-connectivity", { interface: iface });
  el.textContent = JSON.stringify(body, null, 2);
}

async function runCfunReset(resultElId) {
  const elId = resultElId || "cfun-reset-result";
  const el = document.getElementById(elId);
  if (
    !confirm(
      "Soft-reset radio (AT+CFUN 0→1) on the selected device?\n\nThis drops cellular briefly. Only use when eSIM hits QMI Internal / voltage-mismatch style errors."
    )
  ) {
    return;
  }
  if (el) el.textContent = "Running CFUN reset...";
  try {
    const { body } = await post(withDevice("/modem/cfun-reset"), { confirm: true });
    if (el) el.textContent = JSON.stringify(body, null, 2);
    else alert(JSON.stringify(body));
    if (body && body.ok && currentTab() === "esim") {
      setTimeout(renderEsim, 2000);
    }
  } catch (err) {
    if (el) el.textContent = `Error: ${err.message}`;
    else alert(err.message);
  }
}

function renderDiagnostics() {
  // Buttons trigger their own fetches; nothing to pre-render.
}

// ---- Utilities ----------------------------------------------------

function escapeHtml(value) {
  if (value == null) return "";
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

// ---- Boot ----------------------------------------------------

async function boot() {
  if (!apiKey) {
    promptForKey();
    return;
  }
  try {
    await loadDevices();
  } catch (err) {
    console.error(err);
  }
  renderCurrentTab();
}

document.addEventListener("DOMContentLoaded", () => {
  document.getElementById("device-select").addEventListener("change", onDeviceChange);
  document.getElementById("key-submit").addEventListener("click", submitKey);
  document.getElementById("key-input").addEventListener("keydown", (e) => {
    if (e.key === "Enter") submitKey();
  });
  document.getElementById("status-refresh-btn").addEventListener("click", renderStatus);
  document.getElementById("sms-reveal").addEventListener("change", toggleSmsReveal);
  document.getElementById("sms-send-btn").addEventListener("click", sendSms);
  document.getElementById("sms-refresh-btn").addEventListener("click", renderSms);
  document.getElementById("sms-sync-btn").addEventListener("click", syncSmsFromModem);
  document.getElementById("allowlist-add-btn").addEventListener("click", addAllowlistNumber);
  document.getElementById("esim-reveal").addEventListener("change", toggleEsimReveal);
  document.getElementById("esim-download-btn").addEventListener("click", downloadEsim);
  document.getElementById("esim-refresh-btn").addEventListener("click", renderEsim);
  document.getElementById("doctor-btn").addEventListener("click", runDoctor);
  document.getElementById("diagnose-btn").addEventListener("click", runDataDiagnose);
  document.getElementById("connectivity-btn").addEventListener("click", runConnectivityTest);
  document.getElementById("cfun-reset-btn").addEventListener("click", () => runCfunReset("cfun-reset-result"));
  boot();
});
