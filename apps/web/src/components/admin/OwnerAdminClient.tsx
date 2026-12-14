"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import React, { useCallback, useEffect, useState } from "react";
import {
  Activity,
  AlertTriangle,
  BarChart3,
  Check,
  Eye,
  FileSpreadsheet,
  Flag,
  FlaskConical,
  GitMerge,
  Handshake,
  Image as ImageIcon,
  Layout,
  Lock,
  LogOut,
  Mail,
  Pause,
  Play,
  Plus,
  RefreshCw,
  Shield,
  ShieldAlert,
  Store,
  UserCog,
  Users,
} from "lucide-react";

import { Members, Operations } from "./Operations";
import { SiteEditor } from "./SiteEditor";
import { NotificationCenter } from "./NotificationCenter";
import { AdminExtendedModules } from "@/components/admin/AdminExtendedModules";
import { HomepageBannerManager } from "@/components/admin/HomepageBannerManager";
import { usePlatformSession } from "@/components/layout/OwnerPreviewContext";
import { AsrtBrandMark } from "@/components/ui/AsrtBrandMark";
import { PitShopBrandMark } from "@/components/ui/PitShopBrandMark";
import {
  adminApi,
  type AdminAnalyticsPayload,
  type AdminMatchingReviewItem,
  type AdminRetailerItem,
  type AdminSocialReportItem,
} from "@/lib/admin-api";
import { driverApi } from "@/lib/driver-api";
import { formatInr } from "@/lib/marketplace-api";
import { PitShopCatalog } from "@/components/admin/PitShopCatalog";
import { RetailerFeedSettings } from "@/components/admin/RetailerFeedSettings";

type AdminTab =
  | "overview"
  | "members"
  | "notifications"
  | "drivers"
  | "moderation"
  | "directories"
  | "racing_news"
  | "retailers"
  | "matching"
  | "analytics"
  | "email"
  | "media_enquiries"
  | "cms"
  | "staff_system";

const ADMIN_TABS: { key: AdminTab; label: string; icon: React.ComponentType<{ className?: string }> }[] = [
  { key: "overview", label: "Overview & Audit", icon: Activity },
  { key: "members", label: "Members", icon: UserCog },
  { key: "notifications", label: "Notifications", icon: Mail },
  { key: "drivers", label: "Drivers & Sim Sync", icon: Users },
  { key: "moderation", label: "Social Moderation", icon: ShieldAlert },
  { key: "directories", label: "Partners / Collab / Sponsors", icon: Handshake },
  { key: "racing_news", label: "Events & News", icon: Flag },
  { key: "retailers", label: "ASRT.co Pit Shop Retailers", icon: Store },
  { key: "matching", label: "Products, Categories & Offers", icon: GitMerge },
  { key: "analytics", label: "Affiliate Analytics", icon: BarChart3 },
  { key: "email", label: "Dual Email System", icon: Mail },
  { key: "media_enquiries", label: "Media, Enquiries & Rollback", icon: ImageIcon },
  { key: "cms", label: "Homepage CMS", icon: Layout },
  { key: "staff_system", label: "Staff, ARC & Health", icon: UserCog },
];

function formatUtcTimestamp(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toISOString().replace("T", " ").slice(0, 19) + " UTC";
}

type Staff = { display_name: string; role: string; permissions?: string[] };
function visibleTabs(user: Staff | null) {
  const permissions = user?.permissions || [];
  if (user?.role === "owner") return ADMIN_TABS;
  const admin = user?.role === "admin";
  const steward = admin || user?.role === "steward";
  const editor = admin || user?.role === "editor";
  return ADMIN_TABS.filter(({key}) => {
    switch (key) {
      case "drivers": return steward && permissions.includes("drivers:moderate");
      case "moderation": return admin && permissions.includes("social:moderate");
      case "directories": return editor && permissions.includes("directories:manage");
      case "racing_news": return (steward && permissions.includes("racing:manage")) ||
                               (editor && permissions.includes("news:manage"));
      case "matching": case "analytics": case "retailers": return admin && permissions.includes("pit_shop:manage");
      case "media_enquiries": return (editor && permissions.includes("media:manage")) ||
        (admin && permissions.includes("enquiries:manage")) || (admin && permissions.includes("cms:edit"));
      default: return false;
    }
  });
}

