"use client";

import { Eye, EyeSlash, X } from "@phosphor-icons/react";
import { useId, useState, useTransition, type RefObject } from "react";

import { dismissModalFrom } from "../../shared/ui/modal";
import { authErrorMessage, updatePassword } from "./auth-api";
import { AuthDialog } from "./auth-dialog";

function PasswordField({
  name,
  label,
  autoComplete,
  readOnly,
  required,
  descriptionId,
}: {
  name: string;
  label: string;
  autoComplete: "current-password" | "new-password";
  readOnly: boolean;
  required: boolean;
  descriptionId?: string;
}) {
  const inputId = useId();
  const [visible, setVisible] = useState(false);
  const visibilityLabel = `显示${label}`;
  return (
    <div className="auth-password-field">
      <label className="pigfive-floating-field" htmlFor={inputId}>
        <span className="floating-label">{label}</span>
        <input
          id={inputId}
          name={name}
          type={visible ? "text" : "password"}
          autoComplete={autoComplete}
          aria-describedby={descriptionId}
          placeholder=" "
          spellCheck={false}
          autoCapitalize="none"
          autoCorrect="off"
          minLength={autoComplete === "new-password" ? 15 : undefined}
          maxLength={256}
          required={required}
          readOnly={readOnly}
        />
      </label>
      <button
        type="button"
        className="text-button"
        aria-label={visibilityLabel}
        aria-controls={inputId}
        aria-pressed={visible}
        title={visible ? `隐藏${label}` : visibilityLabel}
        onClick={() => setVisible((current) => !current)}
      >
        {visible ? <EyeSlash size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}
      </button>
    </div>
  );
}

export function PasswordLoginForm({
  email,
  emailRef,
  controlsDisabled,
  isPending,
  onEmailChange,
  onLogin,
  onUseEmailCode,
}: {
  email: string;
  emailRef: RefObject<HTMLInputElement | null>;
  controlsDisabled: boolean;
  isPending: boolean;
  onEmailChange: (email: string) => void;
  onLogin: (email: string, password: string) => void;
  onUseEmailCode: () => void;
}) {
  return (
    <form
      className="login-form"
      method="post"
      aria-labelledby="login-title"
      aria-busy={isPending}
      onSubmit={(event) => {
        event.preventDefault();
        const data = new FormData(event.currentTarget);
        onLogin(String(data.get("email") ?? "").trim(), String(data.get("password") ?? ""));
      }}
    >
      <label className="pigfive-floating-field">
        <span className="floating-label">邮箱</span>
        <input
          ref={emailRef}
          name="email"
          type="email"
          autoComplete="username"
          spellCheck={false}
          value={email}
          onChange={(event) => onEmailChange(event.target.value)}
          placeholder="name@example.com"
          required
          readOnly={controlsDisabled}
        />
      </label>
      <PasswordField
        name="password"
        label="密码"
        autoComplete="current-password"
        required
        readOnly={controlsDisabled}
      />
      <button className="primary-button strong-action" type="submit" disabled={controlsDisabled}>
        {isPending ? "正在登录…" : "登录"}
      </button>
      <button className="text-button" type="button" onClick={onUseEmailCode} disabled={controlsDisabled}>
        使用邮箱验证码（首次设置或忘记密码）
      </button>
    </form>
  );
}

export function PasswordSettingsDialog({
  email,
  verificationToken,
  onClose,
}: {
  email: string;
  verificationToken?: string;
  onClose: () => void;
}) {
  const [isPending, startTransition] = useTransition();
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  return (
    <AuthDialog
      titleId="login-password-title"
      descriptionId="login-password-description"
      closingDisabled={isPending}
      onClose={onClose}
    >
      <div className="auth-dialog-header">
        <h2 id="login-password-title">设置登录密码</h2>
        <button
          type="button"
          data-ui-anchor="modal-close"
          aria-label="关闭密码设置"
          disabled={isPending}
          onClick={(event) => dismissModalFrom(event.currentTarget)}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </div>
      <p id="login-password-description">
        {email} 下的学习账号共用一个登录密码。
        {verificationToken ? null : "首次设置可留空当前密码。忘记密码时，可在登录页通过邮箱验证码重置。"}
      </p>
      {error ? <p className="experience-login-error" role="alert">{error}</p> : null}
      <form
        method="post"
        aria-labelledby="login-password-title"
        aria-busy={isPending}
        onSubmit={(event) => {
          event.preventDefault();
          if (isPending) return;
          const form = event.currentTarget;
          const data = new FormData(form);
          const currentPassword = String(data.get("current-password") ?? "");
          setError(null);
          setSaved(false);
          startTransition(async () => {
            try {
              await updatePassword({
                email,
                password: String(data.get("new-password") ?? ""),
                currentPassword: currentPassword || undefined,
                verificationToken,
              });
              form.reset();
              setSaved(true);
            } catch (reason) {
              setError(authErrorMessage(reason));
            }
          });
        }}
      >
        <input type="hidden" name="email" autoComplete="username" value={email} />
        {verificationToken ? null : (
          <PasswordField
            name="current-password"
            label="当前密码"
            autoComplete="current-password"
            required={false}
            readOnly={isPending}
          />
        )}
        <PasswordField
          name="new-password"
          label="新密码"
          autoComplete="new-password"
          descriptionId="login-password-hint"
          required
          readOnly={isPending}
        />
        <p id="login-password-hint" className="login-assurance">使用 15 至 128 个字符。</p>
        <button className="primary-button strong-action" type="submit" disabled={isPending}>
          {isPending ? "正在保存…" : "保存密码"}
        </button>
        <div role="status" className="auth-password-status login-assurance">
          {saved ? "密码已保存，下次可以用邮箱和密码登录。" : null}
        </div>
      </form>
    </AuthDialog>
  );
}
