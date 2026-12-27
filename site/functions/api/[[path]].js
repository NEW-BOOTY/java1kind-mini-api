// API-mini /api/* proxy (SaaS Phase 1):
//   /api/health, /api/check and every other /api/* path -> the real
//   zero-trust gateway (tunnel hostname), which proxies to the governance
//   API on :8765. The caller's X-API-Key / Authorization headers are
//   forwarded untouched: the gateway validates bootstrap AND customer fac_
//   keys, resolves the tenant from the key, and meters customer calls.
//   /api/keys, /api/keys/<id>, /api/usage, /api/entitlements, /api/checkout
//   -> the customer accounts service (session-cookie auth), NOT the gateway.
//   /api/checkout MUST go to the customers service: it is session-authed and
//   creates the Stripe session; the gateway rejects it with 401 (it expects
//   an X-API-Key), which left the dashboard Buy/Subscribe buttons dead.
// No key is held or sent by this function. Unreachable upstream -> honest
// 502 JSON, never a mock.
// Copyright © 2026 Devin B. Royal. All Rights Reserved.
const GATEWAY = "https://api-mini-gateway.java1kind.xyz";
const CUSTOMERS = "https://api-mini-customers.java1kind.xyz";

function outHeaders(resp) {
  const headers = new Headers();
  const ct = resp.headers.get("Content-Type");
  if (ct) headers.set("Content-Type", ct);
  const loc = resp.headers.get("Location");
  if (loc) headers.set("Location", loc);
  if (resp.headers.getSetCookie) {
    for (const c of resp.headers.getSetCookie()) headers.append("Set-Cookie", c);
  } else {
    const sc = resp.headers.get("Set-Cookie");
    if (sc) headers.set("Set-Cookie", sc);
  }
  return headers;
}

async function proxy(base, targetPath, request) {
  try {
    const init = { method: request.method, redirect: "manual", headers: {} };
    for (const h of ["Content-Type", "X-API-Key", "Authorization", "Cookie", "Accept"]) {
      const v = request.headers.get(h);
      if (v) init.headers[h] = v;
    }
    if (request.method !== "GET" && request.method !== "HEAD") {
      init.body = await request.text();
    }
    const resp = await fetch(base + targetPath, { ...init, signal: AbortSignal.timeout(15000) });
    const body = await resp.text();
    return new Response(body, { status: resp.status, headers: outHeaders(resp) });
  } catch (e) {
    return new Response(JSON.stringify({ error: "upstream_unreachable", detail: String(e).slice(0, 200) }),
      { status: 502, headers: { "Content-Type": "application/json" } });
  }
}

export async function onRequest(context) {
  const url = new URL(context.request.url);
  const path = url.pathname.replace(/^\/api\//, "");
  if (path === "keys" || path.startsWith("keys/") || path === "usage" || path === "entitlements" || path === "checkout" || path === "platform-status") {
    return proxy(CUSTOMERS, url.pathname + url.search, context.request);
  }
  const target = { health: "/health", check: "/check" }[path] || ("/api/" + path);
  return proxy(GATEWAY, target + url.search, context.request);
}
// Copyright © 2026 Devin B. Royal. All Rights Reserved.
