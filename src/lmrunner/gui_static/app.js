const $ = (id) => document.getElementById(id);
let models = [], running = {}, selected = "", catalog = [];
const views = ["overview", "endpoints", "models", "settings"];

function showView(id) {
  const active = views.includes(id) ? id : "overview";
  for (const view of views) $(view).hidden = view !== active;
  for (const link of document.querySelectorAll("nav a")) {
    if (link.hash === `#${active}`) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
}
window.addEventListener("hashchange", () => showView(location.hash.slice(1)));
for (const link of document.querySelectorAll("nav a")) {
  link.addEventListener("click", () => showView(link.hash.slice(1)));
}
showView(location.hash.slice(1));

function notice(message, error = false) {
  $("notice").textContent = message;
  $("notice").classList.toggle("error", error);
}

async function api(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)
  });
  const result = await response.json();
  if (!response.ok || result.ok === false) throw Error(result.error || result.message || "Action failed");
  return result;
}

async function attempt(action) {
  try { const message = await action(); if (message) notice(message); }
  catch (error) { notice(error.message, true); }
}

function button(label, callback, className = "quiet") {
  const element = document.createElement("button");
  element.textContent = label;
  element.className = className;
  element.type = "button";
  element.addEventListener("click", () => attempt(callback));
  return element;
}

async function action(type, name) {
  const result = await api("/api/action", {action: type, name});
  await refresh();
  return result.message || "Done.";
}

function renderRunning() {
  const area = $("running"), overview = $("overview-running");
  area.replaceChildren();
  overview.replaceChildren();
  const names = Object.keys(running);
  $("count").textContent = String(names.length);
  $("stop-all").disabled = !names.length;
  if (!names.length) {
    const empty = document.createElement("p");
    empty.className = "empty";
    empty.textContent = "No endpoints are running. Start a model from the Models view.";
    area.append(empty);
    const overviewEmpty = document.createElement("p");
    overviewEmpty.className = "empty";
    overviewEmpty.textContent = "No endpoints are running.";
    overview.append(overviewEmpty);
  }
  for (const name of names) {
    const row = document.createElement("div");
    row.className = "model-row";
    const overviewName = document.createElement("strong");
    overviewName.textContent = name;
    const status = document.createElement("small");
    status.textContent = `Running · PID ${running[name]}`;
    row.append(overviewName, status);
    overview.append(row);
    const card = document.createElement("div");
    card.className = "card";
    const title = document.createElement("strong");
    title.textContent = name;
    const pid = document.createElement("small");
    pid.textContent = `● Running · PID ${running[name]}`;
    card.append(title, pid, document.createElement("br"),
      button("Restart", () => action("restart", name)),
      " ", button("Stop", () => action("stop", name), "danger"));
    area.append(card);
  }
}

function renderModels() {
  const area = $("model-list"), picker = $("log-model"), previous = picker.value;
  area.replaceChildren();
  picker.replaceChildren(new Option("Select an endpoint", ""));
  for (const model of models) {
    const name = model.name;
    picker.add(new Option(name, name));
    const row = document.createElement("div");
    row.className = "model-row";
    const info = document.createElement("div"), title = document.createElement("strong");
    title.textContent = name;
    const details = document.createElement("small");
    details.textContent = `${model.port || "—"} · ${model["hf-repo"] || model.model || "No model path"}`;
    info.append(title, details);
    const controls = document.createElement("div");
    controls.append(button("Edit", () => { selectModel(name); }),
      button(running[name] ? "Running" : "Start", () => action("start", name)));
    controls.lastChild.disabled = !!running[name];
    row.append(info, controls);
    area.append(row);
  }
  picker.value = previous;
  if (!models.some((model) => model.name === selected)) {
    selected = "";
    $("editor").hidden = true;
  }
  const autostart = $("autostart"), old = autostart.value;
  autostart.replaceChildren(new Option("None", ""));
  for (const model of models) autostart.add(new Option(model.name, model.name));
  autostart.value = old;
}

function selectModel(name) {
  const model = models.find((entry) => entry.name === name);
  if (!model) return;
  selected = name;
  $("editor").hidden = false;
  $("editor-title").textContent = `Parameters · ${name}`;
  const fields = $("fields");
  fields.replaceChildren();
  for (const [key, value] of Object.entries(model)) {
    if (key === "name") continue;
    const label = document.createElement("label");
    label.textContent = key;
    const input = document.createElement("input");
    input.name = key;
    input.type = key === "api-key" ? "password" : "text";
    input.value = String(value ?? "");
    label.append(input);
    fields.append(label);
  }
  $("editor").scrollIntoView({behavior: "smooth", block: "nearest"});
}

