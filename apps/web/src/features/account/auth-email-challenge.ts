"use client";

import { useEffect, useState } from "react";
import { confirmEmailCode, requestEmailCode } from "./auth-api";

export function useEmailChallenge() {
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [codeRequested, setCodeRequested] = useState(false);
  const [resendAt, setResendAt] = useState(0);
  const [resendSeconds, setResendSeconds] = useState(0);
  const [verificationToken, setVerificationToken] = useState<string | null>(null);

  useEffect(() => {
    if (!resendAt) return;
    const timer = window.setInterval(() => {
      const seconds = Math.max(0, Math.ceil((resendAt - Date.now()) / 1000));
      setResendSeconds(seconds);
      if (!seconds) window.clearInterval(timer);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [resendAt]);

  const send = async () => {
    const result = await requestEmailCode(email.trim());
    setCodeRequested(true);
    setCode("");
    setVerificationToken(null);
    setResendSeconds(result.resend_after_seconds);
    setResendAt(Date.now() + result.resend_after_seconds * 1000);
  };

  const verify = async () => {
    if (verificationToken) return verificationToken;
    const result = await confirmEmailCode(email.trim(), code);
    setVerificationToken(result.verification_token);
    return result.verification_token;
  };

  const reset = () => {
    setCodeRequested(false);
    setCode("");
    setVerificationToken(null);
    setResendAt(0);
    setResendSeconds(0);
  };

  return {
    email,
    setEmail,
    code,
    setCode,
    codeRequested,
    resendSeconds,
    verificationToken,
    send,
    verify,
    reset,
  };
}
