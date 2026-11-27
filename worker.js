export function configuredApiOrigin(value) {
  try {
    const url = new URL(value);
    if (url.protocol !== "https:" || url.pathname !== "/" || url.search || url.hash || url.username || url.password || url.hostname === "your_python_api_host") return "'none'";
    return url.origin;
  } catch {
    return "'none'";
  }
}

const securityHeaders = (apiOrigin, serviceOrigin) => ({
  "Content-Security-Policy": `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:${serviceOrigin}; media-src 'self' blob:; connect-src 'self' ${apiOrigin}${serviceOrigin}; worker-src 'self' blob:; object-src 'none'; base-uri 'self'; form-action 'self'; frame-ancestors 'none'`,
  "Permissions-Policy": "camera=(self), microphone=(), geolocation=(self)",
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
  "X-Frame-Options": "DENY",
});

function apiUnavailable() {
  return Response.json({ detail: "The attendance API is unavailable." }, { status: 503 });
}

async function forwardApi(request, url, origin) {
  if (origin === "'none'" || origin === url.origin) {
    return apiUnavailable();
  }
  const target = new URL(origin);
  target.pathname = url.pathname.slice("/api".length) || "/";
  target.search = url.search;
  try {
    const upstream = await fetch(new Request(target, request), { redirect: "manual" });
    if (upstream.status >= 300 && upstream.status < 400) return apiUnavailable();
    return upstream;
  } catch {
    return apiUnavailable();
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const isApi = url.pathname === "/api" || url.pathname.startsWith("/api/");
    const apiOrigin = configuredApiOrigin(env.API_ORIGIN);
    const response = isApi ? await forwardApi(request, url, apiOrigin) : await env.ASSETS.fetch(request);
    const headers = new Headers(response.headers);
    const serviceOrigin = configuredApiOrigin(env.NEON_SERVICE_ORIGIN);
    const serviceSource = serviceOrigin === "'none'" ? "" : ` ${serviceOrigin}`;
    for (const [name, value] of Object.entries(securityHeaders(apiOrigin, serviceSource))) headers.set(name, value);
    if (isApi || url.pathname === "/") headers.set("Cache-Control", "no-store");
    return new Response(response.body, {
      status: response.status,
      statusText: response.statusText,
      headers,
    });
  },
};
