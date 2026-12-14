"use client";

import { useCallback, useEffect, useRef, useState } from "react";

import { adminApi, type AdminRacingEvent } from "@/lib/admin-api";
import { notificationRequest } from "@/lib/notification-api";

const path = "/admin/notifications";
const audiences = {
  members: "All verified members", sim_shepherd: "Verified Sim Shepherds", acc: "ACC", lmu: "Le Mans Ultimate",
  iracing: "iRacing", ac: "Assetto Corsa", no_hesi: "Assetto Corsa · No Hesi",
  event: "Registered and confirmed entrants", group: "Selected verified members", channel: "Discord channel announcement",
};
const destinations = { portal: "Driver Portal", email: "Community email", discord: "Discord DM via ARC" };
type Audience = keyof typeof audiences;
type Member = { id: string; name: string };
type Delivery = { channel: string; count: number; status: string; reason: string };
type Job = { id: string; title: string; audience: string; created_at: string; deliveries: Delivery[] };
type History = {
  workers: { task: string; completed_at: string; status: string; processed: number }[];
  totals: Record<string, number>; jobs: Job[]; more: boolean; guild_configured: boolean;
  email_enabled: boolean; arc_token: boolean; last_claim_at: string | null;
};
const field = "block mt-1 min-h-11 w-full min-w-0 border border-white/15 bg-black px-3 py-2 text-sm text-white";
const button = "min-h-11 border border-white/20 px-3 py-2 text-sm font-semibold text-white hover:border-amber-300 disabled:opacity-40";
const card = "min-w-0 space-y-4 border border-white/10 bg-black/30 p-4";
const title = "font-display text-2xl font-bold uppercase text-white";

