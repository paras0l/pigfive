"use client";

import { useEffect, useRef, useState, useSyncExternalStore, useTransition } from "react";
import type { ReactNode, RefObject } from "react";
import {
  BookOpenText,
  Books,
  EnvelopeSimple,
  House,
  Key,
  Notebook,
  SidebarSimple,
  SlidersHorizontal,
  Sparkle,
  SignOut,
  UserCircle,
  X,
} from "@phosphor-icons/react";

import { dismissModalFrom, openModalFrom } from "../../shared/ui/modal";
import {
  AuthApiError,
  authErrorMessage,
  upgradeGuestAccount,
  type LearnerIdentity,
} from "./auth-api";
import { AuthDialog } from "./auth-dialog";
import { useEmailChallenge } from "./auth-email-challenge";
import { EmailChallengeFields, EmailChallengeStatus } from "./auth-login-flows";
import { PasswordSettingsDialog } from "./auth-password";
import type { LearningSurface } from "../../shared/shell/learning-experience-shell";

interface AccountSidebarProps {
  identity: LearnerIdentity;
  surface: LearningSurface;
  workspacePresent: boolean;
  studyTopicsAvailable: boolean;
  navCollapsed: boolean;
  activeThemeLabel: string;
  onReturnHome: () => void;
  onResumeTraining: () => void;
  onSurfaceChange: (surface: LearningSurface) => void;
  onToggleNavigation: () => void;
  onThemeArtbookOpen: () => void;
  onLogout: () => Promise<void>;
  themeArtbookTriggerRef: RefObject<HTMLButtonElement | null>;
}

const mobileNavigation = "(max-width: 900px)";

function subscribeToNavigationLayout(onChange: () => void) {
  const media = window.matchMedia?.(mobileNavigation);
  media?.addEventListener("change", onChange);
  return () => media?.removeEventListener("change", onChange);
}

function mobileNavigationVisible() {
  return window.matchMedia?.(mobileNavigation).matches ?? false;
}

export function AccountSidebar({
  identity,
  surface,
  workspacePresent,
  studyTopicsAvailable,
  navCollapsed,
  activeThemeLabel,
  onReturnHome,
  onResumeTraining,
  onSurfaceChange,
  onToggleNavigation,
  onThemeArtbookOpen,
  onLogout,
  themeArtbookTriggerRef,
}: AccountSidebarProps) {
  const isMobile = useSyncExternalStore(subscribeToNavigationLayout, mobileNavigationVisible, () => false);
  const iconOnly = navCollapsed && !isMobile;
  return (
    <aside className="account-bar" aria-label="当前学习账号" data-ui-anchor="sidebar">
      <span data-theme-slot="sidebar-ornament" aria-hidden="true" />
      <div className="account-brand" aria-label="PigFive" data-ui-anchor="brand">
        P
      </div>
      <nav
        id="account-navigation"
        className="account-navigation"
        aria-label="学习功能导航"
        data-ui-anchor="navigation"
      >
        <NavButton
          destination="home"
          label="阅读首页"
          iconOnly={iconOnly}
          shortLabel="首页"
          selected={surface === "home"}
          onClick={onReturnHome}
          icon={<House size={22} weight={surface === "home" ? "fill" : "regular"} />}
        />
        {workspacePresent ? (
          <NavButton
            destination="training"
            label="当前阅读"
            iconOnly={iconOnly}
            shortLabel="阅读"
            selected={surface === "training"}
            onClick={onResumeTraining}
            icon={<BookOpenText size={22} weight={surface === "training" ? "fill" : "regular"} />}
          />
        ) : null}
        {studyTopicsAvailable ? (
          <NavButton
            destination="study-topics"
            label="笔记复习"
            shortLabel={isMobile ? "复习" : undefined}
            iconOnly={iconOnly}
            selected={surface === "study-topics"}
            onClick={() => onSurfaceChange("study-topics")}
            icon={<Notebook size={22} weight={surface === "study-topics" ? "fill" : "regular"} aria-hidden="true" />}
          />
        ) : null}
        <NavButton
          destination="assets"
          label="学习资产"
          iconOnly={iconOnly}
          shortLabel="资产"
          selected={surface === "assets"}
          onClick={() => onSurfaceChange("assets")}
          icon={<Books size={22} weight={surface === "assets" ? "fill" : "regular"} />}
        />
        <NavButton
          destination="progress"
          label="学习进度"
          iconOnly={iconOnly}
          shortLabel="进度"
          selected={surface === "progress"}
          onClick={() => onSurfaceChange("progress")}
          icon={<UserCircle size={22} weight={surface === "progress" ? "fill" : "regular"} />}
        />
        <NavButton
          destination="preferences"
          label="偏好设置"
          iconOnly={iconOnly}
          selected={surface === "preferences"}
          onClick={() => onSurfaceChange("preferences")}
          icon={
            <SlidersHorizontal
              size={22}
              weight={surface === "preferences" ? "fill" : "regular"}
            />
          }
        />
      </nav>
      <button
        type="button"
        className="navigation-collapse"
        aria-label={navCollapsed ? "展开左侧导航" : "收起左侧导航"}
        aria-expanded={!navCollapsed}
        aria-controls="account-navigation"
        onClick={onToggleNavigation}
      >
        <SidebarSimple size={19} />
        <span>{navCollapsed ? "展开" : "收起"}</span>
      </button>
      <button
        type="button"
        className="theme-artbook-trigger"
        ref={themeArtbookTriggerRef}
        data-ui-anchor="theme-artbook-trigger"
        aria-label={`打开${activeThemeLabel}皮肤图鉴`}
        aria-haspopup="dialog"
        title={navCollapsed ? "打开皮肤图鉴" : undefined}
        onClick={(event) => openModalFrom(event.currentTarget, onThemeArtbookOpen)}
      >
        <Sparkle size={18} weight="fill" />
        <span>皮肤图鉴</span>
      </button>
      <AccountIdentity identity={identity} onLogout={onLogout} />
    </aside>
  );
}

