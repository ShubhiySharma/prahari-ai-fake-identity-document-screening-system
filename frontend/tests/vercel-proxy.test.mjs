import test from "node:test";
import assert from "node:assert/strict";

const proxyModule = await import("../../api/proxy.mjs");
const { proxyRequest } = proxyModule;

function makeEnv(overrides = {}) {
  return {
    PRAHARI_BACKEND_URL: "https://backend.example.com",
    PRAHARI_API_KEY: "secret-key",
    ...overrides,
  };
}

test("Vercel proxy returns 503 when the backend URL is missing", async () => {
  const request = new Request("https://site.vercel.app/api/health");
  const response = await proxyRequest(request, {});
  assert.equal(response.status, 503);
  assert.match(await response.text(), /not configured/i);
});

test("Vercel proxy forwards the request and injects the server-side API key", async () => {
  const calls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input, init) => {
    calls.push({ input, init });
    return new Response(new Uint8Array([1, 2, 3]), {
      status: 200,
      headers: {
        "content-type": "application/pdf",
        "content-disposition": 'attachment; filename="report.pdf"',
        "content-encoding": "gzip",
      },
    });
  };
  try {
    const request = new Request("https://site.vercel.app/api/report/abc?format=pdf", {
      method: "GET",
      headers: {
        accept: "application/pdf",
        "x-api-key": "client-supplied-key",
      },
    });
    const response = await proxyRequest(request, makeEnv());

    assert.equal(response.status, 200);
    assert.equal(calls.length, 1);
    assert.equal(calls[0].input, "https://backend.example.com/api/report/abc?format=pdf");
    assert.equal(calls[0].init.headers.get("x-api-key"), "secret-key");
    assert.equal(calls[0].init.headers.get("accept"), "application/pdf");
    assert.equal(response.headers.get("content-type"), "application/pdf");
    assert.equal(response.headers.get("content-disposition"), 'attachment; filename="report.pdf"');
    assert.equal(response.headers.get("content-encoding"), null);
    assert.deepEqual(Array.from(new Uint8Array(await response.arrayBuffer())), [1, 2, 3]);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Vercel proxy streams POST bodies without embedding the key in the browser", async () => {
  const calls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input, init) => {
    calls.push({ input, init });
    return new Response("ok", { status: 201, headers: { "content-type": "text/plain" } });
  };
  try {
    const request = new Request("https://site.vercel.app/api/analyze", {
      method: "POST",
      headers: { "content-type": "multipart/form-data; boundary=abc" },
      body: "payload",
    });
    const response = await proxyRequest(request, makeEnv());
    assert.equal(response.status, 201);
    assert.equal(calls[0].init.method, "POST");
    assert.equal(calls[0].init.duplex, "half");
    assert.equal(calls[0].init.body instanceof ReadableStream, true);
    assert.equal(await new Response(calls[0].init.body).text(), "payload");
    assert.equal(response.headers.get("content-type"), "text/plain");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Vercel proxy forwards the idempotency key header", async () => {
  const calls = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async (input, init) => {
    calls.push({ input, init });
    return new Response("{}", { status: 202, headers: { "content-type": "application/json" } });
  };
  try {
    const request = new Request("https://site.vercel.app/api/screening/jobs", {
      method: "POST",
      headers: {
        "content-type": "multipart/form-data; boundary=abc",
        "idempotency-key": "key-123",
        "x-api-key": "client-value",
      },
      body: "payload",
    });
    const response = await proxyRequest(request, makeEnv());
    assert.equal(response.status, 202);
    assert.equal(calls[0].init.headers.get("idempotency-key"), "key-123");
    assert.equal(calls[0].init.headers.get("x-api-key"), "secret-key");
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Vercel proxy returns 502 without leaking backend errors", async () => {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = async () => {
    throw new Error("dial tcp 10.0.0.1:8080: connect: connection refused");
  };
  try {
    const request = new Request("https://site.vercel.app/api/health");
    const response = await proxyRequest(request, makeEnv());
    assert.equal(response.status, 502);
    const body = await response.text();
    assert.match(body, /unreachable/i);
    assert.doesNotMatch(body, /10\.0\.0\.1/);
  } finally {
    globalThis.fetch = originalFetch;
  }
});

test("Vercel proxy rejects an invalid backend URL", async () => {
  const request = new Request("https://site.vercel.app/api/health");
  const response = await proxyRequest(request, {
    PRAHARI_BACKEND_URL: "https://backend.example.com/private",
    PRAHARI_API_KEY: "secret",
  });
  assert.equal(response.status, 503);
});

test("Vercel proxy only forwards /api/ paths", async () => {
  const request = new Request("https://site.vercel.app/internal");
  const response = await proxyRequest(request, makeEnv());
  assert.equal(response.status, 404);
});
