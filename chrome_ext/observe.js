(() => {
  const key = "__projectTrackObserve";
  if (globalThis[key]) {
    globalThis[key].sendState();
    return;
  }
  const stopSelector = [
    'button[data-testid*="stop" i]', '[role="button"][data-testid*="stop" i]',
    'button[data-testid*="cancel-generat" i]', 'button[data-testid*="abort" i]',
    'button[aria-label*="stop generat" i]', 'button[aria-label*="stop respond" i]',
    'button[aria-label*="stop stream" i]', 'button[aria-label*="stop answer" i]',
    'button[aria-label*="stop respons" i]',
    'button[aria-label*="cancel generat" i]', 'button[aria-label*="停止生成"]',
    'button[aria-label*="停止回答"]', 'button[aria-label*="中止生成"]',
    'button[aria-label="Stop" i]', 'button[aria-label="停止"]',
  ].join(",");
  const ignored = 'nav,header,aside,form,textarea,input,[contenteditable="true"],script,style,[role="status"],[aria-hidden="true"]';

  let lastChange = performance.now();
  let lastBatch = -Infinity;
  let state;

  function sendState() {
    try {
      chrome.runtime.sendMessage({type: "projecttrack:status", status: state}).catch(() => {});
    } catch {
      // Extension reload invalidates already injected script contexts.
    }
  }

  function report(next) {
    if (state === next) return;
    state = next;
    sendState();
  }

  function hasStopButton() {
    return [...document.querySelectorAll(stopSelector)].some(node =>
      !node.disabled && node.getAttribute("aria-disabled") !== "true" && node.getClientRects().length > 0
    );
  }

  function check() {
    if (hasStopButton()) {
      lastChange = performance.now();
      report("RUNNING");
    } else if (performance.now() - lastChange >= 10000) {
      report("IDLE");
    }
  }

  const observer = new MutationObserver(records => {
    const root = document.querySelector('main,[role="main"]') ?? document.body;
    if (!root) return;
    const changed = records.some(record => {
      if (record.type === "attributes") return false;
      const element = record.target.nodeType === Node.ELEMENT_NODE ? record.target : record.target.parentElement;
      return element && root.contains(element) && !element.closest(ignored) &&
        (record.type === "characterData" || [...record.addedNodes].some(node =>
          node.nodeType === Node.TEXT_NODE ||
          node.nodeType === Node.ELEMENT_NODE && !node.matches(ignored)
        ));
    });

    if (changed) {
      const now = performance.now();
      if (now - lastBatch < 2000) report("RUNNING");
      lastBatch = now;
      lastChange = now;
    }
    check();
  });
  observer.observe(document.documentElement, {subtree: true, childList: true, characterData: true,
    attributes: true, attributeFilter: ["aria-label", "data-testid", "hidden", "disabled", "aria-disabled"]});
  const timer = setInterval(check, 750);

  function stop(message) {
    if (message?.type !== "projecttrack:stop") return;
    observer.disconnect();
    clearInterval(timer);
    chrome.runtime.onMessage.removeListener(stop);
    delete globalThis[key];
  }

  globalThis[key] = {sendState};
  chrome.runtime.onMessage.addListener(stop);
  report("PENDING");
  check();
})();
