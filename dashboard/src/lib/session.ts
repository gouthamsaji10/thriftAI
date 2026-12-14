// A signed, expiring session cookie. The dashboard has one shared admin password for now
// (THRIFT_ADMIN_TOKEN), so the session only needs to prove "this browser logged in".
import { createHmac, timingSafeEqual } from "node:crypto";

export const SESSION_COOKIE = "thrift_session";
export const SESSION_MAX_AGE_SECONDS = 60 * 60 * 12; // 12 hours

function secret(): string {
  const value = process.env.THRIFT_SESSION_SECRET || process.env.THRIFT_ADMIN_TOKEN;
  if (!value) throw new Error("THRIFT_ADMIN_TOKEN is not set");
  return value;
}

function sign(payload: string): string {
  return createHmac("sha256", secret()).update(payload).digest("base64url");
}

export function createSessionValue(now = Date.now()): string {
  const expires = String(Math.floor(now / 1000) + SESSION_MAX_AGE_SECONDS);
  return `${expires}.${sign(expires)}`;
}

export function isValidSession(value: string | undefined, now = Date.now()): boolean {
  if (!value) return false;
  const [expires, signature] = value.split(".");
  if (!expires || !signature || !/^\d+$/.test(expires)) return false;
  if (Number(expires) * 1000 < now) return false;
  const expected = Buffer.from(sign(expires));
  const given = Buffer.from(signature);
  return expected.length === given.length && timingSafeEqual(expected, given);
}

// The login password is THRIFT_DASHBOARD_PASSWORD, or the admin token when that isn't set.
export function passwordMatches(given: string): boolean {
  const expected = Buffer.from(process.env.THRIFT_DASHBOARD_PASSWORD || process.env.THRIFT_ADMIN_TOKEN || "");
  const actual = Buffer.from(given);
  return expected.length > 0 && expected.length === actual.length && timingSafeEqual(expected, actual);
}
