import { PUBLIC_API_BASE } from "@/lib/api";
import type { DriverCard, DriverSimulator, RacingEventCard } from "@/types/platform";

export interface AuthSessionResponse {
  authenticated: boolean;
  access_state?: "guest" | "steam_only" | "verified_member";
  can_preview_directory?: boolean;
  membership_expires_at?: string | null;
  discord_verification_stale?: boolean;
  discord_invite_url?: string;
  pit_shop_public_enabled?: boolean;
  user: {
    id: string;
    display_name: string;
    role: string;
    permissions?: string[];
    last_login_at: string | null;
  } | null;
  driver: {
    id: string;
    slug: string;
    racing_name: string;
    onboarding_status: string;
    onboarding_step: number;
    approval_status: string;
    steam_verified: boolean;
    steam_import_source: string;
    discord_linked?: boolean;
    discord_username?: string | null;
    discord_server_member_verified?: boolean;
    is_public: boolean;
    is_sim_shepherd: boolean;
  } | null;
}

export interface AuthCapabilities {
  owner_login_enabled: boolean;
  steam_openid_configured: boolean;
  steam_web_api_configured: boolean;
  discord_oauth_configured: boolean;
  local_dev_auth_helpers_enabled?: boolean;
  ai_portrait_provider: string;
  arc_service_independent: boolean;
  notes: string[];
}

export interface AchievementEntry {
  title: string;
  simulator: string;
  year?: number | null;
  notes: string;
  verification_status: string;
}

export interface DriverProfileSelf {
  id: string;
  slug: string;
  racing_name: string;
  real_name: string | null;
  show_real_name_publicly: boolean;
  bio: string;
  country_code: string;
  show_country_publicly: boolean;
  car_number: string | null;
  onboarding_status: string;
  onboarding_step: number;
  experience_level: string;
  preferred_classes_json: string[];
  social_links_json: Record<string, string>;
  achievements_json: AchievementEntry[];
  is_public: boolean;
  show_stats_publicly: boolean;
  profile_display_consent: boolean;
  stats_display_consent: boolean;
  share_steam_with_members: boolean;
  share_discord_with_members: boolean;
  consent_recorded_at: string | null;
  approval_status: string;
  approval_notes: string;
  approved_at: string | null;
  is_featured: boolean;
  is_sim_shepherd: boolean;
  sim_shepherd_role: string | null;
  steam_id_64: string | null;
  steam_verified_at: string | null;
  steam_profile_url: string | null;
  steam_display_name: string;
  steam_avatar_url: string;
  steam_profile_imported_at: string | null;
  steam_import_source: string;
  discord_user_id: string | null;
  discord_username: string | null;
  discord_linked_at: string | null;
  avatar_url: string;
  approved_portrait_url: string;
  created_at: string;
  updated_at: string;
}

export interface TeamMembershipReq {
  id: string;
  driver_id: string;
  team_name: string;
  requested_simulators_json: string[];
  preferred_role: string;
  motivation: string;
  status: string;
  review_notes: string;
  reviewed_at: string | null;
  created_at: string;
}

export interface DriverNotificationItem {
  id: string;
  category: string;
  title: string;
  message: string;
  link_href: string;
  is_read: boolean;
  read_at: string | null;
  created_at: string;
}

export interface DriverRegistrationItem {
  entry_id: string;
  event_id: string;
  event_slug: string;
  event_title: string;
  simulator: string;
  track_name: string;
  car_class: string;
  event_status: string;
  starts_at: string | null;
  car_number: string | null;
  car_model: string | null;
  team_name: string | null;
  entry_status: string;
}

export interface DriverRacingEvent extends RacingEventCard {
  registration_block_reason: string | null;
}

export interface RaceHistoryItem {
  result_id: string;
  event_id: string;
  event_title: string;
  simulator: string;
  track_name: string;
  position: number;
  laps_completed: number;
  points_awarded: number;
  status_flag: string;
  verified: boolean;
  date: string | null;
}

export interface DriverSyncJobItem {
  id: string;
  provider: string;
  triggered_by: string;
  status: string;
  games_detected: number;
  details: Record<string, unknown>;
  error_message: string;
  created_at: string;
}

