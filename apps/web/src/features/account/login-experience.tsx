"use client";

import { useState, useTransition } from "react";

import { loginAsGuest, loginWithExperienceCode, type LearnerIdentity } from "./auth-api";
import { EmailAccountLogin, ExperienceCodeLogin, authErrorMessage } from "./auth-login-flows";

interface LoginExperienceProps {
  serviceError: string | null;
  checkingConnection: boolean;
  onRetry: () => void;
  onAuthenticated: (identity: LearnerIdentity) => void;
}

export function LoginExperience({
  serviceError,
  checkingConnection,
  onRetry,
  onAuthenticated,
}: LoginExperienceProps) {
  const [experienceOpen, setExperienceOpen] = useState(false);
  const [experienceCode, setExperienceCode] = useState("");
  const [experienceUsername, setExperienceUsername] = useState("");
  const [experienceError, setExperienceError] = useState<string | null>(null);
  const [isExperiencePending, startExperienceTransition] = useTransition();
  const [guestError, setGuestError] = useState<string | null>(null);
  const [isGuestPending, startGuestTransition] = useTransition();

  const enterAsGuest = () => {
    if (isGuestPending || isExperiencePending) return;
    setGuestError(null);
    startGuestTransition(async () => {
      try {
        onAuthenticated(await loginAsGuest());
      } catch (reason) {
        setGuestError(authErrorMessage(reason));
      }
    });
  };

  const enterWithExperienceCode = () => {
    if (isExperiencePending || isGuestPending) return;
    setExperienceError(null);
    startExperienceTransition(async () => {
      try {
        onAuthenticated(await loginWithExperienceCode(experienceCode.trim(), experienceUsername.trim()));
      } catch (reason) {
        setExperienceError(authErrorMessage(reason));
      }
    });
  };

  return (
    <main className="login-shell" data-ui-anchor="auth-shell">
      <section className="login-intro">
        <p className="eyebrow">PigFive</p>
        <h1>从阅读开始学英语</h1>
        <p>阅读英文文章，在语境中积累词汇、语法和表达。游客绑定邮箱后可保留学习进度。</p>
      </section>
      <EmailAccountLogin
        serviceError={serviceError}
        checkingConnection={checkingConnection}
        onRetry={onRetry}
        onAuthenticated={onAuthenticated}
        onGuestLogin={enterAsGuest}
        onExperienceOpen={() => setExperienceOpen(true)}
        guestPending={isGuestPending}
        guestError={guestError}
        experiencePending={isExperiencePending}
        experienceError={experienceOpen ? null : experienceError}
      />
      {experienceOpen ? (
        <ExperienceCodeLogin
          onClose={() => setExperienceOpen(false)}
          experienceCode={experienceCode}
          username={experienceUsername}
          error={experienceError}
          isPending={isExperiencePending}
          onExperienceCodeChange={setExperienceCode}
          onUsernameChange={setExperienceUsername}
          onSubmit={enterWithExperienceCode}
        />
      ) : null}
    </main>
  );
}
