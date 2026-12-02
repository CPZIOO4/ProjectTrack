// Run with PLAYWRIGHT_PATH pointing at an installed Playwright package.
const assert = require("node:assert/strict");
const {spawn} = require("node:child_process");
const fs = require("node:fs/promises");
const path = require("node:path");
const {setTimeout: sleep} = require("node:timers/promises");
const {chromium} = require(process.env.PLAYWRIGHT_PATH || "playwright");

const root = path.resolve(__dirname, "..");
const port = 18865;
const address = "http://127.0.0.1:" + port;
const pageTarget = "https://projecttrack-fixture.test/conversation?id=sample";
const title = "网页联动";

async function until(operation, message, timeout = 15000) {
  const deadline = Date.now() + timeout;
  do {
    if (await operation()) return;
    await sleep(250);
  } while (Date.now() < deadline);
  throw new Error(message);
}

async function getState() {
  const response = await fetch(address + "/api/state");
  assert.equal(response.status, 200);
  return response.json();
}

async function test() {
  const dir = await fs.mkdtemp(path.join(root, ".verify-"));
  let child;
  let childExit;
  let browser;
  let commandLog = "";
  try {
    async function startHub() {
      child = spawn(path.join(root, ".venv", "Scripts", "python.exe"),
        ["-B", "-X", "utf8", "-m", "tests.serve_fixture", path.join(dir, "fixtures"), String(port)],
        {cwd: root, windowsHide: true, stdio: ["pipe", "pipe", "pipe"]});
      childExit = new Promise(resolve => child.once("close", resolve));
      child.stderr.on("data", data => { commandLog += data.toString(); });
      await until(async () => {
        if (child.exitCode !== null) throw new Error("Fixture server exited: " + commandLog);
        try { return (await getState()).antigravity_recent.length === 1; }
        catch { return false; }
      }, "Fixture Hub did not start");
    }

    const extensionCopy = path.join(dir, "chrome_ext");
    await fs.cp(path.join(root, "chrome_ext"), extensionCopy, {recursive: true});
    for (const filename of ["manifest.json", "background.js"]) {
      const file = path.join(extensionCopy, filename);
      const content = (await fs.readFile(file, "utf8")).replaceAll("127.0.0.1:18765", "127.0.0.1:" + port);
      await fs.writeFile(file, content);
    }

    browser = await chromium.launchPersistentContext(path.join(dir, "chrome"), {
      executablePath: process.env.PROJECTTRACK_CHROME || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe",
      headless: true,
      ignoreDefaultArgs: ["--disable-extensions"],
      args: ["--enable-unsafe-extension-debugging"],
      viewport: {width: 430, height: 780},
    });
    const cdp = await browser.browser().newBrowserCDPSession();
    const extension = await cdp.send("Extensions.loadUnpacked", {path: extensionCopy});
    assert.match(extension.id, /^[a-p]{32}$/);
    const manager = await browser.newPage();
    await manager.goto("chrome://extensions");
    await manager.evaluate(() => chrome.developerPrivate.updateProfileConfiguration({inDeveloperMode: true}));
    async function errorCount() {
      return manager.evaluate(async id => {
        const info = await new Promise(resolve => chrome.developerPrivate.getExtensionsInfo(
          {includeDisabled: true, includeTerminated: false}, resolve));
        const item = info.find(extension => extension.id === id);
        return item ? (item.runtimeErrors?.length || 0) + (item.manifestErrors?.length || 0) : -1;
      }, extension.id);
    }
    await sleep(1700);
    assert.equal(await errorCount(), 0, "Extension recorded errors with Hub offline");
    await startHub();
    const refused = await fetch(address + "/api/projects", {
      method: "POST", headers: {"Content-Type": "application/json", Origin: "https://other.test"},
      body: '{"name":"should be rejected"}',
    });
    assert.equal(refused.status, 403);
    await until(async () => (await getState()).chrome_connected, "Extension did not connect to Hub");

    await browser.route("https://projecttrack-fixture.test/**", route => route.fulfill({
      status: 200, contentType: "text/html",
      body: '<html><head><title>Fixture tab</title></head><body><main><div id="reply">Fixture</div></main></body></html>',
    }));

    const panel = browser.pages()[0] || await browser.newPage();
    panel.on("pageerror", error => { commandLog += "\n" + error.name + ": " + error.message; });
    await panel.goto(address);
    async function addProject(name) {
      await panel.getByRole("button", {name: "新建项目"}).click();
      await panel.getByLabel("项目名称").fill(name);
      await panel.getByRole("button", {name: "创建", exact: true}).click();
      const row = panel.locator(".project").filter({hasText: name});
      await row.waitFor();
      return row;
    }

    const codex = await addProject("桌面联动");
    await codex.getByLabel("添加通道").fill("codex://threads/11111111-1111-4111-8111-111111111111");
    await codex.getByRole("button", {name: "添加", exact: true}).click();
    await codex.getByText("侧边×1 · 运行中").waitFor();

    const agy = await addProject("需要关注");
    await agy.getByLabel("最近的 Antigravity 主会话").selectOption("33333333-3333-4333-8333-333333333333");
    await agy.getByText("侧边×1 · 待处理").waitFor({timeout: 14000});

    const chrome = await addProject(title);
    const watched = await browser.newPage();
    await watched.goto(pageTarget + "&tracking=irrelevant#jump");
    await chrome.getByLabel("添加通道").fill(pageTarget + "&utm_source=fixture#anchor");
    await chrome.getByRole("button", {name: "添加", exact: true}).click();
    const getBinding = async () => (await getState()).projects.find(project => project.name === title)?.bindings[0];
    await watched.evaluate(() => { document.title = "Fixture conversation title"; });
    await chrome.getByText("Fixture conversation title", {exact: true}).waitFor();
    await chrome.getByText("projecttrack-fixture.test", {exact: true}).waitFor();

    await watched.evaluate(() => {
      const stop = document.createElement("button");
      stop.id = "stop";
      stop.setAttribute("aria-label", "Stop generating");
      stop.textContent = "Stop";
      document.querySelector("main").append(stop);
    });
    await until(async () => (await getBinding())?.status === "RUNNING", "Stop control did not produce RUNNING");
    assert.equal((await getBinding()).target, pageTarget);
    await panel.bringToFront();
    await chrome.locator(".channel-go").click();
    await panel.getByText("Chrome 已切换到会话标签页。").waitFor();
    assert.equal(browser.pages().filter(page => page.url().startsWith(pageTarget)).length, 1);

    await watched.evaluate(() => document.getElementById("stop").remove());
    await until(async () => (await getBinding())?.status === "IDLE", "Quiet tab did not become IDLE");
    await chrome.getByText("空闲", {exact: true}).first().waitFor();
    const ordered = (await getState()).projects.map(project => project.status);
    assert.deepEqual(ordered, ["NEED_ACTION", "IDLE", "RUNNING"]);
    assert.deepEqual(await panel.locator(".project-name").allTextContents(), ["需要关注", title, "桌面联动"]);
    assert.equal(await panel.evaluate(() => document.documentElement.scrollWidth), 430);
    if (process.env.PROJECTTRACK_PREVIEW) await panel.screenshot({path: process.env.PROJECTTRACK_PREVIEW});

    await watched.close();
    await until(async () => (await getBinding())?.status === "OFFLINE", "Closed tab did not go OFFLINE");
    const toggle = chrome.locator(".project-title");
    await toggle.getByText("离线", {exact: true}).waitFor();
    if (await toggle.getAttribute("aria-expanded") === "false") await toggle.click();
    const [activation] = await Promise.all([
      panel.waitForResponse(response => response.url().endsWith("/activate")),
      chrome.locator(".channel-go").click(),
    ]);
    assert.equal(activation.status(), 200, await activation.text());
    await until(async () => browser.pages().some(page => page.url() === pageTarget + "#anchor"),
      "Chrome did not reopen the safe original address");
    const tab = browser.pages().find(page => page.url() === pageTarget + "#anchor");
    await panel.getByText("Chrome 已切换到会话标签页。").waitFor();
    await until(async () => ["PENDING", "IDLE"].includes((await getBinding())?.status),
      "Reopened URL did not reconnect to the watch list");

    await tab.goto("https://projecttrack-fixture.test/elsewhere");
    await until(async () => (await getBinding())?.status === "OFFLINE", "Tab navigating away did not go OFFLINE");
    child.stdin.end();
    await childExit;
    await sleep(1600);
    assert.equal(await errorCount(), 0, "Extension recorded errors after the Hub stopped");
    await startHub();
    await until(async () => (await getState()).chrome_connected, "Chrome bridge failed to reconnect after Hub restart");
    assert.equal(await errorCount(), 0);
    await cdp.send("Extensions.uninstall", {id: extension.id});
    await until(async () => !(await getState()).chrome_connected, "Extension unload did not disconnect");
    assert.doesNotMatch(commandLog, /Error:|Traceback/);
    console.log("PASS MV3 title updates, Chrome selection and original address, Hub restart, no extension errors");
  } finally {
    try {
      await browser?.close();
    } finally {
      if (child) {
        child.stdin?.end();
        let timeout;
        const released = await Promise.race([childExit.then(() => true),
          new Promise(resolve => { timeout = setTimeout(() => resolve(false), 7000); })]);
        clearTimeout(timeout);
        if (!released) {
          child.kill();
          await childExit;
        }
      }
      if (path.dirname(path.resolve(dir)) === root && path.basename(dir).startsWith(".verify-")) {
        await fs.rm(dir, {recursive: true, force: true, maxRetries: 6, retryDelay: 150});
      }
    }
  }
}

test().catch(error => { console.error(error.message); process.exitCode = 1; });
