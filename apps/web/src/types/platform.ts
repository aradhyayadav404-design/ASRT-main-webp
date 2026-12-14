export interface SocialLinkItem {
  platform: string;
  label: string;
  url: string;
  is_configured?: boolean;
}

export interface BrandSettings {
  organization_name: string;
  full_name: string;
  tagline: string;
  background_color: string;
  surface_color: string;
  surface_elevated_color: string;
  accent_color: string;
  accent_hover_color: string;
  text_color: string;
  muted_text_color: string;
  heading_font: string;
  body_font: string;
  mono_font: string;
  logo_url: string;
  discord_invite_url: string;
  pit_shop_public_enabled?: boolean;
  copyright_text: string;
  social_links_json: SocialLinkItem[];
  public_contact_json: Record<string, string>;
  updated_at?: string;
}

export interface NavigationItem {
  id: string;
  location: string;
  label: string;
  href: string;
  sort_order: number;
  is_visible: boolean;
  open_in_new_tab: boolean;
}

export interface PageSection {
  id: string;
  section_key: string;
  section_type: string;
  title: string;
  sort_order: number;
  is_visible: boolean;
  content_json: Record<string, unknown>;
  style_json: Record<string, unknown>;
  animation_json: Record<string, unknown>;
  responsive_json: Record<string, unknown>;
}

export interface SitePage {
  id: string;
  slug: string;
  title: string;
  meta_description: string;
  status: string;
  published_at: string | null;
  sections: PageSection[];
}

export interface DriverSimulator {
  current_playing?: boolean | null;
  simulator: string;
  in_game_name: string | null;
  primary_class: string | null;
  verification_status:
    | "provider_verified"
    | "admin_verified"
    | "verified"
    | "self_declared"
    | "unavailable"
    | string;
  verification_source: string | null;
  ownership_detected?: boolean;
  lifetime_minutes?: number | null;
  recent_2w_minutes?: number | null;
  last_played_at?: string | null;
  last_synced_at?: string | null;
  activity_tags_json?: string[];
  sync_status?: string;
  last_sync_error?: string;
  stats_json: Record<string, unknown>;
}

export interface DriverCard {
  id: string;
  slug: string;
  racing_name: string;
  country_code: string;
  car_number: string | null;
  bio: string;
  approved_image_url: string;
  is_featured: boolean;
  featured_order: number;
  is_sim_shepherd: boolean;
  sim_shepherd_role: string | null;
  steam_verified: boolean;
  discord_linked: boolean;
  discord_user_id?: string | null;
  discord_username?: string | null;
  discord_server_member_verified?: boolean;
  simulators: DriverSimulator[];
}

export interface DirectoryCard {
  id: string;
  slug: string;
  name: string;
  tagline: string;
  logo_url: string;
  website_url: string | null;
  is_featured: boolean;
  category_label: string;
}

export interface NewsCard {
  id: string;
  slug: string;
  title: string;
  excerpt: string;
  category: string;
  cover_image_url: string;
  is_featured: boolean;
  published_at: string | null;
}

export const RACING_EVENT_ELIGIBILITY_LABELS = {
  driver: "Any signed-in driver",
  verified_member: "Verified ASRT members",
  sim_shepherd: "Verified Sim Shepherds",
} as const;

export type RacingEventEligibility = keyof typeof RACING_EVENT_ELIGIBILITY_LABELS;

export interface RacingEventCard {
  id: string;
  slug: string;
  title: string;
  championship_name: string | null;
  simulator: string;
  track_name: string;
  car_class: string;
  status: string;
  eligibility: RacingEventEligibility;
  is_featured: boolean;
  starts_at: string | null;
}

export interface RecentResultHighlight {
  event_id: string;
  event_slug: string;
  event_title: string;
  simulator: string;
  winner_racing_name: string;
  position: number;
  points_awarded: number;
  completed_at: string | null;
}

export interface PitStopDealCard {
  id: string;
  slug: string;
  title: string;
  category: string;
  brand: string;
  retailer_name: string;
  price_inr: number;
  mrp_inr: number | null;
  availability_status: string;
  product_url: string;
  image_url: string;
  source_type: string;
  last_checked_at: string;
  is_stale: boolean;
}

export interface VerifiedPlatformStats {
  verified_active_members?: number;
  published_drivers: number;
  published_sim_shepherds: number;
  active_events: number;
  published_partners: number;
  published_collaborators: number;
  published_sponsors: number;
  published_news: number;
  published_pit_stop_deals: number;
  pit_shop_has_current_offers?: boolean;
}

export interface HomePagePayload {
  brand: BrandSettings;
  navigation: NavigationItem[];
  page: SitePage;
  featured_drivers: DriverCard[];
  featured_sim_shepherds: DriverCard[];
  sim_shepherds_count: number;
  featured_partners: DirectoryCard[];
  featured_collaborators: DirectoryCard[];
  featured_sponsors: DirectoryCard[];
  latest_news: NewsCard[];
  upcoming_events: RacingEventCard[];
  recent_verified_results: RecentResultHighlight[];
  featured_pit_stop_deals: PitStopDealCard[];
  verified_stats: VerifiedPlatformStats;
}
