export interface LearnerIdentity {
  learner_id: string;
  nickname: string;
  email: string;
  invite_code: string;
  invited_count: number;
  account_type: "registered" | "experience" | "guest";
}

export interface LearnerAccount {
  learner_id: string;
  nickname: string;
}

interface PasswordAccountSelection {
  accounts: LearnerAccount[];
  login_token: string;
}

export class AuthApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly retryAfterSeconds: number | null = null,
  ) {
    super(message);
  }
}

async function authRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(`/api/learner/v1/auth/${path}`, {
    ...init,
    credentials: "include",
    cache: "no-store",
    headers: { "Content-Type": "application/json", ...init?.headers },
  });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as {
      detail?: unknown;
    } | null;
    const retryAfter = response.headers.get("Retry-After");
    throw new AuthApiError(
      typeof body?.detail === "string" ? body.detail : "authentication_request_failed",
      response.status,
      retryAfter && /^\d+$/.test(retryAfter) ? Number(retryAfter) : null,
    );
  }
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

export function getSession(): Promise<LearnerIdentity> {
  return authRequest("session");
}

export function requestEmailCode(email: string): Promise<{
  resend_after_seconds: number;
  delivery_mode?: "smtp" | "console";
}> {
  return authRequest("email-verifications", {
    method: "POST",
    body: JSON.stringify({ email }),
  });
}

export function confirmEmailCode(
  email: string,
  code: string,
): Promise<{ verification_token: string }> {
  return authRequest("email-verifications/confirm", {
    method: "POST",
    body: JSON.stringify({ email, code }),
  });
}

export function lookupAccounts(
  email: string,
  verificationToken: string,
): Promise<{ accounts: LearnerAccount[] }> {
  return authRequest("lookup", {
    method: "POST",
    body: JSON.stringify({ email, verification_token: verificationToken }),
  });
}

export function loginAccount(
  email: string,
  verificationToken: string,
  learnerId: string,
): Promise<LearnerIdentity> {
  return authRequest("login", {
    method: "POST",
    body: JSON.stringify({
      email,
      verification_token: verificationToken,
      learner_id: learnerId,
    }),
  });
}

export function loginWithPassword(
  email: string,
  password: string,
): Promise<LearnerIdentity | PasswordAccountSelection> {
  return authRequest("password-login", {
    method: "POST",
    body: JSON.stringify({ email, password }),
  });
}

export function completePasswordLogin(
  email: string,
  loginToken: string,
  learnerId: string,
): Promise<LearnerIdentity> {
  return authRequest("password-login/complete", {
    method: "POST",
    body: JSON.stringify({ email, login_token: loginToken, learner_id: learnerId }),
  });
}

export function updatePassword({
  email,
  password,
  currentPassword,
  verificationToken,
}: {
  email: string;
  password: string;
  currentPassword?: string;
  verificationToken?: string;
}): Promise<void> {
  return authRequest("password", {
    method: "PUT",
    body: JSON.stringify({
      email,
      password,
      current_password: currentPassword,
      verification_token: verificationToken,
    }),
  });
}

export function registerAccount(
  email: string,
  verificationToken: string,
  nickname: string,
  inviteCode: string,
): Promise<LearnerIdentity> {
  return authRequest("register", {
    method: "POST",
    body: JSON.stringify({
      email,
      verification_token: verificationToken,
      nickname,
      invite_code: inviteCode,
    }),
  });
}

export function loginWithExperienceCode(
  experienceCode: string,
  username: string,
): Promise<LearnerIdentity> {
  return authRequest("experience-login", {
    method: "POST",
    body: JSON.stringify({ experience_code: experienceCode, username }),
  });
}

export function loginAsGuest(): Promise<LearnerIdentity> {
  return authRequest("guest-login", { method: "POST" });
}

export function upgradeGuestAccount(
  email: string,
  verificationToken: string,
  inviteCode: string,
): Promise<LearnerIdentity> {
  return authRequest("upgrade-guest", {
    method: "POST",
    body: JSON.stringify({
      email,
      verification_token: verificationToken,
      invite_code: inviteCode,
    }),
  });
}

export function logoutAccount(): Promise<void> {
  return authRequest("logout", { method: "POST" });
}

export function authErrorMessage(reason: unknown): string {
  if (!(reason instanceof AuthApiError)) return "连接未完成，请检查网络后重试。";
  const messages: Record<string, string> = {
    valid_email_required: "请输入有效邮箱地址。",
    email_verification_required: "邮箱验证已过期，请重新获取验证码。",
    verification_resend_too_soon: "验证码刚刚发送，请稍后再试。",
    verification_code_invalid_or_expired: "验证码错误或已经过期，请检查或重新发送。",
    verification_attempts_exhausted: "尝试次数过多，请重新获取验证码。",
    invalid_invitation_code: "邀请码无效，请向邀请人确认。",
    verification_email_unavailable: "验证码邮件暂时无法发送，请稍后重试。",
    invalid_email_or_password: "邮箱或密码错误。若已多次尝试，请稍后重试或使用验证码。",
    password_login_expired: "账号选择已过期，请重新输入密码。",
    invalid_password_length: "请输入 15 至 128 个字符的密码。",
    current_password_required: "此邮箱已设置密码，请填写当前密码。",
    current_password_invalid: "当前密码错误。若已多次尝试，请稍后重试。",
    experience_code_invalid_or_unavailable: "体验码无效、已到期或名额已满。",
    experience_username_required: "请输入用于保存体验进度的用户名。",
    guest_account_required: "当前账号已完成邮箱绑定，刷新页面后可查看最新状态。",
    authentication_required: "登录状态已过期，请重新登录。",
  };
  return messages[reason.message]
    ?? (reason.status >= 500 ? "学习服务暂时无法连接，请稍后重试。" : "请求未完成，请检查填写的信息后重试。");
}
