import { PUBLIC_API_BASE } from "@/lib/api";

export interface PitStopOfferItem {
  id: string;
  retailer_id: string;
  retailer_slug: string;
  retailer_name: string;
  retailer_country: string;
  retailer_title: string;
  price_inr: number | null;
  retailer_domain: string;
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
  category_label: string;
  description: string;
  image_url: string;
  min_price_inr: number | null;
  max_price_inr: number | null;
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
  category_label: string;
  description: string;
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

export function formatInr(amount: number | null): string {
  if (amount === null) return "Check retailer";
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 0,
  }).format(amount);
}

async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${PUBLIC_API_BASE}${path}`, { credentials: "include", cache: "no-store", ...init });
  const text = await res.text();
  const data = text ? JSON.parse(text) : {};
  if (!res.ok) {
    const detail = data?.detail;
    const msg =
      typeof detail === "string"
        ? detail
        : detail && typeof detail === "object" && typeof detail.message === "string"
        ? detail.message
        : Array.isArray(detail) && detail[0]?.msg
        ? `${detail[0].loc?.at(-1)} — ${detail[0].msg}`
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

export type ShopCategory = { key: string; label: string; note: string; is_enabled: boolean };
export type ShopProduct = Pick<PitStopProductCard,
  "id" | "slug" | "brand" | "name" | "model" | "variant" | "description" | "category" |
  "image_url" | "is_test_data" | "sponsored_label" | "offer_count"
> & { is_published: boolean };
export type ShopOffer = Omit<PitStopOfferItem, "price_inr"> & {
  price_inr: number;
  retailer_product_url: string;
  affiliate_url: string;
  offer_status: string;
};

const save = (path: string, method: "PATCH" | "PUT", fields: Record<string, unknown>) =>
  fetchJson(`/admin/pit-stop/${path}`, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(fields),
  });

export const shopAdmin = {
  categories: () => fetchJson<ShopCategory[]>("/admin/pit-stop/categories"),
  products: (q: string, offset: number) =>
    fetchJson<ShopProduct[]>(`/admin/pit-stop/products?q=${encodeURIComponent(q)}&offset=${offset}`),
  offers: (product: string) => fetchJson<ShopOffer[]>(`/admin/pit-stop/offers?product_id=${encodeURIComponent(product)}`),
  saveCategory: (key: string, fields: Record<string, unknown>) => save(`categories/${encodeURIComponent(key)}`, "PUT", fields),
  saveProduct: (id: string, fields: Record<string, unknown>) => save(`products/${id}`, "PATCH", fields),
  saveOffer: (id: string, fields: Record<string, unknown>) => save(`offers/${id}`, "PATCH", fields),
};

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
    offset?: number;
  }) => {
    const qs = new URLSearchParams();
    if (params?.offset) qs.set("offset", String(params.offset));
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
      categories: ShopCategory[];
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
