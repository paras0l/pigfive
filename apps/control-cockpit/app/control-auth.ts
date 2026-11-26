import "server-only";

import { createHash, createHmac, randomBytes, timingSafeEqual } from "node:crypto";
import { cookies } from "next/headers";

const cookieName = "pigfive_control_session";
const lifetimeSeconds = 8 * 60 * 60;

export function controlToken(): string | undefined {
  const token = process.env.PIGFIVE_CONTROL_TOKEN;
  if (token && token.length >= 32 && token.length <= 128 && !/[^A-Za-z0-9_-]/.test(token)) {
    return token;
  }
}

function equal(left: string, right: string): boolean {
  return timingSafeEqual(
    createHash("sha256").update(left).digest(),
    createHash("sha256").update(right).digest(),
  );
}

function sign(session: string, token: string): string {
  return createHmac("sha256", token).update(`pigfive-cockpit:${session}`).digest("base64url");
}

export async function hasControlSession(): Promise<boolean> {
  const token = controlToken();
  const value = (await cookies()).get(cookieName)?.value;
  if (!token || !value) return false;

  const [expires, nonce, signature, extra] = value.split(".");
  if (!expires || !nonce || !signature || extra !== undefined) return false;
  const expiry = Number(expires);
  return (
    Number.isSafeInteger(expiry) &&
    expiry > Date.now() &&
    equal(signature, sign(`${expires}.${nonce}`, token))
  );
}

export async function startControlSession(candidate: FormDataEntryValue | null): Promise<boolean> {
  const token = controlToken();
  if (!token || typeof candidate !== "string" || candidate.length > 128 || !equal(candidate, token)) {
    return false;
  }

  const session = `${Date.now() + lifetimeSeconds * 1000}.${randomBytes(16).toString("base64url")}`;
  (await cookies()).set(cookieName, `${session}.${sign(session, token)}`, {
    httpOnly: true,
    sameSite: "strict",
    secure: process.env.PIGFIVE_ENV === "production",
    path: "/",
    maxAge: lifetimeSeconds,
  });
  return true;
}

export async function endControlSession(): Promise<void> {
  (await cookies()).delete(cookieName);
}