export interface IRacingProviderStatus {
  provider: string;
  configured: boolean;
  status: string;
  message: string;
}

export interface SimulatorDirectoryCard {
  key: string;
  name: string;
  short_name: string;
  steam_appid: number | null;
  is_community_activity: boolean;
  parent_simulator: string | null;
  detection_note: string;
  eligible_driver_count: number;
}

export interface SimulatorDirectoriesPayload {
  total_public_drivers: number;
  iracing_provider_status: IRacingProviderStatus;
  directories: SimulatorDirectoryCard[];
}

export interface PublicDriverProfilePayload {
  access_expires_at?: string | null;
  driver: {
    id: string;
    slug: string;
    racing_name: string;
    real_name: string | null;
    country_code: string;
    car_number: string | null;
    bio: string;
    experience_level: string;
    preferred_classes: string[];
    approved_image_url: string;
    is_sim_shepherd: boolean;
    sim_shepherd_role: string | null;
    steam_verified: boolean;
    steam_profile_url: string | null;
    discord_linked: boolean;
    discord_user_id: string | null;
    discord_username: string | null;
    discord_server_member_verified: boolean;
    discord_profile_url: string | null;
    social_links: Record<string, string>;
    achievements: AchievementEntry[];
    asrt_member_since: string;
    asrt_participation: {
      hidden: boolean;
      registered_events_count: number;
      verified_results_count: number;
      recent_results: {
        event_title: string;
        simulator: string;
        track_name: string;
        position: number;
        points_awarded: number;
        date: string | null;
      }[];
    };
    simulators: {
      simulator: string;
      in_game_name: string | null;
      primary_class: string | null;
      verification_status: string;
      verification_source: string | null;
      ownership_detected: boolean;
      eligible_for_directory: boolean;
      current_playing: boolean | null;
      lifetime_minutes: number | null;
      recent_2w_minutes: number | null;
      last_played_at: string | null;
      last_synced_at: string | null;
      activity_tags: string[];
      sync_status: string;
      hours_hidden_by_privacy: boolean;
    }[];
  };
  relationship: {
    viewer_authenticated: boolean;
    status: "anonymous" | "self" | "friends" | "pending_outgoing" | "pending_incoming" | "blocked" | "none" | "unavailable";
    friendship_id: string | null;
    can_message: boolean;
  };
}

export interface SocialDriverSummary {
  driver_id: string;
  slug: string;
  racing_name: string;
  avatar_url: string;
  is_sim_shepherd: boolean;
  steam_verified: boolean;
  discord_linked: boolean;
  discord_username: string | null;
}

export interface FriendsOverviewPayload {
  accepted: {
    friendship_id: string;
    status: string;
    created_at: string;
    responded_at: string | null;
    driver: SocialDriverSummary;
  }[];
  incoming: {
    friendship_id: string;
    status: string;
    created_at: string;
    responded_at: string | null;
    driver: SocialDriverSummary;
  }[];
  outgoing: {
    friendship_id: string;
    status: string;
    created_at: string;
    responded_at: string | null;
    driver: SocialDriverSummary;
  }[];
  blocked: {
    block_id: string;
    blocked_at: string;
    reason: string;
    driver: SocialDriverSummary;
  }[];
  counts: {
    friends: number;
    incoming: number;
    outgoing: number;
    blocked: number;
  };
}

export interface ConversationItem {
  conversation_id: string;
  other_driver: SocialDriverSummary;
  can_send: boolean;
  is_blocked: boolean;
  unread_count: number;
  last_message_at: string | null;
  last_message_preview: string;
}

export interface DirectMessageItem {
  read?: boolean;
  id: string;
  conversation_id: string;
  sender_driver_id: string;
  is_mine: boolean;
  body: string;
  is_deleted: boolean;
  is_reported?: boolean;
  created_at: string;
}

