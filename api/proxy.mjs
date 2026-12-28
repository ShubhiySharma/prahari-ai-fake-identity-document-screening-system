/*
 * Vercel Function: proxy /api/* to the FastAPI backend on Render.
 *
 * Required Vercel environment variables:
 *   PRAHARI_BACKEND_URL  https://prahari-api.onrender.com (plain text)
 *   PRAHARI_API_KEY      same value as the backend API_KEY (secret)
 *
 * vercel.json routes /api/* to this function and keeps the original request
 * path. The browser calls the Vercel origin, so the API key never reaches the
 * browser and no browser CORS preflight is needed.
 */

const FORWARD_REQUEST_HEADERS = [
  "accept",
  "content-type",
  "if-modified-since",
  "if-none-match",
  "range",
  "idempotency-key",
];

const DROP_RESPONSE_HEADERS = [
  "connection",
  "content-encoding",
  "content-length",
  "keep-alive",
  "proxy-authenticate",
  "proxy-authorization",
  "te",
  "trailer",
  "transfer-encoding",
  "upgrade",
];

function jsonError(status, detail) {
  return Response.json({ detail }, { status });
}

export function configuredBackend(env) {
  const raw = typeof env.PRAHARI_BACKEND_URL === "string"
    ? env.PRAHARI_BACKEND_URL.trim()
    : "";
  if (!raw) return null;
  let parsed;
  try {
    parsed = new URL(raw);
  } catch {
    return null;
  }
  if (!["http:", "https:"].includes(parsed.protocol)) return null;
  if (parsed.username || parsed.password) return null;
  if (parsed.pathname !== "/" && parsed.pathname !== "") return null;
  return `${parsed.protocol}//${parsed.host}`;
}

export async function proxyRequest(request, env) {
  const backend = configuredBackend(env);
  if (!backend) {
    return jsonError(503, "Backend service is not configured.");
  }

  const incoming = new URL(request.url);
  if (!incoming.pathname.startsWith("/api/")) {
    return jsonError(404, "Not found.");
  }
  const target = new URL(`${incoming.pathname}${incoming.search}`, backend);
  const headers = new Headers();
  for (const name of FORWARD_REQUEST_HEADERS) {
    const value = request.headers.get(name);
    if (value) headers.set(name, value);
  }

  const apiKey = typeof env.PRAHARI_API_KEY === "string"
    ? env.PRAHARI_API_KEY.trim()
    : "";
  if (apiKey) headers.set("X-API-Key", apiKey);

  const hasBody = !["GET", "HEAD"].includes(request.method);
  const init = {
    method: request.method,
    headers,
    body: hasBody ? request.body : undefined,
    redirect: "manual",
  };
  if (hasBody) init.duplex = "half";
  if (request.signal) init.signal = request.signal;
  try {
    const upstream = await fetch(target.toString(), init);
    const responseHeaders = new Headers(upstream.headers);
    for (const name of DROP_RESPONSE_HEADERS) {
      responseHeaders.delete(name);
    }
    return new Response(upstream.body, {
      status: upstream.status,
      statusText: upstream.statusText,
      headers: responseHeaders,
    });
  } catch {
    return jsonError(502, "Backend service is unreachable.");
  }
}

export default {
  fetch(request) {
    return proxyRequest(request, process.env);
  },
};
