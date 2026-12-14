"use client";

import Link from "next/link";
import React, { useEffect, useRef, useState } from "react";
import { CheckCircle2, XCircle } from "lucide-react";

import { PUBLIC_API_BASE } from "@/lib/api";

export default function EmailVerifyPage() {
  const [status, setStatus] = useState<"verifying" | "verified" | "error">("verifying");
  const [message, setMessage] = useState("Verifying your email subscription...");
  const [unsubToken, setUnsubToken] = useState<string | null>(null);
  const submitted = useRef(false);

  useEffect(() => {
    const token =
      typeof window !== "undefined"
        ? new URLSearchParams(window.location.search).get("token")
        : null;
    if (!token) {
      setStatus("error");
      setMessage("Verification token is missing.");
      return;
    }
    // A verification link is single use, including during development effect replays.
    if (submitted.current) return;
    submitted.current = true;
    fetch(`${PUBLIC_API_BASE}/public/email/verify`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ token }),
    })
      .then(async (r) => {
        const d = await r.json();
        if (!r.ok) throw new Error(d.detail || "Verification failed.");
        setStatus("verified");
        setMessage(d.message);
        setUnsubToken(d.unsubscribe_token || null);
      })
      .catch((err) => {
        setStatus("error");
        setMessage(err instanceof Error ? err.message : "Invalid or expired verification link.");
      });
  }, []);

  return (
    <div className="min-h-screen bg-asrt-bg py-20">
      <div className="mx-auto max-w-lg px-4 text-center">
        <div className="asrt-panel asrt-panel-chamfer p-8">
          {status === "verified" ? (
            <CheckCircle2 className="mx-auto h-10 w-10 text-emerald-400" />
          ) : status === "error" ? (
            <XCircle className="mx-auto h-10 w-10 text-red-400" />
          ) : null}
          <h1 className="mt-4 font-display text-4xl font-bold uppercase text-white">
            {status === "verified"
              ? "Subscription Verified"
              : status === "error"
              ? "Verification Failed"
              : "Verifying..."}
          </h1>
          <p className="mt-3 text-sm text-asrt-muted">{message}</p>
          <div className="mt-6 flex flex-wrap justify-center gap-3">
            <Link
              href="/"
              className="asrt-panel-chamfer bg-asrt-accent px-5 py-2.5 font-mono text-xs font-semibold uppercase text-white"
            >
              Return Home
            </Link>
            {unsubToken && (
              <Link
                href={`/email/unsubscribe?token=${encodeURIComponent(unsubToken)}`}
                className="border border-white/15 px-4 py-2.5 font-mono text-xs uppercase text-asrt-muted hover:text-white"
              >
                Manage Preferences
              </Link>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
