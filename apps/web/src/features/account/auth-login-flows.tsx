"use client";

import { X } from "@phosphor-icons/react";
import { useEffect, useRef, useState, useTransition, type RefObject } from "react";

import { dismissModalFrom, openModalFrom } from "../../shared/ui/modal";

import {
  AuthApiError,
  authErrorMessage,
  completePasswordLogin,
  loginAccount,
  loginWithPassword,
  lookupAccounts,
  registerAccount,
  type LearnerAccount,
  type LearnerIdentity,
} from "./auth-api";
import { AuthDialog } from "./auth-dialog";
import { useEmailChallenge } from "./auth-email-challenge";
import { PasswordLoginForm, PasswordSettingsDialog } from "./auth-password";

type EmailChallenge = ReturnType<typeof useEmailChallenge>;
type AccountSelection = { accounts: LearnerAccount[]; passwordLoginToken?: string };

export function AccountLogin({
  serviceError,
  checkingConnection,
  onRetry,
  onAuthenticated,
  onGuestLogin,
  onExperienceOpen,
  guestPending,
  guestError,
  experiencePending,
  experienceError,
}: {
  serviceError: string | null;
  checkingConnection: boolean;
  onRetry: () => void;
  onAuthenticated: (identity: LearnerIdentity) => void;
  onGuestLogin: () => void;
  onExperienceOpen: () => void;
  guestPending: boolean;
  guestError: string | null;
  experiencePending: boolean;
  experienceError: string | null;
}) {
  const challenge = useEmailChallenge();
  const { email, code, codeRequested, verificationToken } = challenge;
  const [method, setMethod] = useState<"email" | "password">("email");
  const [selection, setSelection] = useState<AccountSelection | null>(null);
  const accounts = selection?.accounts ?? null;
  const passwordLoginToken = selection?.passwordLoginToken;
  const [passwordSettingsOpen, setPasswordSettingsOpen] = useState(false);
  const [nickname, setNickname] = useState("");
  const [inviteCode, setInviteCode] = useState("");
  const [choosingId, setChoosingId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();
  const alternativeBusy = isPending || guestPending || checkingConnection;
  const controlsDisabled = alternativeBusy || experiencePending;
  const headingRef = useRef<HTMLHeadingElement>(null);
  const emailRef = useRef<HTMLInputElement>(null);
  const codeRef = useRef<HTMLInputElement>(null);
  const submitRef = useRef<HTMLButtonElement>(null);
  const returnFocus = useRef(false);

  useEffect(() => {
    if (accounts !== null) headingRef.current?.focus();
    else if (!codeRequested && returnFocus.current) {
      returnFocus.current = false;
      emailRef.current?.focus();
    }
  }, [accounts, codeRequested, method]);

  const resetEmail = () => {
    returnFocus.current = true;
    setSelection(null);
    challenge.reset();
  };

  const switchMethod = (next: "email" | "password") => {
    setError(null);
    resetEmail();
    setMethod(next);
  };

  const run = (action: () => Promise<void>) => {
    if (controlsDisabled) return;
    setError(null);
    startTransition(async () => {
      try {
        await action();
      } catch (reason) {
        if (
          reason instanceof AuthApiError
          && (reason.message === "email_verification_required" || reason.message === "password_login_expired")
        ) {
          resetEmail();
        } else if (codeRequested && accounts === null) {
          requestAnimationFrame(() => (codeRef.current ?? submitRef.current)?.focus());
        }
        setError(authErrorMessage(reason));
      } finally {
        setChoosingId(null);
      }
    });
  };

  const send = () => run(async () => {
    await challenge.send();
    codeRef.current?.focus();
  });

  return (
    <section className="login-card" aria-labelledby="login-title">
      <h2 id="login-title" ref={headingRef} tabIndex={-1}>
        {accounts !== null ? "选择学习账号" : method === "password" ? "密码登录" : "登录或创建学习账号"}
      </h2>
      {accounts !== null ? (
        <p className="login-card-description">邮箱 {email.trim()}</p>
      ) : method === "email" ? (
        <p className="login-card-description">用邮箱验证码登录。首次创建学习账号需要邀请码。</p>
      ) : null}
      {serviceError ? (
        <div className="auth-error">
          <span role="alert">{serviceError}</span>
          <button type="button" onClick={onRetry} disabled={controlsDisabled}>
            {checkingConnection ? "正在重连…" : "重试连接"}
          </button>
        </div>
      ) : null}
      {error ? <p className="auth-error" role="alert">{error}</p> : null}
      {guestError ? <p className="auth-error" role="alert">{guestError}</p> : null}
      {accounts === null ? (
        method === "password" ? (
          <PasswordLoginForm
            email={email}
            emailRef={emailRef}
            controlsDisabled={controlsDisabled}
            isPending={isPending}
            onEmailChange={challenge.setEmail}
            onLogin={(submittedEmail, password) => {
              run(async () => {
                challenge.setEmail(submittedEmail);
                const result = await loginWithPassword(submittedEmail, password);
                if ("accounts" in result) {
                  setSelection({ accounts: result.accounts, passwordLoginToken: result.login_token });
                } else {
                  onAuthenticated(result);
                }
              });
            }}
            onUseEmailCode={() => switchMethod("email")}
          />
        ) : (
          <form
            className="login-form"
            aria-labelledby="login-title"
            aria-busy={isPending}
            onSubmit={(event) => {
              event.preventDefault();
              if (!codeRequested) {
                send();
                return;
              }
              run(async () => {
                const token = await challenge.verify();
                const found = await lookupAccounts(email.trim(), token);
                setSelection({ accounts: found.accounts });
              });
            }}
          >
            <EmailChallengeFields
              challenge={challenge}
              controlsDisabled={controlsDisabled}
              emailRef={emailRef}
              codeRef={codeRef}
            />
            <button
              ref={submitRef}
              className="primary-button strong-action"
              type="submit"
              disabled={controlsDisabled || (codeRequested && code.length !== 6 && !verificationToken)}
            >
              {isPending ? "请稍候…" : codeRequested ? "验证并继续" : "获取验证码"}
            </button>
            <EmailChallengeStatus
              challenge={challenge}
              controlsDisabled={controlsDisabled}
              onSend={send}
              onReset={() => {
                setError(null);
                resetEmail();
              }}
            />
            <button
              className="text-button"
              type="button"
              disabled={controlsDisabled}
              onClick={() => switchMethod("password")}
            >
              使用密码登录
            </button>
          </form>
        )
      ) : (
        <AccountPicker
          accounts={accounts}
          nickname={nickname}
          inviteCode={inviteCode}
          choosingId={choosingId}
          isPending={isPending}
          controlsDisabled={controlsDisabled}
          onNicknameChange={setNickname}
          onInviteCodeChange={setInviteCode}
          onChoose={(learnerId) => {
            if ((!verificationToken && !passwordLoginToken) || controlsDisabled) return;
            setChoosingId(learnerId);
            run(async () => {
              if (passwordLoginToken) {
                onAuthenticated(await completePasswordLogin(email.trim(), passwordLoginToken, learnerId));
              } else if (verificationToken) {
                onAuthenticated(await loginAccount(email.trim(), verificationToken, learnerId));
              }
            });
          }}
          onRegister={method === "email" ? () => {
            if (!verificationToken) return;
            run(async () => {
              onAuthenticated(
                await registerAccount(email.trim(), verificationToken, nickname.trim(), inviteCode.trim()),
              );
            });
          } : undefined}
          onOpenPassword={verificationToken && accounts.length > 0
            ? () => setPasswordSettingsOpen(true)
            : undefined}
          resetLabel={method === "password" ? "返回密码登录" : "更换邮箱"}
          onReset={() => {
            setError(null);
            resetEmail();
          }}
        />
      )}
      {accounts === null ? (
        <div className="login-alternatives" role="group" aria-label="其他进入方式">
          <button
            type="button"
            className="quiet-button"
            onClick={onGuestLogin}
            disabled={controlsDisabled}
          >
            {guestPending ? "正在进入…" : "没有邀请码？先以游客身份体验"}
          </button>
          <button
            type="button"
            className="text-button"
            aria-haspopup="dialog"
            onClick={(event) => openModalFrom(event.currentTarget, onExperienceOpen)}
            disabled={alternativeBusy}
          >
            有体验码？直接体验
          </button>
          <div role="status" className="experience-entry-status">
            {experiencePending ? "体验码登录仍在进行。" : experienceError}
          </div>
        </div>
      ) : null}
      {passwordSettingsOpen && verificationToken ? (
        <PasswordSettingsDialog
          email={email.trim()}
          verificationToken={verificationToken}
          onClose={() => setPasswordSettingsOpen(false)}
        />
      ) : null}
    </section>
  );
}

export function EmailChallengeFields({
  challenge,
  controlsDisabled,
  emailRef,
  codeRef,
  focusEmailOnMount = false,
}: {
  challenge: EmailChallenge;
  controlsDisabled: boolean;
  emailRef: RefObject<HTMLInputElement | null>;
  codeRef: RefObject<HTMLInputElement | null>;
  focusEmailOnMount?: boolean;
}) {
  return (
    <>
      <label className="pigfive-floating-field">
        <span className="floating-label">邮箱</span>
        <input
          ref={emailRef}
          name="email"
          type="email"
          autoComplete="email"
          value={challenge.email}
          onChange={(event) => challenge.setEmail(event.target.value)}
          placeholder="name@example.com"
          required
          readOnly={challenge.codeRequested || controlsDisabled}
          autoFocus={focusEmailOnMount}
        />
      </label>
      {challenge.codeRequested && !challenge.verificationToken ? (
        <label className="pigfive-floating-field">
          <span className="floating-label">6 位验证码</span>
          <input
            ref={codeRef}
            name="verification-code"
            placeholder=" "
            inputMode="numeric"
            autoComplete="one-time-code"
            pattern="[0-9]{6}"
            value={challenge.code}
            onChange={(event) => {
              const digits = event.target.value.normalize("NFKC").replace(/[^0-9]/g, "");
              challenge.setCode(digits.slice(0, 6));
            }}
            required
            readOnly={controlsDisabled}
            autoFocus
          />
        </label>
      ) : null}
    </>
  );
}

export function EmailChallengeStatus({
  challenge,
  controlsDisabled,
  onSend,
  onReset,
}: {
  challenge: EmailChallenge;
  controlsDisabled: boolean;
  onSend: () => void;
  onReset: () => void;
}) {
  const deliveryMessages = {
    smtp: "验证码已发送。若未收到，请查看垃圾邮件或稍后重发。",
    console: "验证码已写入本地开发服务日志。",
    previous: "如果已收到尚未使用的验证码，可以继续输入。",
  };
  return (
    <>
      <p className="login-assurance" role="status">
        {challenge.verificationToken
          ? "邮箱已验证，可以继续。"
          : challenge.delivery
            ? deliveryMessages[challenge.delivery]
            : "验证码将发送至填写的邮箱。"}
      </p>
      {challenge.codeRequested ? (
        <div className="login-verification-actions">
          <button type="button" className="text-button" onClick={onReset} disabled={controlsDisabled}>
            更换邮箱
          </button>
          {!challenge.verificationToken ? (
            <button
              type="button"
              className="text-button"
              onClick={onSend}
              disabled={controlsDisabled || challenge.resendSeconds > 0}
            >
              {challenge.resendSeconds > 0 ? `${challenge.resendSeconds} 秒后可重发` : "重新发送验证码"}
            </button>
          ) : null}
        </div>
      ) : null}
    </>
  );
}

function AccountPicker(props: {
  accounts: LearnerAccount[];
  nickname: string;
  inviteCode: string;
  choosingId: string | null;
  isPending: boolean;
  controlsDisabled: boolean;
  onNicknameChange: (value: string) => void;
  onInviteCodeChange: (value: string) => void;
  onChoose: (learnerId: string) => void;
  onRegister?: () => void;
  onOpenPassword?: () => void;
  resetLabel: string;
  onReset: () => void;
}) {
  const { onOpenPassword, onRegister } = props;
  return (
    <div className="account-picker" aria-busy={props.isPending}>
      {props.accounts.length > 0 ? (
        <div className="account-list">
          {props.accounts.map((account) => (
            <button
              type="button"
              key={account.learner_id}
              onClick={() => props.onChoose(account.learner_id)}
              disabled={props.controlsDisabled}
            >
              <span>{account.nickname}</span>
              <small>{props.choosingId === account.learner_id ? "正在进入…" : "进入"}</small>
            </button>
          ))}
        </div>
      ) : (
        <p className="empty-account">这个邮箱还没有学习账号，填写昵称和邀请码即可开始。</p>
      )}
      {onOpenPassword ? (
        <button
          className="text-button"
          type="button"
          aria-haspopup="dialog"
          disabled={props.controlsDisabled}
          onClick={(event) => openModalFrom(event.currentTarget, onOpenPassword)}
        >
          设置或重置登录密码
        </button>
      ) : null}
      {onRegister ? (
        <form
          className="register-form"
          onSubmit={(event) => {
            event.preventDefault();
            onRegister();
          }}
        >
          <h3>{props.accounts.length > 0 ? "创建另一个学习账号" : "创建学习账号"}</h3>
          <label className="pigfive-floating-field">
            <span className="floating-label">昵称</span>
            <input
              name="nickname"
              placeholder=" "
              value={props.nickname}
              onChange={(event) => props.onNicknameChange(event.target.value)}
              autoComplete="nickname"
              required
              maxLength={100}
              readOnly={props.controlsDisabled}
            />
          </label>
          <label className="pigfive-floating-field">
            <span className="floating-label">邀请码</span>
            <input
              value={props.inviteCode}
              onChange={(event) => props.onInviteCodeChange(event.target.value.toUpperCase())}
              placeholder="PIG-…"
              required
              maxLength={32}
              readOnly={props.controlsDisabled}
            />
          </label>
          <button
            className={props.accounts.length ? "quiet-button" : "primary-button strong-action"}
            type="submit"
            disabled={props.controlsDisabled}
          >
            {props.isPending && !props.choosingId ? "正在创建…" : "创建并进入"}
          </button>
        </form>
      ) : null}
      <button
        className="text-button"
        type="button"
        onClick={props.onReset}
        disabled={props.controlsDisabled}
      >
        {props.resetLabel}
      </button>
    </div>
  );
}

export function ExperienceCodeLogin({
  onClose,
  experienceCode,
  username,
  error,
  isPending,
  onExperienceCodeChange,
  onUsernameChange,
  onSubmit,
}: {
  onClose: () => void;
  experienceCode: string;
  username: string;
  error: string | null;
  isPending: boolean;
  onExperienceCodeChange: (code: string) => void;
  onUsernameChange: (name: string) => void;
  onSubmit: () => void;
}) {
  return (
    <AuthDialog
      titleId="experience-login-title"
      descriptionId="experience-login-description"
      onClose={onClose}
    >
      <div className="auth-dialog-header">
        <h2 id="experience-login-title">使用体验码</h2>
        <button
          type="button"
          data-ui-anchor="modal-close"
          aria-label="关闭体验码登录"
          onClick={(event) => dismissModalFrom(event.currentTarget)}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </div>
      <p id="experience-login-description">使用相同的体验码和用户名，可找回之前的体验进度。</p>
      {error ? <p className="experience-login-error" role="alert">{error}</p> : null}
      {isPending ? <p role="status">登录正在处理，可以先关闭此窗口。</p> : null}
      <form
        aria-busy={isPending}
        onSubmit={(event) => {
          event.preventDefault();
          if (!isPending) onSubmit();
        }}
      >
        <label className="pigfive-floating-field">
          <span className="floating-label">体验码</span>
          <input
            value={experienceCode}
            onChange={(event) => onExperienceCodeChange(event.target.value.toUpperCase())}
            placeholder="TRY-…"
            autoComplete="off"
            maxLength={32}
            required
            readOnly={isPending}
            autoFocus
          />
        </label>
        <label className="pigfive-floating-field">
          <span className="floating-label">用户名</span>
          <input
            name="username"
            value={username}
            onChange={(event) => onUsernameChange(event.target.value)}
            placeholder="例如：小林"
            autoComplete="nickname"
            maxLength={100}
            required
            readOnly={isPending}
          />
        </label>
        <button className="primary-button strong-action" type="submit" disabled={isPending}>
          {isPending ? "正在进入…" : "进入体验"}
        </button>
      </form>
    </AuthDialog>
  );
}