export function OwnerAdminClient() {
  const router = useRouter();
  const { refreshSession } = usePlatformSession();
  const [selected, setTab] = useState<AdminTab>("overview");
  const [refreshCount, setRefreshCount] = useState(0);
  const [checkingAuth, setCheckingAuth] = useState(true);
  const [adminUser, setAdminUser] = useState<Staff | null>(null);
  const tabs = visibleTabs(adminUser);
  const tab = tabs.find(t => t.key === selected)?.key ?? tabs[0]?.key;
  const owner = adminUser?.role === "owner";
  const [localDevHelpersEnabled, setLocalDevHelpersEnabled] = useState(false);
  const [toast, setToast] = useState<{ type: "ok" | "err"; text: string } | null>(null);

  // Login form
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [loginBusy, setLoginBusy] = useState(false);

  // Data slices
  const [auditLogs, setAuditLogs] = useState<
    { id: string; action: string; resource_type: string; resource_id: string | null; created_at: string }[]
  >([]);
  const [drivers, setDrivers] = useState<Record<string, unknown>[]>([]);
  const [syncJobs, setSyncJobs] = useState<
    { id: string; driver_racing_name: string; status: string; games_detected: number; error_message: string; created_at: string }[]
  >([]);
  const [teamRequests, setTeamRequests] = useState<Record<string, unknown>[]>([]);
  const [reports, setReports] = useState<AdminSocialReportItem[]>([]);
  const [inspectedMsg, setInspectedMsg] = useState<
    Record<string, { body: string; audit_notice: string; created_at: string }>
  >({});

  // Pit Stop state
  const [prospects, setProspects] = useState<
    { slug: string; name: string; country_code: string; affiliate_status: string }[]
  >([]);
  const [retailers, setRetailers] = useState<AdminRetailerItem[]>([]);
  const [importJobs, setImportJobs] = useState<
    { id: string; retailer_name: string; adapter_type: string; status: string; items_processed: number; offers_created: number; offers_updated: number; queued_for_review: number }[]
  >([]);
  const [reviews, setReviews] = useState<AdminMatchingReviewItem[]>([]);
  const [offers, setOffers] = useState<
    { id: string; retailer_name: string; retailer_active: boolean; canonical_product_name: string | null; retailer_title: string; price_inr: number; availability_status: string; offer_status: string; is_stale: boolean }[]
  >([]);
  const [staleOnly, setStaleOnly] = useState(false);
  const [analytics, setAnalytics] = useState<AdminAnalyticsPayload | null>(null);
  const [commissionReports, setCommissionReports] = useState<
    { id: string; retailer_name: string; period_start: string; period_end: string; reported_conversions: number; confirmed_sales: number; reported_commission_inr: number; confirmed_paid_commission_inr: number }[]
  >([]);

  // New retailer form
  const [newRetName, setNewRetName] = useState("");
  const [newRetUrl, setNewRetUrl] = useState("");
  const [newRetStatus, setNewRetStatus] = useState<"prospect" | "pending" | "approved" | "paused">(
    "prospect"
  );
  const [newRetTestData, setNewRetTestData] = useState(false);

  // Feed / Integration form for selected retailer
  const [selectedRetailerId, setSelectedRetailerId] = useState("");
  const [feedAdapter, setFeedAdapter] = useState<"json_feed" | "csv_feed" | "xml_feed" | "manual">(
    "json_feed"
  );
  const [feedRaw, setFeedRaw] = useState("");
  const [feedAutoPublish, setFeedAutoPublish] = useState(false);
  useEffect(() => {
    setFeedRaw("");
    setFeedAutoPublish(false);
    setPreviewResult(null);
  }, [selectedRetailerId]);
  const [previewResult, setPreviewResult] = useState<
    { external_product_id: string; retailer_title: string; price_inr: number; decision: string; reason: string; is_affiliate_approved: boolean }[] | null
  >(null);

  // Commission report form
  const [commRetailerId, setCommRetailerId] = useState("");
  const [commReportedConv, setCommReportedConv] = useState("0");
  const [commConfirmedSales, setCommConfirmedSales] = useState("0");
  const [commReportedInr, setCommReportedInr] = useState("0");
  const [commConfirmedInr, setCommConfirmedInr] = useState("0");
  const [commRef, setCommRef] = useState("");

  // CMS quick state + Global Visibility & Discord Invite controls
  const [pitShopPublicEnabled, setPitShopPublicEnabled] = useState(true);
  const [discordInviteInput, setDiscordInviteInput] = useState("");
  const notify = useCallback((type: "ok" | "err", text: string) => setToast({ type, text }), []);

  const loadAllAdminData = useCallback(async () => {
    try {
      const requests: Promise<unknown>[] = [];
      if (tab === "overview") {
        requests.push(adminApi.listAuditLogs().then(setAuditLogs));
        requests.push(adminApi.getHomePageCms().then(home => {
          const brand = home.brand as Record<string, unknown>;
          setPitShopPublicEnabled(brand.pit_shop_public_enabled !== false);
          setDiscordInviteInput(String(brand.discord_invite_url || ""));
        }));
      }
      if (tab === "drivers") {
        requests.push(adminApi.listDrivers().then(setDrivers), adminApi.listTeamRequests().then(setTeamRequests));
        if (adminUser?.role !== "steward") requests.push(adminApi.listDriverSyncJobs().then(setSyncJobs));
      }
      if (tab === "moderation") requests.push(adminApi.listSocialReports().then(setReports));
      if (tab === "retailers" || tab === "matching" || tab === "analytics") {
        requests.push(adminApi.listRetailers().then(retailers => {
          setRetailers(retailers);
          setSelectedRetailerId(prev => prev || retailers[0]?.id || "");
          setCommRetailerId(prev => prev || retailers[0]?.id || "");
        }));
        if (tab === "retailers") requests.push(adminApi.listProspects().then(p => setProspects(p.prospects)),
          adminApi.listImportJobs().then(setImportJobs));
        if (tab === "matching") requests.push(adminApi.listMatchingReviews("pending").then(setReviews),
          adminApi.listOffers(staleOnly).then(setOffers));
        if (tab === "analytics") requests.push(adminApi.getAnalytics().then(setAnalytics),
          adminApi.listCommissionReports().then(setCommissionReports));
      }
      await Promise.all(requests);
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "Failed to load admin data.");
    }
  }, [staleOnly, adminUser, tab, notify]);

  useEffect(() => {
    driverApi
      .getCapabilities()
      .then((caps) => setLocalDevHelpersEnabled(Boolean(caps.local_dev_auth_helpers_enabled)))
      .catch(() => setLocalDevHelpersEnabled(false));
    driverApi
      .getSession()
      .then((s) => {
        if (s.authenticated && s.user && ["owner","admin","editor","steward"].includes(s.user.role)) {
          setAdminUser(s.user);
        }
      })
      .catch(() => setAdminUser(null))
      .finally(() => setCheckingAuth(false));
  }, []);

  useEffect(() => {
    if (adminUser) {
      loadAllAdminData();
    }
  }, [adminUser, loadAllAdminData]);

  async function handleOwnerLogin(e: React.FormEvent) {
    e.preventDefault();
    setLoginBusy(true);
    try {
      const res = await adminApi.ownerLogin(email.trim(), password);
      const session = await driverApi.getSession();
      if (!session.authenticated || !session.user) throw new Error("Session could not be established.");
      setPassword("");
      setAdminUser(session.user);
      await refreshSession();
      notify("ok", `Signed in as ${res.display_name} (${res.role}).`);
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "Invalid owner credentials.");
    } finally {
      setLoginBusy(false);
    }
  }

  async function handleLocalDevOwner() {
    setLoginBusy(true);
    try {
      const res = await adminApi.createLocalDevOwnerSession();
      setAdminUser({ display_name: res.display_name, role: res.role });
      await refreshSession();
      notify("ok", res.warning);
    } catch (err) {
      notify("err", err instanceof Error ? err.message : "Local dev owner session unavailable.");
    } finally {
      setLoginBusy(false);
    }
  }

  async function handleLogout() {
    await driverApi.logout();
    window.location.replace("/admin");
  }

  if (checkingAuth) {
    return (
      <div className="min-h-screen bg-asrt-bg py-20 text-center font-mono text-xs uppercase tracking-widest text-asrt-muted">
        Checking Owner Admin Session...
      </div>
    );
  }

  if (!adminUser) {
    return (
      <div className="min-h-screen bg-asrt-bg py-16">
        <div className="mx-auto max-w-md px-4">
          <div className="asrt-panel asrt-panel-chamfer p-8">
            <div className="mb-5">
              <AsrtBrandMark className="h-9" />
            </div>
            <div className="flex items-center gap-2 font-mono text-xs uppercase tracking-widest text-asrt-accent">
              <Lock className="h-4 w-4" />
              <span>Private Owner Control Centre</span>
            </div>
            <h1 className="mt-2 font-display text-4xl font-extrabold uppercase text-white">
              ASRT Owner Sign In
            </h1>
            <p className="mt-2 text-xs text-asrt-muted">
              Manage ASRT members, races, announcements and Pit Shop listings with your staff account.
            </p>

            {toast && (
              <div
                className={`mt-4 border px-3 py-2 text-xs ${
                  toast.type === "ok"
                    ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
                    : "border-red-500/40 bg-red-500/10 text-red-200"
                }`}
              >
                {toast.text}
              </div>
            )}

            <form onSubmit={handleOwnerLogin} className="mt-6 space-y-4">
              <div>
                <label htmlFor="owner-email" className="block font-mono text-[11px] uppercase text-asrt-muted">
                  Owner Email
                </label>
                <input
                  id="owner-email" autoComplete="username" type="email"
                  required
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  className="mt-1 w-full border border-white/15 bg-black/50 px-3.5 py-2.5 text-sm text-white"
                />
              </div>
              <div>
                <label htmlFor="owner-password" className="block font-mono text-[11px] uppercase text-asrt-muted">
                  Password
                </label>
                <input
                  id="owner-password" autoComplete="current-password" type="password"
                  required
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  className="mt-1 w-full border border-white/15 bg-black/50 px-3.5 py-2.5 text-sm text-white"
                />
              </div>
              <button
                type="submit"
                disabled={loginBusy}
                className="asrt-panel-chamfer w-full bg-asrt-accent py-3 font-mono text-xs font-semibold uppercase tracking-wider text-white hover:bg-asrt-accentHover disabled:opacity-50"
              >
                {loginBusy ? "Signing In..." : "Sign In To Owner Dashboard"}
              </button>
            </form>

            {localDevHelpersEnabled && (
              <div className="mt-6 border-t border-white/10 pt-5">
                <p className="flex items-center gap-1.5 font-mono text-[10px] uppercase text-amber-300">
                  <FlaskConical className="h-3.5 w-3.5" />
                  <span>Local Development Helper (Explicitly Enabled · Loopback Only)</span>
                </p>
                <button
                  type="button"
                  disabled={loginBusy}
                  onClick={handleLocalDevOwner}
                  className="mt-2.5 w-full border border-amber-400/40 bg-amber-500/15 py-2.5 font-mono text-[11px] font-semibold uppercase text-amber-200 hover:bg-amber-500/25"
                >
                  Start Local Dev Owner Session
                </button>
              </div>
            )}
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-asrt-bg py-10 lg:py-14">
      <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
        {/* Top Bar */}
        <div className="flex flex-wrap items-center justify-between gap-4 border-b border-white/[0.08] pb-6">
          <div>
            <div className="mb-3">
              <AsrtBrandMark className="h-9" />
            </div>
            <p className="inline-flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.22em] text-asrt-goldLight">
              <span className="h-1.5 w-1.5 rounded-full bg-asrt-gold" />
              <span>Private Owner Control Centre · {adminUser.role.toUpperCase()}</span>
            </p>
            <h1 className="mt-1.5 font-display text-4xl font-extrabold uppercase text-white">
              ASRT Operations Dashboard
            </h1>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            {owner && <button
              type="button"
              onClick={() => setTab("cms")}
              className="inline-flex items-center gap-1.5 border border-asrt-gold/45 bg-asrt-gold/10 px-3 py-2 font-mono text-[11px] uppercase text-asrt-goldLight transition-colors hover:bg-asrt-gold/20 hover:text-white"
            >
              <ImageIcon className="h-3.5 w-3.5" />
              <span>Banner Studio</span>
            </button>}
            <button
              type="button"
              onClick={() => { setRefreshCount(n => n + 1); void loadAllAdminData(); }}
              className="inline-flex items-center gap-1.5 border border-white/15 px-3 py-2 font-mono text-xs uppercase text-asrt-muted hover:border-asrt-gold/50 hover:text-white"
            >
              <RefreshCw className="h-3.5 w-3.5" />
              <span>Refresh</span>
            </button>
            <button
              type="button"
              onClick={handleLogout}
              className="inline-flex items-center gap-1.5 border border-white/15 px-3 py-2 font-mono text-xs uppercase text-asrt-muted hover:border-red-400/50 hover:text-white"
            >
              <LogOut className="h-3.5 w-3.5" />
              <span>Sign out on all devices</span>
            </button>
          </div>
        </div>

        {toast && (
          <div
            role="status"
            className={`sticky top-20 z-40 mt-5 flex items-center justify-between gap-3 border bg-asrt-bg px-4 py-3 text-xs ${
              toast.type === "ok"
                ? "border-emerald-500/40 bg-emerald-500/10 text-emerald-200"
                : "border-red-500/40 bg-red-500/10 text-red-200"
            }`}
          >
            <span>{toast.text}</span>
            <button type="button" onClick={() => setToast(null)} className="font-mono uppercase">
              Dismiss
            </button>
          </div>
        )}

        {/* Navigation Tabs */}
        <div className="mt-6 flex flex-wrap gap-2">
          {tabs.map((t) => {
            const Icon = t.icon;
            return (
              <button
                key={t.key}
                type="button"
                onClick={() => setTab(t.key)}
                className={`inline-flex items-center gap-2 border px-3.5 py-2 font-mono text-xs uppercase tracking-wider transition-colors ${
                  tab === t.key
                    ? "border-asrt-accent bg-asrt-accent/20 text-white"
                    : "border-white/10 bg-asrt-surface text-asrt-muted hover:text-white"
                }`}
              >
                <Icon className="h-3.5 w-3.5 text-asrt-accent" />
                <span>{t.label}</span>
              </button>
            );
          })}
        </div>

        {/* Main Workspace */}
        <div className="asrt-panel studio-workspace mt-6 min-w-0 p-3 sm:p-6 lg:p-8" key={String(tab) + refreshCount}>
          {!tab && <p>No workspace has been granted to this account. Contact the ASRT owner.</p>}
          {owner && tab === "members" && <Members onNotify={notify} />}
          {owner && tab === "notifications" && <NotificationCenter />}
          {/* 1. OVERVIEW & AUDIT LOGS */}
          {tab === "overview" && (
            <div className="space-y-6">
              <Operations />
              {/* Critical Platform Controls: Global ASRT.co PIT SHOP Visibility & Official Discord Invite URL */}
              <div className="grid gap-4 lg:grid-cols-2">
                <div className="border border-white/15 bg-black/45 p-5">
                  <div className="flex items-center justify-between gap-3">
                    <div>
                      <PitShopBrandMark size="nav" />
                      <p className="mt-2 font-mono text-[10px] uppercase tracking-wider text-asrt-muted">
                        Global Public Visibility (Separate From Individual Product Publish Status)
                      </p>
                    </div>
                    <span
                      className={`border px-2.5 py-1 font-mono text-[10px] font-semibold uppercase ${
                        pitShopPublicEnabled
                          ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                          : "border-amber-500/40 bg-amber-500/15 text-amber-300"
                      }`}
                    >
                      {pitShopPublicEnabled ? "Published" : "Hidden"}
                    </span>
                  </div>
                  <p className="mt-2.5 text-xs text-asrt-muted">
                    Hiding removes ASRT.co Pit Shop from desktop/mobile navigation, homepage,
                    footer, and public APIs while preserving all products, retailers, feeds, and
                    Owner preview access.
                  </p>
                  <div className="mt-4 flex flex-wrap items-center gap-2.5">
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          const next = !pitShopPublicEnabled;
                          await adminApi.updateBrandSettings({ pit_shop_public_enabled: next });
                          setPitShopPublicEnabled(next);
                          await loadAllAdminData();
                          router.refresh();
                          notify(
                            "ok",
                            next
                              ? "ASRT.co PIT SHOP is now PUBLISHED to public visitors."
                              : "ASRT.co PIT SHOP is now HIDDEN from public visitors (Owner preview remains active)."
                          );
                        } catch (err) {
                          notify(
                            "err",
                            err instanceof Error
                              ? err.message
                              : "Unable to update Pit Shop visibility."
                          );
                        }
                      }}
                      className={`px-4 py-2 font-mono text-xs font-semibold uppercase ${
                        pitShopPublicEnabled
                          ? "border border-amber-400/50 bg-amber-500/20 text-amber-200 hover:bg-amber-500/30"
                          : "bg-emerald-600 text-white hover:bg-emerald-500"
                      }`}
                    >
                      {pitShopPublicEnabled ? "Hide Pit Shop From Public" : "Publish Pit Shop"}
                    </button>
                    <Link
                      href="/pit-shop"
                      target="_blank"
                      className="border border-white/15 px-3 py-2 font-mono text-[11px] uppercase text-white hover:border-asrt-accent"
                    >
                      Preview /pit-shop →
                    </Link>
                  </div>
                </div>

                <div className="border border-white/15 bg-black/45 p-5">
                  <div className="flex items-center justify-between gap-3">
                    <p className="font-display text-xl font-bold uppercase text-white">
                      Official ASRT Discord Invite URL
                    </p>
                    <span
                      className={`border px-2.5 py-1 font-mono text-[10px] font-semibold uppercase ${
                        discordInviteInput.trim()
                          ? "border-emerald-500/40 bg-emerald-500/15 text-emerald-300"
                          : "border-red-500/40 bg-red-500/15 text-red-300"
                      }`}
                    >
                      {discordInviteInput.trim() ? "Configured" : "Not Configured"}
                    </span>
                  </div>
                  <p className="mt-1.5 text-xs text-asrt-muted">
                    Central invite used by every Join ASRT Discord button across the site. Must be a
                    real <code>https://discord.gg/...</code> or <code>https://discord.com/invite/...</code> link.
                  </p>
                  <div className="mt-3 flex flex-wrap gap-2">
                    <input
                      type="url"
                      value={discordInviteInput}
                      onChange={(e) => setDiscordInviteInput(e.target.value)}
                      placeholder="https://discord.gg/your-asrt-invite"
                      className="flex-1 min-w-[200px] border border-white/15 bg-black/60 px-3 py-2 text-xs text-white"
                    />
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          await adminApi.updateBrandSettings({
                            discord_invite_url: discordInviteInput.trim(),
                          });
                          await loadAllAdminData();
                          notify("ok", "Official ASRT Discord invite URL validated and saved.");
                        } catch (err) {
                          notify(
                            "err",
                            err instanceof Error ? err.message : "Invalid Discord invite URL."
                          );
                        }
                      }}
                      className="bg-asrt-accent px-4 py-2 font-mono text-xs font-semibold uppercase text-white"
                    >
                      Save Invite
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          const r = await adminApi.checkDiscordInvite(discordInviteInput.trim());
                          notify(r.valid ? "ok" : "err", r.message);
                        } catch (err) {
                          notify(
                            "err",
                            err instanceof Error ? err.message : "Could not check Discord invite."
                          );
                        }
                      }}
                      className="border border-white/20 px-3 py-2 font-mono text-[11px] uppercase text-white hover:border-asrt-accent"
                    >
                      Check Invite
                    </button>
                    {discordInviteInput.trim() && (
                      <a
                        href={discordInviteInput.trim()}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="border border-indigo-400/40 px-3 py-2 font-mono text-[11px] uppercase text-indigo-200 hover:border-indigo-300"
                      >
                        Test Invite →
                      </a>
                    )}
                  </div>
                </div>
              </div>

              <div>
                <h2 className="font-display text-2xl font-bold uppercase text-white">
                  Immutable Admin Audit Log
                </h2>
                <div className="mt-3 max-h-[380px] overflow-y-auto border border-white/10 bg-black/40">
                  <table className="w-full text-left text-xs">
                    <thead className="border-b border-white/10 font-mono text-[10px] uppercase text-asrt-muted">
                      <tr>
                        <th className="px-4 py-2.5">Timestamp</th>
                        <th className="px-4 py-2.5">Action</th>
                        <th className="px-4 py-2.5">Resource</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-white/[0.06]">
                      {auditLogs.map((log) => (
                        <tr key={log.id}>
                          <td className="px-4 py-2 font-mono text-asrt-muted">
                            {formatUtcTimestamp(log.created_at)}
                          </td>
                          <td className="px-4 py-2 font-mono text-white">{log.action}</td>
                          <td className="px-4 py-2 text-asrt-muted">
                            {log.resource_type} {log.resource_id ? `(${log.resource_id.slice(0, 8)})` : ""}
                          </td>
                        </tr>
                      ))}
                      {auditLogs.length === 0 && (
                        <tr>
                          <td colSpan={3} className="px-4 py-6 text-center text-asrt-muted">
                            No admin actions recorded yet.
                          </td>
                        </tr>
                      )}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )}

          {/* 2. DRIVERS & SIMULATOR SYNC */}
          {tab === "drivers" && (
            <div className="space-y-8">
              <div>
                <h2 className="font-display text-2xl font-bold uppercase text-white">
                  Driver Approvals &amp; Manual Simulator Verification
                </h2>
                <p className="mt-1 text-xs text-asrt-muted">
                  Manual review marks a simulator as <code>admin_verified</code> — never{" "}
                  <code>provider_verified</code>.
                </p>
                <div className="mt-4 space-y-3">
                  {drivers.map((d) => {
                    const id = String(d.id);
                    const racingName = String(d.racing_name || "Driver");
                    const approvalStatus = String(d.approval_status || "pending");
                    return (
                      <div
                        key={id}
                        className="flex flex-wrap items-center justify-between gap-3 border border-white/10 bg-black/40 p-4"
                      >
                        <div>
                          <p className="font-display text-xl font-bold uppercase text-white">
                            {racingName}
                          </p>
                          <p className="font-mono text-[11px] text-asrt-muted">
                            Status: {approvalStatus} · Public: {d.is_public ? "Yes" : "No"} ·
                            Sim Shepherds: {d.is_sim_shepherd ? "Yes" : "No"}
                          </p>
                        </div>
                        <div className="flex flex-wrap gap-2">
                          <button
                            type="button"
                            onClick={async () => {
                              await adminApi.reviewDriver(id, { approval_status: "approved" });
                              await loadAllAdminData();
                              notify("ok", `Approved ${racingName}.`);
                            }}
                            className="bg-emerald-600 px-3 py-1.5 font-mono text-[11px] uppercase text-white"
                          >
                            Approve Driver
                          </button>
                          <button
                            type="button"
                            onClick={async () => {
                              await adminApi.reviewDriver(id, { approval_status: "rejected" });
                              await loadAllAdminData();
                              notify("ok", `Rejected ${racingName}.`);
                            }}
                            className="border border-red-500/40 px-3 py-1.5 font-mono text-[11px] uppercase text-red-300"
                          >
                            Reject
                          </button>
                        </div>
                      </div>
                    );
                  })}
                  {drivers.length === 0 && (
                    <p className="text-xs text-asrt-muted">No driver profiles registered yet.</p>
                  )}
                </div>
              </div>

              <div>
                <h3 className="font-display text-xl font-bold uppercase text-white">
                  Sim Shepherds Team Requests ({teamRequests.length})
                </h3>
                <div className="mt-3 space-y-2">
                  {teamRequests.map((tr) => {
                    const id = String(tr.id);
                    const status = String(tr.status);
                    return (
                      <div
                        key={id}
                        className="flex flex-wrap items-center justify-between gap-3 border border-white/10 bg-black/40 p-3 text-xs"
                      >
                        <div>
                          <p className="font-semibold text-white">
                            {String(tr.team_name)} · {String(tr.preferred_role)} ({status})
                          </p>
                          <p className="text-asrt-muted">{String(tr.motivation || "")}</p>
                        </div>
                        {status === "pending" && (
                          <div className="flex gap-2">
                            <button
                              type="button"
                              onClick={async () => {
                                await adminApi.decideTeamRequest(id, "approved");
                                await loadAllAdminData();
                                notify("ok", "Team membership request approved.");
                              }}
                              className="bg-emerald-600 px-2.5 py-1 font-mono text-[10px] uppercase text-white"
                            >
                              Approve
                            </button>
                            <button
                              type="button"
                              onClick={async () => {
                                await adminApi.decideTeamRequest(id, "rejected");
                                await loadAllAdminData();
                                notify("ok", "Team membership request rejected.");
                              }}
                              className="border border-white/15 px-2.5 py-1 font-mono text-[10px] uppercase text-asrt-muted"
                            >
                              Reject
                            </button>
                          </div>
                        )}
                      </div>
                    );
                  })}
                  {teamRequests.length === 0 && (
                    <p className="text-xs text-asrt-muted">No team requests submitted.</p>
                  )}
                </div>
              </div>

              <div>
                <h3 className="font-display text-xl font-bold uppercase text-white">
                  Recent Steam Simulator Sync Jobs ({syncJobs.length})
                </h3>
                <div className="mt-3 space-y-1.5 text-xs">
                  {syncJobs.slice(0, 10).map((j) => (
                    <div
                      key={j.id}
                      className="flex flex-wrap items-center justify-between border border-white/10 bg-black/40 px-3 py-2"
                    >
                      <span className="font-semibold text-white">
                        {j.driver_racing_name} — {j.status.toUpperCase()} ({j.games_detected} sims)
                      </span>
                      <span className="text-asrt-muted">
                        {j.error_message || formatUtcTimestamp(j.created_at)}
                      </span>
                    </div>
                  ))}
                  {syncJobs.length === 0 && (
                    <p className="text-xs text-asrt-muted">No simulator sync jobs run yet.</p>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* 3. AUDITED SOCIAL MODERATION */}
          {tab === "moderation" && (
            <div className="space-y-5">
              <div className="flex items-start gap-3 border border-white/10 bg-black/40 p-4 text-xs text-asrt-muted">
                <Shield className="mt-0.5 h-4 w-4 shrink-0 text-asrt-accent" />
                <p>
                  <strong>Privacy Protection Enforced:</strong> Admins cannot browse arbitrary
                  private conversations. Only the single message explicitly cited in a user abuse
                  report can be inspected, and every inspection writes an immutable entry to{" "}
                  <code>AdminAuditLog</code>.
                </p>
              </div>

              {reports.length > 0 ? (
                <div className="space-y-3">
                  {reports.map((rep) => (
                    <div key={rep.id} className="border border-white/10 bg-black/40 p-4 space-y-3">
                      <div className="flex flex-wrap items-start justify-between gap-3">
                        <div>
                          <span className="border border-amber-400/40 bg-amber-500/10 px-2 py-0.5 font-mono text-[10px] uppercase text-amber-300">
                            {rep.category} · {rep.status}
                          </span>
                          <p className="mt-2 text-sm text-white">
                            <strong>{rep.reporter.racing_name}</strong> reported{" "}
                            <strong>{rep.reported.racing_name}</strong>
                          </p>
                          <p className="mt-1 text-xs text-asrt-muted">{rep.details}</p>
                        </div>

                        <div className="flex flex-wrap gap-2">
                          {rep.has_reported_message && (
                            <button
                              type="button"
                              onClick={async () => {
                                const msg = await adminApi.inspectReportedMessage(rep.id);
                                setInspectedMsg((prev) => ({ ...prev, [rep.id]: msg }));
                                await loadAllAdminData();
                                notify("ok", msg.audit_notice);
                              }}
                              className="inline-flex items-center gap-1 border border-amber-400/40 px-3 py-1.5 font-mono text-[11px] uppercase text-amber-200"
                            >
                              <Eye className="h-3.5 w-3.5" />
                              <span>Inspect Reported Message (Audited)</span>
                            </button>
                          )}
                          <button
                            type="button"
                            onClick={async () => {
                              await adminApi.decideSocialReport(
                                rep.id,
                                "resolved",
                                "Resolved by owner."
                              );
                              await loadAllAdminData();
                              notify("ok", "Report marked resolved.");
                            }}
                            className="bg-emerald-600 px-3 py-1.5 font-mono text-[11px] uppercase text-white"
                          >
                            Resolve
                          </button>
                          <button
                            type="button"
                            onClick={async () => {
                              await adminApi.decideSocialReport(
                                rep.id,
                                "dismissed",
                                "Dismissed after review."
                              );
                              await loadAllAdminData();
                              notify("ok", "Report dismissed.");
                            }}
                            className="border border-white/15 px-3 py-1.5 font-mono text-[11px] uppercase text-asrt-muted"
                          >
                            Dismiss
                          </button>
                          {rep.reported.user_id && (
                            <button
                              type="button"
                              onClick={async () => {
                                await adminApi.suspendUser(
                                  rep.reported.user_id!,
                                  `Suspended following abuse report ${rep.id}`
                                );
                                await loadAllAdminData();
                                notify("ok", `Suspended ${rep.reported.racing_name}.`);
                              }}
                              className="border border-red-500/40 bg-red-500/10 px-3 py-1.5 font-mono text-[11px] uppercase text-red-300"
                            >
                              Suspend User
                            </button>
                          )}
                        </div>
                      </div>

                      {inspectedMsg[rep.id] && (
                        <div className="border border-amber-500/30 bg-amber-500/5 p-3 text-xs">
                          <p className="font-mono text-[10px] uppercase text-amber-300">
                            Reported Message Snippet (Audit Logged)
                          </p>
                          <p className="mt-1 text-white">&ldquo;{inspectedMsg[rep.id].body}&rdquo;</p>
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              ) : (
                <p className="text-xs text-asrt-muted">No abuse reports submitted.</p>
              )}
            </div>
          )}

          {/* 4. ASRT.co PIT SHOP RETAILERS & ZERO-CODE FEED ONBOARDING */}
          {tab === "retailers" && (
            <div className="space-y-8">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-white/10 pb-4">
                <PitShopBrandMark size="nav" />
                <span className="font-mono text-[10px] uppercase tracking-wider text-asrt-muted">
                  India Marketplace Administration
                </span>
              </div>
              {/* Indian Prospect Quick-Add Bar */}
              <div className="border border-white/10 bg-black/40 p-5">
                <p className="font-mono text-xs uppercase tracking-wider text-amber-300">
                  Indian Sim-Racing Retailer Prospects (Strictly Prospects — Not Live Partners)
                </p>
                <p className="mt-1 text-xs text-asrt-muted">
                  Click any prospect to add it to your onboarding pipeline with status{" "}
                  <code>prospect</code> and zero fabricated products.
                </p>
                <div className="mt-3 flex flex-wrap gap-2">
                  {prospects.map((p) => {
                    const alreadyAdded = retailers.some((r) => r.slug === p.slug);
                    return (
                      <button
                        key={p.slug}
                        type="button"
                        disabled={alreadyAdded}
                        onClick={async () => {
                          await adminApi.createRetailer({
                            name: p.name,
                            slug: p.slug,
                            country_code: "IN",
                            affiliate_status: "prospect",
                            is_active: true,
                          });
                          await loadAllAdminData();
                          notify("ok", `Added ${p.name} as prospect.`);
                        }}
                        className="border border-white/15 bg-asrt-surface px-3 py-1.5 font-mono text-[11px] uppercase text-white hover:border-asrt-accent disabled:opacity-40"
                      >
                        {alreadyAdded ? `✓ ${p.name}` : `+ ${p.name} (Prospect)`}
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* Add Custom Retailer Form */}
              <form
                onSubmit={async (e) => {
                  e.preventDefault();
                  try {
                    const created = await adminApi.createRetailer({
                      name: newRetName.trim(),
                      website_url: newRetUrl.trim(),
                      country_code: "IN",
                      affiliate_status: newRetStatus,
                      is_active: true,
                      is_test_data: newRetTestData,
                    });
                    setNewRetName("");
                    setNewRetUrl("");
                    setSelectedRetailerId(created.id);
                    await loadAllAdminData();
                    notify("ok", `Created retailer '${created.name}'.`);
                  } catch (err) {
                    notify("err", err instanceof Error ? err.message : "Failed to create retailer.");
                  }
                }}
                className="grid gap-3 border border-white/10 bg-black/40 p-5 sm:grid-cols-12"
              >
                <p className="font-display text-xl font-bold uppercase text-white sm:col-span-12">
                  Add New Retailer (Zero-Code)
                </p>
                <input
                  type="text"
                  required
                  value={newRetName}
                  onChange={(e) => setNewRetName(e.target.value)}
                  placeholder="Retailer Name (e.g., SimGear India)"
                  className="border border-white/15 bg-black/50 px-3 py-2 text-xs text-white sm:col-span-4"
                />
                <input
                  type="url"
                  value={newRetUrl}
                  onChange={(e) => setNewRetUrl(e.target.value)}
                  placeholder="https://retailer-website.in"
                  className="border border-white/15 bg-black/50 px-3 py-2 text-xs text-white sm:col-span-3"
                />
                <select
                  value={newRetStatus}
                  onChange={(e) =>
                    setNewRetStatus(
                      e.target.value as "prospect" | "pending" | "approved" | "paused"
                    )
                  }
                  className="border border-white/15 bg-black/70 px-3 py-2 text-xs text-white sm:col-span-2"
                >
                  <option value="prospect">Prospect</option>
                  <option value="pending">Pending</option>
                  <option value="approved">Approved Affiliate</option>
                  <option value="paused">Paused</option>
                </select>
                <label className="flex items-center gap-1.5 font-mono text-[10px] uppercase text-asrt-muted sm:col-span-1">
                  <input
                    type="checkbox"
                    checked={newRetTestData}
                    onChange={(e) => setNewRetTestData(e.target.checked)}
                    className="accent-asrt-accent"
                  />
                  Test
                </label>
                <button
                  type="submit"
                  className="inline-flex items-center justify-center gap-1 bg-asrt-accent px-3 py-2 font-mono text-xs font-semibold uppercase text-white sm:col-span-2"
                >
                  <Plus className="h-3.5 w-3.5" />
                  <span>Add Retailer</span>
                </button>
              </form>

              {/* Retailer List with Pause / Resume / Status */}
              <div className="space-y-2.5">
                <h3 className="font-display text-2xl font-bold uppercase text-white">
                  Onboarded Retailers ({retailers.length})
                </h3>
                {retailers.map((r) => (
                  <div
                    key={r.id}
                    className="flex flex-wrap items-center justify-between gap-3 border border-white/10 bg-black/40 p-4 text-xs"
                  >
                    <div>
                      <p className="font-display text-xl font-bold uppercase text-white">
                        {r.name}{" "}
                        {r.is_test_data && (
                          <span className="ml-1 border border-amber-400/40 px-1.5 py-0.5 font-mono text-[9px] text-amber-300">
                            TEST DATA
                          </span>
                        )}
                      </p>
                      <p className="font-mono text-[10px] uppercase text-asrt-muted">
                        Status: {r.affiliate_status} · Active: {r.is_active ? "Yes" : "Paused"} ·
                        Offers: {r.offer_count} · Encrypted Key:{" "}
                        {r.integration?.has_credentials ? "Stored (Hidden)" : "None"}
                      </p>
                    </div>
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={() => setSelectedRetailerId(r.id)}
                        className={`border px-2.5 py-1.5 font-mono text-[10px] uppercase ${
                          selectedRetailerId === r.id
                            ? "border-asrt-accent bg-asrt-accent/20 text-white"
                            : "border-white/15 text-asrt-muted hover:text-white"
                        }`}
                      >
                        Configure Feed
                      </button>
                      {r.affiliate_status !== "approved" && (
                        <button
                          type="button"
                          onClick={async () => {
                            await adminApi.updateRetailer(r.id, { affiliate_status: "approved" });
                            await loadAllAdminData();
                            notify("ok", `Marked ${r.name} as Approved Affiliate.`);
                          }}
                          className="border border-emerald-500/40 px-2.5 py-1.5 font-mono text-[10px] uppercase text-emerald-300"
                        >
                          Approve Affiliate
                        </button>
                      )}
                      <button
                        type="button"
                        onClick={async () => {
                          await adminApi.updateRetailer(r.id, { is_active: !r.is_active });
                          await loadAllAdminData();
                          notify("ok", `${r.is_active ? "Paused" : "Resumed"} ${r.name}.`);
                        }}
                        className="inline-flex items-center gap-1 border border-white/15 px-2.5 py-1.5 font-mono text-[10px] uppercase text-white"
                      >
                        {r.is_active ? <Pause className="h-3 w-3" /> : <Play className="h-3 w-3" />}
                        <span>{r.is_active ? "Pause" : "Resume"}</span>
                      </button>
                    </div>
                  </div>
                ))}
              </div>

              {/* Feed Adapter, Encrypted Credentials & Import Workbench */}
              {selectedRetailerId && (
                <div className="space-y-4 border border-asrt-accent/40 bg-black/50 p-5">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <h3 className="font-display text-2xl font-bold uppercase text-white">
                      Feed Adapter, Encrypted Credentials &amp; Import Preview
                    </h3>
                    <select
                      value={selectedRetailerId}
                      onChange={(e) => setSelectedRetailerId(e.target.value)}
                      className="border border-white/15 bg-black/70 px-3 py-1.5 text-xs text-white"
                    >
                      {retailers.map((r) => (
                        <option key={r.id} value={r.id}>
                          {r.name}
                        </option>
                      ))}
                    </select>
                  </div>

                  {retailers.filter(r => r.id === selectedRetailerId).map(r => (
                    <RetailerFeedSettings key={r.id} retailer={r} owner={adminUser?.role === "owner"} refresh={loadAllAdminData} onNotify={notify} />
                  ))}
                  <div className="grid gap-3 border-t border-white/15 pt-4 sm:grid-cols-3">
                    <label htmlFor="feed-format" className="self-center text-sm text-white">Manual import format</label>
                    <select
                      id="feed-format"
                      value={feedAdapter}
                      onChange={(e) =>
                        setFeedAdapter(
                          e.target.value as "json_feed" | "csv_feed" | "xml_feed" | "manual"
                        )
                      }
                      className="border border-white/15 bg-black/70 px-3 py-2 text-xs text-white"
                    >
                      <option value="json_feed">JSON Partner Feed</option>
                      <option value="csv_feed">CSV Product Feed</option>
                      <option value="xml_feed">XML Product Feed</option>
                      <option value="manual">Manual Approved Entry (JSON)</option>
                    </select>
                  </div>

                  <div>
                    <label className="block font-mono text-[10px] uppercase text-asrt-muted">
                      Paste Partner Feed Payload (JSON / CSV / XML)
                    </label>
                    <textarea
                      rows={7}
                      value={feedRaw}
                      aria-label="Approved retailer feed payload"
                      onChange={(e) => { setFeedRaw(e.target.value); setPreviewResult(null); }}
                      className="mt-1.5 w-full border border-white/15 bg-black/60 p-3 font-mono text-xs text-white"
                    />
                  </div>

                  <div className="flex flex-wrap items-center gap-3">
                    <label className="inline-flex items-center gap-2 font-mono text-xs text-asrt-muted">
                      <input
                        type="checkbox"
                        checked={feedAutoPublish}
                        onChange={(e) => setFeedAutoPublish(e.target.checked)}
                        className="accent-asrt-accent"
                      />
                      Publish new products and exact matches immediately
                    </label>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          const res = await adminApi.previewImport(selectedRetailerId, {
                            adapter_type: feedAdapter,
                            raw_content: feedRaw,
                            auto_publish: feedAutoPublish,
                          });
                          setPreviewResult(res.items);
                          notify(
                            "ok",
                            `Dry-run preview complete: ${res.item_count} item(s) classified without saving.`
                          );
                        } catch (err) {
                          notify("err", err instanceof Error ? err.message : "Preview failed.");
                        }
                      }}
                      className="border border-white/20 px-4 py-2 font-mono text-xs uppercase text-white hover:border-asrt-accent"
                    >
                      Dry-Run Match Preview
                    </button>
                    <button
                      type="button"
                      onClick={async () => {
                        try {
                          if (!window.confirm("Import this feed? Existing offers will update immediately.")) return;
                          const res = await adminApi.executeImport(selectedRetailerId, {
                            adapter_type: feedAdapter,
                            raw_content: feedRaw,
                            auto_publish: feedAutoPublish,
                          });
                          setPreviewResult(null);
                          await loadAllAdminData();
                          notify(
                            "ok",
                            `Import succeeded: ${res.offers_created} created, ${res.offers_updated} updated, ${res.queued_for_review} queued for match review.`
                          );
                        } catch (err) {
                          notify("err", err instanceof Error ? err.message : "Import failed.");
                        }
                      }}
                      className="asrt-panel-chamfer bg-asrt-accent px-5 py-2 font-mono text-xs font-semibold uppercase text-white hover:bg-asrt-accentHover"
                    >
                      Execute Feed Import
                    </button>
                  </div>

                  {previewResult && (
                    <div className="border border-white/10 bg-asrt-surface p-4 text-xs">
                      <p className="font-mono text-[10px] uppercase text-emerald-300">
                        Dry-Run Classification Preview
                      </p>
                      <ul className="mt-2 space-y-1.5">
                        {previewResult.map((p) => (
                          <li key={p.external_product_id} className="text-white">
                            <strong>{p.retailer_title}</strong> ({formatInr(p.price_inr)}) →{" "}
                            <span className="font-mono text-asrt-accent">{p.decision}</span> —{" "}
                            <span className="text-asrt-muted">{p.reason}</span>
                          </li>
                        ))}
                      </ul>
                    </div>
                  )}
                </div>
              )}

              {/* Import Jobs History */}
              {importJobs.length > 0 && (
                <div>
                  <h3 className="font-display text-xl font-bold uppercase text-white">
                    Recent Feed Import Jobs
                  </h3>
                  <div className="mt-2 space-y-1.5 text-xs">
                    {importJobs.slice(0, 8).map((j) => (
                      <div
                        key={j.id}
                        className="flex flex-wrap justify-between border border-white/10 bg-black/40 px-3 py-2"
                      >
                        <span className="text-white">
                          {j.retailer_name} ({j.adapter_type}) · {j.status}
                        </span>
                        <span className="font-mono text-asrt-muted">
                          Processed {j.items_processed} · +{j.offers_created} new ·{" "}
                          {j.offers_updated} updated · {j.queued_for_review} review
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* 5. MATCHING QUEUE & OFFERS */}
          {tab === "matching" && (
            <div className="space-y-8">
              <PitShopCatalog retailers={retailers} owner={adminUser?.role === "owner"} refresh={loadAllAdminData} onNotify={notify} />
              <div>
                <h2 className="font-display text-2xl font-bold uppercase text-white">
                  Ambiguous Product Matching Review Queue ({reviews.length})
                </h2>
                <p className="mt-1 text-xs text-asrt-muted">
                  Conservative matching routes uncertain variants here so bundles, wheelbases, and
                  pedal versions are never wrongly merged.
                </p>

                {reviews.length > 0 ? (
                  <div className="mt-4 space-y-3">
                    {reviews.map((rev) => (
                      <div key={rev.id} className="border border-amber-500/35 bg-black/40 p-4 text-xs">
                        <div className="flex flex-wrap items-start justify-between gap-4">
                          <div>
                            <p className="font-semibold text-white">
                              Incoming Offer: {rev.offer?.retailer_title} (
                              {rev.offer ? formatInr(rev.offer.price_inr) : ""}) from{" "}
                              {rev.offer?.retailer_name}
                            </p>
                            <p className="mt-1 text-asrt-muted">
                              Suggested Match: {rev.suggested_product?.name || "None"} ·{" "}
                              {rev.match_reason}
                            </p>
                          </div>
                          <div className="flex flex-wrap gap-2">
                            {rev.suggested_product && (
                              <button
                                type="button"
                                onClick={async () => {
                                  await adminApi.decideMatchingReview(rev.id, "approved_merge", true);
                                  await loadAllAdminData();
                                  notify("ok", "Merged offer into existing canonical product.");
                                }}
                                className="inline-flex items-center gap-1 bg-emerald-600 px-3 py-1.5 font-mono text-[10px] uppercase text-white"
                              >
                                <Check className="h-3 w-3" />
                                <span>Approve Merge</span>
                              </button>
                            )}
                            <button
                              type="button"
                              onClick={async () => {
                                await adminApi.decideMatchingReview(rev.id, "created_new", true);
                                await loadAllAdminData();
                                notify("ok", "Created separate canonical product and published.");
                              }}
                              className="border border-white/20 px-3 py-1.5 font-mono text-[10px] uppercase text-white"
                            >
                              Create Separate Product
                            </button>
                            <button
                              type="button"
                              onClick={async () => {
                                await adminApi.decideMatchingReview(rev.id, "rejected", false);
                                await loadAllAdminData();
                                notify("ok", "Rejected & paused offer.");
                              }}
                              className="border border-red-500/40 px-3 py-1.5 font-mono text-[10px] uppercase text-red-300"
                            >
                              Reject
                            </button>
                          </div>
                        </div>
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="mt-3 text-xs text-asrt-muted">
                    No ambiguous offers awaiting manual matching review.
                  </p>
                )}
              </div>

              <div>
                <div className="flex items-center justify-between">
                  <h3 className="font-display text-2xl font-bold uppercase text-white">
                    Retailer Offers ({offers.length})
                  </h3>
                  <label className="inline-flex items-center gap-2 font-mono text-xs text-asrt-muted">
                    <input
                      type="checkbox"
                      checked={staleOnly}
                      onChange={(e) => setStaleOnly(e.target.checked)}
                      className="accent-asrt-accent"
                    />
                    Unavailable prices only (stale or failed feed)
                  </label>
                </div>

                <div className="mt-3 space-y-2 text-xs">
                  {offers.map((o) => (
                    <div
                      key={o.id}
                      className="flex flex-wrap items-center justify-between gap-3 border border-white/10 bg-black/40 p-3.5"
                    >
                      <div>
                        <p className="font-semibold text-white">
                          {o.retailer_title} — {formatInr(o.price_inr)} ({o.retailer_name})
                        </p>
                        <p className="font-mono text-[10px] uppercase text-asrt-muted">
                          Status: {o.offer_status} · Canonical:{" "}
                          {o.canonical_product_name || "Unassigned"}
                          {o.is_stale ? " · STALE" : ""}
                        </p>
                      </div>
                      <div className="flex gap-2">
                        {o.offer_status !== "published" && (
                          <button
                            type="button"
                            onClick={async () => {
                              await adminApi.updateOffer(o.id, { offer_status: "published" });
                              await loadAllAdminData();
                              notify("ok", "Offer published.");
                            }}
                            className="bg-emerald-600 px-2.5 py-1 font-mono text-[10px] uppercase text-white"
                          >
                            Publish
                          </button>
                        )}
                        {o.offer_status === "published" && (
                          <button
                            type="button"
                            onClick={async () => {
                              await adminApi.updateOffer(o.id, { offer_status: "paused" });
                              await loadAllAdminData();
                              notify("ok", "Offer paused.");
                            }}
                            className="border border-white/15 px-2.5 py-1 font-mono text-[10px] uppercase text-asrt-muted"
                          >
                            Pause
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={async () => {
                            await adminApi.updateOffer(o.id, { offer_status: "broken" });
                            await loadAllAdminData();
                            notify("ok", "Offer marked broken.");
                          }}
                          className="border border-red-500/35 px-2.5 py-1 font-mono text-[10px] uppercase text-red-300"
                        >
                          Mark Broken
                        </button>
                      </div>
                    </div>
                  ))}
                  {offers.length === 0 && (
                    <p className="text-xs text-asrt-muted">No retailer offers in this view.</p>
                  )}
                </div>
              </div>
            </div>
          )}

          {/* 6. AFFILIATE ANALYTICS & COMMISSIONS */}
          {tab === "analytics" && analytics && (
            <div className="space-y-8">
              <div className="border border-white/10 bg-black/40 p-4 text-xs text-asrt-muted">
                <AlertTriangle className="mr-1.5 inline h-4 w-4 text-amber-400" />
                {analytics.note}
              </div>

              <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                <div className="border border-white/10 bg-black/40 p-4">
                  <p className="font-mono text-[10px] uppercase text-asrt-muted">Product Views</p>
                  <p className="mt-1 font-display text-3xl font-bold text-white">
                    {analytics.totals.product_views}
                  </p>
                </div>
                <div className="border border-white/10 bg-black/40 p-4">
                  <p className="font-mono text-[10px] uppercase text-asrt-muted">
                    Outbound Clicks (Aff / Std)
                  </p>
                  <p className="mt-1 font-display text-3xl font-bold text-asrt-accent">
                    {analytics.totals.affiliate_clicks} / {analytics.totals.non_affiliate_clicks}
                  </p>
                </div>
                <div className="border border-white/10 bg-black/40 p-4">
                  <p className="font-mono text-[10px] uppercase text-asrt-muted">
                    Reported Conv / Confirmed Sales
                  </p>
                  <p className="mt-1 font-display text-3xl font-bold text-white">
                    {analytics.totals.reported_conversions} / {analytics.totals.confirmed_sales}
                  </p>
                </div>
                <div className="border border-white/10 bg-black/40 p-4">
                  <p className="font-mono text-[10px] uppercase text-asrt-muted">
                    Reported / Confirmed Paid Comm
                  </p>
                  <p className="mt-1 font-display text-2xl font-bold text-emerald-400">
                    {formatInr(analytics.totals.reported_commission_inr)} /{" "}
                    {formatInr(analytics.totals.confirmed_paid_commission_inr)}
                  </p>
                </div>
              </div>

              {/* Import Commission Reconciliation Report */}
              {retailers.length > 0 && (
                <form
                  onSubmit={async (e) => {
                    e.preventDefault();
                    const now = new Date();
                    const start = new Date(now.getTime() - 30 * 86400 * 1000);
                    await adminApi.createCommissionReport({
                      retailer_id: commRetailerId || retailers[0].id,
                      period_start: start.toISOString(),
                      period_end: now.toISOString(),
                      reported_conversions: Number(commReportedConv) || 0,
                      confirmed_sales: Number(commConfirmedSales) || 0,
                      reported_commission_inr: Number(commReportedInr) || 0,
                      confirmed_paid_commission_inr: Number(commConfirmedInr) || 0,
                      source_reference: commRef,
                    });
                    setCommRef("");
                    await loadAllAdminData();
                    notify("ok", "Commission reconciliation report recorded.");
                  }}
                  className="grid gap-3 border border-white/10 bg-black/40 p-5 sm:grid-cols-12"
                >
                  <p className="flex items-center gap-2 font-display text-xl font-bold uppercase text-white sm:col-span-12">
                    <FileSpreadsheet className="h-4 w-4 text-asrt-accent" />
                    <span>Import Retailer Commission Report</span>
                  </p>
                  <select
                    value={commRetailerId}
                    onChange={(e) => setCommRetailerId(e.target.value)}
                    className="border border-white/15 bg-black/70 px-3 py-2 text-xs text-white sm:col-span-3"
                  >
                    {retailers.map((r) => (
                      <option key={r.id} value={r.id}>
                        {r.name}
                      </option>
                    ))}
                  </select>
                  <input
                    type="number"
                    min={0}
                    value={commReportedConv}
                    onChange={(e) => setCommReportedConv(e.target.value)}
                    placeholder="Reported Conv"
                    className="border border-white/15 bg-black/50 px-3 py-2 text-xs text-white sm:col-span-2"
                  />
                  <input
                    type="number"
                    min={0}
                    value={commConfirmedSales}
                    onChange={(e) => setCommConfirmedSales(e.target.value)}
                    placeholder="Confirmed Sales"
                    className="border border-white/15 bg-black/50 px-3 py-2 text-xs text-white sm:col-span-2"
                  />
                  <input
                    type="number"
                    min={0}
                    value={commReportedInr}
                    onChange={(e) => setCommReportedInr(e.target.value)}
                    placeholder="Reported INR"
                    className="border border-white/15 bg-black/50 px-3 py-2 text-xs text-white sm:col-span-2"
                  />
                  <input
                    type="number"
                    min={0}
                    value={commConfirmedInr}
                    onChange={(e) => setCommConfirmedInr(e.target.value)}
                    placeholder="Paid INR"
                    className="border border-white/15 bg-black/50 px-3 py-2 text-xs text-white sm:col-span-2"
                  />
                  <button
                    type="submit"
                    className="bg-asrt-accent px-3 py-2 font-mono text-xs font-semibold uppercase text-white sm:col-span-1"
                  >
                    Save
                  </button>
                </form>
              )}

              {commissionReports.length > 0 && (
                <div className="space-y-1.5 text-xs">
                  <p className="font-mono text-[10px] uppercase text-asrt-muted">
                    Imported Commission Reports
                  </p>
                  {commissionReports.map((cr) => (
                    <div
                      key={cr.id}
                      className="flex flex-wrap justify-between border border-white/10 bg-black/40 px-3 py-2"
                    >
                      <span className="font-semibold text-white">{cr.retailer_name}</span>
                      <span className="font-mono text-asrt-muted">
                        Reported: {cr.reported_conversions} ({formatInr(cr.reported_commission_inr)})
                        · Confirmed: {cr.confirmed_sales} (
                        {formatInr(cr.confirmed_paid_commission_inr)})
                      </span>
                    </div>
                  ))}
                </div>
              )}
            </div>
          )}

          {/* 7. HOMEPAGE CMS & BANNER STUDIO */}
          {tab === "cms" && (
            <div className="space-y-6">
              <div>
                <h2 className="font-display text-2xl font-bold uppercase text-white">
                  Homepage CMS &amp; Banner Studio
                </h2>
                <p className="mt-1 text-xs text-asrt-muted">
                  Updates persist live to PostgreSQL/SQLite and record automatic PageVersion
                  snapshots.{" "}
                  <Link href="/" className="text-asrt-goldLight hover:underline">
                    View Live Homepage →
                  </Link>
                </p>
              </div>

              <SiteEditor onNotify={notify} />
              <HomepageBannerManager onNotify={notify} />
            </div>
          )}

          {/* EXTENDED FULL ADMIN MODULES */}
          {(tab === "directories" ||
            tab === "racing_news" ||
            tab === "email" ||
            tab === "media_enquiries" ||
            tab === "staff_system") && (
            <AdminExtendedModules section={tab} owner={owner} permissions={(adminUser.permissions || []).filter(grant =>
              adminUser.role === "admin" || (adminUser.role === "steward" ? ["racing:manage", "drivers:moderate"] :
              ["directories:manage", "news:manage", "media:manage"]).includes(grant))} onNotify={notify} />
          )}
        </div>
      </div>
    </div>
  );
}
