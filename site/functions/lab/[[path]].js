// API-mini /lab/* proxy -> customer accounts service, which hosts the
// Live Engineering Lab module (/lab/info, /lab/score, /lab/verify/*,
// /lab/evidence/*, /lab/execute, /lab/generate). The lab page itself is
// the static /lab/index.html asset: exact /lab and /lab/ fall through to
// static serving via context.next().
// The visitor's real IP is forwarded so the lab's per-IP rate limits
// apply per visitor, not per proxy. No credentials are held or sent by
// this function. Execute/generate can take up to ~2 minutes (sandbox
// boot + generated test suites), hence the long timeout.
// Copyright © 2026 Devin B. Royal. All Rights Reserved.
const CUSTOMERS = "https://api-mini-customers.java1kind.xyz";

export async function onRequest(context) {
  const url = new URL(context.request.url);
  if (url.pathname === "/lab" || url.pathname === "/lab/") {
    return context.next();
  }
  try {
    const init = { method: context.request.method, redirect: "manual", headers: {} };
    for (const h of ["Content-Type", "Accept"]) {
      const v = context.request.headers.get(h);
      if (v) init.headers[h] = v;
    }
    const ip = context.request.headers.get("CF-Connecting-IP");
    if (ip) init.headers["X-Forwarded-For"] = ip;
    if (context.request.method !== "GET" && context.request.method !== "HEAD") {
      init.body = await context.request.text();
    }
    const resp = await fetch(CUSTOMERS + url.pathname + url.search, { ...init, signal: AbortSignal.timeout(150000) });
    const headers = new Headers();
    const ct = resp.headers.get("Content-Type");
    if (ct) headers.set("Content-Type", ct);
    return new Response(await resp.text(), { status: resp.status, headers });
  } catch (e) {
    return new Response(JSON.stringify({ error: "upstream_unreachable", detail: String(e).slice(0, 200) }),
      { status: 502, headers: { "Content-Type": "application/json" } });
  }
}
// Copyright © 2026 Devin B. Royal. All Rights Reserved.
