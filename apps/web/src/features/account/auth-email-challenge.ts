"use client";

import { useEffect, useState } from "react";
import { AuthApiError, confirmEmailCode, requestEmailCode } from "./auth-api";

export function useEmailChallenge() {
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [delivery, setDelivery] = useState<"smtp" | "console" | "previous" | null>(null);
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
    let seconds: number;
    try {
      const result = await requestEmailCode(email.trim());
      setDelivery(result.delivery_mode ?? "previous");
      setCode("");
      setVerificationToken(null);
      seconds = result.resend_after_seconds;
    } catch (reason) {
      if (
        !(reason instanceof AuthApiError)
        || reason.message !== "verification_resend_too_soon"
        || reason.retryAfterSeconds === null
      ) throw reason;
      setDelivery((current) => current ?? "previous");
      seconds = reason.retryAfterSeconds;
    }
    setResendSeconds(seconds);
    setResendAt(Date.now() + seconds * 1000);
  };

  const verify = async () => {
    if (verificationToken) return verificationToken;
    const result = await confirmEmailCode(email.trim(), code);
    setVerificationToken(result.verification_token);
    return result.verification_token;
  };

  const reset = () => {
    setDelivery(null);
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
    codeRequested: delivery !== null,
    delivery,
    resendSeconds,
    verificationToken,
    send,
    verify,
    reset,
  };
}