export interface DriverDashboardPayload {
  profile: DriverProfileSelf;
  social_access: boolean;
  simulators: DriverSimulator[];
  sync_jobs?: DriverSyncJobItem[];
  iracing_status?: IRacingProviderStatus;
  discord_notify_enabled?: boolean;
  team_requests: TeamMembershipReq[];
  registrations: DriverRegistrationItem[];
  upcoming_events: DriverRacingEvent[];
  selected_event?: DriverRacingEvent | null;
  race_history: RaceHistoryItem[];
  notifications: DriverNotificationItem[];
  unread_notifications_count: number;
  connected_accounts: {
    steam: {
      connected: boolean;
      verified_ownership: boolean;
      verified_at: string | null;
      steam_id_64: string | null;
      steam_profile_url: string | null;
      steam_display_name: string;
      import_source: string;
      steam_web_api_configured: boolean;
    };
    discord: {
      connected: boolean;
      discord_user_id?: string | null;
      discord_username: string | null;
      discord_server_member_verified: boolean;
      membership_status: "not_connected" | "verification_required" | "verified" | "expired" | "revoked" | "unavailable" | "not_in_server";
      linked_at: string | null;
      verified_at: string | null;
      verification_expires_at: string | null;
      oauth_configured: boolean;
      membership_check_configured: boolean;
    };
  };
  security: {
    auth_method: string;
    password_stored_by_asrt: boolean;
    session_cookie_httponly: boolean;
    session_expiry_minutes: number;
    last_login_at: string | null;
  };
}

export function parseRaceEventId(value: string | null): string | null {
  return value && /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(value)
    ? value.toLowerCase()
    : null;
}

export function getDriverPortalEventUrl(eventId?: string | null): string {
  return eventId ? `/drivers/portal?tab=events&event=${encodeURIComponent(eventId)}` : "/drivers/portal";
}

export function getSteamLoginStartUrl(eventId?: string | null): string {
  const query = eventId ? `?event=${encodeURIComponent(eventId)}` : "";
  return `${PUBLIC_API_BASE}/auth/steam/login${query}`;
}

export function getDiscordLinkStartUrl(): string {
  return `${PUBLIC_API_BASE}/auth/discord/login`;
}

export function resolveApiMediaUrl(pathOrUrl: string): string {
  if (!pathOrUrl) return "";
  if (pathOrUrl.startsWith("http://") || pathOrUrl.startsWith("https://")) {
    return pathOrUrl;
  }
  if (pathOrUrl.startsWith("/api/v1/")) {
    const origin = PUBLIC_API_BASE.replace(/\/api\/v1\/?$/, "");
    return `${origin}${pathOrUrl}`;
  }
  return pathOrUrl;
}

