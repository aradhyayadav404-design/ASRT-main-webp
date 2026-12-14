"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import React, { useCallback, useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowRight,
  Award,
  BadgeCheck,
  Bell,
  Calendar,
  CheckCircle2,
  Download,
  ExternalLink,
  Flag,
  Gamepad2,
  Link2,
  Lock,
  LogOut,
  MessageSquare,
  Plus,
  RefreshCw,
  Shield,
  Trash2,
  Upload,
  User,
  UserPlus,
  Users,
} from "lucide-react";

import {
  driverApi,
  getDiscordLinkStartUrl,
  getSteamLoginStartUrl,
  parseRaceEventId,
  resolveApiMediaUrl,
  type DriverDashboardPayload,
  type DriverRacingEvent,
} from "@/lib/driver-api";
import { DriverDeliveryPreferences } from "./DriverDeliveryPreferences";
import { DriverSocialPanel } from "@/components/drivers/DriverSocialPanel";
import { usePlatformSession } from "@/components/layout/OwnerPreviewContext";
import { AsrtBrandMark } from "@/components/ui/AsrtBrandMark";
import { InstagramLogo, YouTubeLogo } from "@/components/ui/BrandLogos";
import { RACING_EVENT_ELIGIBILITY_LABELS } from "@/types/platform";

type PortalTab =
  | "overview"
  | "profile"
  | "accounts"
  | "simulators"
  | "friends"
  | "chat"
  | "stats"
  | "team"
  | "events"
  | "results"
  | "notifications"
  | "privacy"
  | "security"
  | "data";

const TABS: { key: PortalTab; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { key: "overview", label: "Dashboard", icon: Flag },
  { key: "profile", label: "Edit Profile", icon: User },
  { key: "accounts", label: "Connected Accounts", icon: Link2 },
  { key: "simulators", label: "Simulators & Sync", icon: Gamepad2 },
  { key: "friends", label: "Friends & Requests", icon: UserPlus },
  { key: "chat", label: "Private Chat", icon: MessageSquare },
  { key: "stats", label: "Stats & Achievements", icon: Award },
  { key: "team", label: "Team Membership", icon: Users },
  { key: "events", label: "Events & Registration", icon: Calendar },
  { key: "results", label: "Race Results", icon: Award },
  { key: "notifications", label: "Notifications", icon: Bell },
  { key: "privacy", label: "Privacy & Visibility", icon: Shield },
  { key: "security", label: "Account Security", icon: Lock },
  { key: "data", label: "Export & Deletion", icon: Download },
];

const DISCORD_MEMBERSHIP_LABELS = {
  not_connected: "Link Discord to verify",
  verification_required: "Verification required",
  verified: "Verified",
  expired: "Verification expired",
  not_in_server: "Not a member of the ASRT server",
  revoked: "Membership revoked",
  unavailable: "Verification temporarily unavailable",
};

function formatAccountDate(value: string): string {
  return new Date(value).toLocaleString(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  });
}