async function refresh() {
  const state = await api("/api/state");
  models = state.models;
  running = state.running;
  $("paths").textContent = `Models: ${state.paths.models} · Server: ${state.paths.settings}`;
  renderRunning();
  renderModels();
}

async function refreshLog() {
  const name = $("log-model").value;
  if (!name) return;
  const log = $("log");
  const follow = log.scrollTop + log.clientHeight >= log.scrollHeight - 25;
  const response = await api(`/api/log?name=${encodeURIComponent(name)}`);
  log.textContent = response.text || "No log output yet.";
  if (follow) log.scrollTop = log.scrollHeight;
}

$("log-model").addEventListener("change", () => {
  $("log").textContent = "";
  attempt(refreshLog);
});
$("stop-all").addEventListener("click", () => attempt(() => action("stop-all")));
$("create").addEventListener("click", () => attempt(async () => {
  const name = prompt("New model name:");
  if (!name) return;
  await api("/api/models", {action: "create", name});
  await refresh();
  selectModel(name);
  return "Model created.";
}));
$("rename").addEventListener("click", () => attempt(async () => {
  const newName = prompt("New model name:", selected);
  if (!newName || newName === selected) return;
  await api("/api/models", {action: "rename", name: selected, new_name: newName});
  await refresh();
  selectModel(newName);
  return "Model renamed.";
}));
$("delete").addEventListener("click", () => attempt(async () => {
  if (!confirm(`Delete model "${selected}"?`)) return;
  await api("/api/models", {action: "delete", name: selected});
  selected = "";
  await refresh();
  return "Model deleted.";
}));
$("model-form").addEventListener("submit", (event) => {
  event.preventDefault();
  attempt(async () => {
    const model = {...models.find((entry) => entry.name === selected)};
    for (const input of $("fields").querySelectorAll("input")) {
      const original = model[input.name];
      model[input.name] = typeof original === "number" ? Number(input.value)
        : typeof original === "boolean" ? input.value.toLowerCase() === "true" : input.value;
    }
    await api("/api/models", {action: "save", name: selected, model});
    await refresh();
    return "Parameters saved.";
  });
});
$("load-raw").addEventListener("click", () => attempt(async () => {
  $("raw").value = (await api("/api/models/raw")).text;
  return "JSON loaded.";
}));
$("save-raw").addEventListener("click", () => attempt(async () => {
  if (!confirm("Replace all saved models with this JSON?")) return;
  await api("/api/models/raw", {text: $("raw").value});
  await refresh();
  return "JSON saved.";
}));
$("load-catalog").addEventListener("click", () => attempt(async () => {
  $("catalog").textContent = "Downloading GitHub catalog…";
  $("import").hidden = true;
  catalog = [];
  const result = await api("/api/catalog");
  catalog = result.models;
  const area = $("catalog");
  area.replaceChildren();
  for (const model of catalog) {
    const label = document.createElement("label");
    label.className = "catalog-row";
    const input = document.createElement("input");
    input.type = "checkbox";
    input.value = model.name;
    const text = document.createElement("span");
    text.textContent = `${model.name} · ${model["hf-repo"] || model.model || "—"}`;
    label.append(input, text);
    if (models.some((entry) => entry.name === model.name)) {
      const warning = document.createElement("small");
      warning.textContent = "Already saved · will be replaced";
      label.append(warning);
    }
    area.append(label);
  }
  $("import").hidden = !catalog.length;
  return "Catalog downloaded.";
}));
$("import").addEventListener("click", () => attempt(async () => {
  const names = [...$("catalog").querySelectorAll("input:checked")].map((input) => input.value);
  if (!names.length || !confirm(`Import ${names.length} model(s)? Selected existing configurations will be replaced.`)) return;
  const result = await api("/api/import", {names});
  await refresh();
  return `${result.count} model(s) imported.`;
}));
async function loadSettings() {
  const settings = (await api("/api/settings")).settings;
  $("server-path").value = settings["llama-server-path"];
  $("backend").value = settings["use-llama-server-python"];
  $("autostart").value = settings["autostart-endpoint"];
}
$("settings-form").addEventListener("submit", (event) => {
  event.preventDefault();
  attempt(async () => {
    await api("/api/settings", {"llama-server-path": $("server-path").value,
      "use-llama-server-python": $("backend").value, "autostart-endpoint": $("autostart").value});
    await loadSettings();
    return "Server settings saved.";
  });
});
$("reload").addEventListener("click", () => attempt(async () => {
  await api("/api/action", {action: "refresh"});
  await refresh();
  await loadSettings();
  return "Configuration reloaded.";
}));
refresh().then(loadSettings).catch((error) => notice(error.message, true));
setInterval(() => {
  refresh().catch((error) => notice(error.message, true));
  refreshLog().catch((error) => notice(error.message, true));
}, 1000);
