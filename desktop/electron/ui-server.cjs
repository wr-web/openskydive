"use strict";

const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");

const LOOPBACK_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);

const MIME_TYPES = {
  ".html": "text/html; charset=utf-8",
  ".js": "application/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".jpg": "image/jpeg",
  ".json": "application/json; charset=utf-8",
};

function hostOnly(rawHost) {
  const val = String(rawHost || "").trim().toLowerCase();
  if (val.startsWith("[")) {
    const end = val.indexOf("]");
    return end !== -1 ? val.slice(0, end + 1) : val;
  }
  return val.split(":")[0];
}

function createUiServer(daemonHttp, daemonWs) {
  const distDir = path.resolve(__dirname, "..", "dist");
  const distReal = fs.existsSync(distDir) ? fs.realpathSync(distDir) : distDir;
  const connectSources = `${new URL(daemonHttp).origin} ${new URL(daemonWs).origin}`;

  return http.createServer((req, res) => {
    try {
      if (!LOOPBACK_HOSTS.has(hostOnly(req.headers.host))) {
        res.writeHead(403);
        res.end("Forbidden");
        return;
      }
      if (req.headers.origin) {
        let originUrl;
        try {
          originUrl = new URL(String(req.headers.origin));
        } catch (_) {
          res.writeHead(403);
          res.end("Forbidden");
          return;
        }
        if (
          (originUrl.protocol !== "http:" && originUrl.protocol !== "https:") ||
          !LOOPBACK_HOSTS.has(hostOnly(originUrl.hostname))
        ) {
          res.writeHead(403);
          res.end("Forbidden");
          return;
        }
      }
      const parsed = new URL(req.url || "/", "http://127.0.0.1");
      let pathname = decodeURIComponent(parsed.pathname || "/");
      if (pathname.includes("\0")) {
        res.writeHead(400);
        res.end("Bad request");
        return;
      }
      if (pathname === "/" || pathname === "") {
        pathname = "/hud.html";
      }
      const relPosix = pathname.replace(/^\/+/, "");
      const candidate = path.resolve(distReal, relPosix);
      if (!fs.existsSync(candidate)) {
        res.writeHead(404);
        res.end("Not found");
        return;
      }
      const fileReal = fs.realpathSync(candidate);
      const rel = path.relative(distReal, fileReal);
      if (!rel || rel.startsWith("..") || path.isAbsolute(rel)) {
        res.writeHead(403);
        res.end("Forbidden");
        return;
      }
      const stat = fs.statSync(fileReal);
      if (!stat.isFile()) {
        res.writeHead(404);
        res.end("Not found");
        return;
      }
      const ext = path.extname(fileReal).toLowerCase();
      res.writeHead(200, {
        "Content-Type": MIME_TYPES[ext] || "application/octet-stream",
        "Cache-Control": "no-cache",
        "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": [
          "default-src 'self'", "script-src 'self'", "style-src 'self' 'unsafe-inline'",
          "img-src 'self' data: blob:", "media-src 'self' blob:", "worker-src 'self' blob:",
          `connect-src 'self' ${connectSources}`,
          "object-src 'none'", "base-uri 'none'", "frame-ancestors 'none'",
        ].join("; "),
      });
      const stream = fs.createReadStream(fileReal);
      stream.on("error", () => {
        if (!res.headersSent) {
          res.writeHead(500);
        }
        res.end();
      });
      stream.pipe(res);
    } catch (_) {
      if (!res.headersSent) {
        res.writeHead(400);
      }
      res.end("Bad request");
    }
  });
}

module.exports = { createUiServer };