export function DriverPortalClient() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const selectedRaceId = parseRaceEventId(searchParams.get("event"));
  const requestedTab = searchParams.get("tab");
  const requestedConversation = searchParams.get("conv");
  const steamStatus = searchParams.get("auth_status");
  const discordResult = searchParams.get("discord_status");
  const { realSession, effectiveAccessState, isSimulatingPreview, refreshSession } = usePlatformSession();
  const [tab, setTab] = useState<PortalTab>("overview");
  const [loading, setLoading] = useState(true);
  const [authRequired, setAuthRequired] = useState(false);
  const [loadError, setLoadError] = useState(false);
  const [dash, setDash] = useState<DriverDashboardPayload | null>(null);
  const [toast, setToast] = useState<{ type: "success" | "error"; text: string } | null>(null);
  const [entrySaving, setEntrySaving] = useState(false);

  // Editable Profile fields
  const [racingName, setRacingName] = useState("");
  const [realName, setRealName] = useState("");
  const [countryCode, setCountryCode] = useState("");
  const [carNumber, setCarNumber] = useState("");
  const [bio, setBio] = useState("");
  const [experienceLevel, setExperienceLevel] = useState("");
  const [instagramUrl, setInstagramUrl] = useState("");
  const [youtubeUrl, setYoutubeUrl] = useState("");

  // Achievement add form
  const [achTitle, setAchTitle] = useState("");
  const [achSim, setAchSim] = useState("ACC");
  const [achYear, setAchYear] = useState("");

  // Team Membership Request form
  const [teamSims, setTeamSims] = useState<string[]>(["acc"]);
  const [teamRole, setTeamRole] = useState("Endurance Driver");
  const [teamMotivation, setTeamMotivation] = useState("");

  // Deletion confirmation
  const [deletePhrase, setDeletePhrase] = useState("");
  const [syncBusy, setSyncBusy] = useState(false);
  const [initialChatConvId, setInitialChatConvId] = useState<string | null>(null);
  const [socialAccessLost, setSocialAccessLost] = useState(false);
  const [socialAccessChecking, setSocialAccessChecking] = useState(false);
  const [elapsedDiscordExpiry, setElapsedDiscordExpiry] = useState<string | null>(null);
  const discordMembership = dash?.connected_accounts.discord.membership_status;
  const discordExpiry = dash?.connected_accounts.discord.verification_expires_at;

  useEffect(() => {
    if (discordMembership !== "verified" || !discordExpiry) return;
    const deadline = Date.parse(discordExpiry);
    if (!Number.isFinite(deadline)) return;

    let timeout: number | undefined;
    const checkExpiry = () => {
      window.clearTimeout(timeout);
      const remaining = deadline - Date.now();
      if (remaining <= 0) {
        setElapsedDiscordExpiry(discordExpiry);
      } else {
        // Browsers use signed 32-bit delays, so long verification periods need a later check.
        timeout = window.setTimeout(checkExpiry, Math.min(remaining, 2_147_483_647));
      }
    };
    checkExpiry();
    document.addEventListener("visibilitychange", checkExpiry);
    return () => {
      window.clearTimeout(timeout);
      document.removeEventListener("visibilitychange", checkExpiry);
    };
  }, [discordMembership, discordExpiry]);

  const loadDashboard = useCallback(async () => {
    setLoadError(false);
    try {
      const payload = await driverApi.getDashboard(selectedRaceId);
      setDash(payload);
      setRacingName(payload.profile.racing_name || "");
      setRealName(payload.profile.real_name || "");
      setCountryCode(payload.profile.country_code || "");
      setCarNumber(payload.profile.car_number || "");
      setBio(payload.profile.bio || "");
      setExperienceLevel(payload.profile.experience_level || "");
      setInstagramUrl(payload.profile.social_links_json?.instagram || "");
      setYoutubeUrl(payload.profile.social_links_json?.youtube || "");
      setAuthRequired(false);
      return payload;
    } catch (error) {
      const status = (error as { status?: number } | null)?.status;
      const needsSignIn = status === 401 || status === 404;
      setAuthRequired(needsSignIn);
      setLoadError(!needsSignIn);
    } finally {
      setLoading(false);
    }
  }, [selectedRaceId]);

  useEffect(() => {
    setLoading(true);
    void loadDashboard();
  }, [loadDashboard]);

  useEffect(() => {
    setTab(selectedRaceId ? "events" : TABS.find((item) => item.key === requestedTab)?.key ?? "overview");
    setInitialChatConvId(requestedConversation);
  }, [selectedRaceId, requestedTab, requestedConversation]);

  const notify = useCallback((type: "success" | "error", text: string) => {
    setToast({ type, text });
  }, []);

  const handleSocialAccessLost = useCallback(() => {
    setSocialAccessLost(true);
    setInitialChatConvId(null);
    setToast(null);
    void loadDashboard();
    void refreshSession();
  }, [loadDashboard, refreshSession]);

  async function checkSocialAccess() {
    setSocialAccessChecking(true);
    const [updated] = await Promise.all([loadDashboard(), refreshSession()]);
    if (updated?.social_access === true) setSocialAccessLost(false);
    setSocialAccessChecking(false);
  }

  async function verifyMembership() {
    setSocialAccessChecking(true);
    try {
      const result = await driverApi.verifyOwnDiscordMembership();
      const [updated] = await Promise.all([loadDashboard(), refreshSession()]);
      setSocialAccessLost(updated?.social_access !== true);
      notify(result.status === "verified" && updated?.social_access ? "success" : "error", result.message);
    } catch (error) {
      notify("error", error instanceof Error ? error.message : "Discord verification is unavailable.");
    } finally {
      setSocialAccessChecking(false);
    }
  }

  useEffect(() => {
    if (!dash) return;
    let active = true;
    const recheck = async () => {
      if (document.visibilityState !== "visible") return;
      try {
        const session = await driverApi.getSession();
        if (!active) return;
        if (!session.authenticated || session.driver?.id !== dash.profile.id) {
          setDash(null);
          setAuthRequired(true);
          await refreshSession();
        } else if (dash.social_access !== (session.access_state === "verified_member")) {
          setSocialAccessLost(session.access_state !== "verified_member");
          await Promise.all([loadDashboard(), refreshSession()]);
        }
      } catch {
        if (active) setSocialAccessLost(true);
      }
    };
    const interval = window.setInterval(recheck, 30_000);
    document.addEventListener("visibilitychange", recheck);
    window.addEventListener("pageshow", recheck);
    return () => {
      active = false;
      window.clearInterval(interval);
      document.removeEventListener("visibilitychange", recheck);
      window.removeEventListener("pageshow", recheck);
    };
  }, [dash, loadDashboard, refreshSession]);

  async function handleSaveProfile(e: React.FormEvent) {
    e.preventDefault();
    try {
      await driverApi.updateProfile({
        racing_name: racingName,
        real_name: realName,
        country_code: countryCode,
        car_number: carNumber,
        bio,
        experience_level: experienceLevel,
        social_links: {
          instagram: instagramUrl.trim(),
          youtube: youtubeUrl.trim(),
        },
      });
      await loadDashboard();
      notify("success", "Driver profile updated and saved.");
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Profile update failed.");
    }
  }

  async function handleAvatarUpload(e: React.ChangeEvent<HTMLInputElement>) {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      await driverApi.uploadAvatar(file);
      await loadDashboard();
      notify("success", "Profile photo updated (original upload preserved).");
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Upload failed.");
    }
  }

  async function handleAddAchievement(e: React.FormEvent) {
    e.preventDefault();
    if (!dash || achTitle.trim().length < 2) return;
    try {
      const next = [
        ...dash.profile.achievements_json,
        {
          title: achTitle.trim(),
          simulator: achSim.trim(),
          year: achYear ? Number(achYear) : null,
          notes: "",
          verification_status: "self_declared",
        },
      ];
      await driverApi.updateProfile({ achievements: next });
      setAchTitle("");
      setAchYear("");
      await loadDashboard();
      notify("success", "Self-declared achievement added.");
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Failed to save achievement.");
    }
  }

  async function handleSubmitTeamRequest(e: React.FormEvent) {
    e.preventDefault();
    try {
      await driverApi.submitTeamRequest({
        team_name: "Sim Shepherds",
        requested_simulators: teamSims,
        preferred_role: teamRole,
        motivation: teamMotivation,
      });
      setTeamMotivation("");
      await loadDashboard();
      notify("success", "Sim Shepherds team membership request submitted for staff review.");
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Could not submit request.");
    }
  }

  async function handlePrivacyToggle(field: string, value: boolean) {
    try {
      await driverApi.updatePrivacy({ [field]: value });
      await loadDashboard();
      notify("success", "Privacy and visibility preference saved.");
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Could not update privacy setting.");
    }
  }

  async function handleExportJson() {
    try {
      const exported = await driverApi.exportData();
      const blob = new Blob([JSON.stringify(exported, null, 2)], {
        type: "application/json",
      });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `asrt-driver-data-${dash?.profile.slug || "export"}.json`;
      a.click();
      URL.revokeObjectURL(url);
      notify("success", "Personal ASRT driver data exported as JSON.");
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Export failed.");
    }
  }

  async function handleDeleteAccount(e: React.FormEvent) {
    e.preventDefault();
    try {
      await driverApi.deleteAccount(deletePhrase);
      await refreshSession();
      router.push("/drivers?auth_status=deleted");
    } catch (err) {
      notify("error", err instanceof Error ? err.message : "Account deletion failed.");
    }
  }

  async function handleLogout() {
    await driverApi.logout();
    await refreshSession();
    router.push("/drivers");
  }

  async function updateEventEntry(event: DriverRacingEvent, withdraw: boolean) {
    if (!dash || entrySaving || (!withdraw && event.registration_block_reason)) return;
    setEntrySaving(true);
    try {
      if (withdraw) {
        await driverApi.withdrawEvent(event.id);
        notify("success", `Withdrew from ${event.title}.`);
      } else {
        const entry = await driverApi.registerEvent(event.id, {
          car_number: dash.profile.car_number || undefined,
        });
        notify(
          "success",
          entry.status === "waitlist"
            ? `You're on the waitlist for ${event.title}.`
            : `You're registered for ${event.title}.`,
        );
      }
    } catch (error) {
      notify("error", error instanceof Error ? error.message : "Could not update your race entry.");
    } finally {
      await loadDashboard();
      setEntrySaving(false);
    }
  }

  if (loading) {
    return (
      <div className="flex min-h-[70vh] items-center justify-center bg-asrt-bg font-mono text-xs uppercase tracking-widest text-asrt-muted">
        Loading ASRT Driver Portal...
      </div>
    );
  }

  if (!dash && loadError) {
    return (
      <section className="min-h-[55vh] bg-asrt-bg px-4 py-20 text-center">
        <p role="alert" className="mb-4 text-sm text-asrt-muted">The driver portal could not load.</p>
        <button
          type="button"
          onClick={() => { setLoading(true); void loadDashboard(); }}
          className="border border-white/20 px-4 py-2 text-sm text-white"
        >
          Try again
        </button>
      </section>
    );
  }

  if (authRequired || !dash) {
    return (
      <section className="flex min-h-[70vh] items-center justify-center bg-asrt-bg px-4 py-20">
        <div className="asrt-panel asrt-panel-chamfer max-w-lg p-8 text-center">
          <div className="mb-5 flex justify-center">
            <AsrtBrandMark className="h-9" />
          </div>
          <h1 className="font-display text-4xl font-bold uppercase text-white">
            Driver Portal Sign-In Required
          </h1>
          <p className="mt-3 text-sm text-asrt-muted">
            {selectedRaceId
              ? "Sign in with Steam to continue to your selected race."
              : "Sign in with Steam to access your personal ASRT Driver Portal."}
          </p>
          {steamStatus === "disconnected" && (
            <p role="status" className="mt-3 text-sm text-asrt-gold">
              Steam disconnected and playtime cleared. Sign in with the same Steam account to recover this profile.
            </p>
          )}
          {steamStatus === "cancelled" && (
            <p role="status" className="mt-3 text-sm text-asrt-muted">Steam sign-in was cancelled.</p>
          )}
          {steamStatus === "error" && (
            <p role="alert" className="mt-3 text-sm text-red-300">Steam sign-in could not be verified. Please try again.</p>
          )}
          <a
            href={getSteamLoginStartUrl(selectedRaceId)}
            className="asrt-panel-chamfer mt-6 inline-flex items-center gap-2 bg-asrt-accent px-6 py-3 font-mono text-xs font-semibold uppercase tracking-wider text-white"
          >
            <span>Sign in with Steam</span>
            <ArrowRight className="h-4 w-4" />
          </a>
        </div>
      </section>
    );
  }

  const p = dash.profile;
  const { steam, discord } = dash.connected_accounts;
  const simulatedSteam = steam.import_source === "simulated_local_test";
  const steamVerified = steam.connected && steam.verified_ownership && !simulatedSteam;
  const steamLibraryStatus = simulatedSteam
    ? "Unavailable for local test accounts."
    : !steam.steam_web_api_configured
      ? "ASRT has yet to configure Steam library access."
      : steamVerified
        ? "Configured. Game data depends on your Steam privacy settings."
        : "A verified Steam connection is required.";
  const discordStatus = discordMembership === "verified" && discordExpiry && discordExpiry === elapsedDiscordExpiry
    ? "expired"
    : discordMembership ?? "verification_required";
  const canUseSocial = dash.social_access === true &&
    discordStatus === "verified" &&
    !socialAccessLost &&
    (!isSimulatingPreview || effectiveAccessState === "verified_member");
  const invite = realSession?.discord_invite_url;
  const latestSync = dash.sync_jobs?.find((job) => job.provider === "steam_library");
  const notifications = canUseSocial
    ? dash.notifications
    : dash.notifications.filter((notification) => notification.category !== "social");
  const unreadNotificationsCount = dash.social_access && !canUseSocial
    ? notifications.filter((notification) => !notification.is_read).length
    : dash.unread_notifications_count;
  const raceEntries = new Map(dash.registrations.map((entry) => [entry.event_id, entry]));
  const selectedRace = dash.selected_event?.id === selectedRaceId
    ? dash.selected_event
    : dash.upcoming_events.find((event) => event.id === selectedRaceId);
  const races = selectedRace
    ? [selectedRace, ...dash.upcoming_events.filter((event) => event.id !== selectedRace.id)]
    : dash.upcoming_events;

  return (
    <section className="min-h-screen bg-asrt-bg py-10 lg:py-14">
      <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
        {/* Top Driver Header Strip */}
        <div className="asrt-panel asrt-panel-chamfer mb-8 flex flex-wrap items-center justify-between gap-4 p-6">
          <div className="flex items-center gap-4">
            {p.avatar_url || p.steam_avatar_url ? (
              <img
                src={resolveApiMediaUrl(p.avatar_url || p.steam_avatar_url)}
                alt={p.racing_name}
                className="h-16 w-16 rounded-sm border border-white/20 object-cover"
              />
            ) : (
              <div className="flex h-16 w-16 items-center justify-center border border-white/15 bg-black/50 text-asrt-muted">
                <User className="h-7 w-7" />
              </div>
            )}
            <div>
              <div className="flex flex-wrap items-center gap-2">
                <h1 className="font-display text-3xl font-extrabold uppercase text-white sm:text-4xl">
                  {p.racing_name}
                </h1>
                {p.car_number && (
                  <span className="font-display text-2xl font-bold text-asrt-accent">
                    #{p.car_number}
                  </span>
                )}
                {simulatedSteam ? (
                  <span className="border border-amber-500/40 bg-amber-500/15 px-2 py-0.5 font-mono text-[10px] uppercase text-amber-300">
                    Simulated Local Test Account
                  </span>
                ) : steamVerified && (
                  <span className="inline-flex items-center gap-1 border border-emerald-500/35 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] uppercase text-emerald-300">
                    <BadgeCheck className="h-3 w-3" />
                    Steam Verified
                  </span>
                )}
              </div>
              <p className="mt-1 font-mono text-[11px] uppercase tracking-wider text-asrt-muted">
                Visibility: {p.is_public ? p.approval_status === "approved" ? "Published" : "Awaiting approval" : "Private"} · Staff Review:{" "}
                {p.approval_status.replace("_", " ")} · Team:{" "}
                {p.is_sim_shepherd ? `Sim Shepherds (${p.sim_shepherd_role || "Driver"})` : "Independent"}
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {p.onboarding_status !== "completed" && (
              <Link
                href="/drivers/onboarding"
                className="border border-asrt-accent bg-asrt-accent/15 px-4 py-2 font-mono text-xs uppercase tracking-wider text-white"
              >
                Resume Onboarding
              </Link>
            )}
            <button
              type="button"
              onClick={handleLogout}
              className="inline-flex items-center gap-2 border border-white/15 px-4 py-2 font-mono text-xs uppercase tracking-wider text-asrt-muted hover:text-white"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span>Sign out on all devices</span>
            </button>
          </div>
        </div>

        {toast && (
          <div
            role="status"
            className={`mb-6 flex items-center justify-between border px-4 py-3 text-xs ${
              toast.type === "success"
                ? "border-emerald-500/35 bg-emerald-500/10 text-emerald-300"
                : "border-red-500/35 bg-red-500/10 text-red-300"
            }`}
          >
            <span>{toast.text}</span>
            <button
              type="button"
              onClick={() => setToast(null)}
              className="font-mono text-[10px] uppercase underline"
            >
              Dismiss
            </button>
          </div>
        )}

        <div className="grid gap-8 lg:grid-cols-12">
          {/* Sidebar Navigation */}
          <aside className="lg:col-span-3">
            <nav aria-label="Driver Portal Sections" className="asrt-panel p-2">
              {TABS.map((item) => {
                const Icon = item.icon;
                const active = tab === item.key;
                const socialTabLocked = !canUseSocial && (item.key === "friends" || item.key === "chat");
                return (
                  <button
                    key={item.key}
                    type="button"
                    aria-current={active ? "page" : undefined}
                    onClick={() => setTab(item.key)}
                    className={`flex w-full items-center justify-between px-3.5 py-2.5 text-left font-mono text-xs uppercase tracking-wider transition-colors ${
                      active
                        ? "border-l-2 border-asrt-accent bg-asrt-accent/15 text-white"
                        : "text-asrt-muted hover:bg-white/[0.04] hover:text-white"
                    }`}
                  >
                    <span className="inline-flex items-center gap-2.5">
                      <Icon className="h-3.5 w-3.5 text-asrt-accent" />
                      <span>{item.label}</span>
                    </span>
                    {socialTabLocked && (
                      <Lock className="h-3.5 w-3.5 shrink-0 text-asrt-muted" aria-hidden="true" />
                    )}
                    {item.key === "notifications" && unreadNotificationsCount > 0 && (
                      <span className="rounded-full bg-asrt-accent px-1.5 py-0.5 text-[10px] font-bold text-white">
                        {unreadNotificationsCount}
                      </span>
                    )}
                  </button>
                );
              })}
            </nav>
          </aside>

          {/* Main Active Module Panel */}
          <div className="lg:col-span-9">
            <div className="asrt-panel p-6 sm:p-8">
              {/* 1. DASHBOARD OVERVIEW */}
              {tab === "overview" && (
                <div className="space-y-6">
                  <h2 className="font-display text-3xl font-bold uppercase text-white">
                    Driver Dashboard
                  </h2>
                  <div className="grid gap-4 sm:grid-cols-4">
                    <div className="border border-white/10 bg-black/40 p-4">
                      <p className="font-mono text-[10px] uppercase text-asrt-muted">Simulators</p>
                      <p className="mt-1 font-display text-3xl font-bold text-white">
                        {dash.simulators.length}
                      </p>
                    </div>
                    <div className="border border-white/10 bg-black/40 p-4">
                      <p className="font-mono text-[10px] uppercase text-asrt-muted">Active Entries</p>
                      <p className="mt-1 font-display text-3xl font-bold text-white">
                        {dash.registrations.length}
                      </p>
                    </div>
                    <div className="border border-white/10 bg-black/40 p-4">
                      <p className="font-mono text-[10px] uppercase text-asrt-muted">Verified Races</p>
                      <p className="mt-1 font-display text-3xl font-bold text-white">
                        {dash.race_history.length}
                      </p>
                    </div>
                    <div className="border border-white/10 bg-black/40 p-4">
                      <p className="font-mono text-[10px] uppercase text-asrt-muted">Unread Alerts</p>
                      <p className="mt-1 font-display text-3xl font-bold text-asrt-accent">
                        {unreadNotificationsCount}
                      </p>
                    </div>
                  </div>

                  <div className="grid gap-4 sm:grid-cols-2">
                    <div className="border border-white/10 bg-black/35 p-5">
                      <p className="font-mono text-xs uppercase text-asrt-accent">Account Provenance</p>
                      <ul className="mt-3 space-y-2 text-xs text-asrt-muted">
                        <li>
                          SteamID64: <code className="text-white">{p.steam_id_64 || "None"}</code>
                        </li>
                        <li>
                          Profile Import Source: <strong className="text-white">{p.steam_import_source || "steam_openid"}</strong>
                        </li>
                        <li>
                          Onboarding Status: <strong className="text-white">{p.onboarding_status}</strong>
                        </li>
                        <li>
                          Staff Approval: <strong className="text-white">{p.approval_status}</strong>
                        </li>
                      </ul>
                    </div>

                    <div className="border border-white/10 bg-black/35 p-5">
                      <p className="font-mono text-xs uppercase text-asrt-accent">Quick Actions</p>
                      <div className="mt-3 flex flex-wrap gap-2">
                        <button
                          type="button"
                          onClick={() => setTab("profile")}
                          className="border border-white/15 px-3 py-1.5 font-mono text-[11px] uppercase text-white hover:border-asrt-accent"
                        >
                          Edit Profile
                        </button>
                        <button
                          type="button"
                          onClick={() => setTab("simulators")}
                          className="border border-white/15 px-3 py-1.5 font-mono text-[11px] uppercase text-white hover:border-asrt-accent"
                        >
                          Manage Simulators
                        </button>
                        <button
                          type="button"
                          onClick={() => setTab("team")}
                          className="border border-white/15 px-3 py-1.5 font-mono text-[11px] uppercase text-white hover:border-asrt-accent"
                        >
                          Sim Shepherds Application
                        </button>
                        <button
                          type="button"
                          onClick={() => setTab("privacy")}
                          className="border border-white/15 px-3 py-1.5 font-mono text-[11px] uppercase text-white hover:border-asrt-accent"
                        >
                          Privacy Controls
                        </button>
                      </div>
                    </div>
                  </div>
                </div>
              )}

              {/* 2. EDITABLE DRIVER PROFILE */}
              {tab === "profile" && (
                <form onSubmit={handleSaveProfile} className="space-y-5">
                  <h2 className="font-display text-3xl font-bold uppercase text-white">
                    Editable Driver Profile
                  </h2>
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div>
                      <label className="block font-mono text-xs uppercase text-asrt-muted">
                        Racing Name *
                      </label>
                      <input
                        type="text"
                        required
                        minLength={2}
                        value={racingName}
                        onChange={(e) => setRacingName(e.target.value)}
                        className="mt-1.5 w-full border border-white/15 bg-black/50 px-3.5 py-2.5 text-sm text-white"
                      />
                    </div>
                    <div>
                      <label className="block font-mono text-xs uppercase text-asrt-muted">
                        Real Name (Optional)
                      </label>
                      <input
                        type="text"
                        value={realName}
                        onChange={(e) => setRealName(e.target.value)}
                        className="mt-1.5 w-full border border-white/15 bg-black/50 px-3.5 py-2.5 text-sm text-white"
                      />
                    </div>
                    <div>
                      <label className="block font-mono text-xs uppercase text-asrt-muted">
                        Country Code
                      </label>
                      <input
                        type="text"
                        maxLength={8}
                        value={countryCode}
                        onChange={(e) => setCountryCode(e.target.value.toUpperCase())}
                        className="mt-1.5 w-full border border-white/15 bg-black/50 px-3.5 py-2.5 text-sm text-white"
                      />
                    </div>
                    <div>
                      <label className="block font-mono text-xs uppercase text-asrt-muted">
                        Car Number
                      </label>
                      <input
                        type="text"
                        maxLength={16}
                        value={carNumber}
                        onChange={(e) => setCarNumber(e.target.value)}
                        className="mt-1.5 w-full border border-white/15 bg-black/50 px-3.5 py-2.5 text-sm text-white"
                      />
                    </div>
                  </div>
                  <div>
                    <label className="block font-mono text-xs uppercase text-asrt-muted">
                      Experience Level
                    </label>
                    <select
                      value={experienceLevel}
                      onChange={(e) => setExperienceLevel(e.target.value)}
                      className="mt-1.5 w-full border border-white/15 bg-black/60 px-3.5 py-2.5 text-sm text-white"
                    >
                      <option value="">Not specified</option>
                      <option value="rookie">Rookie</option>
                      <option value="intermediate">Intermediate</option>
                      <option value="experienced">Experienced</option>
                      <option value="competitive">Competitive</option>
                    </select>
                  </div>
                  <div>
                    <label className="block font-mono text-xs uppercase text-asrt-muted">
                      Biography
                    </label>
                    <textarea
                      rows={4}
                      value={bio}
                      onChange={(e) => setBio(e.target.value)}
                      className="asrt-input mt-1.5"
                    />
                  </div>
                  <div className="grid gap-4 border-t border-white/[0.08] pt-5 sm:grid-cols-2">
                    <div>
                      <label className="flex items-center gap-2 font-mono text-xs uppercase text-asrt-muted">
                        <InstagramLogo className="h-3.5 w-3.5 text-pink-300" />
                        <span>Instagram (Optional)</span>
                      </label>
                      <input
                        type="text"
                        value={instagramUrl}
                        onChange={(e) => setInstagramUrl(e.target.value)}
                        placeholder="@handle or https://instagram.com/..."
                        className="asrt-input mt-1.5"
                      />
                    </div>
                    <div>
                      <label className="flex items-center gap-2 font-mono text-xs uppercase text-asrt-muted">
                        <YouTubeLogo className="h-3.5 w-3.5 text-red-400" />
                        <span>YouTube (Optional)</span>
                      </label>
                      <input
                        type="text"
                        value={youtubeUrl}
                        onChange={(e) => setYoutubeUrl(e.target.value)}
                        placeholder="@channel or https://youtube.com/@..."
                        className="asrt-input mt-1.5"
                      />
                    </div>
                    <p className="text-[11px] text-asrt-muted sm:col-span-2">
                      Supported driver social links: Instagram and YouTube only. Links open via
                      official HTTPS URLs in browser or native app if supported by the visitor&apos;s
                      device.
                    </p>
                  </div>
                  <div className="flex flex-wrap items-center gap-4">
                    <button
                      type="submit"
                      className="asrt-panel-chamfer bg-asrt-accent px-6 py-3 font-mono text-xs font-semibold uppercase tracking-wider text-white"
                    >
                      Save Profile Changes
                    </button>
                    <label className="inline-flex cursor-pointer items-center gap-2 border border-white/20 px-4 py-3 font-mono text-xs uppercase text-white hover:border-asrt-accent">
                      <Upload className="h-3.5 w-3.5 text-asrt-accent" />
                      <span>Upload New Photo</span>
                      <input
                        type="file"
                        accept="image/png,image/jpeg,image/webp"
                        onChange={handleAvatarUpload}
                        className="sr-only"
                      />
                    </label>
                  </div>
                </form>
              )}

              {/* 3. CONNECTED ACCOUNTS */}
              {tab === "accounts" && (
                <div className="space-y-5">
                  <div className="flex flex-wrap items-center justify-between gap-3">
                    <h2 className="font-display text-3xl font-bold uppercase text-white">
                      Connected Accounts
                    </h2>
                    <button
                      type="button"
                      disabled={socialAccessChecking}
                      onClick={checkSocialAccess}
                      className="border border-white/20 px-4 py-2 text-sm text-asrt-muted hover:text-white disabled:opacity-50"
                    >
                      {socialAccessChecking ? "Checking status…" : "Refresh status"}
                    </button>
                  </div>
                  <div className="border border-white/10 bg-black/40 p-5">
                    <h3 className="font-display text-2xl font-bold uppercase text-white">Steam</h3>
                    <p className="mt-2 text-sm text-asrt-muted">
                      ASRT account created {formatAccountDate(p.created_at)} · {canUseSocial ? "Full member access" : "Personal portal only"}
                    </p>
                    <dl className="mt-3 grid gap-x-5 gap-y-1 text-sm sm:grid-cols-[max-content_1fr]">
                      <dt className="text-asrt-muted">Account connection</dt>
                      <dd className="text-white">
                        {simulatedSteam ? "Simulated local account" : steam.connected ? "Connected" : "Not connected"}
                      </dd>
                      <dt className="text-asrt-muted">Ownership verification</dt>
                      <dd className={steamVerified ? "text-emerald-300" : "text-white"}>
                        {steamVerified ? "Verified" : simulatedSteam ? "Local test data" : steam.connected ? "Verification required" : "No Steam account connected"}
                      </dd>
                      {steamVerified && steam.verified_at && (
                        <>
                          <dt className="text-asrt-muted">Verified on</dt>
                          <dd className="text-white">
                            <time dateTime={steam.verified_at}>{formatAccountDate(steam.verified_at)}</time>
                          </dd>
                        </>
                      )}
                      {steam.connected && !simulatedSteam && steam.steam_id_64 && (
                        <>
                          <dt className="text-asrt-muted">SteamID64</dt>
                          <dd className="break-all text-white">{steam.steam_id_64}</dd>
                        </>
                      )}
                      <dt className="text-asrt-muted">Steam library sync</dt>
                      <dd className="text-white">{steamLibraryStatus}</dd>
                    </dl>
                    {!steam.connected && (
                      <p className="mt-3 text-sm text-asrt-muted">
                        <Link href="/contact" className="text-asrt-accent hover:underline">Contact ASRT</Link>{" "}
                        for help restoring your Steam connection.
                      </p>
                    )}
                    {steam.connected && !simulatedSteam && !steamVerified && (
                      <p className="mt-3 text-sm text-asrt-muted">
                        <a href={getSteamLoginStartUrl()} className="text-asrt-accent hover:underline">
                          Sign in with your linked Steam account
                        </a>{" "}
                        to verify ownership.
                      </p>
                    )}
                    {steam.connected && !simulatedSteam && steam.steam_profile_url && (
                      <div className="mt-3 flex flex-wrap items-center gap-4">
                        <a
                          href={steam.steam_profile_url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="inline-flex items-center gap-1.5 font-mono text-xs text-asrt-accent hover:underline"
                        >
                          <span>View Steam Community Profile</span>
                          <ExternalLink className="h-3.5 w-3.5" />
                        </a>
                        <button
                          type="button"
                          onClick={async () => {
                            try {
                              if (!window.confirm("Disconnect Steam, sign out on every device, hide your profile and erase Steam playtime? ASRT keeps a sign-in fingerprint so the same Steam account can reconnect.")) return;
                              await driverApi.unlinkSteam(true);
                              setDash(null);
                              setAuthRequired(true);
                              await refreshSession();
                              router.replace("/drivers/portal?auth_status=disconnected");
                            } catch (err) {
                              notify(
                                "error",
                                err instanceof Error ? err.message : "Steam unlink failed."
                              );
                            }
                          }}
                          className="border border-white/15 px-3 py-1 font-mono text-[10px] uppercase text-asrt-muted hover:border-red-400/50 hover:text-red-300"
                        >
                          Unlink Steam &amp; Clear Stored Playtime
                        </button>
                      </div>
                    )}
                  </div>

                  <div className="border border-white/10 bg-black/40 p-5">
                    <h3 className="font-display text-2xl font-bold uppercase text-white">Discord</h3>
                    <dl className="mt-3 grid gap-x-5 gap-y-1 text-sm sm:grid-cols-[max-content_1fr]">
                      <dt className="text-asrt-muted">Account connection</dt>
                      <dd className="text-white">
                        {discord.connected
                          ? discord.discord_username ? `Linked as @${discord.discord_username}` : "Linked"
                          : "Not linked"}
                      </dd>
                      {!discord.connected && discord.discord_username && (
                        <>
                          <dt className="text-asrt-muted">Saved handle</dt>
                          <dd className="text-white">{discord.discord_username}</dd>
                        </>
                      )}
                      {discord.connected && discord.linked_at && (
                        <>
                          <dt className="text-asrt-muted">Linked on</dt>
                          <dd className="text-white">
                            <time dateTime={discord.linked_at}>{formatAccountDate(discord.linked_at)}</time>
                          </dd>
                        </>
                      )}
                      <dt className="text-asrt-muted">ASRT server membership</dt>
                      <dd aria-live="polite" className={discordStatus === "verified" ? "text-emerald-300" : "text-amber-300"}>
                        {DISCORD_MEMBERSHIP_LABELS[discordStatus]}
                      </dd>
                      {discord.verified_at && (
                        <>
                          <dt className="text-asrt-muted">Last verified</dt>
                          <dd className="text-white">
                            <time dateTime={discord.verified_at}>{formatAccountDate(discord.verified_at)}</time>
                          </dd>
                        </>
                      )}
                      {discord.verification_expires_at && (
                        <>
                          <dt className="text-asrt-muted">{discordStatus === "expired" ? "Expired on" : "Valid until"}</dt>
                          <dd className="text-white">
                            <time dateTime={discord.verification_expires_at}>
                              {formatAccountDate(discord.verification_expires_at)}
                            </time>
                          </dd>
                        </>
                      )}
                    </dl>
                    {discordResult && discordResult !== "linked" && (
                      <p role="alert" className="mt-3 text-sm text-amber-300">
                        {discordResult === "already_linked_elsewhere" ? "This Discord account is linked to a different ASRT driver."
                          : discordResult === "unlink_first" ? "Unlink your current Discord account before linking a different one."
                          : discordResult === "cancelled" ? "Discord linking was cancelled."
                          : "Discord linking could not be verified. Please try again."}
                      </p>
                    )}
                    {!discord.oauth_configured && (
                      <p className="mt-3 text-sm text-asrt-muted">Discord linking has yet to be configured by ASRT.</p>
                    )}
                    {discord.connected && discordStatus !== "verified" && !discord.membership_check_configured && (
                      <p className="mt-3 text-sm text-asrt-muted">
                        ASRT has yet to configure manual membership verification.
                      </p>
                    )}
                    <div className="mt-4 flex flex-wrap items-center gap-2">
                      {discord.oauth_configured && (
                        <a
                          href={getDiscordLinkStartUrl()}
                          className="border border-indigo-400/50 bg-indigo-500/20 px-3 py-1.5 font-mono text-xs uppercase text-white hover:bg-indigo-500/35"
                        >
                          {discord.connected ? "Relink Discord" : "Link Discord"}
                        </a>
                      )}
                      {discordStatus !== "verified" && invite && /^https:\/\/(discord\.gg|discord(?:app)?\.com\/invite)\/[a-z0-9-]+$/i.test(invite) && (
                        <a href={invite} target="_blank" rel="noopener noreferrer"
                          className="border border-indigo-400/50 px-3 py-2 text-xs text-white hover:bg-indigo-500/20">
                          Join ASRT Discord
                        </a>
                      )}
                      {discord.connected && discord.membership_check_configured && (
                        <button type="button" disabled={socialAccessChecking} onClick={verifyMembership}
                          className="border border-white/20 px-3 py-2 text-xs text-white hover:border-asrt-accent disabled:opacity-60">
                          {socialAccessChecking ? "Checking…" : discordStatus === "verified" ? "Renew verification" : "Verify ASRT membership"}
                        </button>
                      )}
                      {(discord.connected || discord.discord_username) && (
                        <button
                          type="button"
                          onClick={async () => {
                            try {
                              await driverApi.unlinkDiscord();
                              await loadDashboard();
                              await refreshSession();
                              notify("success", discord.connected ? "Discord account unlinked." : "Saved Discord handle cleared.");
                            } catch (error) {
                              notify("error", error instanceof Error ? error.message : "Could not update your Discord connection.");
                            }
                          }}
                          className="border border-white/20 px-3 py-1.5 font-mono text-xs uppercase text-asrt-muted hover:text-white"
                        >
                          {discord.connected ? "Unlink Discord" : "Clear saved handle"}
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              )}

              {/* 4. SIMULATORS & AUTHORISED SYNC */}
              {tab === "simulators" && (
                <div className="space-y-6">
                  <div className="flex flex-wrap items-center justify-between gap-4">
                    <div>
                      <h2 className="font-display text-3xl font-bold uppercase text-white">
                        Simulators &amp; Steam Library Sync
                      </h2>
                      <p className="mt-1 text-xs text-asrt-muted">
                        Official Steam Web API reflects ACC, Assetto Corsa, LMU, and Steam-linked
                        iRacing when your Steam Game Details are set to Public.
                      </p>
                    </div>
                    <button
                      type="button"
                      disabled={syncBusy || !steamVerified || !steam.steam_web_api_configured}
                      onClick={async () => {
                        setSyncBusy(true);
                        try {
                          const res = await driverApi.syncSteamSimulators();
                          await loadDashboard();
                          notify(
                            res.job.status === "synced" ? "success" : "error",
                            res.job.error_message ||
                              `Steam sync complete (${res.job.games_detected} simulator(s) detected).`
                          );
                        } catch (err) {
                          notify(
                            "error",
                            err instanceof Error ? err.message : "Steam sync failed."
                          );
                        } finally {
                          setSyncBusy(false);
                        }
                      }}
                      className="asrt-panel-chamfer inline-flex items-center gap-2 bg-asrt-accent px-4 py-2.5 font-mono text-xs font-semibold uppercase text-white hover:bg-asrt-accentHover disabled:opacity-50"
                    >
                      <RefreshCw className={`h-3.5 w-3.5 ${syncBusy ? "animate-spin" : ""}`} />
                      <span>{syncBusy ? "Syncing Steam..." : "Sync Steam Library"}</span>
                    </button>
                  </div>

                  <p className="text-sm text-asrt-muted">
                    {steamLibraryStatus}
                    {latestSync && <> Last checked {formatAccountDate(latestSync.created_at)}.</>}
                  </p>

                  {/* Honest iRacing & No Hesi Controls */}
                  <div className="grid gap-4 sm:grid-cols-2">
                    <div className="border border-white/10 bg-black/40 p-4 text-xs">
                      <p className="font-mono text-[10px] uppercase text-amber-300">
                        iRacing Official Provider Status
                      </p>
                      <p className="mt-1.5 leading-relaxed text-asrt-muted">
                        {dash.iracing_status?.message ||
                          "Direct iRacing verification is unavailable."}
                      </p>
                    </div>
                    <div className="border border-white/10 bg-black/40 p-4 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <div>
                          <p className="font-mono text-[10px] uppercase text-asrt-accent">
                            No Hesi (Assetto Corsa Community)
                          </p>
                          <p className="mt-1 text-asrt-muted">
                            Tagged strictly under original Assetto Corsa (AC). Never mixes with ACC
                            or LMU.
                          </p>
                        </div>
                        {(() => {
                          const acSim = dash.simulators.find((s) => s.simulator === "ac");
                          if (!acSim) return <span className="text-asrt-muted">Requires verified AC</span>;
                          const isNoHesi = Boolean(
                            acSim?.activity_tags_json?.includes("no_hesi")
                          );
                          return (
                            <button
                              type="button"
                              onClick={async () => {
                                try {
                                  await driverApi.toggleNoHesi(!isNoHesi);
                                  await loadDashboard();
                                  notify(
                                    "success",
                                    !isNoHesi
                                      ? "No Hesi community tag added under Assetto Corsa (AC)."
                                      : "No Hesi community tag removed."
                                  );
                                } catch (err) {
                                  notify(
                                    "error",
                                    err instanceof Error ? err.message : "Toggle failed."
                                  );
                                }
                              }}
                              className={`shrink-0 border px-3 py-1.5 font-mono text-[10px] uppercase ${
                                isNoHesi
                                  ? "border-asrt-accent bg-asrt-accent/20 text-white"
                                  : "border-white/15 text-asrt-muted hover:text-white"
                              }`}
                            >
                              {isNoHesi ? "Enabled" : "Enable"}
                            </button>
                          );
                        })()}
                      </div>
                    </div>
                  </div>

                  {dash.simulators.length > 0 ? (
                    <div className="grid gap-3 sm:grid-cols-2">
                      {dash.simulators.map((sim) => {
                        const unavailable = sim.sync_status === "error" || sim.sync_status === "not_configured";
                        const hours = (minutes?: number | null) => minutes == null ? "Unavailable" : (minutes / 60).toFixed(1) + " hr";
                        return (
                          <article key={sim.simulator} className="border border-white/10 bg-black/40 p-4">
                            <h3 className="font-display text-2xl font-bold uppercase text-white">{sim.simulator}</h3>
                            <p className="mt-1 text-xs text-asrt-gold">
                              {sim.verification_source || "ASRT"} · {unavailable ? "Last verified" : "Verified"}
                              {sim.last_synced_at && <> {formatAccountDate(sim.last_synced_at)}</>}
                            </p>
                            {unavailable && <p className="mt-2 text-xs text-amber-300">Latest check unavailable. Showing saved data.</p>}
                            <dl className="mt-3 grid grid-cols-2 gap-1 text-sm">
                              <dt className="text-asrt-muted">Total playtime</dt><dd>{hours(sim.lifetime_minutes)}</dd>
                              <dt className="text-asrt-muted">Last two weeks</dt><dd>{hours(sim.recent_2w_minutes)}</dd>
                              {sim.last_played_at && <><dt className="text-asrt-muted">Last played</dt><dd>{formatAccountDate(sim.last_played_at)}</dd></>}
                            </dl>
                            {sim.current_playing && <p className="mt-2 text-xs text-emerald-300">Playing at last refresh</p>}
                            {sim.simulator === "ac" && sim.activity_tags_json?.includes("no_hesi") && (
                              <p className="mt-2 text-xs text-asrt-muted">No Hesi · Member provided</p>
                            )}
                          </article>
                        );
                      })}
                    </div>
                  ) : (
                    <p className="border border-dashed border-white/15 p-6 text-center text-sm text-asrt-muted">
                      {latestSync?.status === "synced" ? "No supported games found in your last Steam library check." : "No verified games available yet."}
                    </p>
                  )}

                  {dash.sync_jobs && dash.sync_jobs.length > 0 && (
                    <div className="border border-white/10 bg-black/40 p-4">
                      <p className="font-mono text-[10px] uppercase tracking-wider text-asrt-muted">
                        Recent Sync History
                      </p>
                      <div className="mt-2 space-y-1.5 text-xs">
                        {dash.sync_jobs.slice(0, 5).map((j) => (
                          <div
                            key={j.id}
                            className="flex flex-wrap items-center justify-between gap-2 border-b border-white/[0.05] pb-1.5 last:border-none"
                          >
                            <span className="font-mono text-white">
                              {j.status.toUpperCase()} ({j.games_detected} detected)
                            </span>
                            <span className="text-asrt-muted">
                              {j.error_message || new Date(j.created_at).toLocaleString()}
                            </span>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}

              {/* 4B & 4C. FRIENDS & PRIVATE CHAT */}
              {(tab === "friends" || tab === "chat") && (
                canUseSocial ? (
                  <DriverSocialPanel
                    mode={tab}
                    initialConversationId={initialChatConvId}
                    onNotify={notify}
                    onAccessLost={handleSocialAccessLost}
                    onOpenChatTab={(convId) => {
                      setInitialChatConvId(convId);
                      setTab("chat");
                    }}
                  />
                ) : (
                  <section aria-labelledby="social-access-heading" className="space-y-4">
                    <h2 id="social-access-heading" className="font-display text-3xl font-bold uppercase text-white">
                      {tab === "friends" ? "Friends & Requests" : "Private Chat"}
                    </h2>
                    <p role="status" className="max-w-prose text-sm text-asrt-muted">
                      Friends and private chat require verified ASRT Discord membership.
                    </p>
                    <div className="flex flex-wrap gap-3">
                      <Link
                        href="/drivers#membership-access"
                        className="border border-asrt-accent/50 px-4 py-2 text-sm text-white hover:border-asrt-accent"
                      >
                        Go to membership verification
                      </Link>
                      <button
                        type="button"
                        disabled={socialAccessChecking}
                        onClick={checkSocialAccess}
                        className="border border-white/20 px-4 py-2 text-sm text-asrt-muted hover:text-white disabled:opacity-50"
                      >
                        {socialAccessChecking ? "Checking access…" : "Recheck access"}
                      </button>
                    </div>
                  </section>
                )
              )}

              {/* 5. STATS & ACHIEVEMENTS */}
              {tab === "stats" && (
                <div className="space-y-6">
                  <h2 className="font-display text-3xl font-bold uppercase text-white">
                    Statistics &amp; Achievements
                  </h2>
                  <div className="border border-white/10 bg-black/40 p-5 text-sm text-asrt-muted">
                    <p className="font-mono text-xs uppercase text-emerald-400">
                      Verified ASRT Race Statistics
                    </p>
                    {dash.race_history.length > 0 ? (
                      <p className="mt-2 text-white">
                        Completed ASRT Races: {dash.race_history.length} · Total Points:{" "}
                        {dash.race_history.reduce((acc, r) => acc + r.points_awarded, 0)}
                      </p>
                    ) : (
                      <p className="mt-2 text-xs">
                        No verified ASRT race results recorded yet. ASRT never fabricates statistics or external rankings.
                      </p>
                    )}
                  </div>

                  <form onSubmit={handleAddAchievement} className="grid gap-3 sm:grid-cols-12">
                    <input
                      type="text"
                      value={achTitle}
                      onChange={(e) => setAchTitle(e.target.value)}
                      placeholder="Add self-declared achievement..."
                      className="border border-white/15 bg-black/50 px-3 py-2 text-xs text-white sm:col-span-6"
                    />
                    <input
                      type="text"
                      value={achSim}
                      onChange={(e) => setAchSim(e.target.value)}
                      placeholder="Sim"
                      className="border border-white/15 bg-black/50 px-3 py-2 text-xs text-white sm:col-span-2"
                    />
                    <input
                      type="number"
                      value={achYear}
                      onChange={(e) => setAchYear(e.target.value)}
                      placeholder="Year"
                      className="border border-white/15 bg-black/50 px-3 py-2 text-xs text-white sm:col-span-2"
                    />
                    <button
                      type="submit"
                      className="bg-asrt-accent px-3 py-2 font-mono text-xs font-semibold uppercase text-white sm:col-span-2"
                    >
                      Add
                    </button>
                  </form>

                  {p.achievements_json.length > 0 ? (
                    <ul className="space-y-2.5">
                      {p.achievements_json.map((a, idx) => (
                        <li
                          key={`${a.title}-${idx}`}
                          className="border border-white/10 bg-black/40 px-4 py-3 text-sm"
                        >
                          <p className="font-semibold text-white">{a.title}</p>
                          <p className="font-mono text-[10px] uppercase text-asrt-muted">
                            {a.simulator} {a.year ? `· ${a.year}` : ""} · Self-Declared
                          </p>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-xs text-asrt-muted">No self-declared achievements listed yet.</p>
                  )}
                </div>
              )}

              {/* 6. TEAM MEMBERSHIP REQUESTS */}
              {tab === "team" && (
                <div className="space-y-6">
                  <h2 className="font-display text-3xl font-bold uppercase text-white">
                    Sim Shepherds Team Membership
                  </h2>
                  {p.is_sim_shepherd ? (
                    <div className="border border-emerald-500/35 bg-emerald-500/10 p-5">
                      <p className="font-mono text-xs uppercase text-emerald-300">
                        Active Sim Shepherds Member
                      </p>
                      <p className="mt-1 text-sm text-white">
                        Approved Role: {p.sim_shepherd_role || "Driver"}
                      </p>
                    </div>
                  ) : (
                    <form onSubmit={handleSubmitTeamRequest} className="space-y-4 border border-white/10 bg-black/40 p-5">
                      <p className="font-mono text-xs uppercase text-asrt-accent">
                        Apply to Join Sim Shepherds
                      </p>
                      <div className="flex flex-wrap gap-2">
                        {["acc", "lmu", "iracing"].map((sim) => {
                          const on = teamSims.includes(sim);
                          return (
                            <button
                              key={sim}
                              type="button"
                              onClick={() =>
                                setTeamSims((prev) =>
                                  on ? prev.filter((x) => x !== sim) : [...prev, sim]
                                )
                              }
                              className={`border px-3 py-1.5 font-mono text-xs uppercase ${
                                on
                                  ? "border-asrt-accent bg-asrt-accent/20 text-white"
                                  : "border-white/15 text-asrt-muted"
                              }`}
                            >
                              {sim}
                            </button>
                          );
                        })}
                      </div>
                      <input
                        type="text"
                        required
                        value={teamRole}
                        onChange={(e) => setTeamRole(e.target.value)}
                        placeholder="Preferred Role (e.g. Endurance Driver, GT3 Specialist)"
                        className="w-full border border-white/15 bg-black/50 px-3.5 py-2.5 text-sm text-white"
                      />
                      <textarea
                        rows={3}
                        required
                        minLength={10}
                        value={teamMotivation}
                        onChange={(e) => setTeamMotivation(e.target.value)}
                        placeholder="Why would you like to represent Sim Shepherds?"
                        className="w-full border border-white/15 bg-black/50 px-3.5 py-2.5 text-sm text-white"
                      />
                      <button
                        type="submit"
                        disabled={teamSims.length === 0}
                        className="asrt-panel-chamfer bg-asrt-accent px-5 py-3 font-mono text-xs font-semibold uppercase text-white disabled:opacity-50"
                      >
                        Submit Team Application
                      </button>
                    </form>
                  )}

                  {dash.team_requests.length > 0 && (
                    <div className="space-y-3">
                      <p className="font-mono text-xs uppercase text-asrt-muted">Application History</p>
                      {dash.team_requests.map((req) => (
                        <div
                          key={req.id}
                          className="flex flex-wrap items-center justify-between gap-3 border border-white/10 bg-black/40 p-4 text-sm"
                        >
                          <div>
                            <p className="font-semibold text-white">
                              {req.team_name} · {req.preferred_role}
                            </p>
                            <p className="font-mono text-[10px] uppercase text-asrt-muted">
                              Status: {req.status} · Simulators:{" "}
                              {req.requested_simulators_json.join(", ").toUpperCase()}
                            </p>
                            {req.review_notes && (
                              <p className="mt-1 text-xs text-asrt-muted">Staff note: {req.review_notes}</p>
                            )}
                          </div>
                          {req.status === "pending" && (
                            <button
                              type="button"
                              onClick={async () => {
                                await driverApi.withdrawTeamRequest(req.id);
                                await loadDashboard();
                                notify("success", "Team application withdrawn.");
                              }}
                              className="border border-white/20 px-3 py-1.5 font-mono text-[11px] uppercase text-asrt-muted hover:text-white"
                            >
                              Withdraw
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}

              {/* 7. EVENTS & REGISTRATION */}
              {tab === "events" && (
                <div className="space-y-6" id="race-registration">
                  <h2 className="font-display text-3xl font-bold uppercase text-white">
                    Event Discovery &amp; Registration
                  </h2>
                  {selectedRaceId && !selectedRace && (
                    <p role="status" className="text-sm text-asrt-muted">
                      This race is no longer available. <Link href="/racing" className="text-white underline">Browse published races</Link>.
                    </p>
                  )}
                  {loadError && (
                    <p role="alert" className="text-sm text-red-300">
                      Race entries could not refresh. <button type="button" onClick={loadDashboard} className="underline">Try again</button>.
                    </p>
                  )}
                  {races.length > 0 ? (
                    <div className="space-y-3">
                      {races.map((evt) => {
                        const registration = raceEntries.get(evt.id);
                        const isWaitlisted = registration?.entry_status === "waitlist";
                        const blockReason = !registration && evt.status === "registration_open"
                          ? evt.registration_block_reason
                          : null;
                        const blockReasonId = blockReason ? `registration-block-${evt.id}` : undefined;
                        return (
                          <article
                            key={evt.id}
                            className={`flex flex-wrap items-center justify-between gap-4 border bg-black/40 p-5 ${
                              evt.id === selectedRaceId ? "border-asrt-gold/60" : "border-white/10"
                            }`}
                          >
                            <div>
                              <p className="font-mono text-[10px] uppercase text-asrt-accent">
                                {evt.simulator.toUpperCase()} · {evt.status.replace("_", " ")}
                              </p>
                              <h3 className="font-display text-2xl font-bold uppercase text-white">
                                {evt.title}
                              </h3>
                              <p className="text-xs text-asrt-muted">
                                {evt.track_name} {evt.car_class ? `· ${evt.car_class}` : ""}
                              </p>
                              <p className="mt-1 text-xs text-asrt-muted">
                                Registration · {RACING_EVENT_ELIGIBILITY_LABELS[evt.eligibility ?? "driver"]}
                              </p>
                              {blockReason && (
                                <p id={blockReasonId} className="mt-2 text-sm text-amber-300">{blockReason}</p>
                              )}
                              {registration && (
                                <p className={`mt-2 text-sm font-semibold ${isWaitlisted ? "text-amber-300" : "text-emerald-300"}`}>
                                  {isWaitlisted ? "On the waitlist" : registration.entry_status === "confirmed" ? "Confirmed" : "Registered"}
                                </p>
                              )}
                            </div>
                            {registration ? (
                              <button
                                type="button"
                                disabled={entrySaving || loadError}
                                onClick={() => void updateEventEntry(evt, true)}
                                className="border border-white/20 px-4 py-2 font-mono text-xs uppercase text-asrt-muted hover:text-white disabled:opacity-50"
                              >
                                {isWaitlisted ? "Leave waitlist" : "Withdraw entry"}
                              </button>
                            ) : evt.status === "registration_open" ? (
                              <button
                                type="button"
                                disabled={entrySaving || loadError || Boolean(blockReason)}
                                aria-describedby={blockReasonId}
                                onClick={() => void updateEventEntry(evt, false)}
                                className="asrt-panel-chamfer bg-asrt-accent px-5 py-2.5 font-mono text-xs font-semibold uppercase text-white disabled:opacity-50"
                              >
                                Register Now
                              </button>
                            ) : (
                              <span className="font-mono text-xs uppercase text-asrt-muted">
                                Registration Not Open
                              </span>
                            )}
                          </article>
                        );
                      })}
                    </div>
                  ) : (
                    <p className="border border-dashed border-white/15 p-8 text-center text-sm text-asrt-muted">
                      No upcoming ASRT racing events have been published yet. Events will appear here automatically once scheduled by administrators.
                    </p>
                  )}
                </div>
              )}

              {/* 8. RACE RESULTS & HISTORY */}
              {tab === "results" && (
                <div className="space-y-5">
                  <h2 className="font-display text-3xl font-bold uppercase text-white">
                    Race Results &amp; History
                  </h2>
                  {dash.race_history.length > 0 ? (
                    <div className="overflow-x-auto">
                      <table className="w-full text-left text-sm">
                        <thead className="border-b border-white/10 font-mono text-[11px] uppercase text-asrt-muted">
                          <tr>
                            <th className="py-2 pr-4">Event</th>
                            <th className="py-2 pr-4">Sim</th>
                            <th className="py-2 pr-4">Pos</th>
                            <th className="py-2 pr-4">Pts</th>
                            <th className="py-2">Status</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-white/[0.06]">
                          {dash.race_history.map((r) => (
                            <tr key={r.result_id}>
                              <td className="py-3 pr-4 text-white">{r.event_title}</td>
                              <td className="py-3 pr-4 font-mono text-xs uppercase text-asrt-accent">
                                {r.simulator}
                              </td>
                              <td className="py-3 pr-4 font-mono text-white">P{r.position}</td>
                              <td className="py-3 pr-4 font-mono text-white">{r.points_awarded}</td>
                              <td className="py-3 font-mono text-xs uppercase text-asrt-muted">
                                {r.status_flag}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  ) : (
                    <p className="border border-dashed border-white/15 p-8 text-center text-sm text-asrt-muted">
                      No official race results recorded for your account yet. Verified results appear here after steward publication.
                    </p>
                  )}
                </div>
              )}

              {/* 9. NOTIFICATIONS */}
              {tab === "notifications" && (
                <div className="space-y-5">
                  <DriverDeliveryPreferences />
                  <div className="flex items-center justify-between">
                    <h2 className="font-display text-3xl font-bold uppercase text-white">
                      Notifications
                    </h2>
                    {unreadNotificationsCount > 0 && (
                      <button
                        type="button"
                        onClick={async () => {
                          await driverApi.markAllNotificationsRead();
                          await loadDashboard();
                        }}
                        className="font-mono text-xs uppercase text-asrt-accent hover:underline"
                      >
                        Mark All Read
                      </button>
                    )}
                  </div>
                  {notifications.length > 0 ? (
                    <div className="space-y-3">
                      {notifications.map((n) => (
                        <div
                          key={n.id}
                          className={`flex items-start justify-between gap-4 border p-4 ${
                            n.is_read
                              ? "border-white/[0.07] bg-black/30"
                              : "border-asrt-accent/40 bg-asrt-accent/5"
                          }`}
                        >
                          <div>
                            <p className="font-mono text-[10px] uppercase text-asrt-accent">
                              {n.category} {!n.is_read ? "· UNREAD" : ""}
                            </p>
                            <p className="mt-1 font-semibold text-white">{n.title}</p>
                            <p className="mt-1 whitespace-pre-line break-words text-sm text-asrt-muted">{n.message}</p>
                            <time className="mt-1 block text-xs text-asrt-muted" dateTime={n.created_at}>{formatAccountDate(n.created_at)}</time>
                            {n.link_href && /^\/(?![\/\\])/.test(n.link_href) && (
                              <Link href={n.link_href} className="mt-2 inline-block text-sm text-asrt-gold hover:underline">View details</Link>
                            )}
                          </div>
                          {!n.is_read && (
                            <button
                              type="button"
                              onClick={async () => {
                                await driverApi.markNotificationRead(n.id);
                                await loadDashboard();
                              }}
                              className="shrink-0 border border-white/15 px-2.5 py-1 font-mono text-[10px] uppercase text-white"
                            >
                              Mark Read
                            </button>
                          )}
                        </div>
                      ))}
                    </div>
                  ) : (
                    <p className="text-sm text-asrt-muted">No notifications yet.</p>
                  )}
                </div>
              )}

              {/* 10. PRIVACY & VISIBILITY */}
              {tab === "privacy" && (
                <div className="space-y-4">
                  <h2 className="font-display text-3xl font-bold uppercase text-white">
                    Privacy &amp; Profile Visibility
                  </h2>
                  <p className="text-sm text-asrt-muted">
                    Approved public profiles can appear on the homepage and event entry lists.
                    Withdrawing profile consent also turns off Steam and Discord sharing.
                  </p>
                  {[
                    {
                      field: "profile_display_consent",
                      label: "Profile Display Consent (required for public listing)",
                      checked: p.profile_display_consent,
                    },
                    {
                      field: "is_public",
                      label: "Public Profile Listing on ASRT Drivers Directory",
                      checked: p.is_public,
                    },
                    {
                      field: "show_country_publicly",
                      label: "Display Country Code Publicly",
                      checked: p.show_country_publicly,
                    },
                    {
                      field: "show_real_name_publicly",
                      label: "Show my real name to verified ASRT members",
                      checked: p.show_real_name_publicly,
                    },
                    {
                      field: "share_discord_with_members",
                      label: "Share my Discord handle and profile link with verified ASRT members",
                      checked: p.share_discord_with_members,
                    },
                    {
                      field: "share_steam_with_members",
                      label: "Share my Steam profile link with verified ASRT members",
                      checked: p.share_steam_with_members,
                    },
                    {
                      field: "stats_display_consent",
                      label: "Statistics Display Consent",
                      checked: p.stats_display_consent,
                    },
                    {
                      field: "show_stats_publicly",
                      label: "Share simulator statistics with verified members and show my name in public race results",
                      checked: p.show_stats_publicly,
                    },
                  ].map((item) => (
                    <label
                      key={item.field}
                      className="flex cursor-pointer items-center justify-between border border-white/10 bg-black/40 p-4 text-sm text-white"
                    >
                      <span>{item.label}</span>
                      <input
                        type="checkbox"
                        checked={item.checked}
                        disabled={
                          (!p.profile_display_consent && ["is_public", "share_discord_with_members", "share_steam_with_members"].includes(item.field)) ||
                          (!p.stats_display_consent && item.field === "show_stats_publicly")
                        }
                        onChange={(e) => handlePrivacyToggle(item.field, e.target.checked)}
                        className="h-4 w-4 accent-[#E10600]"
                      />
                    </label>
                  ))}
                </div>
              )}

              {/* 11. ACCOUNT SECURITY */}
              {tab === "security" && (
                <div className="space-y-5">
                  <h2 className="font-display text-3xl font-bold uppercase text-white">
                    Account Security
                  </h2>
                  <div className="space-y-3 border border-white/10 bg-black/40 p-5 text-sm">
                    <p className="text-white">
                      <strong>Authentication Method:</strong> {dash.security.auth_method}
                    </p>
                    <p className="text-asrt-muted">
                      <strong>Steam Password Stored by ASRT:</strong> Never (False)
                    </p>
                    <p className="text-asrt-muted">
                      <strong>Session Cookie:</strong> HttpOnly + SameSite=Lax (expires after{" "}
                      {dash.security.session_expiry_minutes} minutes)
                    </p>
                    <p className="text-asrt-muted">
                      <strong>Last Login:</strong>{" "}
                      {dash.security.last_login_at
                        ? new Date(dash.security.last_login_at).toLocaleString()
                        : "Current session"}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={handleLogout}
                    className="inline-flex items-center gap-2 border border-white/20 px-5 py-3 font-mono text-xs uppercase text-white hover:border-asrt-accent"
                  >
                    <LogOut className="h-4 w-4 text-asrt-accent" />
                    <span>Sign out on all devices</span>
                  </button>
                </div>
              )}

              {/* 12 & 13. DATA EXPORT & ACCOUNT DELETION */}
              {tab === "data" && (
                <div className="space-y-6">
                  <h2 className="font-display text-3xl font-bold uppercase text-white">
                    Data Export &amp; Account Deletion
                  </h2>

                  <div className="border border-white/10 bg-black/40 p-5">
                    <h3 className="font-display text-2xl font-bold uppercase text-white">
                      Export Personal Data (JSON)
                    </h3>
                    <p className="mt-1 text-xs text-asrt-muted">
                      Download a complete portable JSON archive of your profile, Steam verification metadata, simulators, team requests, event entries, race results, and notifications.
                    </p>
                    <button
                      type="button"
                      onClick={handleExportJson}
                      className="mt-4 inline-flex items-center gap-2 border border-white/20 bg-white/5 px-5 py-2.5 font-mono text-xs uppercase text-white hover:border-asrt-accent"
                    >
                      <Download className="h-4 w-4 text-asrt-accent" />
                      <span>Download JSON Data Export</span>
                    </button>
                  </div>

                  <form
                    onSubmit={handleDeleteAccount}
                    className="space-y-4 border border-red-500/35 bg-red-500/5 p-5"
                  >
                    <div className="flex items-center gap-2 text-red-400">
                      <AlertTriangle className="h-5 w-5" />
                      <h3 className="font-display text-2xl font-bold uppercase text-white">
                        Delete &amp; Anonymize ASRT Account
                      </h3>
                    </div>
                    <p className="text-xs text-red-200/85">
                      This immediately removes public profile visibility, clears personal details, unlinks Steam/Discord identifiers, and deactivates your ASRT login. Type{" "}
                      <code className="font-mono font-bold text-white">DELETE MY ACCOUNT</code> to confirm.
                    </p>
                    <input
                      type="text"
                      value={deletePhrase}
                      onChange={(e) => setDeletePhrase(e.target.value)}
                      placeholder="Type DELETE MY ACCOUNT"
                      className="w-full border border-red-500/40 bg-black/60 px-3.5 py-2.5 text-sm text-white"
                    />
                    <button
                      type="submit"
                      disabled={deletePhrase.trim() !== "DELETE MY ACCOUNT"}
                      className="bg-red-700 px-5 py-2.5 font-mono text-xs font-semibold uppercase text-white hover:bg-red-600 disabled:opacity-40"
                    >
                      Permanently Deactivate &amp; Anonymize Account
                    </button>
                  </form>
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </section>
  );
}
