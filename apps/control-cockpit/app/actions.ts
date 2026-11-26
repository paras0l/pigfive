"use server";

import { redirect } from "next/navigation";
import { ControlApiError, controlRequest } from "./control-api";
import { endControlSession, hasControlSession, startControlSession } from "./control-auth";

export async function login(formData: FormData): Promise<void> {
  if (!(await startControlSession(formData.get("token")))) {
    redirect("/?notice=invalid-key");
  }
  redirect("/");
}

export async function logout(): Promise<void> {
  await endControlSession();
  redirect("/");
}

export async function revokeSessions(formData: FormData): Promise<void> {
  if (!(await hasControlSession())) redirect("/");

  const learnerId = formData.get("learner_id");
  const offset = formData.get("offset");
  const page = typeof offset === "string" && /^\d{1,10}$/.test(offset) && Number(offset) <= 2_147_483_647
    ? `&offset=${offset}` : "";
  const destination = `/?view=users${page}`;
  if (typeof learnerId !== "string" || !/^[A-Za-z0-9_-]{1,128}$/.test(learnerId)) {
    redirect(`${destination}&notice=revoke-error`);
  }

  let result: { revoked_sessions: number };
  try {
    result = await controlRequest(`/users/${encodeURIComponent(learnerId)}/revoke-sessions`, {
      method: "POST",
    });
  } catch {
    redirect(`${destination}&notice=revoke-error`);
  }
  redirect(`${destination}&revoked=${result.revoked_sessions}`);
}

export async function updateToolPolicy(formData: FormData): Promise<void> {
  if (!(await hasControlSession())) redirect("/");

  const name = formData.get("tool_name");
  const enabled = formData.get("enabled");
  const version = formData.get("expected_version");
  const destination = "/?view=agent&section=tools";
  if (
    typeof name !== "string" || !/^[A-Za-z0-9_-][A-Za-z0-9_.-]{0,127}$/.test(name) ||
    (enabled !== "true" && enabled !== "false") ||
    typeof version !== "string" || !/^\d{1,10}$/.test(version) || Number(version) >= 2_147_483_647
  ) {
    redirect(`${destination}&notice=policy-error`);
  }

  try {
    await controlRequest(`/tools/${encodeURIComponent(name)}/policy`, {
      method: "PUT",
      body: JSON.stringify({ enabled: enabled === "true", expected_version: Number(version) }),
    });
  } catch (reason) {
    const notice = reason instanceof ControlApiError && reason.status === 409
      ? "policy-conflict" : "policy-error";
    redirect(`${destination}&notice=${notice}`);
  }
  redirect(`${destination}&notice=policy-updated`);
}
