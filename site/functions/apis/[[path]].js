// API-mini /apis/* proxy (SaaS Phase 2): hosted catalog API execution.
// Forwards /apis/<slug>/* untouched to the zero-trust gateway, which
// requires a customer fac_ key, checks the caller's hosting entitlement
// for <slug>, and proxies to the on-demand runner's scaffold instance.
// No key is held or sent by this function.
// Copyright © 2026 Devin B. Royal. All Rights Reserved.
const GATEWAY = "https://api-mini-gateway.java1kind.xyz";

export async function onRequest(context) {
  const url = new URL(context.request.url);
  try {
    const init = { method: context.request.method, redirect: "manual", headers: {} };
    for (const h of ["Content-Type", "X-API-Key", "Authorization", "Accept"]) {
      const v = context.request.headers.get(h);
      if (v) init.headers[h] = v;
    }
    if (context.request.method !== "GET" && context.request.method !== "HEAD") {
      init.body = await context.request.text();
    }
    const resp = await fetch(GATEWAY + url.pathname + url.search, { ...init, signal: AbortSignal.timeout(30000) });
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