async function apiRequest<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${PUBLIC_API_BASE}${path}`, {
    credentials: "include",
    cache: "no-store",
    ...init,
    headers: {
      ...(init?.body instanceof FormData ? {} : { "Content-Type": "application/json" }),
      ...(init?.headers || {}),
    },
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : {};
  if (!res.ok) {
    const detail = data?.detail;
    const msg =
      typeof detail === "string"
        ? detail
        : detail && typeof detail === "object" && typeof detail.message === "string"
        ? detail.message
        : `Request failed (${res.status})`;
    const err = new Error(msg) as Error & { status?: number; code?: string };
    err.status = res.status;
    if (detail && typeof detail === "object" && typeof detail.code === "string") {
      err.code = detail.code;
    }
    throw err;
  }
  return data as T;
}

export const driverApi = {
  getSession: () => apiRequest<AuthSessionResponse>("/auth/me"),
  getCapabilities: () => apiRequest<AuthCapabilities>("/auth/capabilities"),
  logout: () => apiRequest<{ status: string }>("/auth/logout", { method: "POST" }),
  createSimulatedLocalSession: (racing_name: string, steam_id_suffix = "990001") =>
    apiRequest<{
      authenticated: boolean;
      simulated_local_test: boolean;
      warning: string;
      onboarding_status: string;
    }>("/auth/dev/simulated-driver-session", {
      method: "POST",
      body: JSON.stringify({ racing_name, steam_id_suffix }),
    }),
  listPublicDrivers: (q?: string, simulator?: string, simShepherds = false, offset = 0) => {
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (simulator && simulator !== "all") {
      params.set("simulator", simulator);
    }
    if (simShepherds) params.set("sim_shepherds", "true");
    params.set("offset", String(offset));
    params.set("limit", "25");
    const qs = params.toString() ? `?${params.toString()}` : "";
    return apiRequest<DriverCard[]>(`/public/drivers${qs}`);
  },
  getSimulatorDirectories: () =>
    apiRequest<SimulatorDirectoriesPayload>("/public/drivers/directories"),
  getPublicDriverProfile: (slug: string) =>
    apiRequest<PublicDriverProfilePayload>(`/public/drivers/${encodeURIComponent(slug)}`),
  getDashboard: (eventId?: string | null) =>
    apiRequest<DriverDashboardPayload>(`/driver/dashboard${eventId ? `?event=${encodeURIComponent(eventId)}` : ""}`),
  syncSteamSimulators: () =>
    apiRequest<{
      job: DriverSyncJobItem;
      iracing_status: IRacingProviderStatus;
      simulators: DriverSimulator[];
    }>("/driver/simulators/sync", { method: "POST" }),
  toggleNoHesi: (enabled: boolean) =>
    apiRequest<{ simulator: string; no_hesi_enabled: boolean; note?: string }>(
      "/driver/simulators/no-hesi",
      { method: "PUT", body: JSON.stringify({ enabled }) }
    ),
  unlinkSteam: (clear_stored_playtime = true) =>
    apiRequest<{ status: string; message: string }>("/driver/providers/steam/unlink", {
      method: "POST",
      body: JSON.stringify({ clear_stored_playtime }),
    }),
  saveOnboarding: (payload: Record<string, unknown>) =>
    apiRequest<{
      status: string;
      onboarding_status: string;
      onboarding_step: number;
      profile: DriverProfileSelf;
    }>("/driver/onboarding", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  updateProfile: (payload: Record<string, unknown>) =>
    apiRequest<DriverProfileSelf>("/driver/profile", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  uploadAvatar: (file: File) => {
    const fd = new FormData();
    fd.append("file", file);
    return apiRequest<{ media_id: string; avatar_url: string; original_preserved: boolean }>(
      "/driver/avatar",
      { method: "POST", body: fd }
    );
  },
  upsertSimulator: (payload: {
    simulator: string;
    in_game_name?: string;
    primary_class?: string;
    experience_notes?: string;
  }) =>
    apiRequest<DriverSimulator>("/driver/simulators", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  deleteSimulator: (simulator: string) =>
    apiRequest<{ status: string }>(`/driver/simulators/${encodeURIComponent(simulator)}`, {
      method: "DELETE",
    }),
  updatePrivacy: (payload: Record<string, boolean>) =>
    apiRequest<DriverProfileSelf>("/driver/privacy", {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  unlinkDiscord: () =>
    apiRequest<{ status: string }>("/driver/connected-accounts/discord/unlink", {
      method: "POST",
    }),
  verifyOwnDiscordMembership: () =>
    apiRequest<{
      status: string;
      is_server_member: boolean;
      roles_assigned: string[];
      message: string;
    }>("/driver/connected-accounts/discord/verify-membership", {
      method: "POST",
    }),
  submitTeamRequest: (payload: {
    team_name: string;
    requested_simulators: string[];
    preferred_role: string;
    motivation: string;
  }) =>
    apiRequest<TeamMembershipReq>("/driver/team-requests", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  withdrawTeamRequest: (requestId: string) =>
    apiRequest<{ status: string }>(`/driver/team-requests/${requestId}/withdraw`, {
      method: "POST",
    }),
  registerEvent: (
    eventId: string,
    payload: { car_number?: string; car_model?: string; team_name?: string }
  ) =>
    apiRequest<{ entry_id: string; status: string }>(`/driver/events/${eventId}/register`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  withdrawEvent: (eventId: string) =>
    apiRequest<{ status: string }>(`/driver/events/${eventId}/register`, {
      method: "DELETE",
    }),
  markNotificationRead: (id: string) =>
    apiRequest<{ status: string }>(`/driver/notifications/${id}/read`, { method: "POST" }),
  markAllNotificationsRead: () =>
    apiRequest<{ status: string }>("/driver/notifications/read-all", { method: "POST" }),
  exportData: () => apiRequest<Record<string, unknown>>("/driver/export"),
  deleteAccount: (confirm_phrase: string) =>
    apiRequest<{ status: string; message: string }>("/driver/account/delete", {
      method: "POST",
      body: JSON.stringify({ confirm_phrase }),
    }),
};

export function getSocialWebSocketUrl(): string {
  const wsBase = PUBLIC_API_BASE.replace(/^http/, "ws");
  return `${wsBase}/social/ws`;
}

export function isSocialAccessDenied(error: unknown): boolean {
  const failure = error as { status?: number; code?: string } | null;
  return failure?.status === 401 || failure?.code === "discord_membership_required";
}

export const socialApi = {
  listFriends: () => apiRequest<FriendsOverviewPayload>("/social/friends"),
  sendFriendRequest: (targetDriverId: string) =>
    apiRequest<{ friendship_id: string; status: string }>(`/social/friends/request/${targetDriverId}`, {
      method: "POST",
    }),
  acceptFriendRequest: (friendshipId: string) =>
    apiRequest<{ friendship_id: string; status: string }>(`/social/friends/${friendshipId}/accept`, {
      method: "POST",
    }),
  declineFriendRequest: (friendshipId: string) =>
    apiRequest<{ friendship_id: string; status: string }>(`/social/friends/${friendshipId}/decline`, {
      method: "POST",
    }),
  cancelFriendRequest: (friendshipId: string) =>
    apiRequest<{ friendship_id: string; status: string }>(`/social/friends/${friendshipId}/cancel`, {
      method: "POST",
    }),
  removeFriend: (targetDriverId: string) =>
    apiRequest<{ status: string }>(`/social/friends/${targetDriverId}`, { method: "DELETE" }),
  blockDriver: (targetDriverId: string, reason = "") =>
    apiRequest<{ status: string }>(`/social/blocks/${targetDriverId}`, {
      method: "POST",
      body: JSON.stringify({ reason }),
    }),
  unblockDriver: (targetDriverId: string) =>
    apiRequest<{ status: string }>(`/social/blocks/${targetDriverId}`, { method: "DELETE" }),
  submitReport: (payload: {
    reported_driver_id: string;
    message_id?: string;
    category: "harassment" | "spam" | "impersonation" | "message_abuse" | "other";
    details: string;
  }) =>
    apiRequest<{ report_id: string; status: string; message: string }>("/social/reports", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  listConversations: () =>
    apiRequest<{ conversations: ConversationItem[]; total_unread: number }>("/social/conversations"),
  openConversationWith: (targetDriverId: string) =>
    apiRequest<{ conversation_id: string; pair_key: string }>(
      `/social/conversations/with/${targetDriverId}`,
      { method: "POST" }
    ),
  listMessages: (conversationId: string, markRead = true, beforeId?: string) =>
    apiRequest<{
      conversation_id: string;
      other_driver_id: string;
      messages: DirectMessageItem[];
      has_older: boolean;
    }>(`/social/conversations/${encodeURIComponent(conversationId)}/messages?mark_read=${markRead ? "true" : "false"}${beforeId ? `&before_id=${encodeURIComponent(beforeId)}` : ""}`),
  sendMessage: (conversationId: string, body: string) =>
    apiRequest<DirectMessageItem>(`/social/conversations/${conversationId}/messages`, {
      method: "POST",
      body: JSON.stringify({ body }),
    }),
  deleteMessage: (messageId: string) =>
    apiRequest<{ status: string }>(`/social/messages/${messageId}`, { method: "DELETE" }),
  updateDiscordPreferences: (discord_notify_enabled: boolean) =>
    apiRequest<{ discord_notify_enabled: boolean; note: string }>("/social/discord-preferences", {
      method: "PATCH",
      body: JSON.stringify({ discord_notify_enabled }),
    }),
};
