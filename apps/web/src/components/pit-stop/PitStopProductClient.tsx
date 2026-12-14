"use client";

import Link from "next/link";
import React, { useEffect, useState } from "react";
import {
  AlertTriangle,
  ArrowLeft,
  ExternalLink,
  Info,
  Store,
} from "lucide-react";

import { PitShopBrandMark } from "@/components/ui/PitShopBrandMark";
import { ProductHeader } from "./ProductHeader";
import {
  formatInr,
  marketplaceApi,
  resolveOfferRedirectUrl,
  type PitStopProductDetail,
} from "@/lib/marketplace-api";

export function PitStopProductClient({ slug }: { slug: string }) {
  const [product, setProduct] = useState<PitStopProductDetail | null>(null);
  const [disclosure, setDisclosure] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [isHidden, setIsHidden] = useState(false);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError(null);
    setIsHidden(false);
    setProduct(null);
    marketplaceApi
      .getProductDetail(slug)
      .then((res) => {
        if (!active) return;
        setProduct(res.product);
        setDisclosure(res.disclosure);
      })
      .catch((err) => {
        if (!active) return;
        const e = err as Error & { code?: string };
        if (e.code === "pit_shop_hidden") setIsHidden(true);
        setError(e.message || "Product not found.");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [slug]);

  if (loading) {
    return (
      <div className="min-h-screen bg-asrt-bg py-20 text-center font-mono text-xs uppercase tracking-widest text-asrt-muted">
        Loading Product Comparison...
      </div>
    );
  }

  if (error || !product) {
    return (
      <div className="min-h-screen bg-asrt-bg py-20">
        <div className="mx-auto max-w-2xl px-4 text-center">
          <div className="asrt-panel p-10">
            <h1 className="font-display text-4xl font-bold uppercase text-white">
              {isHidden ? "ASRT.co Pit Shop Temporarily Unavailable" : "Product Unavailable"}
            </h1>
            <p className="mt-3 text-sm text-asrt-muted">{error}</p>
            <Link
              href={isHidden ? "/" : "/pit-shop"}
              className="mt-6 inline-flex items-center gap-2 border border-white/20 px-5 py-2.5 font-mono text-xs uppercase text-white hover:border-asrt-accent"
            >
              <ArrowLeft className="h-4 w-4" />
              <span>{isHidden ? "Return to ASRT Home" : "Back to ASRT.co Pit Shop"}</span>
            </Link>
          </div>
        </div>
      </div>
    );
  }

  return (
    <div className="min-h-screen bg-asrt-bg py-12 lg:py-16">
      <div className="mx-auto max-w-6xl px-4 sm:px-6 lg:px-8">
        <div className="flex flex-wrap items-center justify-between gap-4">
          <Link
            href="/pit-shop"
            className="inline-flex items-center gap-2 font-mono text-xs uppercase tracking-wider text-asrt-muted hover:text-white"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span>Back to ASRT.co Pit Shop</span>
          </Link>
          <PitShopBrandMark size="nav" />
        </div>

        <ProductHeader product={product}>
          {disclosure && (
            <div className="mt-6 flex items-start gap-2.5 border border-white/10 bg-black/40 px-4 py-3 text-xs text-asrt-muted">
              <Info className="mt-0.5 h-4 w-4 shrink-0 text-asrt-accent" />
              <p>{disclosure}</p>
            </div>
          )}
        </ProductHeader>

        {/* Independent Retailer Offers Comparison Table */}
        <section className="mt-8">
          <h2 className="font-display text-3xl font-bold uppercase text-white">
            Compare Participating Indian Retailers
          </h2>
          <p className="mt-1 text-xs text-asrt-muted">
            Prices are sorted lowest first. Check final stock and shipping directly with the retailer.
          </p>

          <div className="mt-5 overflow-x-auto border border-white/10 bg-asrt-surface">
            <table className="w-full min-w-[680px] text-left text-sm">
              <thead className="border-b border-white/10 bg-black/50 font-mono text-[11px] uppercase tracking-wider text-asrt-muted">
                <tr>
                  <th className="px-5 py-3.5">Retailer</th>
                  <th className="px-5 py-3.5">Price (INR)</th>
                  <th className="px-5 py-3.5">Availability &amp; Shipping</th>
                  <th className="px-5 py-3.5">Last Synced</th>
                  <th className="px-5 py-3.5">Link Disclosure</th>
                  <th className="px-5 py-3.5 text-right">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-white/[0.06]">
                {product.offers.map((offer, idx) => (
                  <tr key={offer.id} className="hover:bg-white/[0.02]">
                    <td className="px-5 py-4">
                      <div className="flex items-center gap-2">
                        <Store className="h-4 w-4 text-asrt-accent" />
                        <div>
                          <p className="font-semibold text-white">
                            {offer.retailer_name}
                            {idx === 0 && !offer.is_stale && (
                              <span className="ml-2 border border-emerald-500/40 bg-emerald-500/10 px-1.5 py-0.5 font-mono text-[9px] uppercase text-emerald-300">
                                Best Price
                              </span>
                            )}
                          </p>
                          <p className="text-xs text-asrt-muted">{offer.retailer_title}</p>
                          <p className="text-xs text-asrt-muted">{offer.retailer_domain}</p>
                        </div>
                      </div>
                    </td>
                    <td className="px-5 py-4">
                      <p className="font-display text-2xl font-bold text-white">
                        {formatInr(offer.price_inr)}
                      </p>
                      {offer.mrp_inr && offer.price_inr !== null && offer.mrp_inr > offer.price_inr && (
                        <p className="font-mono text-[11px] text-asrt-muted line-through">
                          MRP {formatInr(offer.mrp_inr)}
                        </p>
                      )}
                    </td>
                    <td className="px-5 py-4">
                      <span className="inline-flex items-center gap-1 font-mono text-xs uppercase text-white">
                        {offer.availability_status.replaceAll("_", " ")}
                      </span>
                      {offer.shipping_info && (
                        <p className="mt-1 text-[11px] text-asrt-muted">{offer.shipping_info}</p>
                      )}
                    </td>
                    <td className="px-5 py-4 font-mono text-xs text-asrt-muted">
                      <span>{new Date(offer.last_synced_at).toLocaleString()}</span>
                      <p className="mt-1">{offer.source_type.replaceAll("_", " ")}</p>
                      {offer.is_stale && (
                        <span className="mt-1 flex items-center gap-1 text-[10px] text-amber-300">
                          <AlertTriangle className="h-3 w-3" />
                          Feed unavailable or over 14 days old
                        </span>
                      )}
                    </td>
                    <td className="px-5 py-4 font-mono text-[11px] text-asrt-muted">
                      {offer.link_disclosure}
                    </td>
                    <td className="px-5 py-4 text-right">
                      <a
                        href={resolveOfferRedirectUrl(offer.redirect_url)}
                        target="_blank"
                        rel="noopener noreferrer sponsored"
                        className="asrt-panel-chamfer inline-flex items-center gap-1.5 bg-asrt-accent px-4 py-2 font-mono text-xs font-semibold uppercase text-white hover:bg-asrt-accentHover"
                      >
                        <span>Visit Store</span>
                        <ExternalLink className="h-3.5 w-3.5" />
                      </a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>
  );
}
