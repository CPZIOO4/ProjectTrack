import {targetOf} from "./targets.js";

const origin = "http://127.0.0.1:18765";
const hubUrl = "ws://127.0.0.1:18765/ws/chrome";
const managed = new Map();
let targets = new Set();
let revision = -1;
let socket;
let connecting = false;
let reconnect = 0;
let heartbeat;
let backoff = 500;
let queue = Promise.resolve();

function enqueue(job) {
  queue = queue.then(job).catch(() => {});
}

function send(data) {
  try {
    if (socket?.readyState === WebSocket.OPEN) socket.send(JSON.stringify(data));
  } catch {
    // The Hub can close the socket between the state check and send.
  }
}

function report(tabId, record) {
  send({type: "tab", tabId, revision, windowId: record.windowId, target: record.target,
    status: record.status, title: record.title, active: record.active});
}

async function forget(tabId, removed = false) {
  const record = managed.get(tabId);
  if (!record) return;
  managed.delete(tabId);
  send({type: "remove", tabId, revision});
  if (removed) return;
  // Wrap both the call and its promise. The tab can move, close or lose its content script.
  try { await chrome.tabs.sendMessage(tabId, {type: "projecttrack:stop"}); } catch {}
  if (record.discardable === true) {
    try { await chrome.tabs.update(tabId, {autoDiscardable: true}); } catch {}
  }
}

async function managedTab(tab, newDocument = false) {
  if (!Number.isInteger(tab.id) || tab.id < 0) return;
  const target = targetOf(tab.pendingUrl ?? tab.url);
  let record = managed.get(tab.id);
  if (record && (record.target !== target || !targets.has(target))) {
    await forget(tab.id);
    record = null;
  }
  if (!targets.has(target)) return;

  if (!record) {
    record = {target, status: "PENDING", discardable: tab.autoDiscardable, injected: false};
    managed.set(tab.id, record);
    if (tab.autoDiscardable !== false) {
      try { await chrome.tabs.update(tab.id, {autoDiscardable: false}); } catch {}
    }
  }
  record.windowId = tab.windowId;
  record.title = (tab.title ?? "").slice(0, 512);
  record.active = tab.active === true;
  if (newDocument) {
    record.status = "PENDING";
    record.injected = false;
  }
  report(tab.id, record);

  if (!record.injected && tab.status === "complete" && !tab.pendingUrl) {
    try {
      await chrome.scripting.executeScript({target: {tabId: tab.id}, files: ["observe.js"]});
      record.injected = true;
    } catch {
      // A reload or browser-restricted page may reject injection. Retry on a later update.
    }
  }
}

async function reconcile() {
  if (socket?.readyState !== WebSocket.OPEN || revision < 0) return;
  const tabs = await chrome.tabs.query({});
  const live = new Set(tabs.map(tab => tab.id));
  for (const id of managed.keys()) {
    if (!live.has(id)) await forget(id, true);
  }
  for (const tab of tabs) await managedTab(tab);
}

async function navigate(data) {
  const target = data.target;
  const address = targetOf(data.url) === target ? data.url : target;
  let result = {ok: false};
  if (targets.has(target) && targetOf(target) === target) {
    try {
      let tab = Number.isInteger(data.tabId) ? await chrome.tabs.get(data.tabId).catch(() => null) : null;
      if (!tab || targetOf(tab.pendingUrl ?? tab.url) !== target) {
        tab = (await chrome.tabs.query({})).find(item => targetOf(item.pendingUrl ?? item.url) === target);
      }
      if (!tab) tab = await chrome.tabs.create({url: address, active: true});
      let win = await chrome.windows.get(tab.windowId);
      try {
        const change = win.state === "minimized" ? {state: "normal", focused: true} : {focused: true};
        win = await chrome.windows.update(win.id, change);
      } catch {}
      tab = await chrome.tabs.update(tab.id, {active: true});
      result = {ok: true, focused: win.focused === true, title: tab.title ?? "",
        bounds: [win.left, win.top, win.width, win.height]};
    } catch {
      // Chrome can close the tab while handling the request.
    }
  }
  send({type: "result", requestId: data.requestId, ...result});
}

function retry() {
  if (reconnect) return;
  reconnect = setTimeout(() => {
    reconnect = 0;
    // Renew the MV3 worker while awaiting a local Hub start.
    try { chrome.tabs.query({active: true}).catch(() => {}); } catch {}
    void connect();
  }, backoff);
  backoff = Math.min(backoff * 2, 8000);
}

async function connect() {
  if (connecting || reconnect || socket) return;
  connecting = true;
  try {
    const ready = await fetch(origin + "/health", {signal: AbortSignal.timeout(1800), cache: "no-store"});
    if (!ready.ok || (await ready.json())?.projecttrack_bridge !== 1) {
      retry();
      return;
    }
    const connection = new WebSocket(hubUrl);
    socket = connection;
    // Failed handshakes and network events are routine while Hub is restarting.
    connection.onerror = () => {};
    connection.onopen = () => {
      backoff = 500;
      send({type: "ping"});
      heartbeat = setInterval(() => {
        send({type: "ping"});
        enqueue(reconcile);
      }, 15000);
    };
    connection.onmessage = event => {
      let data;
      try { data = JSON.parse(event.data); } catch { return; }
      enqueue(async () => {
        if (socket !== connection || connection.readyState !== WebSocket.OPEN) return;
        if (data.type === "watch" && Number.isInteger(data.revision) && Array.isArray(data.urls)) {
          revision = data.revision;
          targets = new Set(data.urls.filter(url => targetOf(url) === url));
          await reconcile();
        } else if (data.type === "navigate") {
          await navigate(data);
        }
      });
    };
    connection.onclose = () => {
      if (socket !== connection) return;
      clearInterval(heartbeat);
      socket = null;
      revision = -1;
      targets = new Set();
      enqueue(async () => {
        for (const id of managed.keys()) await forget(id);
      });
      retry();
    };
  } catch {
    retry();
  } finally {
    connecting = false;
  }
}

chrome.tabs.onUpdated.addListener((_id, change, tab) => {
  if (socket?.readyState !== WebSocket.OPEN) {
    void connect();
  } else if (revision >= 0 && ["url", "status", "discarded", "title"].some(key => key in change)) {
    enqueue(() => managedTab(tab, change.status === "loading" || change.discarded === true));
  }
});
chrome.tabs.onActivated.addListener(() => enqueue(reconcile));
chrome.tabs.onAttached.addListener(() => enqueue(reconcile));
chrome.tabs.onRemoved.addListener(id => enqueue(() => forget(id, true)));
chrome.tabs.onReplaced.addListener((added, removed) => enqueue(async () => {
  await forget(removed, true);
  const tab = await chrome.tabs.get(added).catch(() => null);
  if (tab && revision >= 0) await managedTab(tab);
}));

chrome.runtime.onMessage.addListener((message, sender) => {
  if (message?.type !== "projecttrack:status" || sender.frameId !== 0) return;
  if (!["PENDING", "IDLE", "RUNNING"].includes(message.status)) return;
  const tabId = sender.tab?.id;
  const record = managed.get(tabId);
  if (!record || !targets.has(record.target) || targetOf(sender.url) !== record.target) return;
  record.status = message.status;
  report(tabId, record);
});

chrome.runtime.onStartup.addListener(connect);
chrome.runtime.onInstalled.addListener(connect);
void connect();
