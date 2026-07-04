/**
 * IntelliTrade NEXUS — Cloudflare Edge Worker
 *
 * Responsibilities:
 *  1. Proxy all requests to the Fly.io origin
 *  2. Edge-cache read-only API responses (market data, flow, causal graph)
 *  3. Pass through WebSocket upgrades without caching
 *  4. Pass through auth, write endpoints, and WS without caching
 *  5. Add security headers on all responses
 */

const ORIGIN = "https://intellitrade-nexus.fly.dev";

// Cache TTLs (seconds) per path prefix
const CACHE_RULES = [
  { prefix: "/market/",   ttl: 30,  label: "market-data"  },
  { prefix: "/flow/",     ttl: 15,  label: "flow-feed"    },
  { prefix: "/causal/",   ttl: 60,  label: "causal-graph" },
  { prefix: "/alerts/",   ttl: 10,  label: "alerts"       },
  { prefix: "/compete/leaderboard", ttl: 60, label: "leaderboard" },
  { prefix: "/calendar/", ttl: 300, label: "calendar"     },
  { prefix: "/health",    ttl: 5,   label: "health"       },
];

// Never cache these prefixes
const PASSTHROUGH_PREFIXES = [
  "/auth/",
  "/ws/",
  "/agents/",
  "/users/",
  "/compete/register",
  "/compete/xp",
];

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    const path = url.pathname;

    // ── WebSocket upgrade — pass through immediately ─────────────────────────
    const upgradeHeader = request.headers.get("Upgrade");
    if (upgradeHeader?.toLowerCase() === "websocket") {
      return proxyToOrigin(request, url);
    }

    // ── Non-GET requests — pass through without caching ─────────────────────
    if (request.method !== "GET") {
      return proxyToOrigin(request, url);
    }

    // ── Passthrough paths — no cache ─────────────────────────────────────────
    if (PASSTHROUGH_PREFIXES.some(p => path.startsWith(p))) {
      return proxyToOrigin(request, url);
    }

    // ── Cacheable GET request ─────────────────────────────────────────────────
    const rule = CACHE_RULES.find(r => path.startsWith(r.prefix));
    if (!rule) {
      return proxyToOrigin(request, url);
    }

    const cacheKey = `${rule.label}:${path}${url.search}`;

    // Try KV edge cache first
    if (env.EDGE_CACHE) {
      const cached = await env.EDGE_CACHE.get(cacheKey, { type: "text" });
      if (cached) {
        return buildCachedResponse(cached, rule, { hit: true });
      }
    }

    // Cache miss — fetch from origin
    const originResponse = await proxyToOrigin(request, url);

    // Only cache successful JSON responses
    if (
      originResponse.ok &&
      originResponse.headers.get("content-type")?.includes("application/json") &&
      env.EDGE_CACHE
    ) {
      const body = await originResponse.clone().text();
      ctx.waitUntil(
        env.EDGE_CACHE.put(cacheKey, body, { expirationTtl: rule.ttl })
      );
      return buildCachedResponse(body, rule, { hit: false });
    }

    return withSecurityHeaders(originResponse);
  },
};

// ── Helpers ──────────────────────────────────────────────────────────────────

async function proxyToOrigin(request, url) {
  const originURL = new URL(url.pathname + url.search, ORIGIN);
  const originRequest = new Request(originURL.toString(), {
    method: request.method,
    headers: request.headers,
    body: request.body,
    redirect: "follow",
  });
  const response = await fetch(originRequest);
  return withSecurityHeaders(response);
}

function buildCachedResponse(body, rule, { hit }) {
  return new Response(body, {
    status: 200,
    headers: {
      "Content-Type": "application/json",
      "Cache-Control": `public, max-age=${rule.ttl}`,
      "X-Cache": hit ? "HIT" : "MISS",
      "X-Cache-TTL": String(rule.ttl),
      "X-Cache-Label": rule.label,
      ...securityHeaders(),
    },
  });
}

function withSecurityHeaders(response) {
  const newHeaders = new Headers(response.headers);
  for (const [k, v] of Object.entries(securityHeaders())) {
    newHeaders.set(k, v);
  }
  return new Response(response.body, {
    status: response.status,
    statusText: response.statusText,
    headers: newHeaders,
  });
}

function securityHeaders() {
  return {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Strict-Transport-Security": "max-age=31536000; includeSubDomains",
    "X-Powered-By": "IntelliTrade NEXUS",
  };
}
