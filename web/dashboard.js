const states = {
  NEED_ACTION: ["待处理", "need"],
  IDLE: ["空闲", "idle"],
  RUNNING: ["运行中", "running"],
  OFFLINE: ["离线", "offline"],
  PENDING: ["检查中", "pending"],
};
const platforms = {codex: "Codex", antigravity: "Antigravity", chrome: "Chrome"};
const pathLabels = {
  codex_home: "Codex 数据目录", codex_exe: "Codex 可执行文件",
  antigravity_home: "Antigravity 数据目录", antigravity_exe: "Antigravity 可执行文件",
};
const pathSources = {
  manual: "手动覆盖", process: "运行进程", protocol: "URL 协议", registry: "安装记录",
  shortcut: "开始菜单", environment: "环境变量", default: "默认路径",
};
const native = () => window.pywebview?.api;
const byId = id => document.getElementById(id);
const list = byId("projects");
const collapsed = new Map();
const edit = new Map();
const activating = new Set();
let state = {projects: [], antigravity_recent: [], chrome_connected: false};
let lastView = "";
let toastTimer;

function node(tag, classes, text) {
  const el = document.createElement(tag);
  if (classes) el.className = classes;
  if (text) el.textContent = text;
  return el;
}

function button(label, classes, act, title) {
  const el = node("button", classes, label);
  el.type = "button";
  el.addEventListener("click", act);
  if (title) {
    el.title = title;
    el.setAttribute("aria-label", title);
  }
  return el;
}

function pill(status, prefix = "") {
  const [label, color] = states[status] ?? states.PENDING;
  return node("span", "pill " + color, prefix + label);
}

function feedback(message, error = false) {
  const item = byId("feedback");
  item.classList.toggle("error", error);
  item.textContent = message;
  item.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { item.hidden = true; }, error ? 7800 : 3400);
}

async function request(path, options) {
  const r = await fetch(path, options);
  if (!r.ok) {
    const data = await r.json().catch(() => null);
    throw new Error(typeof data?.detail === "string" ? data.detail : "请求失败，请检查输入。");
  }
  return r.status === 204 ? null : r.json();
}

function post(path, values) {
  return request(path, {method: "POST", headers: {"Content-Type": "application/json"},
    body: JSON.stringify(values ?? {})});
}

async function refresh() {
  try {
    state = await request("/api/state");
    const key = JSON.stringify(state, (name, value) => name === "last_activity" ? undefined : value);
    if (key !== lastView) {
      lastView = key;
      render();
    }
    list.setAttribute("aria-busy", "false");
  } catch {
    const banner = byId("probe-error");
    banner.textContent = "本地 Hub 未连接，正在重试。";
    banner.hidden = false;
    lastView = "";
  }
}

async function remove(path, question, after) {
  if (!window.confirm(question)) return;
  try {
    await request(path, {method: "DELETE"});
    after?.();
    await refresh();
  } catch (error) {
    feedback(error.message, true);
  }
}

