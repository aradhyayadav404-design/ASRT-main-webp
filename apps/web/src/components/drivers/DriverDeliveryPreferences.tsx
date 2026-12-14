"use client";

import { useEffect, useState } from "react";

import { socialApi } from "@/lib/driver-api";
import { notificationRequest } from "@/lib/notification-api";

type Subscription = { email: string | null; community: boolean; pit_shop: boolean };
type Preferences = Subscription & { discord: boolean; verified: boolean };
const endpoint = "/driver/delivery";
const input = "block mt-1 min-h-11 w-full border border-white/15 bg-black/60 px-3 text-sm text-white";
const button = "min-h-11 border border-white/20 px-4 text-sm font-semibold text-white hover:border-amber-300 disabled:opacity-50";

export function DriverDeliveryPreferences() {
  const [prefs, setPrefs] = useState<Preferences | null>(null);
  const [address, setAddress] = useState("");
  const [pending, setPending] = useState(false);
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState("");
  const [error, setError] = useState("");

  useEffect(() => {
    let active = true;
    notificationRequest<Preferences>(endpoint)
      .then((data) => { if (active) setPrefs(data); })
      .catch((err) => { if (active) setError(err.message); });
    return () => { active = false; };
  }, []);

  async function perform(action: () => Promise<string>) {
    if (busy) return;
    setBusy(true);
    setError("");
    setResult("");
    try {
      setResult(await action());
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Could not save this change.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <section aria-label="Delivery preferences" className="space-y-4 border border-white/10 bg-black/20 p-4 text-sm text-asrt-muted">
      <h3 className="font-display text-2xl font-bold uppercase text-white">Delivery preferences</h3>
      {prefs && <>
        <div>
          {prefs.verified ? (
            <label className="flex min-h-11 cursor-pointer items-center gap-3 text-white">
              <input
                type="checkbox"
                className="h-5 w-5"
                checked={prefs.discord}
                disabled={busy}
                onChange={(event) => {
                  const enabled = event.target.checked;
                  void perform(async () => {
                    const saved = await socialApi.updateDiscordPreferences(enabled);
                    setPrefs({ ...prefs, discord: saved.discord_notify_enabled });
                    return "Discord preference saved.";
                  });
                }}
              />
              Allow ARC to send race and community updates by Discord DM
            </label>
          ) : <p>Verify your ASRT Discord membership to enable direct messages from ARC.</p>}
          <p>Delivery requires ARC to be online and your Discord privacy settings to allow messages.</p>
        </div>
        <form className="space-y-3 border-t border-white/10 pt-4" onSubmit={(event) => {
          event.preventDefault();
          void perform(async () => {
            if (!prefs.email && !pending) {
              await notificationRequest(endpoint + "/challenge", "POST", { email: address.trim() });
              setPending(true);
              return "Check your email for an eight-digit code. It expires in ten minutes.";
            }
            const saved = await notificationRequest<Subscription>(endpoint, "PUT", {
              community: prefs.community, pit_shop: prefs.pit_shop, ...(pending ? { code } : {}),
            });
            setPrefs({ ...prefs, ...saved });
            setPending(false);
            setCode("");
            return "Email preferences saved.";
          });
        }}>
          {prefs.email ? <p className="break-all text-white">Verified email · {prefs.email}</p> : (
            <label className="block">
              Email for notifications
              <input required disabled={pending || busy} type="email" autoComplete="email" maxLength={255}
                value={address} onChange={(event) => setAddress(event.target.value)} className={input} />
            </label>
          )}
          {pending && (
            <label className="block">
              Verification code
              <input className={input} type="text" inputMode="numeric" autoComplete="one-time-code"
                required maxLength={8} pattern="[0-9]{8}" value={code} onChange={(event) => setCode(event.target.value)} />
            </label>
          )}
          <div>
            {(["community", "pit_shop"] as const).map((key) => (
              <label key={key} className="flex min-h-11 cursor-pointer items-center gap-3 text-white">
                <input className="h-5 w-5 shrink-0" type="checkbox" checked={prefs[key]} disabled={busy}
                  onChange={(event) => setPrefs({ ...prefs, [key]: event.target.checked })} />
                {key === "community" ? "ASRT news, race confirmations, reminders and changes" : "Pit Shop offers and promotions"}
              </label>
            ))}
          </div>
          <p>These choices replace the existing subscriptions for this address. You can unsubscribe anytime.</p>
          <div className="flex flex-wrap gap-2">
            <button type="submit" disabled={busy} className={button}>
              {prefs.email ? "Save email preferences" : pending ? "Verify and save" : "Email me a code"}
            </button>
            {pending && <button type="button" disabled={busy} className={button} onClick={() => {
              setPending(false); setCode(""); setResult(""); setError("");
            }}>Change email or resend</button>}
            {prefs.email && <button type="button" disabled={busy} className={button} onClick={() => {
              if (window.confirm("Disconnect this email and unsubscribe from both lists?")) {
                void perform(async () => {
                  const saved = await notificationRequest<Subscription>(endpoint, "DELETE");
                  setPrefs({ ...prefs, ...saved });
                  setAddress("");
                  return "Email disconnected and subscriptions disabled.";
                });
              }
            }}>Disconnect and unsubscribe</button>}
          </div>
        </form>
      </>}
      {error && <p role="alert" className="text-red-300">{error}</p>}
      <p role="status" className="text-amber-200">{prefs || error ? result : "Loading preferences…"}</p>
    </section>
  );
}
