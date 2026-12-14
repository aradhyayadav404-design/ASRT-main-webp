"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  Award,
  BadgeCheck,
  Ban,
  Calendar,
  Clock,
  ExternalLink,
  Flag,
  MessageSquare,
  ShieldAlert,
  User,
  UserCheck,
  UserPlus,
  UserX,
} from "lucide-react";

import { DiscordConnectActions } from "@/components/drivers/DiscordConnectActions";
import { InstagramLogo, SteamLogo, YouTubeLogo } from "@/components/ui/BrandLogos";
import {
  driverApi,
  isSocialAccessDenied,
  resolveApiMediaUrl,
  socialApi,
  type PublicDriverProfilePayload,
} from "@/lib/driver-api";

function formatMinutesAsHours(mins: number | null): string {
  if (mins === null || mins === undefined) return "Private / Unavailable";
  const hrs = mins / 60;
  return hrs >= 10 ? `${Math.round(hrs)} hrs` : `${hrs.toFixed(1)} hrs`;
}

export function DriverPublicProfileClient({ slug }: { slug: string }) {
  const router = useRouter();
  const [data, setData] = useState<PublicDriverProfilePayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [errorCode, setErrorCode] = useState<string | null>(null);
  const [statusMsg, setStatusMsg] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  // Report modal state
  const [showReport, setShowReport] = useState(false);
  const [reportCategory, setReportCategory] = useState<
    "harassment" | "spam" | "impersonation" | "message_abuse" | "other"
  >("other");
  const [reportDetails, setReportDetails] = useState("");
  const [actionBusy, setActionBusy] = useState(false);

  const profileRequest = useRef(0);
  const loadProfile = useCallback(async () => {
    const requestId = ++profileRequest.current;
    try {
      const payload = await driverApi.getPublicDriverProfile(slug);
      if (requestId !== profileRequest.current) return;
      if (payload.access_expires_at && !(Date.parse(payload.access_expires_at) > Date.now())) {
        setData(null);
        setError("Verify your ASRT Discord membership to view this profile.");
        setErrorCode("discord_membership_required");
        return;
      }
      setData(payload);
      setError(null);
    } catch (err) {
      if (requestId !== profileRequest.current) return;
      setData(null);
      const e = err as Error & { code?: string };
      setError(e.message || "Driver profile could not be loaded.");
      setErrorCode(e.code || null);
    } finally {
      if (requestId === profileRequest.current) setLoading(false);
    }
  }, [slug]);

  useEffect(() => {
    const clearProfile = () => {
      profileRequest.current++;
      setLoading(true);
      setData(null);
    };
    clearProfile();
    const refresh = () => {
      if (document.visibilityState === "visible") void loadProfile();
    };
    refresh();
    const timer = window.setInterval(refresh, 30_000);
    document.addEventListener("visibilitychange", refresh);
    window.addEventListener("pagehide", clearProfile);
    window.addEventListener("pageshow", refresh);
    return () => {
      profileRequest.current++;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", refresh);
      window.removeEventListener("pagehide", clearProfile);
      window.removeEventListener("pageshow", refresh);
    };
  }, [loadProfile]);

  useEffect(() => {
    if (!data?.access_expires_at) return;
    const timer = window.setTimeout(() => {
      profileRequest.current++;
      setData(null);
      setLoading(true);
      if (document.visibilityState === "visible") void loadProfile();
    }, Math.max(0, Date.parse(data.access_expires_at) - Date.now()));
    return () => window.clearTimeout(timer);
  }, [data?.access_expires_at, loadProfile]);

  async function handleSocialError(error: unknown, fallbackMessage: string) {
    if (isSocialAccessDenied(error)) {
      setData(null);
      setLoading(true);
      await loadProfile();
    }
    setStatusMsg({
      type: "err",
      text: error instanceof Error ? error.message : fallbackMessage,
    });
  }

  async function runSocialAction(fn: () => Promise<unknown>, successText: string) {
    setActionBusy(true);
    setStatusMsg(null);
    try {
      await fn();
      await loadProfile();
      setStatusMsg({ type: "ok", text: successText });
    } catch (err) {
      await handleSocialError(err, "Action failed.");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleOpenChat() {
    if (!data) return;
    setActionBusy(true);
    try {
      const res = await socialApi.openConversationWith(data.driver.id);
      router.push(`/drivers/portal?tab=chat&conv=${res.conversation_id}`);
    } catch (err) {
      await handleSocialError(err, "Could not open chat.");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleReportSubmit(e: React.FormEvent) {
    e.preventDefault();
    if (!data) return;
    await runSocialAction(
      () =>
        socialApi.submitReport({
          reported_driver_id: data.driver.id,
          category: reportCategory,
          details: reportDetails,
        }),
      "Report submitted safely for ASRT moderation review."
    );
    setReportDetails("");
    setShowReport(false);
  }

  if (loading) {
    return (
      <div className="min-h-screen bg-asrt-bg py-20 text-center font-mono text-xs uppercase tracking-widest text-asrt-muted">
        Loading ASRT Driver Profile...
      </div>
    );
  }

  if (error || !data) {
    return (
      <div className="min-h-screen bg-asrt-bg py-20">
        <div className="mx-auto max-w-2xl px-4 text-center">
          <div className="asrt-panel p-10">
            <AlertTriangle className="mx-auto h-10 w-10 text-amber-400" />
            <h1 className="mt-4 font-display text-4xl font-bold uppercase text-white">
              {errorCode === "member_access_required" || errorCode === "discord_membership_required"
                ? "Verified ASRT Member Access Required"
                : "Driver Profile Unavailable"}
            </h1>
            <p className="mt-3 text-sm text-asrt-muted">
              {error || "This profile does not exist or is set to private by the driver."}
            </p>
            <Link
              href="/drivers"
              className="mt-6 inline-flex items-center gap-2 border border-white/20 px-5 py-2.5 font-mono text-xs uppercase text-white hover:border-asrt-accent"
            >
              <ArrowLeft className="h-4 w-4" />
              <span>Back to Drivers Network</span>
            </Link>
          </div>
        </div>
      </div>
    );
  }

  const { driver, relationship } = data;

  return (
    <div className="min-h-screen bg-asrt-bg py-12 lg:py-16">
      <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
        <Link
          href="/drivers"
          className="inline-flex items-center gap-2 font-mono text-xs uppercase tracking-wider text-asrt-muted hover:text-white"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          <span>Back to ASRT Driver Directories</span>
        </Link>

        {statusMsg && (
          <div
            role="status"
            className={`mt-5 border px-4 py-3 text-xs ${
              statusMsg.type === "ok"
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
                : "border-red-500/40 bg-red-500/10 text-red-200"
            }`}
          >
            {statusMsg.text}
          </div>
        )}

        {/* Driver Header Card */}
        <section className="asrt-panel asrt-panel-chamfer mt-6 p-7 lg:p-9">
          <div className="flex flex-col gap-6 lg:flex-row lg:items-start lg:justify-between">
            <div className="flex items-start gap-5">
              {driver.approved_image_url ? (
                <img
                  src={resolveApiMediaUrl(driver.approved_image_url)}
                  alt={driver.racing_name}
                  className="h-24 w-24 shrink-0 rounded-sm border border-white/15 object-cover"
                />
              ) : (
                <div className="flex h-24 w-24 shrink-0 items-center justify-center rounded-sm border border-white/15 bg-black/50 text-asrt-muted">
                  <User className="h-10 w-10" />
                </div>
              )}
              <div>
                <div className="flex flex-wrap items-center gap-2 font-mono text-[11px] uppercase tracking-wider text-asrt-muted">
                  {driver.country_code && <span>{driver.country_code}</span>}
                  {driver.is_sim_shepherd && (
                    <span className="border border-asrt-accent/40 bg-asrt-accent/15 px-2 py-0.5 text-asrt-accent">
                      Sim Shepherds {driver.sim_shepherd_role ? `· ${driver.sim_shepherd_role}` : ""}
                    </span>
                  )}
                  {driver.experience_level && (
                    <span className="border border-white/10 px-2 py-0.5 text-white">
                      {driver.experience_level}
                    </span>
                  )}
                </div>
                <div className="mt-1 flex items-baseline gap-3">
                  <h1 className="font-display text-4xl font-extrabold uppercase text-white sm:text-5xl">
                    {driver.racing_name}
                  </h1>
                  {driver.car_number && (
                    <span className="font-display text-3xl font-extrabold text-asrt-accent">
                      #{driver.car_number}
                    </span>
                  )}
                </div>
                {driver.real_name && (
                  <p className="mt-1 text-sm text-asrt-muted">{driver.real_name}</p>
                )}

                {/* Identity & External Links */}
                <div className="mt-4 flex flex-wrap items-center gap-2">
                  {driver.steam_verified && (
                    <span className="inline-flex items-center gap-1.5 border border-emerald-500/35 bg-emerald-500/10 px-2.5 py-1 font-mono text-[11px] uppercase text-emerald-300">
                      <BadgeCheck className="h-3.5 w-3.5" />
                      Steam identity verified
                    </span>
                  )}
                  {driver.steam_profile_url && (
                    <a
                      href={driver.steam_profile_url}
                      target="_blank"
                      rel="noopener noreferrer"
                      className="inline-flex items-center gap-1.5 border border-white/15 bg-black/45 px-3 py-1.5 font-mono text-[11px] uppercase text-asrt-text transition-colors hover:border-asrt-gold/60 hover:text-white"
                    >
                      <SteamLogo className="h-3.5 w-3.5 text-asrt-goldLight" />
                      <span>Steam</span>
                      <ExternalLink className="h-3 w-3 opacity-70" />
                    </a>
                  )}
                  {driver.social_links?.instagram && (
                    <a
                      href={driver.social_links.instagram}
                      target="_blank"
                      rel="noopener noreferrer"
                      title="Opens official Instagram link in browser or app if supported"
                      className="inline-flex items-center gap-1.5 border border-pink-400/35 bg-pink-500/10 px-3 py-1.5 font-mono text-[11px] uppercase text-pink-100 transition-colors hover:border-pink-300/70 hover:bg-pink-500/20"
                    >
                      <InstagramLogo className="h-3.5 w-3.5 text-pink-300" />
                      <span>Instagram</span>
                      <ExternalLink className="h-3 w-3 opacity-70" />
                    </a>
                  )}
                  {driver.social_links?.youtube && (
                    <a
                      href={driver.social_links.youtube}
                      target="_blank"
                      rel="noopener noreferrer"
                      title="Opens official YouTube link in browser or app if supported"
                      className="inline-flex items-center gap-1.5 border border-red-500/40 bg-red-600/12 px-3 py-1.5 font-mono text-[11px] uppercase text-red-100 transition-colors hover:border-red-400/75 hover:bg-red-600/22"
                    >
                      <YouTubeLogo className="h-3.5 w-3.5 text-red-400" />
                      <span>YouTube</span>
                      <ExternalLink className="h-3 w-3 opacity-70" />
                    </a>
                  )}
                </div>
              </div>
            </div>

            {/* Social Relationship Controls */}
            <div className="flex flex-wrap items-center gap-2.5">
              {relationship.status === "anonymous" && (
                <Link
                  href="/drivers#membership-access"
                  className="asrt-panel-chamfer inline-flex items-center gap-2 bg-asrt-accent px-4 py-2.5 font-mono text-xs font-semibold uppercase tracking-wider text-white hover:bg-asrt-accentHover"
                >
                  <UserPlus className="h-4 w-4" />
                  <span>Verify Membership To Add Friends</span>
                </Link>
              )}
              {relationship.status === "self" && (
                <Link
                  href="/drivers/portal"
                  className="border border-white/20 px-4 py-2.5 font-mono text-xs uppercase text-white hover:border-asrt-accent"
                >
                  Edit In Driver Portal
                </Link>
              )}
              {relationship.status === "unavailable" && (
                <span className="text-sm text-white/65">Friend requests are unavailable for this driver.</span>
              )}
              {relationship.status === "none" && (
                <button
                  type="button"
                  disabled={actionBusy}
                  onClick={() =>
                    runSocialAction(
                      () => socialApi.sendFriendRequest(driver.id),
                      `Friend request sent to ${driver.racing_name}.`
                    )
                  }
                  className="asrt-panel-chamfer inline-flex items-center gap-2 bg-asrt-accent px-4 py-2.5 font-mono text-xs font-semibold uppercase tracking-wider text-white hover:bg-asrt-accentHover disabled:opacity-50"
                >
                  <UserPlus className="h-4 w-4" />
                  <span>Add Friend</span>
                </button>
              )}
              {relationship.status === "pending_outgoing" && relationship.friendship_id && (
                <button
                  type="button"
                  disabled={actionBusy}
                  onClick={() =>
                    runSocialAction(
                      () => socialApi.cancelFriendRequest(relationship.friendship_id!),
                      "Friend request cancelled."
                    )
                  }
                  className="inline-flex items-center gap-2 border border-amber-400/40 bg-amber-500/10 px-4 py-2.5 font-mono text-xs uppercase text-amber-200 hover:bg-amber-500/20"
                >
                  <Clock className="h-4 w-4" />
                  <span>Pending · Cancel Request</span>
                </button>
              )}
              {relationship.status === "pending_incoming" && relationship.friendship_id && (
                <>
                  <button
                    type="button"
                    disabled={actionBusy}
                    onClick={() =>
                      runSocialAction(
                        () => socialApi.acceptFriendRequest(relationship.friendship_id!),
                        `You are now ASRT friends with ${driver.racing_name}!`
                      )
                    }
                    className="asrt-panel-chamfer inline-flex items-center gap-2 bg-emerald-600 px-4 py-2.5 font-mono text-xs font-semibold uppercase text-white hover:bg-emerald-500"
                  >
                    <UserCheck className="h-4 w-4" />
                    <span>Accept Friend Request</span>
                  </button>
                  <button
                    type="button"
                    disabled={actionBusy}
                    onClick={() =>
                      runSocialAction(
                        () => socialApi.declineFriendRequest(relationship.friendship_id!),
                        "Friend request declined."
                      )
                    }
                    className="border border-white/15 px-3 py-2.5 font-mono text-xs uppercase text-asrt-muted hover:text-white"
                  >
                    Decline
                  </button>
                </>
              )}
              {relationship.status === "friends" && (
                <>
                  <button
                    type="button"
                    disabled={actionBusy}
                    onClick={handleOpenChat}
                    className="asrt-panel-chamfer inline-flex items-center gap-2 bg-asrt-accent px-4 py-2.5 font-mono text-xs font-semibold uppercase tracking-wider text-white hover:bg-asrt-accentHover"
                  >
                    <MessageSquare className="h-4 w-4" />
                    <span>Message Privately</span>
                  </button>
                  <button
                    type="button"
                    disabled={actionBusy}
                    onClick={() =>
                      runSocialAction(
                        () => socialApi.removeFriend(driver.id),
                        `Removed ${driver.racing_name} from friends.`
                      )
                    }
                    className="inline-flex items-center gap-1.5 border border-white/15 px-3 py-2.5 font-mono text-xs uppercase text-asrt-muted hover:text-white"
                  >
                    <UserX className="h-3.5 w-3.5" />
                    <span>Remove Friend</span>
                  </button>
                </>
              )}
              {relationship.status === "blocked" && (
                <span className="border border-red-500/40 bg-red-500/10 px-3 py-2 font-mono text-xs uppercase text-red-300">
                  Blocked
                </span>
              )}
              {relationship.viewer_authenticated &&
                relationship.status !== "self" &&
                relationship.status !== "blocked" && (
                  <>
                    <button
                      type="button"
                      disabled={actionBusy}
                      onClick={() =>
                        runSocialAction(
                          () => socialApi.blockDriver(driver.id),
                          `Blocked ${driver.racing_name}.`
                        )
                      }
                      title="Block driver"
                      className="inline-flex items-center gap-1 border border-white/10 px-3 py-2.5 font-mono text-xs uppercase text-asrt-muted hover:border-red-400/40 hover:text-red-300"
                    >
                      <Ban className="h-3.5 w-3.5" />
                      <span>Block</span>
                    </button>
                    <button
                      type="button"
                      onClick={() => setShowReport((v) => !v)}
                      title="Report driver"
                      className="inline-flex items-center gap-1 border border-white/10 px-3 py-2.5 font-mono text-xs uppercase text-asrt-muted hover:border-amber-400/40 hover:text-amber-300"
                    >
                      <ShieldAlert className="h-3.5 w-3.5" />
                      <span>Report</span>
                    </button>
                  </>
                )}
            </div>
          </div>

          {driver.bio && (
            <p className="mt-6 max-w-3xl border-t border-white/[0.08] pt-5 text-sm leading-relaxed text-asrt-text">
              {driver.bio}
            </p>
          )}

          <DiscordConnectActions
            discordUserId={driver.discord_user_id}
            discordUsername={driver.discord_username}
            discordLinked={driver.discord_linked}
            discordServerMemberVerified={driver.discord_server_member_verified}
          />

          {showReport && (
            <form
              onSubmit={handleReportSubmit}
              className="mt-6 space-y-3 border border-amber-500/35 bg-amber-500/5 p-5"
            >
              <p className="font-mono text-xs uppercase text-amber-300">
                Report {driver.racing_name} to ASRT Moderation
              </p>
              <div className="grid gap-3 sm:grid-cols-3">
                <select
                  aria-label="Report category"
                  value={reportCategory}
                  onChange={(e) =>
                    setReportCategory(
                      e.target.value as
                        | "harassment"
                        | "spam"
                        | "impersonation"
                        | "message_abuse"
                        | "other"
                    )
                  }
                  className="border border-white/15 bg-black/70 px-3 py-2 text-xs text-white"
                >
                  <option value="harassment">Harassment</option>
                  <option value="spam">Spam</option>
                  <option value="impersonation">Impersonation</option>
                  <option value="other">Other</option>
                </select>
                <input
                  type="text"
                  required
                  minLength={5}
                  aria-label="What happened?"
                  value={reportDetails}
                  onChange={(e) => setReportDetails(e.target.value)}
                  placeholder="Describe the issue clearly..."
                  className="border border-white/15 bg-black/50 px-3 py-2 text-xs text-white sm:col-span-2"
                />
              </div>
              <div className="flex gap-2">
                <button
                  type="submit"
                  disabled={actionBusy}
                  className="bg-amber-500 px-4 py-2 font-mono text-xs font-semibold uppercase text-black"
                >
                  Submit Report
                </button>
                <button
                  type="button"
                  onClick={() => setShowReport(false)}
                  className="border border-white/15 px-4 py-2 font-mono text-xs uppercase text-asrt-muted"
                >
                  Cancel
                </button>
              </div>
            </form>
          )}
        </section>

        {/* Independent Simulator Reflection vs ASRT Participation */}
        <div className="mt-8 grid gap-6 lg:grid-cols-12">
          {/* Left: Per-Simulator Breakdown */}
          <section className="space-y-4 lg:col-span-8">
            <div className="flex items-center justify-between">
              <h2 className="font-display text-3xl font-bold uppercase text-white">
                Simulator Breakdown
              </h2>
              <span className="font-mono text-[10px] uppercase tracking-wider text-asrt-muted">
                Independent Hours · Provider Provenance
              </span>
            </div>

            {driver.simulators.length > 0 ? (
              <div className="grid gap-4 sm:grid-cols-2">
                {driver.simulators.map((sim) => (
                  <div
                    key={sim.simulator}
                    className="asrt-panel flex flex-col justify-between p-5"
                  >
                    <div>
                      <div className="flex items-center justify-between gap-2">
                        <h3 className="font-display text-2xl font-bold uppercase text-white">
                          {sim.simulator.toUpperCase()}
                        </h3>
                        <span
                          className={`border px-2 py-0.5 font-mono text-[10px] uppercase ${
                            sim.verification_status === "provider_verified" ||
                            sim.verification_status === "verified"
                              ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-300"
                              : sim.verification_status === "admin_verified"
                              ? "border-sky-500/40 bg-sky-500/10 text-sky-300"
                              : "border-white/15 bg-white/5 text-asrt-muted"
                          }`}
                        >
                          {sim.verification_status.replace("_", " ")}
                        </span>
                      </div>

                      <p className="mt-1 text-xs text-asrt-muted">
                        {sim.in_game_name ? `In-Game: ${sim.in_game_name}` : "In-game name not set"}
                        {sim.primary_class ? ` · ${sim.primary_class}` : ""}
                      </p>

                      {sim.simulator === "ac" && sim.activity_tags.includes("no_hesi") && (
                        <div className="mt-2 inline-flex items-center gap-1.5 border border-asrt-accent/40 bg-asrt-accent/10 px-2.5 py-0.5 font-mono text-[10px] uppercase text-asrt-accent">
                          No Hesi Community (Assetto Corsa)
                        </div>
                      )}

                      {sim.sync_status === "error" && <p className="mt-2 text-xs text-amber-300">Steam refresh temporarily unavailable.</p>}
                      {sim.current_playing && <p className="mt-2 text-xs text-emerald-300">Playing at last refresh</p>}
                      <dl className="mt-4 grid grid-cols-2 gap-3 border-t border-white/[0.06] pt-3 text-xs">
                        <div>
                          <dt className="font-mono text-[10px] uppercase text-asrt-muted">
                            Lifetime Playtime
                          </dt>
                          <dd className="mt-0.5 font-semibold text-white">
                            {sim.hours_hidden_by_privacy
                              ? "Hidden by driver"
                              : formatMinutesAsHours(sim.lifetime_minutes)}
                          </dd>
                        </div>
                        <div>
                          <dt className="font-mono text-[10px] uppercase text-asrt-muted">
                            Last 2 Weeks
                          </dt>
                          <dd className="mt-0.5 font-semibold text-white">
                            {sim.hours_hidden_by_privacy
                              ? "Hidden by driver"
                              : sim.recent_2w_minutes !== null
                              ? formatMinutesAsHours(sim.recent_2w_minutes)
                              : "Unavailable"}
                          </dd>
                        </div>
                      </dl>
                    </div>

                    <div className="mt-4 border-t border-white/[0.06] pt-2.5 font-mono text-[10px] text-asrt-muted">
                      Source: {sim.verification_source || "Driver profile"}
                      {sim.last_synced_at
                        ? ` · Synced ${new Date(sim.last_synced_at).toLocaleString()}`
                        : ""}
                    </div>
                  </div>
                ))}
              </div>
            ) : (
              <div className="asrt-panel p-8 text-center text-sm text-asrt-muted">
                No simulators listed on this public profile yet.
              </div>
            )}
          </section>

          {/* Right: ASRT Membership & Actual ASRT Event Participation */}
          <aside className="space-y-4 lg:col-span-4">
            <div className="asrt-panel p-5">
              <div className="flex items-center gap-2 font-mono text-[11px] uppercase tracking-wider text-asrt-accent">
                <Flag className="h-4 w-4" />
                <span>ASRT Community Record</span>
              </div>
              <p className="mt-2 text-xs text-asrt-muted">
                Strictly distinct from external Steam simulator playtime.
              </p>

              <dl className="mt-4 space-y-3 border-t border-white/[0.08] pt-4 text-xs">
                <div className="flex items-center justify-between">
                  <dt className="flex items-center gap-1.5 text-asrt-muted">
                    <Calendar className="h-3.5 w-3.5" />
                    <span>ASRT Member Since</span>
                  </dt>
                  <dd className="font-mono text-white">
                    {new Date(driver.asrt_member_since).toLocaleDateString()}
                  </dd>
                </div>
                <div className="flex items-center justify-between">
                  <dt className="text-asrt-muted">Registered ASRT Events</dt>
                  <dd className="font-mono text-white">
                    {driver.asrt_participation.hidden ? "Private" : driver.asrt_participation.registered_events_count}
                  </dd>
                </div>
                <div className="flex items-center justify-between">
                  <dt className="text-asrt-muted">Verified ASRT Results</dt>
                  <dd className="font-mono text-white">
                    {driver.asrt_participation.hidden ? "Private" : driver.asrt_participation.verified_results_count}
                  </dd>
                </div>
              </dl>

              {driver.asrt_participation.recent_results.length > 0 && (
                <div className="mt-4 border-t border-white/[0.08] pt-3">
                  <p className="font-mono text-[10px] uppercase text-asrt-muted">
                    Recent Verified Results
                  </p>
                  <ul className="mt-2 space-y-2 text-xs">
                    {driver.asrt_participation.recent_results.map((r, i) => (
                      <li key={i} className="flex items-center justify-between text-white">
                        <span className="truncate">{r.event_title}</span>
                        <span className="font-mono text-asrt-accent">P{r.position}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </div>

            {driver.achievements.length > 0 && (
              <div className="asrt-panel p-5">
                <div className="flex items-center gap-2 font-mono text-[11px] uppercase tracking-wider text-white">
                  <Award className="h-4 w-4 text-asrt-accent" />
                  <span>Declared Achievements</span>
                </div>
                <ul className="mt-3 space-y-2.5 text-xs">
                  {driver.achievements.map((a, idx) => (
                    <li key={idx} className="border-b border-white/[0.06] pb-2 last:border-none">
                      <p className="font-semibold text-white">{a.title}</p>
                      <p className="font-mono text-[10px] uppercase text-asrt-muted">
                        {a.simulator} {a.year ? `· ${a.year}` : ""} ·{" "}
                        {a.verification_status.replace("_", " ")}
                      </p>
                    </li>
                  ))}
                </ul>
              </div>
            )}
          </aside>
        </div>
      </div>
    </div>
  );
}
