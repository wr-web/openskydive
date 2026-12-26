"use strict";

// Test-only main process for a disposable copy of the unpacked Electron runtime.
// Loads the shipped UI server, preload, and built pages without tray or global hooks.
const { app, BrowserWindow, ipcMain, session } = require("electron");
const fs = require("node:fs");
const path = require("node:path");
const { setTimeout: sleep } = require("node:timers/promises");

const {
  PROBE_APP: root,
  PROBE_ORIGIN: origin,
  PROBE_UI_PORT: uiPortText,
  PROBE_TOKEN: token = "",
  PROBE_TASK: task,
  PROBE_STATUS: status,
} = process.env;
const windows = [];
let server = null;
let finished = false;

function writeStatus(message) {
  if (status) {
    try {
      fs.writeFileSync(status, message, "utf8");
    } catch (_) {
      // Best-effort status reporting during shutdown.
    }
  }
}

function finish(code, reason) {
  if (finished) return;
  finished = true;
  if (reason !== undefined) writeStatus(reason);
  for (const win of windows) {
    try {
      if (!win.isDestroyed()) win.destroy();
    } catch (_) {
      // ignore
    }
  }
  const done = () => app.exit(code);
  if (server && server.listening) {
    try {
      server.close(done);
      setTimeout(done, 1000).unref?.();
      return;
    } catch (_) {
      // ignore
    }
  }
  done();
}

function fail(reason) {
  finish(1, reason);
}

function restrict(ui, ws) {
  const ses = session.defaultSession;
  ses.setPermissionCheckHandler(() => false);
  ses.setPermissionRequestHandler((_contents, _name, reply) => {
    reply(false);
    fail("unexpected permission request");
  });
  ses.setDevicePermissionHandler?.(() => false);

  const wsUrl = new URL(ws);
  wsUrl.searchParams.set("frames", "0");
  if (token) wsUrl.searchParams.set("token", token);
  const apiAllowed = new Set([origin + "/api/settings", origin + "/api/providers"]);
  const getAllowed = new Set([wsUrl.toString(), ...apiAllowed]);

  ses.webRequest.onBeforeRequest(({ url, method }, reply) => {
    const ok = (method === "GET" && (url.startsWith(ui + "/") || getAllowed.has(url))) ||
      (method === "OPTIONS" && apiAllowed.has(url));
    reply({ cancel: !ok });
    if (!ok) fail("unexpected renderer request");
  });
}

async function waitFor(contents, condition) {
  while (!finished && !await contents.executeJavaScript("Boolean(" + condition + ")")) {
    await sleep(50);
  }
}

async function openPage(ui, page, ready) {
  writeStatus("loading " + page);
  const win = new BrowserWindow({
    show: false,
    skipTaskbar: true,
    width: 540,
    height: 540,
    webPreferences: {
      preload: path.join(root, "electron", "preload.cjs"),
      nodeIntegration: false,
      contextIsolation: true,
      sandbox: true,
      spellcheck: false,
      backgroundThrottling: false,
    },
  });
  windows.push(win);
  const contents = win.webContents;
  contents.on("preload-error", () => fail(page + " preload failed"));
  contents.on("render-process-gone", () => fail(page + " exited"));
  contents.on("console-message", (event) => {
    if (event.level === "error") fail(page + " console error");
  });
  contents.setWindowOpenHandler(() => {
    fail(page + " unexpected window open");
    return { action: "deny" };
  });
  contents.on("will-navigate", (event) => {
    event.preventDefault();
    fail(page + " unexpected navigation");
  });
  await win.loadURL(ui + "/" + page + ".html");
  await waitFor(contents, "window.skydiveShell && typeof window.require === 'undefined' && (" + ready + ")");
  return contents;
}

async function run() {
  const uiPort = Number(uiPortText);
  if (
    !app.isPackaged ||
    !root ||
    !task ||
    !status ||
    !/^http:\/\/127\.0\.0\.1:\d+$/.test(origin || "") ||
    !/^[1-9]\d{0,4}$/.test(uiPortText || "") ||
    uiPort > 65535
  ) {
    return fail("invalid test environment");
  }
  const ws = origin.replace("http:", "ws:") + "/ws";
  const { createUiServer } = require(path.join(root, "electron", "ui-server.cjs"));
  server = createUiServer(origin, ws);
  await new Promise((resolve, reject) => server.on("error", reject).listen(uiPort, "127.0.0.1", resolve));
  const ui = "http://127.0.0.1:" + server.address().port;
  restrict(ui, ws);
  ipcMain.on("skydive:language", (event) => {
    event.returnValue = { language: "en", choice: "" };
  });
  ipcMain.handle("skydive:config", () => ({
    daemonHttp: origin,
    daemonWs: ws,
    ...(token ? { daemonToken: token } : {}),
    runMode: "demo",
    shareHud: false,
    shareSettings: false,
    platform: "win32",
    alwaysOnTop: true,
  }));
  const hud = await openPage(ui, "hud", "document.querySelector('.pill-input')?.disabled === false");
  await openPage(
    ui,
    "settings",
    "document.querySelector('.segments[aria-label=\"Connection mode\"] button[aria-pressed=true]')",
  );
  await openPage(ui, "overlay", "document.querySelector('canvas.overlay-canvas')");
  if (finished) return;
  writeStatus("submitting virtual note");
  // Dispatch DOM events inside this hidden renderer. Never send native keys.
  await hud.executeJavaScript("(" + function edit(value) {
    const field = document.querySelector(".pill-input");
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(field, value);
    field.dispatchEvent(new Event("input", { bubbles: true }));
  }.toString() + ")(" + JSON.stringify(task) + ")");
  await waitFor(hud, "document.querySelector('.send-circle-btn')?.disabled === false");
  if (finished) return;
  await hud.executeJavaScript("document.querySelector('.send-circle-btn').click()");
  await waitFor(hud, "document.querySelector('.pill-input').value === '' && document.querySelector('.notice-line.done')");
  if (finished) return;
  if (windows.some((win) => !win.isDestroyed() && win.isVisible())) return fail("visible window");
  finish(0, "completed");
}

app.disableHardwareAcceleration();
setTimeout(() => finish(2, "timeout"), 40000).unref?.();
process.on("uncaughtException", () => fail("main process exception"));
process.on("unhandledRejection", () => fail("main process rejection"));
app.whenReady().then(run).catch(() => fail("renderer startup failed"));
