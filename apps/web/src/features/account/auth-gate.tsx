"use client";

import { useEffect, useState } from "react";

import { AuthApiError, getSession, logoutAccount, type LearnerIdentity } from "./auth-api";
import { LearningExperience } from "../../shared/shell/learning-experience";
import { LoginExperience } from "./login-experience";
import "./account-desktop.css";

export function AuthGate() {
  const [identity, setIdentity] = useState<LearnerIdentity | null>(null);
  const [checking, setChecking] = useState(true);
  const [checkingConnection, setCheckingConnection] = useState(false);
  const [serviceError, setServiceError] = useState<string | null>(null);

  const checkSession = () => {
    if (checkingConnection) return;
    setCheckingConnection(true);
    void getSession()
      .then((value) => {
        setIdentity(value);
        setServiceError(null);
      })
      .catch((error: unknown) => {
        setIdentity(null);
        setServiceError(error instanceof AuthApiError && error.status === 401
          ? null
          : "暂时无法连接学习服务，请重试。");
      })
      .finally(() => setCheckingConnection(false));
  };

  useEffect(() => {
    let active = true;
    void getSession()
      .then((value) => {
        if (active) setIdentity(value);
      })
      .catch((error: unknown) => {
        if (!active) return;
        setIdentity(null);
        if (!(error instanceof AuthApiError) || error.status !== 401) {
          setServiceError("暂时无法连接学习服务，请重试。");
        }
      })
      .finally(() => {
        if (active) setChecking(false);
      });
    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const updateIdentity = (event: Event) => {
      setIdentity((event as CustomEvent<LearnerIdentity>).detail);
    };
    window.addEventListener("pigfive:identity-updated", updateIdentity);
    return () => window.removeEventListener("pigfive:identity-updated", updateIdentity);
  }, []);

  if (checking) {
    return (
      <main className="loading-shell" aria-busy="true" data-ui-anchor="auth-shell">
        <p className="eyebrow">PigFive · 英语阅读</p>
        <h1>正在确认登录状态…</h1>
      </main>
    );
  }
  if (!identity) {
    return (
      <LoginExperience
        serviceError={serviceError}
        checkingConnection={checkingConnection}
        onRetry={checkSession}
        onAuthenticated={setIdentity}
      />
    );
  }
  return (
    <LearningExperience
      identity={identity}
      onLogout={async () => {
        await logoutAccount();
        setIdentity(null);
      }}
    />
  );
}