function bindingEditor(project, url) {
  const model = edit.get(project.id);
  const form = node("form", "editor");
  const input = node("input");
  input.placeholder = "粘贴链接或 Antigravity UUID";
  input.required = true;
  input.autocomplete = "off";
  input.maxLength = 8192;
  input.id = "target-" + project.id;
  input.dataset.focusKey = input.id;
  input.value = model.value;
  input.addEventListener("input", () => { model.value = input.value; });
  const label = node("label", "", "添加通道");
  label.htmlFor = input.id;

  const submit = node("button", "primary", "添加");
  submit.type = "submit";
  const close = button("取消", "secondary", () => {
    edit.delete(project.id);
    render();
    document.querySelector('[data-focus-key="add-' + project.id + '"]')?.focus();
  });
  const row = node("div", "form-line");
  row.append(input, submit, close);
  const chooser = node("select");
  chooser.id = "recent-" + project.id;
  chooser.dataset.focusKey = chooser.id;
  const recentLabel = node("label", "", "最近的 Antigravity 主会话");
  recentLabel.htmlFor = chooser.id;
  const hint = node("option", "", state.antigravity_recent.length ? "选择已存在的会话" : "暂无可选会话");
  hint.value = "";
  chooser.append(hint);
  chooser.disabled = state.antigravity_recent.length === 0;
  for (const conversation of state.antigravity_recent) {
    const workspace = conversation.workspace[0]?.split(/[\\/]/).filter(Boolean).at(-1);
    const option = node("option", "", conversation.title + (workspace ? " · " + workspace : ""));
    option.title = conversation.workspace.join("\n");
    option.value = conversation.id;
    chooser.append(option);
  }

  async function save(value) {
    if (model.saving) return;
    model.saving = true;
    submit.disabled = true;
    chooser.disabled = true;
    try {
      await post(url + "/bindings", {target: value});
      edit.delete(project.id);
      await refresh();
      render();
    } catch (error) {
      feedback(error.message, true);
      model.saving = false;
      submit.disabled = false;
      chooser.disabled = false;
      chooser.value = "";
    }
  }

  chooser.addEventListener("change", () => { if (chooser.value) save(chooser.value); });
  form.addEventListener("submit", event => {
    event.preventDefault();
    save(input.value);
  });
  form.append(label, row, recentLabel, chooser);
  return form;
}

function channelView(channel, projectUrl) {
  const row = node("div", "channel");
  const url = projectUrl + "/bindings/" + channel.id;
  const action = button("", "channel-go", async () => {
    if (activating.has(channel.id)) return;
    action.disabled = true;
    activating.add(channel.id);
    try {
      const reply = await post(url + "/activate");
      if (reply.collapse && native()?.collapse) {
        await native().collapse();
      } else {
        feedback(reply.message);
      }
    } catch (error) {
      feedback(error.message, true);
    } finally {
      activating.delete(channel.id);
      render();
    }
  });
  action.dataset.focusKey = channel.id;
  action.disabled = activating.has(channel.id);
  action.title = [channel.title, ...channel.workspace, channel.detail].filter(Boolean).join("\n");

  const details = node("div", "channel-text");
  details.append(node("span", "platform", platforms[channel.platform]),
    node("strong", "channel-name", channel.title));
  if (channel.subtitle || channel.detail) {
    details.append(node("span", "channel-subtitle", channel.subtitle || channel.detail));
  }
  const pills = node("div", "channel-pills");
  pills.append(pill(channel.main, channel.side.length ? "主线 · " : ""));
  const grouped = new Map();
  for (const child of channel.side) {
    if (!grouped.has(child.status)) grouped.set(child.status, []);
    grouped.get(child.status).push(child);
  }
  for (const status of Object.keys(states)) {
    const items = grouped.get(status);
    if (!items) continue;
    const label = pill(status, "侧边×" + items.length + " · ");
    label.title = items.map(child => child.title + (child.open ? "（已开）" : "") +
      (child.detail ? " · " + child.detail : "")).join("\n");
    pills.append(label);
  }
  const arrow = node("span", "jump-arrow", "↗");
  arrow.setAttribute("aria-hidden", "true");
  action.append(details, pills, arrow);
  const actions = node("div", "channel-actions");
  actions.append(button("×", "icon danger", event => {
    event.stopPropagation();
    return remove(url, "移除这个监控通道？");
  }, "移除通道"));
  row.append(action, actions);
  return row;
}

