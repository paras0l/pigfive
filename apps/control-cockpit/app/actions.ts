"use server";

import { redirect } from "next/navigation";
import { ControlApiError, controlRequest } from "./control-api";
import { endControlSession, hasControlSession, startControlSession } from "./control-auth";
import { href, isLearnerId, maxTokenLimit, offsetParam, userFilters } from "./dashboard/format";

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

function userListQuery(formData: FormData) {
  const offset = formData.get("offset");
  return {
    view: "users",
    ...userFilters(Object.fromEntries(formData)),
    offset: offsetParam({ offset: typeof offset === "string" ? offset : undefined }),
  };
}

export async function revokeSessions(formData: FormData): Promise<void> {
  if (!(await hasControlSession())) redirect("/");

  const learnerId = formData.get("learner_id");
  const destination = href(userListQuery(formData));
  if (!isLearnerId(learnerId)) {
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

function usageActionTarget(formData: FormData) {
  const learnerId = formData.get("learner_id");
  const list = userListQuery(formData);

  if (!isLearnerId(learnerId)) redirect(href({ ...list, notice: "usage-user-invalid" }));

  return {
    path: `/users/${encodeURIComponent(learnerId)}/usage`,
    destination: href({ ...list, learner_id: learnerId }),
  };
}

function readTokenLimit(value: FormDataEntryValue | null) {
  if (typeof value !== "string") return undefined;
  const limit = Number(value);
  return Number.isInteger(limit) && limit >= 1 && limit <= maxTokenLimit ? limit : undefined;
}

export async function changeUserTokenLimit(formData: FormData): Promise<void> {
  if (!(await hasControlSession())) redirect("/");
  const { path, destination } = usageActionTarget(formData);
  const requested = formData.get("token_limit");
  const expected = formData.get("expected_limit_override");
  const limit = requested === "default" ? null : readTokenLimit(requested);
  const expectedLimit = expected === "" ? null : readTokenLimit(expected);

  if (limit === undefined || expectedLimit === undefined) redirect(`${destination}&notice=usage-limit-invalid`);

  try {
    await controlRequest(`${path}/limit`, {
      method: "PUT",
      body: JSON.stringify({ token_limit: limit, expected_limit_override: expectedLimit }),
    });
  } catch (reason) {
    const notice = reason instanceof ControlApiError && reason.status === 409 ? "usage-conflict" : "usage-limit-error";
    redirect(`${destination}&notice=${notice}`);
  }
  redirect(`${destination}&notice=${limit === null ? "usage-default-restored" : "usage-limit-updated"}`);
}

export async function resetUserTokenUsage(formData: FormData): Promise<void> {
  if (!(await hasControlSession())) redirect("/");
  const { path, destination } = usageActionTarget(formData);
  const expected = formData.get("expected_reset_at");

  if (typeof expected !== "string" || (expected !== "" && (expected.length > 40 || !Number.isFinite(Date.parse(expected))))) {
    redirect(`${destination}&notice=usage-reset-error`);
  }

  try {
    await controlRequest(`${path}/reset`, {
      method: "POST",
      body: JSON.stringify({ expected_reset_at: expected || null }),
    });
  } catch (reason) {
    const notice = reason instanceof ControlApiError && reason.status === 409 ? "usage-conflict" : "usage-reset-error";
    redirect(`${destination}&notice=${notice}`);
  }
  redirect(`${destination}&notice=usage-reset-done`);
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
