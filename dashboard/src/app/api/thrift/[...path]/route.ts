// Passes dashboard data calls to the Thrift AI backend's /api endpoints, adding the admin
// token on the server so it never reaches the browser. Streams responses through, which
// keeps the live feed (server-sent events) working.
import type { NextRequest } from "next/server";

const ALLOWED_PREFIXES = ["usage/", "requests", "task-types", "projects/", "events", "live", "keys", "fx", "budgets", "budget-alerts"];

async function forward(request: NextRequest, ctx: RouteContext<"/api/thrift/[...path]">) {
  const { path } = await ctx.params;
  const joined = path.map(encodeURIComponent).join("/");
  if (!ALLOWED_PREFIXES.some((p) => joined === p || joined.startsWith(p))) {
    return Response.json({ detail: "Not found." }, { status: 404 });
  }
  const base = (process.env.THRIFT_API_URL || "http://localhost:8000").replace(/\/$/, "");
  const url = `${base}/api/${joined}${request.nextUrl.search}`;
  const hasBody = request.method !== "GET" && request.method !== "HEAD";

  let upstream: Response;
  try {
    upstream = await fetch(url, {
      method: request.method,
      headers: {
        authorization: `Bearer ${process.env.THRIFT_ADMIN_TOKEN ?? ""}`,
        ...(hasBody ? { "content-type": "application/json" } : {}),
      },
      body: hasBody ? await request.text() : undefined,
      cache: "no-store",
      signal: request.signal,
    });
  } catch {
    return Response.json({ detail: "Can't reach the Thrift AI proxy. Is it running?" }, { status: 502 });
  }

  const headers = new Headers();
  for (const name of ["content-type", "cache-control"]) {
    const value = upstream.headers.get(name);
    if (value) headers.set(name, value);
  }
  headers.set("x-accel-buffering", "no");
  return new Response(upstream.body, { status: upstream.status, headers });
}

export const GET = forward;
export const PUT = forward;
export const PATCH = forward;
export const POST = forward;
export const DELETE = forward;