function NavButton({
  destination,
  label,
  iconOnly,
  shortLabel = label,
  selected,
  onClick,
  icon,
}: {
  destination: LearningSurface;
  label: string;
  iconOnly: boolean;
  shortLabel?: string;
  selected: boolean;
  onClick: () => void;
  icon: ReactNode;
}) {
  return (
    <button
      type="button"
      className={selected ? "selected" : ""}
      data-nav-destination={destination}
      aria-label={label}
      aria-current={selected ? "page" : undefined}
      title={iconOnly ? label : undefined}
      onClick={onClick}
    >
      {icon}
      <span>{shortLabel}</span>
    </button>
  );
}

function AccountIdentity({
  identity,
  onLogout,
}: {
  identity: LearnerIdentity;
  onLogout: () => Promise<void>;
}) {
  const [upgradeOpen, setUpgradeOpen] = useState(false);
  const [passwordSettingsOpen, setPasswordSettingsOpen] = useState(false);
  const [guestLogoutOpen, setGuestLogoutOpen] = useState(false);
  const [logoutError, setLogoutError] = useState<string | null>(null);
  const [logoutPending, startLogout] = useTransition();
  const [bindingStatus, setBindingStatus] = useState("");
  const logoutRef = useRef<HTMLButtonElement>(null);
  const upgradeRef = useRef<HTMLButtonElement>(null);
  const isGuest = identity.account_type === "guest";
  const canSetPassword = identity.account_type === "registered"
    && Boolean(identity.email) && identity.learner_id !== "learner_synthetic_local";
  const accountLabel =
    identity.account_type === "guest"
      ? "游客账号"
      : identity.account_type === "experience"
        ? "体验账号"
        : identity.email;
  const logout = () => {
    if (logoutPending) return;
    setLogoutError(null);
    setGuestLogoutOpen(false);
    startLogout(async () => {
      try {
        await onLogout();
      } catch {
        setLogoutError("退出登录未完成，请检查网络后重试。");
        requestAnimationFrame(() => logoutRef.current?.focus());
      }
    });
  };

  return (
    <>
      <div className="account-bar-identity" data-ui-anchor="account-area">
        <span>
          <strong>{identity.nickname}</strong>
          <small>{accountLabel}</small>
        </span>
        {isGuest ? (
          <button
            ref={upgradeRef}
            type="button"
            onClick={(event) => openModalFrom(event.currentTarget, () => setUpgradeOpen(true))}
            aria-label="绑定邮箱"
            aria-haspopup="dialog"
            title="绑定邮箱"
            disabled={logoutPending}
          >
            <EnvelopeSimple size={16} />
            <span>绑定邮箱</span>
          </button>
        ) : null}
        {canSetPassword ? (
          <button
            type="button"
            onClick={(event) => openModalFrom(event.currentTarget, () => setPasswordSettingsOpen(true))}
            aria-label="设置登录密码"
            aria-haspopup="dialog"
            title="设置登录密码"
            disabled={logoutPending}
          >
            <Key size={16} aria-hidden="true" />
            <span>设置密码</span>
          </button>
        ) : null}
        <button
          ref={logoutRef}
          type="button"
          onClick={(event) => {
            if (isGuest) openModalFrom(event.currentTarget, () => setGuestLogoutOpen(true));
            else logout();
          }}
          aria-label={logoutPending ? "正在退出登录" : "退出登录"}
          aria-haspopup={isGuest ? "dialog" : undefined}
          aria-busy={logoutPending}
          title={logoutPending ? "正在退出登录" : "退出登录"}
          disabled={logoutPending}
        >
          <SignOut size={16} aria-hidden="true" />
          <span>{logoutPending ? "正在退出…" : "退出登录"}</span>
        </button>
        {logoutError ? <p className="account-logout-error" role="alert">{logoutError}</p> : null}
        <span className="account-action-status" role="status">
          {logoutPending ? "正在退出登录。" : bindingStatus}
        </span>
      </div>
      {passwordSettingsOpen ? (
        <PasswordSettingsDialog
          email={identity.email}
          onClose={() => setPasswordSettingsOpen(false)}
        />
      ) : null}
      {guestLogoutOpen ? (
        <AuthDialog
          titleId="guest-logout-title"
          descriptionId="guest-logout-description"
          onClose={() => setGuestLogoutOpen(false)}
        >
          <div className="auth-dialog-header">
            <h2 id="guest-logout-title">退出游客账号？</h2>
          </div>
          <p id="guest-logout-description">
            退出后，再次以游客身份进入会创建新账号。先绑定邮箱，下次就能继续当前学习进度。
          </p>
          <div className="guest-logout-actions">
            <button
              type="button"
              className="quiet-button"
              data-dialog-initial-focus=""
              onClick={(event) => dismissModalFrom(event.currentTarget)}
            >
              继续学习
            </button>
            <button
              type="button"
              className="primary-button strong-action"
              onClick={(event) => dismissModalFrom(event.currentTarget, () => {
                upgradeRef.current?.focus({ preventScroll: true });
                setUpgradeOpen(true);
              })}
            >
              先绑定邮箱
            </button>
            <button type="button" className="text-button" onClick={(event) => dismissModalFrom(event.currentTarget, logout)}>
              仍要退出
            </button>
          </div>
        </AuthDialog>
      ) : null}
      {upgradeOpen ? (
        <GuestUpgradeDialog
          onClose={() => setUpgradeOpen(false)}
          onUpgraded={(updatedIdentity) => {
            setUpgradeOpen(false);
            setBindingStatus("邮箱已绑定，学习进度已保留。");
            window.dispatchEvent(
              new CustomEvent("pigfive:identity-updated", { detail: updatedIdentity }),
            );
            requestAnimationFrame(() => logoutRef.current?.focus());
          }}
        />
      ) : null}
    </>
  );
}