export function NotificationCenter() {
  const [history, setHistory] = useState<History>();
  const [offset, setOffset] = useState(0);
  const [events, setEvents] = useState<AdminRacingEvent[]>([]);
  const [audience, setAudience] = useState<Audience>("members");
  const [headline, setHeadline] = useState("");
  const [body, setBody] = useState("");
  const [channels, setChannels] = useState(["portal"]);
  const [query, setQuery] = useState("");
  const [matches, setMatches] = useState<Member[]>([]);
  const [members, setMembers] = useState<Member[]>([]);
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const request = useRef({ signature: "", key: "" });

  const refresh = useCallback(async (start: number) => {
    const data = await notificationRequest<History>(path + "?offset=" + start);
    setHistory(data);
    setOffset(start);
  }, []);
  useEffect(() => {
    refresh(0).catch((err) => setError(err.message));
    adminApi.listRacingEvents().then(setEvents).catch((err) => setError(err.message));
  }, [refresh]);

  async function perform(run: () => Promise<void>) {
    if (busy) return;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      await run();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Please try again.");
    } finally {
      setBusy(false);
    }
  }

  function submit(data: FormData) {
    const selected = audience === "channel" ? ["discord"] : channels;
    const payload = {
      approved: true, title: headline.trim(), message: body.trim(), audience, channels: selected,
      event_id: data.get("race"), channel_id: data.get("channel"), driver_ids: audience === "group" ? members.map((m) => m.id) : [],
    };
    const signature = JSON.stringify(payload);
    if (!window.confirm("Send “" + payload.title + "” to " + audiences[audience] + " via " + selected.join(", ") + "?")) return;
    void perform(async () => {
      if (signature !== request.current.signature) request.current = { signature, key: crypto.randomUUID() };
      const result = await notificationRequest<{ duplicate: boolean; recipients?: number }>(
        path, "POST", { ...payload, idempotency_key: request.current.key }
      );
      setNotice(result.duplicate ? "Already recorded. No duplicate was sent." :
        "Recorded for " + result.recipients + " recipients. Check channel outcomes below.");
      setBody("");
      setHeadline("");
      request.current = { signature: "", key: "" };
      await refresh(0);
    });
  }

  return (
    <div className="min-w-0 space-y-5 text-sm text-asrt-muted">
      <header>
        <h2 className={title}>Notifications</h2>
        <p>Publish a portal update, queue email or request ARC delivery. Pit Shop promotions use the separate opted-in campaign list in Email.</p>
      </header>
      <div className="grid gap-4 xl:grid-cols-[1.5fr_1fr]">
        <form className={card} onSubmit={(event) => { event.preventDefault(); submit(new FormData(event.currentTarget)); }}>
          <label className="block">Audience
            <select className={field} value={audience} onChange={(event) => setAudience(event.target.value as Audience)}>
              {Object.entries(audiences).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </label>
          {audience === "event" && <label className="block">Race
            <select name="race" className={field} required defaultValue="">
              <option disabled value="">Choose a race</option>
              {events.filter((e) => !["draft", "cancelled"].includes(e.status)).map((e) =>
                <option value={e.id} key={e.id}>{e.title}</option>)}
            </select>
          </label>}
          {audience === "group" && <div className="space-y-2">
            <label className="block">Find verified members
              <input className={field} maxLength={80} value={query} onChange={(event) => setQuery(event.target.value)} />
            </label>
            <button type="button" disabled={busy || query.trim().length < 2} className={button} onClick={() => void perform(async () => {
              const rows = await notificationRequest<Member[]>(path + "/members?q=" + encodeURIComponent(query.trim()));
              setMatches(rows);
              if (!rows.length) setNotice("No matching verified members.");
            })}>Search</button>
            <div className="flex flex-wrap gap-2">{matches.filter((m) => !members.some((a) => a.id === m.id)).map((m) =>
              <button key={m.id} className={button} type="button" onClick={() => setMembers([...members, m])}>+ {m.name}</button>)}</div>
            <div className="flex flex-wrap gap-2">{members.map((m) =>
              <button key={m.id} className={button + " bg-white/10"} type="button"
                onClick={() => setMembers(members.filter((a) => a.id !== m.id))}>{m.name} ×</button>)}</div>
          </div>}
          {audience === "channel" ? (
            <label className="block">Official ASRT Discord channel ID
              <input className={field} required name="channel" inputMode="numeric" pattern="[0-9]{15,22}" />
              Everyone who can read this channel may see the post. Keep entrant details and private information out.
            </label>
          ) : <fieldset>
            <legend>Delivery channels</legend>
            <div className="flex flex-wrap gap-x-4">{Object.entries(destinations).map(([key, label]) =>
              <label className="flex min-h-11 cursor-pointer items-center gap-2 text-white" key={key}>
                <input type="checkbox" className="h-4 w-4" checked={channels.includes(key)} onChange={(event) =>
                  setChannels(event.target.checked ? [...channels, key] : channels.filter((k) => k !== key))} />
                {label}
              </label>)}</div>
            Email and Discord DMs require opt-in. Discord also requires current membership.
          </fieldset>}
          <label className="block">Headline
            <input className={field} required minLength={2} maxLength={160} value={headline} onChange={(event) => setHeadline(event.target.value)} />
          </label>
          <label className="block">Message
            <textarea className={field} rows={5} required minLength={2} maxLength={1500} value={body} onChange={(event) => setBody(event.target.value)} />
          </label>
          <button type="submit" className={button + " bg-asrt-accent"} disabled={busy || (audience !== "channel" && !channels.length)
            || (audience === "group" && !members.length)}>Review and send</button>
        </form>
        <aside className={card}>
          <h3 className={title}>Delivery setup</h3>
          {history && <>
            <p>Community sender · {history.email_enabled ? "Active and tested" : "Inactive or unverified"}</p>
            <p>Discord server · {history.guild_configured ? "Configured" : "Missing guild ID"}</p>
            <p>ARC delivery token · {history.arc_token ? "Issued" : "None active"}</p>
            <p>Last ARC claim · {history.last_claim_at ? new Date(history.last_claim_at).toLocaleString() : "No claims recorded"}</p>
            <h4 className="border-t border-white/10 pt-3 font-semibold text-white">Scheduled tasks</h4>
            {!history.workers.length && <p className="text-amber-200">No worker check-ins recorded. Start the scheduler for email, reminders and scheduled content.</p>}
            {history.workers.map(w => <div key={w.task} className="text-xs">
              <p className={w.status === "ok" ? "text-white" : "text-amber-200"}>
                {w.task.replace(/^run_/, "").replace(/_pass$/, "").replaceAll("_", " ")} · {w.status}
              </p>
              <p>{new Date(w.completed_at).toLocaleString()} · {w.processed} processed</p>
            </div>)}
            <p className="text-xs">A check-in records that a task ran. Check delivery history for each message’s outcome.</p>
          </>}
          <p>ARC must use a token with delivery permission and poll the backend. A token alone cannot send messages.</p>
          {token ? <div className="space-y-2">
            <p className="text-amber-200">Copy this token into the bot secret store now. It is shown only once.</p>
            <code className="block break-all text-white">{token}</code>
            <button type="button" className={button} onClick={() => setToken("")}>Hide token</button>
          </div> : (
            <button type="button" className={button} disabled={busy} onClick={() => {
              if (window.confirm("Create an ARC token that can claim and acknowledge Discord deliveries?")) {
                void perform(async () => {
                  setToken((await adminApi.createArcServiceToken("ARC delivery", ["notifications:deliver"])).raw_token);
                  await refresh(offset);
                });
              }
            }}>Create ARC delivery token</button>
          )}
          {(headline || body) && <div className="space-y-2 border-t border-white/15 pt-3 [overflow-wrap:anywhere]">
            <p>Message preview</p>
            <strong className="text-white">{headline}</strong>
            <p className="whitespace-pre-wrap text-white">{body}</p>
          </div>}
        </aside>
      </div>
      {error && <p role="alert" className="text-red-300">{error}</p>}
      <p role="status" className="text-amber-200">{notice}</p>
      <section className={card}>
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h3 className={title}>Delivery history</h3>
          <button className={button} type="button" disabled={busy} onClick={() => void perform(() => refresh(offset))}>Refresh</button>
        </div>
        <p>Email delivery means the SMTP relay accepted the message. Discord delivery requires ARC to report a message ID.</p>
        {history && <div className="flex flex-wrap gap-3 text-white">{Object.entries(history.totals).map(([key, count]) =>
          <span className="capitalize" key={key}>{key} · {count}</span>)}</div>}
        {history && !history.jobs.length && <p>No deliveries recorded yet.</p>}
        {history?.jobs.map((job) => (
          <article key={job.id} className="space-y-1 border-t border-white/10 pt-3 [overflow-wrap:anywhere]">
            <p className="font-semibold text-white">{job.title}</p>
            <p>{job.audience.replaceAll("_", " ")} · {new Date(job.created_at).toLocaleString()}</p>
            {job.deliveries.map((d) =>
              <p key={[d.channel, d.status, d.reason].join("/")} className={d.status === "failed" ? "text-red-300" : ""}>
                {d.channel} · {d.count} {d.status}{d.reason && " · " + d.reason}
              </p>)}
            {job.deliveries.some((d) => d.status === "failed") && (
              <button type="button" className={button} disabled={busy} onClick={() => {
                if (window.confirm("Retry failed deliveries only? Check the provider first to avoid duplicate messages.")) {
                  void perform(async () => {
                    await notificationRequest(path + "/" + job.id + "/retry", "POST");
                    await refresh(offset);
                  });
                }
              }}>Retry failed deliveries</button>
            )}
          </article>
        ))}
        <div className="flex gap-2">
          {offset > 0 && <button className={button} disabled={busy} type="button" onClick={() => void perform(() => refresh(offset - 25))}>Newer</button>}
          {history?.more && <button className={button} disabled={busy} type="button" onClick={() => void perform(() => refresh(offset + 25))}>Older</button>}
        </div>
      </section>
    </div>
  );
}
