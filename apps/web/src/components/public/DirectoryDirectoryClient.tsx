"use client";

import Link from "next/link";
import React, { useEffect, useState } from "react";
import { ArrowLeft, ArrowRight, ExternalLink, Handshake, ShieldCheck } from "lucide-react";

import { PUBLIC_API_BASE } from "@/lib/api";
import { resolveApiMediaUrl } from "@/lib/driver-api";
import type { DirectoryCard } from "@/types/platform";

interface DirectoryListConfig {
  kind: "partners" | "collaborators" | "sponsors";
  sector: string;
  eyebrow: string;
  title: string;
  description: string;
  emptyTitle: string;
  emptyCopy: string;
  enquiryType: "partnership" | "collaboration";
}

export function DirectoryListClient({ config }: { config: DirectoryListConfig }) {
  const [items, setItems] = useState<DirectoryCard[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetch(`${PUBLIC_API_BASE}/public/${config.kind}`)
      .then((r) => (r.ok ? r.json() : []))
      .then((data) => setItems(Array.isArray(data) ? data : []))
      .catch(() => setItems([]))
      .finally(() => setLoading(false));
  }, [config.kind]);

  return (
    <div className="min-h-screen bg-asrt-bg">
      <section className="relative overflow-hidden border-b border-white/[0.08] py-16 lg:py-20">
        <div aria-hidden="true" className="pointer-events-none absolute inset-0 bg-gold-radial" />
        <div
          aria-hidden="true"
          className="pointer-events-none absolute inset-0 bg-telemetry-grid opacity-20"
        />
        <div className="relative z-10 mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          <div className="mb-4 inline-flex items-center gap-3 font-mono text-[11px] uppercase tracking-[0.22em] text-asrt-muted">
            <span className="text-asrt-goldLight">{config.sector}</span>
            <span className="h-px w-6 bg-white/15" />
            <span>{config.eyebrow}</span>
          </div>
          <div className="flex flex-col gap-6 lg:flex-row lg:items-end lg:justify-between">
            <div>
              <h1 className="font-display text-5xl font-extrabold uppercase leading-[0.94] text-white sm:text-6xl">
                {config.title}
              </h1>
              <p className="mt-4 max-w-2xl text-base leading-relaxed text-asrt-muted">
                {config.description}
              </p>
            </div>
            <div className="flex flex-wrap gap-2">
              <Link
                href="/partners"
                className={`border px-3.5 py-2 font-mono text-[11px] uppercase tracking-wider transition-colors ${
                  config.kind === "partners"
                    ? "border-asrt-gold/70 bg-asrt-gold/15 text-white"
                    : "border-white/12 text-asrt-muted hover:border-white/25 hover:text-white"
                }`}
              >
                Partners
              </Link>
              <Link
                href="/collaborators"
                className={`border px-3.5 py-2 font-mono text-[11px] uppercase tracking-wider transition-colors ${
                  config.kind === "collaborators"
                    ? "border-asrt-gold/70 bg-asrt-gold/15 text-white"
                    : "border-white/12 text-asrt-muted hover:border-white/25 hover:text-white"
                }`}
              >
                Collaborators
              </Link>
              <Link
                href="/sponsors"
                className={`border px-3.5 py-2 font-mono text-[11px] uppercase tracking-wider transition-colors ${
                  config.kind === "sponsors"
                    ? "border-asrt-gold/70 bg-asrt-gold/15 text-white"
                    : "border-white/12 text-asrt-muted hover:border-white/25 hover:text-white"
                }`}
              >
                Sponsors
              </Link>
            </div>
          </div>
        </div>
      </section>

      <section className="py-14 lg:py-16">
        <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
          {loading ? (
            <p className="font-mono text-xs uppercase tracking-widest text-asrt-muted">
              Loading directory...
            </p>
          ) : items.length > 0 ? (
            <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
              {items.map((item) => (
                <Link
                  key={item.id}
                  href={`/${config.kind}/${item.slug}`}
                  className="asrt-panel asrt-card-hover group flex flex-col justify-between overflow-hidden"
                >
                  {/* Premium Architectural Brand Logo Showcase */}
                  <div className="flex h-36 items-center justify-center border-b border-white/[0.07] bg-[#090B0F] px-8 py-6">
                    {item.logo_url ? (
                      <img
                        src={resolveApiMediaUrl(item.logo_url)}
                        alt={`${item.name} official logo`}
                        className="max-h-20 max-w-[200px] object-contain transition-transform duration-300 group-hover:scale-105"
                      />
                    ) : (
                      <span className="font-display text-3xl font-extrabold uppercase tracking-[0.08em] text-white/80">
                        {item.name}
                      </span>
                    )}
                  </div>

                  <div className="flex flex-1 flex-col justify-between p-6">
                    <div>
                      <span className="font-mono text-[10px] uppercase tracking-[0.2em] text-asrt-goldLight">
                        {item.category_label}
                      </span>
                      <h2 className="mt-2 font-display text-3xl font-bold uppercase text-white group-hover:text-asrt-goldLight">
                        {item.name}
                    </h2>
                    {item.tagline && (
                      <p className="mt-2 text-sm text-asrt-muted">{item.tagline}</p>
                    )}
                  </div>
                    <div className="mt-6 flex items-center justify-between border-t border-white/[0.06] pt-3 font-mono text-[11px] uppercase text-asrt-muted group-hover:text-white">
                      <span>Open Profile</span>
                      <ArrowRight className="h-3.5 w-3.5 text-asrt-goldLight" />
                    </div>
                  </div>
                </Link>
              ))}
            </div>
          ) : (
            <div className="asrt-panel p-10 text-center">
              <Handshake className="mx-auto h-10 w-10 text-asrt-accent/70" />
              <h2 className="mt-4 font-display text-3xl font-bold uppercase text-white">
                {config.emptyTitle}
              </h2>
              <p className="mx-auto mt-3 max-w-xl text-sm text-asrt-muted">{config.emptyCopy}</p>
              <Link
                href={`/contact?type=${config.enquiryType}`}
                className="asrt-panel-chamfer mt-6 inline-flex items-center gap-2 bg-asrt-accent px-5 py-2.5 font-mono text-xs font-semibold uppercase text-white"
              >
                <span>Submit Enquiry</span>
                <ArrowRight className="h-4 w-4" />
              </Link>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}

export interface DirectoryDetailData {
  id: string;
  slug: string;
  name: string;
  tagline: string;
  description: string;
  products_services: string;
  logo_url: string;
  website_url: string | null;
  instagram_url: string | null;
  youtube_url: string | null;
  discord_url: string | null;
  category_label: string;
  campaign_title?: string | null;
  campaign_description?: string;
}

export function DirectoryDetailClient({
  kind,
  slug,
}: {
  kind: "partners" | "collaborators" | "sponsors";
  slug: string;
}) {
  const [item, setItem] = useState<DirectoryDetailData | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    fetch(`${PUBLIC_API_BASE}/public/${kind}/${encodeURIComponent(slug)}`)
      .then((r) => (r.ok ? r.json() : null))
      .then(setItem)
      .catch(() => setItem(null))
      .finally(() => setLoading(false));
  }, [kind, slug]);

  if (loading) {
    return (
      <div className="min-h-screen bg-asrt-bg py-20 text-center font-mono text-xs uppercase text-asrt-muted">
        Loading profile...
      </div>
    );
  }

  if (!item) {
    return (
      <div className="min-h-screen bg-asrt-bg py-20 text-center">
        <p className="font-display text-3xl font-bold uppercase text-white">Profile Not Found</p>
        <Link
          href={`/${kind}`}
          className="mt-4 inline-flex items-center gap-2 font-mono text-xs uppercase text-asrt-accent"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>Back to {kind}</span>
        </Link>
      </div>
    );
  }

  return <DirectoryView item={item} kind={kind} />;
}