function GuestUpgradeDialog({
  onClose,
  onUpgraded,
}: {
  onClose: () => void;
  onUpgraded: (identity: LearnerIdentity) => void;
}) {
  const challenge = useEmailChallenge();
  const { email, code, codeRequested, verificationToken } = challenge;
  const [inviteCode, setInviteCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [isPending, startTransition] = useTransition();
  const emailRef = useRef<HTMLInputElement>(null);
  const codeRef = useRef<HTMLInputElement>(null);
  const inviteRef = useRef<HTMLInputElement>(null);
  const returnFocus = useRef(false);

  useEffect(() => {
    if (!codeRequested && returnFocus.current) {
      returnFocus.current = false;
      emailRef.current?.focus();
    }
  }, [codeRequested]);

  const resetEmail = () => {
    returnFocus.current = true;
    challenge.reset();
  };

  const run = (action: () => Promise<void>) => {
    if (isPending) return;
    setError(null);
    startTransition(async () => {
      try {
        await action();
      } catch (reason) {
        if (reason instanceof AuthApiError && reason.message === "email_verification_required") {
          resetEmail();
        } else if (reason instanceof AuthApiError && reason.message === "invalid_invitation_code") {
          requestAnimationFrame(() => inviteRef.current?.focus());
        }
        setError(authErrorMessage(reason));
      }
    });
  };
  const send = () => run(async () => {
    await challenge.send();
    codeRef.current?.focus();
  });

  return (
    <AuthDialog
      titleId="guest-upgrade-title"
      descriptionId="guest-upgrade-description"
      closingDisabled={isPending}
      onClose={onClose}
    >
      <div className="auth-dialog-header">
        <h2 id="guest-upgrade-title">绑定邮箱</h2>
        <button
          type="button"
          data-ui-anchor="modal-close"
          aria-label="关闭邮箱绑定"
          onClick={(event) => dismissModalFrom(event.currentTarget)}
          disabled={isPending}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </div>
      <p id="guest-upgrade-description">绑定后可保留学习进度、获得更多智能辅助用量，并邀请其他人加入。</p>
      {error ? <p className="experience-login-error" role="alert">{error}</p> : null}
      <form
        aria-busy={isPending}
        onSubmit={(event) => {
          event.preventDefault();
          if (!codeRequested) {
            send();
            return;
          }
          run(async () => {
            const token = await challenge.verify();
            onUpgraded(await upgradeGuestAccount(email.trim(), token, inviteCode.trim()));
          });
        }}
      >
        <EmailChallengeFields
          challenge={challenge}
          controlsDisabled={isPending}
          emailRef={emailRef}
          codeRef={codeRef}
          focusEmailOnMount
        />
        <label className="pigfive-floating-field">
          <span className="floating-label">邀请码</span>
          <input
            ref={inviteRef}
            value={inviteCode}
            onChange={(event) => setInviteCode(event.target.value.toUpperCase())}
            placeholder="PIG-…"
            required={codeRequested}
            maxLength={32}
            readOnly={isPending}
          />
        </label>
        <button
          className="primary-button strong-action"
          type="submit"
          disabled={isPending || (codeRequested && code.length !== 6 && !verificationToken)}
        >
          {isPending ? "请稍候…" : codeRequested ? "验证并绑定" : "获取验证码"}
        </button>
        <EmailChallengeStatus
          challenge={challenge}
          controlsDisabled={isPending}
          onSend={send}
          onReset={() => {
            setError(null);
            resetEmail();
          }}
        />
      </form>
    </AuthDialog>
  );
}
