import { PUBLIC_API_BASE } from "@/lib/api";

export interface PitStopOfferItem {
  id: string;
  retailer_id: string;
  retailer_slug: string;
  retailer_name: string;
  retailer_country: string;
  retailer_title: string;
  price_inr: number;
  mrp_inr: number | null;
  currency: string;
  availability_status: string;
  shipping_info?: string;
  is_affiliate_approved: boolean;
  link_disclosure: string;
  redirect_url: string;
  image_url: string;
  last_synced_at: string;
  is_stale: boolean;
  source_type: string;
}

export interface PitStopProductCard {
  id: string;
  slug: string;
  brand: string;
  name: string;
  model: string;
  variant: string;
  category: string;
  image_url: string;
  min_price_inr: number;
  max_price_inr: number;
  offer_count: number;
  retailers: string[];
  best_availability: string;
  has_stale_offer: boolean;
  sponsored_label: string;
  is_test_data: boolean;
  offers: PitStopOfferItem[];
}

export interface PitStopProductDetail {
  id: string;
  slug: string;
  brand: string;
  name: string;
  model: string;
  variant: string;
  category: string;
  specs: Record<string, unknown>;
  compatible_accessories: string[];
  image_url: string;
  view_count: number;
  sponsored_label: string;
  is_test_data: boolean;
  min_price_inr: number | null;
  offer_count: number;
  offers: PitStopOfferItem[];
}

export interface PublicRetailerItem {
  id: string;
  slug: string;
  name: string;
  country_code: string;
  website_url: string;
  affiliate_status: string;
  disclosure_text: string;
}

export function resolveOfferRedirectUrl(redirectPath: string): string {
  const origin = PUBLIC_API_BASE.replace(/\/api\/v1\/?$/, "");
  return `${origin}${redirectPath}`;
}

export function formatInr(amount: number): string {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 0,
  }).format(amount);
}

async function fetchJson<T>(path: string): Promise<T> {
  const res = await fetch(`${PUBLIC_API_BASE}${path}`, { credentials: "include" });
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

export const marketplaceApi = {
  getStatus: () =>
    fetchJson<{
      pit_shop_public_enabled: boolean;
      can_admin_preview: boolean;
      status: "published" | "hidden";
    }>("/public/pit-stop/status"),
  listProducts: (params?: {
    q?: string;
    category?: string;
    retailer?: string;
    brand?: string;
    minPriceInr?: number;
    maxPriceInr?: number;
    sort?: "price_asc" | "price_desc" | "availability";
    include_test?: boolean;
  }) => {
    const qs = new URLSearchParams();
    if (params?.q) qs.set("q", params.q);
    if (params?.category && params.category !== "all") qs.set("category", params.category);
    if (params?.retailer && params.retailer !== "all") qs.set("retailer", params.retailer);
    if (params?.brand) qs.set("brand", params.brand);
    if (params?.minPriceInr !== undefined) qs.set("min_price_inr", String(params.minPriceInr));
    if (params?.maxPriceInr !== undefined) qs.set("max_price_inr", String(params.maxPriceInr));
    if (params?.sort) qs.set("sort", params.sort);
    if (params?.include_test) qs.set("include_test", "true");
    const suffix = qs.toString() ? `?${qs.toString()}` : "";
    return fetchJson<{
      disclosure: string;
      admin_preview_hidden?: boolean;
      total: number;
      available_brands: string[];
      price_filter_available: boolean;
      products: PitStopProductCard[];
    }>(`/public/pit-stop/products${suffix}`);
  },
  getProductDetail: (slug: string, includeTest = false) =>
    fetchJson<{
      disclosure: string;
      admin_preview_hidden?: boolean;
      product: PitStopProductDetail;
    }>(
      `/public/pit-stop/products/${encodeURIComponent(slug)}${includeTest ? "?include_test=true" : ""}`
    ),
  listRetailers: (includeTest = false) =>
    fetchJson<PublicRetailerItem[]>(
      `/public/pit-stop/retailers${includeTest ? "?include_test=true" : ""}`
    ),
};
