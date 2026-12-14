import { PUBLIC_API_BASE } from "@/lib/api";
import type { RacingEventEligibility, SitePage } from "@/types/platform";

export async function adminRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${PUBLIC_API_BASE}${path}`, {
    credentials: "include",
    cache: "no-store",
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
  });
  const text = await res.text();
  let data;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    throw new Error(`Could not read the server response (${res.status}). Please retry.`);
  }
  if (!res.ok) {
    const detail = data.detail;
    throw new Error((Array.isArray(detail) ? detail.map(e => e.msg).join(" · ")
      : typeof detail === "string" ? detail : detail?.message) || `Admin request failed (${res.status})`);
  }
  return data as T;
}

export type AdminRacingEventStatus =
  | "draft"
  | "scheduled"
  | "upcoming"
  | "registration_open"
  | "live"
  | "completed"
  | "cancelled";

export interface AdminRacingEventInput {
  title: string;
  simulator: "acc" | "lmu" | "iracing" | "ac" | "multi";
  track_name: string;
  championship_name: string | null;
  car_class: string;
  max_entries: number | null;
  briefing_markdown: string;
  status: AdminRacingEventStatus;
  eligibility: RacingEventEligibility;
  registration_opens_at: string | null;
  registration_closes_at: string | null;
  starts_at: string | null;
  ends_at: string | null;
  is_featured: boolean;
}

export interface AdminRacingEvent extends AdminRacingEventInput {
  id: string;
  slug: string;
  effective_status: AdminRacingEventStatus;
  entries_count: number;
  results_count: number;
}

export interface AdminRacingEventEntry {
  id: string;
  racing_name: string;
  status: string;
  car_number: string | null;
  car_model: string | null;
  team_name: string | null;
  created_at: string;
}

export interface AdminRetailerItem {
  id: string;
  slug: string;
  name: string;
  logo_url: string;
  website_url: string;
  contact_email: string;
  country_code: string;
  affiliate_program_name: string;
  affiliate_status: "prospect" | "pending" | "approved" | "paused";
  is_active: boolean;
  is_test_data: boolean;
  disclosure_text: string;
  notes: string;
  offer_count: number;
  created_at: string;
  integration: {
    id: string;
    adapter_type: string;
    feed_url: string;
    has_credentials: boolean;
    field_mapping: Record<string, string>;
    affiliate_url_template: string;
    affiliate_params: Record<string, string>;
    sync_interval_minutes: number;
    is_enabled: boolean;
    last_synced_at: string | null;
    last_sync_status: string;
    last_sync_error: string;
  } | null;
}

export interface AdminMatchingReviewItem {
  id: string;
  status: string;
  confidence_score: number;
  match_reason: string;
  created_at: string;
  offer: {
    id: string;
    retailer_name: string;
    retailer_title: string;
    brand_raw: string;
    model_code: string;
    variant_raw: string;
    price_inr: number;
    availability_status: string;
  } | null;
  suggested_product: {
    id: string;
    slug: string;
    brand: string;
    name: string;
    model: string;
    variant: string;
  } | null;
}

export interface AdminAnalyticsPayload {
  note: string;
  totals: {
    product_views: number;
    offer_views: number;
    affiliate_clicks: number;
    non_affiliate_clicks: number;
    reported_conversions: number;
    confirmed_sales: number;
    reported_commission_inr: number;
    confirmed_paid_commission_inr: number;
  };
  by_retailer: {
    retailer_id: string;
    retailer_name: string;
    affiliate_status: string;
    is_active: boolean;
    offer_views: number;
    affiliate_clicks: number;
    non_affiliate_clicks: number;
    reported_conversions: number;
    confirmed_sales: number;
    reported_commission_inr: number;
    confirmed_paid_commission_inr: number;
  }[];
}

export interface HomepageBannerConfig {
  media_id: string | null;
  image_url: string;
  original_filename: string;
  width: number;
  height: number;
  size_bytes: number;
  focal_x: number;
  focal_y: number;
  zoom: number;
  overlay_opacity: number;
  alt_text: string;
  uploaded_at?: string;
  updated_at?: string;
  published_at?: string;
}

export interface HomepageBannerState {
  section_id: string;
  draft: HomepageBannerConfig | null;
  published: HomepageBannerConfig | null;
  previous_published: HomepageBannerConfig | null;
  has_unpublished_changes: boolean;
  can_rollback: boolean;
  constraints: {
    allowed_mime_types: string[];
    max_size_bytes: number;
    min_width: number;
    min_height: number;
    max_width: number;
    max_height: number;
  };
}

export interface AdminSocialReportItem {
  id: string;
  category: string;
  details: string;
  status: string;
  has_reported_message: boolean;
  message_id: string | null;
  reporter: { driver_id: string; racing_name: string };
  reported: { driver_id: string; user_id: string | null; racing_name: string };
  resolution_notes: string;
  created_at: string;
}

export const adminApi = {
  ownerLogin: (email: string, password: string) =>
    adminRequest<{ access_token: string; role: string; display_name: string }>("/auth/owner/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  createLocalDevOwnerSession: () =>
    adminRequest<{
      authenticated: boolean;
      simulated_local_owner: boolean;
      warning: string;
      role: string;
      display_name: string;
    }>("/auth/dev/simulated-owner-session", { method: "POST" }),

  // Audit & Drivers
  listAuditLogs: () =>
    adminRequest<
      {
        id: string;
        actor_user_id: string | null;
        action: string;
        resource_type: string;
        resource_id: string | null;
        metadata: Record<string, unknown>;
        created_at: string;
      }[]
    >("/admin/audit-logs"),
  listDrivers: () => adminRequest<Record<string, unknown>[]>("/admin/drivers"),
  reviewDriver: (driverId: string, payload: Record<string, unknown>) =>
    adminRequest<Record<string, unknown>>(`/admin/drivers/${driverId}/review`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  listDriverSyncJobs: () =>
    adminRequest<
      {
        id: string;
        driver_id: string;
        driver_racing_name: string;
        provider: string;
        triggered_by: string;
        status: string;
        games_detected: number;
        error_message: string;
        created_at: string;
      }[]
    >("/admin/drivers/sync-jobs"),
  reviewDriverSimulator: (
    driverId: string,
    simulator: string,
    verification_status: "admin_verified" | "unverified" | "self_declared",
    notes = ""
  ) =>
    adminRequest<Record<string, unknown>>(
      `/admin/drivers/${driverId}/simulators/${encodeURIComponent(simulator)}/review`,
      {
        method: "PATCH",
        body: JSON.stringify({ verification_status, notes }),
      }
    ),
  listTeamRequests: () => adminRequest<Record<string, unknown>[]>("/admin/team-requests"),
  decideTeamRequest: (requestId: string, status: "approved" | "rejected", review_notes = "") =>
    adminRequest<Record<string, unknown>>(`/admin/team-requests/${requestId}`, {
      method: "PATCH",
      body: JSON.stringify({ status, review_notes }),
    }),

  // Social Moderation
  listSocialReports: () => adminRequest<AdminSocialReportItem[]>("/admin/social/reports"),
  inspectReportedMessage: (reportId: string) =>
    adminRequest<{
      report_id: string;
      message_id: string;
      body: string;
      is_deleted: boolean;
      created_at: string;
      audit_notice: string;
    }>(`/admin/social/reports/${reportId}/reported-message`),
  decideSocialReport: (
    reportId: string,
    status: "under_review" | "resolved" | "dismissed",
    resolution_notes: string
  ) =>
    adminRequest<{ id: string; status: string }>(`/admin/social/reports/${reportId}`, {
      method: "PATCH",
      body: JSON.stringify({ status, resolution_notes }),
    }),
  suspendUser: (userId: string, reason: string) =>
    adminRequest<{ user_id: string; is_active: boolean }>(`/admin/users/${userId}/suspend`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  reactivateUser: (userId: string) =>
    adminRequest<{ user_id: string; is_active: boolean }>(`/admin/users/${userId}/reactivate`, {
      method: "POST",
    }),

  // Pit Stop Retailers, Feeds, Matching, Offers & Analytics
  listProspects: () =>
    adminRequest<{
      label: string;
      prospects: { slug: string; name: string; country_code: string; affiliate_status: string }[];
    }>("/admin/pit-stop/prospects"),
  listRetailers: () => adminRequest<AdminRetailerItem[]>("/admin/pit-stop/retailers"),
  createRetailer: (payload: Record<string, unknown>) =>
    adminRequest<AdminRetailerItem>("/admin/pit-stop/retailers", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateRetailer: (retailerId: string, payload: Record<string, unknown>) =>
    adminRequest<AdminRetailerItem>(`/admin/pit-stop/retailers/${retailerId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  upsertIntegration: (retailerId: string, payload: Record<string, unknown>) =>
    adminRequest<AdminRetailerItem>(`/admin/pit-stop/retailers/${retailerId}/integration`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  testFeed: (retailerId: string, payload: Record<string, unknown>) =>
    adminRequest<{ valid: boolean; item_count: number; sample: Record<string, unknown>[] }>(
      `/admin/pit-stop/retailers/${retailerId}/test-feed`,
      { method: "POST", body: JSON.stringify(payload) }
    ),
  previewImport: (retailerId: string, payload: Record<string, unknown>) =>
    adminRequest<{
      dry_run: boolean;
      item_count: number;
      items: {
        external_product_id: string;
        retailer_title: string;
        price_inr: number;
        decision: string;
        confidence: number;
        reason: string;
        matched_canonical_product: { id: string; slug: string; name: string } | null;
        is_affiliate_approved: boolean;
      }[];
    }>(`/admin/pit-stop/retailers/${retailerId}/preview-import`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  executeImport: (retailerId: string, payload: Record<string, unknown>) =>
    adminRequest<{
      job_id: string;
      status: string;
      items_processed: number;
      offers_created: number;
      offers_updated: number;
      queued_for_review: number;
    }>(`/admin/pit-stop/retailers/${retailerId}/import`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listImportJobs: () =>
    adminRequest<
      {
        id: string;
        retailer_name: string;
        adapter_type: string;
        status: string;
        items_processed: number;
        offers_created: number;
        offers_updated: number;
        queued_for_review: number;
        completed_at: string | null;
      }[]
    >("/admin/pit-stop/import-jobs"),
  listMatchingReviews: (status = "pending") =>
    adminRequest<AdminMatchingReviewItem[]>(`/admin/pit-stop/matching-reviews?status=${status}`),
  decideMatchingReview: (
    reviewId: string,
    decision: "approved_merge" | "created_new" | "rejected",
    publish_offer = true
  ) =>
    adminRequest<Record<string, unknown>>(`/admin/pit-stop/matching-reviews/${reviewId}/decide`, {
      method: "POST",
      body: JSON.stringify({ decision, publish_offer }),
    }),
  listOffers: (staleOnly = false) =>
    adminRequest<
      {
        id: string;
        retailer_name: string;
        retailer_active: boolean;
        canonical_product_name: string | null;
        canonical_product_slug: string | null;
        retailer_title: string;
        price_inr: number;
        availability_status: string;
        offer_status: string;
        is_affiliate_approved: boolean;
        is_stale: boolean;
        is_test_data: boolean;
        last_synced_at: string;
      }[]
    >(`/admin/pit-stop/offers${staleOnly ? "?stale_only=true" : ""}`),
  updateOffer: (offerId: string, payload: Record<string, unknown>) =>
    adminRequest<Record<string, unknown>>(`/admin/pit-stop/offers/${offerId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  listCanonicalProducts: () =>
    adminRequest<
      {
        id: string;
        slug: string;
        brand: string;
        name: string;
        model: string;
        variant: string;
        category: string;
        is_published: boolean;
        is_test_data: boolean;
        sponsored_label: string;
        view_count: number;
        offer_count: number;
      }[]
    >("/admin/pit-stop/products"),
  updateCanonicalProduct: (productId: string, payload: Record<string, unknown>) =>
    adminRequest<Record<string, unknown>>(`/admin/pit-stop/products/${productId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  getAnalytics: () => adminRequest<AdminAnalyticsPayload>("/admin/pit-stop/analytics"),
  listCommissionReports: () =>
    adminRequest<
      {
        id: string;
        retailer_name: string;
        period_start: string;
        period_end: string;
        reported_conversions: number;
        confirmed_sales: number;
        reported_commission_inr: number;
        confirmed_paid_commission_inr: number;
        source_reference: string;
      }[]
    >("/admin/pit-stop/commission-reports"),
  createCommissionReport: (payload: Record<string, unknown>) =>
    adminRequest<{ id: string; status: string }>("/admin/pit-stop/commission-reports", {
      method: "POST",
      body: JSON.stringify(payload),
    }),

  // Homepage CMS Quick Controls
  getHomePageCms: () => adminRequest<Record<string, unknown>>("/public/home"),
  getHomepageEditorData: () => adminRequest<SitePage>("/cms/admin/pages/home/preview"),
  updateBrandSettings: (payload: Record<string, unknown>) =>
    adminRequest<Record<string, unknown>>("/cms/admin/brand", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  updateCmsSection: (sectionId: string, payload: Record<string, unknown>) =>
    adminRequest<Record<string, unknown>>(`/cms/admin/sections/${sectionId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  reorderCmsSections: (slug: string, items: { section_id: string; sort_order: number }[]) =>
    adminRequest<Record<string, unknown>[]>(`/cms/admin/pages/${slug}/sections/reorder`, {
      method: "PUT",
      body: JSON.stringify({ items }),
    }),
  listPageVersions: (slug: string) =>
    adminRequest<{ id: string; version_number: number; change_summary: string; created_at: string }[]>(
      `/admin/cms/pages/${slug}/versions`
    ),
  rollbackPageVersion: (slug: string, versionNumber: number) =>
    adminRequest<{ status: string }>(`/admin/cms/pages/${slug}/rollback/${versionNumber}`, {
      method: "POST",
    }),

  // Independent Directories (Partners, Collaborators, Sponsors)
  listDirectory: (kind: "partners" | "collaborators" | "sponsors") =>
    adminRequest<Record<string, unknown>[]>(`/admin/${kind}`),
  createDirectory: (
    kind: "partners" | "collaborators" | "sponsors",
    payload: Record<string, unknown>
  ) =>
    adminRequest<Record<string, unknown>>(`/admin/${kind}`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateDirectory: (
    kind: "partners" | "collaborators" | "sponsors",
    id: string,
    payload: Record<string, unknown>
  ) =>
    adminRequest<Record<string, unknown>>(`/admin/${kind}/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteDirectory: (kind: "partners" | "collaborators" | "sponsors", id: string) =>
    adminRequest<{ status: string }>(`/admin/${kind}/${id}`, { method: "DELETE" }),

  // Racing & Newsroom
  listRacingEvents: () => adminRequest<AdminRacingEvent[]>("/admin/racing/events"),
  listRacingEventEntries: (id: string, signal: AbortSignal) =>
    adminRequest<AdminRacingEventEntry[]>(`/admin/racing/events/${encodeURIComponent(id)}/entries`, { signal }),
  confirmRacingEventEntry: (eventId: string, entryId: string) =>
    adminRequest<{ id: string; status: "confirmed" }>(
      `/admin/racing/events/${encodeURIComponent(eventId)}/entries/${encodeURIComponent(entryId)}/confirm`,
      { method: "POST" },
    ),
  remindRacingEventDrivers: (eventId: string) =>
    adminRequest<{ notified_count: number }>(
      `/admin/racing/events/${encodeURIComponent(eventId)}/reminders`,
      { method: "POST" },
    ),
  createRacingEvent: (payload: AdminRacingEventInput) =>
    adminRequest<Pick<AdminRacingEvent, "id" | "slug" | "status" | "effective_status">>("/admin/racing/events", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateRacingEvent: (id: string, payload: Partial<AdminRacingEventInput>) =>
    adminRequest<Pick<AdminRacingEvent, "id" | "status" | "effective_status">>(`/admin/racing/events/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  listNews: () => adminRequest<Record<string, unknown>[]>("/admin/news"),
  createNews: (payload: Record<string, unknown>) =>
    adminRequest<Record<string, unknown>>("/admin/news", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateNews: (id: string, payload: Record<string, unknown>) =>
    adminRequest<Record<string, unknown>>(`/admin/news/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteNews: (id: string) =>
    adminRequest<{ status: string }>(`/admin/news/${id}`, { method: "DELETE" }),

  // Contact Enquiries & Media Library
  listEnquiries: () => adminRequest<Record<string, unknown>[]>("/admin/enquiries"),
  updateEnquiryStatus: (id: string, status: string) =>
    adminRequest<Record<string, unknown>>(`/admin/enquiries/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
  listMedia: () => adminRequest<Record<string, unknown>[]>("/admin/media"),
  uploadMedia: async (file: File, folder = "cms", altText = "") => {
    const fd = new FormData();
    fd.append("file", file);
    const res = await fetch(
      `${PUBLIC_API_BASE}/admin/media/upload?folder=${encodeURIComponent(folder)}&alt_text=${encodeURIComponent(altText)}`,
      { method: "POST", credentials: "include", body: fd }
    );
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Media upload failed.");
    return data as { id: string; public_url: string; original_filename: string };
  },

  // Dual-Sender Email System
  listEmailSenders: () =>
    adminRequest<{
      deliverability_note: string;
      senders: {
        id: string;
        sender_key: "pit_shop" | "community_events";
        display_name: string;
        from_email: string;
        reply_to_email: string;
        provider_type: string;
        smtp_host: string;
        smtp_port: number;
        smtp_username: string;
        has_smtp_password: boolean;
        use_tls: boolean;
        is_verified: boolean;
        is_active: boolean;
        last_test_status: string;
        last_test_error: string;
      }[];
    }>("/admin/email/senders"),
  updateEmailSender: (senderKey: "pit_shop" | "community_events", payload: Record<string, unknown>) =>
    adminRequest<Record<string, unknown>>(`/admin/email/senders/${senderKey}`, {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  testEmailSender: (senderKey: "pit_shop" | "community_events", to_email: string) =>
    adminRequest<{ success: boolean; error: string; is_verified: boolean }>(
      `/admin/email/senders/${senderKey}/test`,
      { method: "POST", body: JSON.stringify({ to_email }) }
    ),
  listEmailSubscribers: () =>
    adminRequest<{
      counts: {
        total: number;
        verified_active: number;
        pit_shop_verified: number;
        community_verified: number;
      };
      subscribers: Record<string, unknown>[];
    }>("/admin/email/subscribers"),
  listEmailCampaigns: () => adminRequest<Record<string, unknown>[]>("/admin/email/campaigns"),
  createEmailCampaign: (payload: Record<string, unknown>) =>
    adminRequest<{ id: string; status: string }>("/admin/email/campaigns", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  approveEmailCampaign: (id: string) =>
    adminRequest<{ id: string; status: string }>(`/admin/email/campaigns/${id}/approve`, {
      method: "POST",
    }),
  sendEmailCampaign: (id: string) =>
    adminRequest<{ id: string; status: string; sent_count: number; failed_count: number }>(
      `/admin/email/campaigns/${id}/send`,
      { method: "POST" }
    ),

  // Staff, ARC Integrations & System Health
  listStaff: () =>
    adminRequest<{
      available_permissions: string[];
      staff: {
        id: string;
        email: string | null;
        display_name: string;
        role: string;
        permissions: string[];
        is_active: boolean;
      }[];
    }>("/admin/staff"),
  inviteStaff: (payload: Record<string, unknown>) =>
    adminRequest<{ id: string; role: string }>("/admin/staff/invite", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  updateStaff: (userId: string, payload: Record<string, unknown>) =>
    adminRequest<Record<string, unknown>>(`/admin/staff/${userId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  getSystemHealth: () => adminRequest<Record<string, unknown>>("/admin/system/health"),
  createArcServiceToken: (name: string, scopes: string[]) =>
    adminRequest<{ id: string; raw_token: string; token_prefix: string }>(
      "/integrations/admin/service-tokens",
      { method: "POST", body: JSON.stringify({ name, service_type: "arc_bot", scopes }) }
    ),
  createWebhook: (name: string, target_url: string, subscribed_events: string[]) =>
    adminRequest<{ id: string; signing_secret: string }>("/integrations/admin/webhooks", {
      method: "POST",
      body: JSON.stringify({ name, target_url, subscribed_events }),
    }),

  // Official ASRT Discord Bot, Invite Validation & Role Mappings
  getDiscordIntegrationStatus: () =>
    adminRequest<{
      application_id_configured: boolean;
      oauth_configured: boolean;
      bot_token_configured: boolean;
      guild_id_configured: boolean;
      guild_id: string;
      bot_ready_for_live_verification: boolean;
      canonical_invite_url: string;
      state: {
        status: string;
        guild_name: string;
        bot_username: string;
        bot_top_role_position: number;
        last_verified_at: string | null;
        last_sync_at: string | null;
        last_error: string;
        consecutive_failures: number;
      };
      role_mappings: {
        id: string;
        role_key: string;
        display_name: string;
        discord_role_id: string;
        assignment_mode: "automatic" | "approval_required" | "staff_only";
        auto_assign_on_verify: boolean;
        description: string;
        is_active: boolean;
      }[];
    }>("/integrations/admin/discord/status"),
  testDiscordConnection: () =>
    adminRequest<Record<string, unknown>>("/integrations/admin/discord/test-connection", {
      method: "POST",
    }),
  checkDiscordInvite: (invite_url?: string) =>
    adminRequest<{
      url: string;
      format_valid: boolean;
      reachable: boolean;
      valid: boolean;
      guild_name: string | null;
      expires_at: string | null;
      expiry_status: string;
      message: string;
    }>("/integrations/admin/discord/check-invite", {
      method: "POST",
      body: JSON.stringify({ invite_url: invite_url || "" }),
    }),
  updateDiscordRoleMapping: (roleId: string, payload: Record<string, unknown>) =>
    adminRequest<Record<string, unknown>>(`/integrations/admin/discord/roles/${roleId}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  resyncAllDiscordMembers: () =>
    adminRequest<{ processed: number; results: Record<string, unknown>[] }>(
      "/integrations/admin/discord/resync-all",
      { method: "POST" }
    ),
  syncSimShepherdsFromDiscord: () =>
    adminRequest<{
      status: string;
      synced_at: string;
      checked: number;
      promoted: number;
      removed: number;
      unchanged: number;
      errors: number;
      message: string;
    }>("/integrations/admin/discord/sync-sim-shepherds", { method: "POST" }),

  // Owner-Managed Homepage Banner Studio
  getHomepageBanner: () =>
    adminRequest<HomepageBannerState>("/admin/homepage-banner"),
  uploadHomepageBanner: async (file: File): Promise<HomepageBannerState> => {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch(`${PUBLIC_API_BASE}/admin/homepage-banner/upload`, {
      method: "POST",
      credentials: "include",
      body: form,
    });
    const text = await res.text();
    const data = text ? JSON.parse(text) : {};
    if (!res.ok) {
      throw new Error(data.detail || `Banner upload failed (${res.status})`);
    }
    return data as HomepageBannerState;
  },
  updateHomepageBannerDraft: (payload: {
    focal_x?: number;
    focal_y?: number;
    zoom?: number;
    overlay_opacity?: number;
    alt_text?: string;
  }) =>
    adminRequest<HomepageBannerState>("/admin/homepage-banner/draft", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  publishHomepageBanner: () =>
    adminRequest<HomepageBannerState>("/admin/homepage-banner/publish", {
      method: "POST",
    }),
  unpublishHomepageBanner: () =>
    adminRequest<HomepageBannerState>("/admin/homepage-banner/unpublish", {
      method: "POST",
    }),
  rollbackHomepageBanner: () =>
    adminRequest<HomepageBannerState>("/admin/homepage-banner/rollback", {
      method: "POST",
    }),
};
