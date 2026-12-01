import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { createRef } from "react";
import { afterEach, expect, it, vi } from "vitest";

import { AccountSidebar } from "./account-sidebar";
import type { LearnerIdentity } from "./auth-api";
import { AccountLogin } from "./auth-login-flows";

const identity: LearnerIdentity = {
  learner_id: "learner_bound_0001",
  nickname: "小林",
  email: "lin@example.test",
  account_type: "registered",
  invite_code: "BINN-EXAMPLE",
  invited_count: 0,
};

function renderLogin(onAuthenticated = vi.fn()) {
  render(
    <AccountLogin
      serviceError={null}
      checkingConnection={false}
      onRetry={vi.fn()}
      onAuthenticated={onAuthenticated}
      onGuestLogin={vi.fn()}
      onExperienceOpen={vi.fn()}
      guestPending={false}
      guestError={null}
      experiencePending={false}
      experienceError={null}
    />,
  );
  return onAuthenticated;
}

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("keeps an unsuccessful send editable and accepts a prior code during the resend cooldown", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({ detail: "verification_email_unavailable" }, { status: 503 }))
    .mockResolvedValueOnce(Response.json(
      { detail: "verification_resend_too_soon" },
      { status: 429, headers: { "Retry-After": "45" } },
    ));
  vi.stubGlobal("fetch", fetch);
  renderLogin();

  fireEvent.change(screen.getByLabelText("邮箱"), { target: { value: identity.email } });
  fireEvent.click(screen.getByRole("button", { name: "获取验证码" }));
  expect(await screen.findByRole("alert")).toHaveTextContent("验证码邮件暂时无法发送");
  expect(screen.queryByLabelText("6 位验证码")).not.toBeInTheDocument();
  await waitFor(() => expect(screen.getByLabelText("邮箱")).not.toHaveAttribute("readonly"));

  fireEvent.click(screen.getByRole("button", { name: "获取验证码" }));
  expect(await screen.findByLabelText("6 位验证码")).toHaveFocus();
  expect(screen.getByRole("button", { name: /秒后可重发/ })).toBeDisabled();
  expect(screen.getByText("如果已收到尚未使用的验证码，可以继续输入。")).toBeVisible();
});

it("distinguishes console delivery from an emailed code", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue(
    Response.json({ delivery_mode: "console", resend_after_seconds: 60 }, { status: 202 }),
  ));
  renderLogin();
  fireEvent.change(screen.getByLabelText("邮箱"), { target: { value: identity.email } });
  fireEvent.click(screen.getByRole("button", { name: "获取验证码" }));

  expect(await screen.findByText("验证码已写入本地开发服务日志。")).toBeVisible();
  expect(screen.queryByText(/验证码已发送/)).not.toBeInTheDocument();
});

it("uses a password login token to enter the selected account", async () => {
  const fetch = vi.fn()
    .mockResolvedValueOnce(Response.json({
      accounts: [
        { learner_id: identity.learner_id, nickname: identity.nickname },
        { learner_id: "learner_bound_0002", nickname: "小周" },
      ],
      login_token: "password-selection-token",
    }))
    .mockResolvedValueOnce(Response.json(identity));
  vi.stubGlobal("fetch", fetch);
  const onAuthenticated = renderLogin();

  fireEvent.click(screen.getByRole("button", { name: "使用密码登录" }));
  expect(screen.getByLabelText("邮箱")).toHaveFocus();
  fireEvent.change(screen.getByLabelText("邮箱"), { target: { value: identity.email } });
  const passwordInput = screen.getByLabelText("密码");
  expect(passwordInput).toHaveAttribute("autocomplete", "current-password");
  fireEvent.change(passwordInput, { target: { value: "A test login passphrase" } });
  fireEvent.click(screen.getByRole("button", { name: "登录" }));

  expect(await screen.findByRole("heading", { name: "选择学习账号" })).toHaveFocus();
  expect(screen.queryByRole("button", { name: "创建并进入" })).not.toBeInTheDocument();
  expect(screen.queryByRole("button", { name: "设置或重置登录密码" })).not.toBeInTheDocument();
  const choose = screen.getByRole("button", { name: /小林/ });
  await waitFor(() => expect(choose).toBeEnabled());
  fireEvent.click(choose);
  await waitFor(() => expect(onAuthenticated).toHaveBeenCalledWith(identity));
  expect(fetch).toHaveBeenNthCalledWith(2, "/api/learner/v1/auth/password-login/complete",
    expect.objectContaining({
      body: JSON.stringify({
        email: identity.email,
        login_token: "password-selection-token",
        learner_id: identity.learner_id,
      }),
    }),
  );
});

it("offers initial password setup in the account area once email is bound", async () => {
  const fetch = vi.fn().mockResolvedValue(new Response(null, { status: 204 }));
  vi.stubGlobal("fetch", fetch);
  const props = {
    surface: "home" as const,
    workspacePresent: false,
    studyTopicsAvailable: false,
    navCollapsed: false,
    activeThemeLabel: "默认",
    onReturnHome: vi.fn(),
    onResumeTraining: vi.fn(),
    onSurfaceChange: vi.fn(),
    onToggleNavigation: vi.fn(),
    onThemeArtbookOpen: vi.fn(),
    onLogout: vi.fn(),
    themeArtbookTriggerRef: createRef<HTMLButtonElement>(),
  };
  const view = render(
    <AccountSidebar {...props} identity={{ ...identity, account_type: "guest", email: "" }} />,
  );
  expect(screen.queryByRole("button", { name: "设置登录密码" })).not.toBeInTheDocument();
  view.rerender(<AccountSidebar {...props} identity={identity} />);

  fireEvent.click(screen.getByRole("button", { name: "设置登录密码" }));
  const dialog = within(screen.getByRole("dialog", { name: "设置登录密码" }));
  fireEvent.change(dialog.getByLabelText("新密码"), { target: { value: "A test login passphrase" } });
  fireEvent.click(dialog.getByRole("button", { name: "保存密码" }));
  expect(await dialog.findByText("密码已保存，下次可以用邮箱和密码登录。")).toBeVisible();
  expect(dialog.getByLabelText("新密码")).toHaveValue("");
  expect(fetch).toHaveBeenCalledWith("/api/learner/v1/auth/password", expect.objectContaining({
    method: "PUT",
    body: JSON.stringify({ email: identity.email, password: "A test login passphrase" }),
  }));
});