export function DirectoryView({ item, kind }: { item: DirectoryDetailData; kind: string }) {
  const links = [
    { label: "Official Website", url: item.website_url },
    { label: "Instagram", url: item.instagram_url },
    { label: "YouTube", url: item.youtube_url },
    { label: "Discord", url: item.discord_url },
  ].filter((l) => l.url && /^https?:\/\//i.test(l.url));

  return (
    <div className="min-h-screen bg-asrt-bg py-12 lg:py-16">
      <div className="mx-auto max-w-5xl px-4 sm:px-6 lg:px-8">
        <Link
          href={`/${kind}`}
          className="inline-flex items-center gap-2 font-mono text-xs uppercase text-asrt-muted hover:text-white"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          <span>Back to {kind}</span>
        </Link>

        <div className="asrt-panel asrt-panel-chamfer mt-6 p-8 lg:p-10">
          <div className="flex flex-wrap items-center justify-between gap-6">
            <div>
              <span className="inline-flex items-center gap-1.5 border border-asrt-accent/40 bg-asrt-accent/10 px-2.5 py-1 font-mono text-[10px] uppercase text-asrt-accent">
                <ShieldCheck className="h-3.5 w-3.5" />
                {item.category_label}
              </span>
              <h1 className="mt-3 font-display text-4xl font-extrabold uppercase text-white sm:text-5xl">
                {item.name}
              </h1>
              {item.tagline && <p className="mt-2 text-lg text-asrt-muted">{item.tagline}</p>}
            </div>
            {item.logo_url && (
              <img
                src={resolveApiMediaUrl(item.logo_url)}
                alt={item.name}
                className="h-16 w-auto max-w-[200px] object-contain"
              />
            )}
          </div>

          {item.description && (
            <div className="mt-6 border-t border-white/[0.08] pt-6 text-sm leading-relaxed text-asrt-text whitespace-pre-line">
              {item.description}
            </div>
          )}

          {item.products_services && (
            <div className="mt-6 border-t border-white/[0.08] pt-6">
              <h2 className="font-mono text-xs uppercase tracking-wider text-asrt-accent">
                Products &amp; Services
              </h2>
              <p className="mt-2 text-sm text-asrt-muted whitespace-pre-line">
                {item.products_services}
              </p>
            </div>
          )}

          {item.campaign_title && (
            <div className="mt-6 border border-asrt-accent/30 bg-asrt-accent/5 p-5">
              <p className="font-mono text-[10px] uppercase text-asrt-accent">Active Campaign</p>
              <h2 className="mt-1 font-display text-2xl font-bold uppercase text-white">
                {item.campaign_title}
              </h2>
              {item.campaign_description && (
                <p className="mt-2 text-sm text-asrt-muted">{item.campaign_description}</p>
              )}
            </div>
          )}

          {links.length > 0 && (
            <div className="mt-6 flex flex-wrap gap-3 border-t border-white/[0.08] pt-6">
              {links.map((l) => (
                <a
                  key={l.label}
                  href={l.url!}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="inline-flex items-center gap-1.5 border border-white/15 bg-black/40 px-4 py-2 font-mono text-xs uppercase text-white hover:border-asrt-accent"
                >
                  <span>{l.label}</span>
                  <ExternalLink className="h-3.5 w-3.5 text-asrt-accent" />
                </a>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
