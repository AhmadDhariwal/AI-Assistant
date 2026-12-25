"use strict";

/**
 * Local Angular dev-server proxy to the authenticated loopback FastAPI backend.
 * Rewrites origin/fetch-site headers so transport.py accepts same-origin dev traffic.
 * Production builds do NOT use this proxy — FastAPI serves static assets same-origin.
 */
module.exports = [
  {
    context: ["/api", "/health"],
    target: "http://127.0.0.1:8000",
    secure: false,
    changeOrigin: true,
    ws: false,
    onProxyReq(proxyReq) {
      proxyReq.setHeader("Host", "127.0.0.1:8000");
      proxyReq.setHeader("Origin", "http://127.0.0.1:8000");
      proxyReq.setHeader("Sec-Fetch-Site", "same-origin");
    },
  },
];
