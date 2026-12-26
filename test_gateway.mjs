import assert from "node:assert/strict";
import test from "node:test";
import gateway from "./api/gateway.mjs";

const req = (path) => new Request("https://demo.example"+path, {
  method: "POST", headers: {Authorization:"Bearer test", Cookie:"private=yes"},
  body: JSON.stringify({action:"test"}),
});

test("cold start retries only health checks", async t => {
  const calls = [];
  t.mock.method(globalThis,"fetch",async (url, opts) => {
    calls.push(new URL(url).pathname);
    if (calls.length === 1) return new Response("Bad Gateway", {status:502});
    if (calls.length === 2) return Response.json({ok:true});
    assert.equal(opts.headers.get("Authorization"),"Bearer test");
    assert.equal(opts.headers.has("Cookie"),false);
    return Response.json({ok:true});
  });
  const r = await gateway.fetch(req("/api/gateway?route=mcp"));
  assert.equal(r.status,200);
  assert.deepEqual(calls,["/healthz","/healthz","/mcp"]);
});

test("network failure does not replay checkout", async t => {
  const f = t.mock.method(globalThis,"fetch",async () => { throw Error("offline"); });
  const r = await gateway.fetch(req("/api/tools/place_order"));
  assert.equal(r.status,503);
  assert.equal(f.mock.callCount(),1);
});