function projectView(project) {
  const url = "/api/projects/" + project.id;
  const isCollapsed = collapsed.get(project.id) ?? project.status === "OFFLINE";
  const section = node("article", "project " + states[project.status][1]);
  const head = node("div", "project-header");
  const title = button("", "project-title", () => {
    collapsed.set(project.id, !isCollapsed);
    render();
  });
  title.dataset.focusKey = "toggle-" + project.id;
  title.setAttribute("aria-expanded", String(!isCollapsed));
  const caret = node("span", "chevron");
  caret.setAttribute("aria-hidden", "true");
  title.append(caret, node("span", "project-name", project.name),
    pill(project.bindings.length ? project.status : "PENDING"));
  const add = button("＋", "icon", () => {
    collapsed.set(project.id, false);
    if (!edit.has(project.id)) edit.set(project.id, {value: "", saving: false});
    render();
    byId("target-" + project.id)?.focus();
  }, "添加监控通道");
  add.dataset.focusKey = "add-" + project.id;
  head.append(title, add, button("×", "icon danger", () => remove(url, "移除这个项目和它的监控通道？", () => {
    collapsed.delete(project.id);
    edit.delete(project.id);
  }), "移除项目"));
  section.append(head);

  if (!isCollapsed) {
    const body = node("div", "project-content");
    if (edit.has(project.id)) body.append(bindingEditor(project, url));
    for (const channel of project.bindings) body.append(channelView(channel, url));
    if (!project.bindings.length && !edit.has(project.id)) {
      body.append(node("p", "channel-empty", "点击 ＋ 添加监控通道。"));
    }
    section.append(body);
  }
  return section;
}

function render() {
  const focused = document.activeElement;
  const focusKey = focused?.dataset?.focusKey;
  const range = focused?.tagName === "INPUT" ? [focused.selectionStart, focused.selectionEnd] : null;
  const counts = Object.fromEntries(Object.keys(states).map(key => [key, 0]));
  for (const project of state.projects) counts[project.status] += 1;
  for (const status of ["NEED_ACTION", "IDLE", "RUNNING", "OFFLINE"]) {
    byId("count-" + status).textContent = String(counts[status]);
  }
  const bridge = byId("bridge");
  bridge.classList.toggle("connected", state.chrome_connected);
  bridge.lastElementChild.textContent = state.chrome_connected ? "Chrome 已连接" : "Chrome 未连接";
  byId("chrome-guide").hidden = state.chrome_connected;
  const banner = byId("probe-error");
  banner.textContent = "桌面探针暂时无法读取状态，正在重试。";
  banner.hidden = !state.probe_error;
  byId("empty").hidden = state.projects.length > 0;
  list.replaceChildren(...state.projects.map(projectView));
  if (focusKey) {
    const next = [...list.querySelectorAll("[data-focus-key]")].find(item => item.dataset.focusKey === focusKey);
    next?.focus({preventScroll: true});
    if (next?.tagName === "INPUT" && range) next.setSelectionRange(...range);
  }
}

const projectForm = byId("project-form");
const projectName = byId("project-name");
byId("new-project").addEventListener("click", () => {
  projectForm.hidden = false;
  projectName.focus();
});
byId("cancel-project").addEventListener("click", () => {
  projectForm.hidden = true;
  byId("new-project").focus();
});
projectForm.addEventListener("submit", async event => {
  event.preventDefault();
  const submit = projectForm.querySelector("[type=submit]");
  submit.disabled = true;
  try {
    const project = await post("/api/projects", {name: projectName.value});
    projectForm.reset();
    projectForm.hidden = true;
    edit.set(project.id, {value: "", saving: false});
    await refresh();
    byId("target-" + project.id)?.focus();
  } catch (error) {
    feedback(error.message, true);
  } finally {
    submit.disabled = false;
  }
});

async function tick() {
  await refresh();
  setTimeout(tick, 1200);
}

const dialog = byId("settings");
const fields = byId("path-settings");
const settingsError = byId("settings-error");
let settingsSerial = 0;

