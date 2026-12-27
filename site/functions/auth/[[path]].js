// API-mini /auth/* proxy -> customer accounts service (register, login,
// logout). Cookies and redirects pass through untouched; the session cookie
// is issued by the service itself (HttpOnly, Secure, SameSite=Lax).
// Copyright © 2026 Devin B. Royal. All Rights Reserved.
const CUSTOMERS = "https://api-mini-customers.java1kind.xyz";

export async function onRequest(context) {
  const url = new URL(context.request.url);
  try {
    const init = { method: context.request.method, redirect: "manual", headers: {} };
    for (const h of ["Content-Type", "Cookie", "Accept"]) {
      const v = context.request.headers.get(h);
      if (v) init.headers[h] = v;
    }
    if (context.request.method !== "GET" && context.request.method !== "HEAD") {
      init.body = await context.request.text();
    }
    const resp = await fetch(CUSTOMERS + url.pathname + url.search, { ...init, signal: AbortSignal.timeout(15000) });
    const headers = new Headers();
    for (const h of ["Content-Type", "Location"]) {
      const v = resp.headers.get(h);
      if (v) headers.set(h, v);
    }
    if (resp.headers.getSetCookie) {
      for (const c of resp.headers.getSetCookie()) headers.append("Set-Cookie", c);
    }
    return new Response(await resp.text(), { status: resp.status, headers });
  } catch (e) {
    return new Response(JSON.stringify({ error: "upstream_unreachable", detail: String(e).slice(0, 200) }),
      { status: 502, headers: { "Content-Type": "application/json" } });
  }
}
// Copyright © 2026 Devin B. Royal. All Rights Reserved.
