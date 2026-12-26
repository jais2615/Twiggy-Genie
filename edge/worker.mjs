// Only forward Twiggy traffic to this fixed origin. Never forward cookies.
const origin = "https://twiggy-genie-ifrt.onrender.com";
const unavailable = () => Response.json({detail:"The kitchen is waking up. Please try again shortly."},
  {status:503,headers:{"Retry-After":"5","Cache-Control":"no-store"}});

async function ready() {
  const deadline = Date.now() + 75000;
  do {
    try {
      const r = await fetch(origin + "/healthz", {redirect:"manual", signal:AbortSignal.timeout(12000)});
      if (r.ok && (await r.json()).ok === true) return true;
      await r.body?.cancel();
    } catch {}
    await new Promise(resolve => setTimeout(resolve, 2500));
  } while (Date.now() < deadline);
  return false;
}

export default {
  async fetch(request) {
    const url = new URL(request.url);
    // Mount the complete Twiggy application at /twiggy. The host owns root /mcp.
    const path = url.pathname.replace(/^\/twiggy(?=\/|$)/, "") || "/";
    const method = request.method;
    if (path === "/" && ["GET","HEAD"].includes(method))
      return new Response(method === "HEAD" ? null : page, {headers:{
        "Content-Type":"text/html; charset=utf-8","Cache-Control":"no-cache",
        "Referrer-Policy":"no-referrer","X-Content-Type-Options":"nosniff"
      }});
    if (path === "/favicon.ico") return new Response(null,{status:204});
    if (!/^\/(healthz|mcp|api\/[a-zA-Z0-9_/-]+)$/.test(path))
      return new Response("Not found",{status:404});
    if (request.headers.has("Origin") && request.headers.get("Origin") !== url.origin)
      return new Response("Invalid origin",{status:403});
    const headers = new Headers();
    for (const key of ["Authorization","Accept","Content-Type","MCP-Protocol-Version","Mcp-Session-Id","Last-Event-ID"]) {
      if (request.headers.has(key)) headers.set(key,request.headers.get(key));
    }
    // Probe first for direct API clients. Never retry a state-changing call.
    if ((path === "/mcp" || path === "/api/eval/token") && !await ready()) return unavailable();
    try {
      const upstream = await fetch(origin+path+url.search, {method,headers,body:request.body,redirect:"manual"});
      const out = new Headers({"Cache-Control":"no-store"});
      for(const key of ["Content-Type","WWW-Authenticate","Mcp-Session-Id","Retry-After"]) {
        if(upstream.headers.has(key)) out.set(key,upstream.headers.get(key));
      }
      return new Response(upstream.body,{status:upstream.status,headers:out});
    } catch {
      return Response.json({detail:"Connection lost. Check your cart and orders before trying again."},{status:503});
    }
  }
};