async function settingsOpen() {
  if (dialog.open) return;
  settingsError.hidden = true;
  fields.replaceChildren();
  dialog.showModal();
  const serial = ++settingsSerial;
  const submit = byId("settings-form").querySelector('[type="submit"]');
  submit.disabled = true;
  try {
    const current = await request("/api/settings");
    if (!dialog.open || serial !== settingsSerial) return;
    for (const [name, text] of Object.entries(pathLabels)) {
      const group = node("div", "path-setting");
      const label = node("label", "", text);
      const input = node("input");
      input.name = name;
      input.id = "path-" + name;
      input.value = current.paths[name];
      input.placeholder = current.locations[name]?.path || "自动识别";
      input.autocomplete = "off";
      input.maxLength = 4096;
      label.htmlFor = input.id;
      const row = node("div", "form-line");
      row.append(input);
      if (native()?.browse) {
        row.append(button("浏览", "secondary", async () => {
          const value = await native().browse(name).catch(() => null);
          if (value) input.value = value;
        }, "浏览" + text));
      }
      const location = current.locations[name];
      const description = node("small", "path-result" + (location?.found ? "" : " missing"),
        location?.found
          ? (pathSources[location.source] ?? "已识别") + " · " + location.path
          : location?.source === "manual" ? "手动路径当前不可用" : "未检测到客户端");
      description.title = location?.path ?? "";
      group.append(label, row, description);
      fields.append(group);
    }
    byId("stall-seconds").value = current.codex_stall_seconds;
    submit.disabled = false;
  } catch {
    settingsError.textContent = "读取环境设置失败。";
    settingsError.hidden = false;
  }
}

byId("settings-open").addEventListener("click", settingsOpen);
window.addEventListener("projecttrack:settings", settingsOpen);
byId("settings-close").addEventListener("click", () => dialog.close());
byId("settings-form").addEventListener("submit", async event => {
  event.preventDefault();
  const form = event.currentTarget;
  const submit = form.querySelector('[type="submit"]');
  submit.disabled = true;
  const selected = new FormData(form);
  const paths = Object.fromEntries(Object.keys(pathLabels).map(name => [name, selected.get(name) || ""]));
  try {
    await request("/api/settings", {method: "PUT", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({paths, codex_stall_seconds: Number(selected.get("codex_stall_seconds"))})});
    dialog.close();
    feedback("设置已保存。");
    await refresh();
  } catch (error) {
    settingsError.textContent = error.message;
    settingsError.hidden = false;
  } finally {
    submit.disabled = false;
  }
});

byId("copy-extensions").addEventListener("click", async () => {
  try {
    if (navigator.clipboard?.writeText) {
      await navigator.clipboard.writeText("chrome://extensions");
    } else if (native()?.copy_extension_address) {
      const copied = await native().copy_extension_address();
      if (!copied) throw new Error();
    } else {
      throw new Error();
    }
    feedback("已复制。在 Chrome 地址栏粘贴并开启「开发者模式」。");
  } catch {
    if (native()?.copy_extension_address && await native().copy_extension_address().catch(() => false)) {
      feedback("已复制。在 Chrome 地址栏粘贴并开启「开发者模式」。");
    } else {
      feedback("请在 Chrome 地址栏输入 chrome://extensions。");
    }
  }
});

byId("open-extension").addEventListener("click", async () => {
  try {
    await post("/api/extension-folder");
    feedback("把选中的 chrome_ext 文件夹拖到 Chrome 扩展页。");
  } catch (error) {
    feedback(error.message, true);
  }
});

function collapseDrawer() {
  if (!native()?.collapse) return;
  if (dialog.open) dialog.close();
  return native().collapse();
}

byId("collapse").addEventListener("click", collapseDrawer);
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && native()?.collapse) {
    event.preventDefault();
    collapseDrawer();
  }
});

function connectShell() {
  if (!native()?.drawer_ready) return;
  document.documentElement.classList.add("desktop");
  for (const item of document.querySelectorAll(".desktop-only")) item.hidden = false;
  native().drawer_ready().catch(() => {});
}

window.addEventListener("pywebviewready", connectShell, {once: true});
connectShell();

tick();
