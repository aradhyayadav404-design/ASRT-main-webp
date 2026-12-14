"use client";

import Link from "next/link";
import React, { useEffect, useRef, useState } from "react";
import { motion, useScroll, useTransform } from "framer-motion";
import { ArrowRight, ArrowUpRight } from "lucide-react";

import { DiscordLogo } from "@/components/ui/BrandLogos";
import {
  fetchDiscordCommunityStats,
  resolveMediaUrl,
  type DiscordCommunityStats,
} from "@/lib/api";
import { MOTORSPORT_EASE } from "@/lib/motion";
import type { BrandSettings, PageSection } from "@/types/platform";

interface HeroSectionProps {
  section: Pick<PageSection, "content_json">;
  activeMembers?: number;
  brand?: Pick<BrandSettings, "discord_invite_url">;
  preview?: {
    viewport: "desktop" | "tablet" | "mobile";
    banner: Omit<PublishedBannerConfig, "image_url"> & { image_url?: string };
  };
}

interface PublishedBannerConfig {
  image_url: string;
  mobile_image_url?: string;
  focal_x?: number;
  focal_y?: number;
  zoom?: number;
  overlay_opacity?: number;
  alt_text?: string;
}

const DEFAULT_HERO_PHOTO = "/images/asrt-hero-gt3.jpg";

/**
 * Full-Bleed Art-Directed ASRT Hero:
 * - Features our bespoke GT3 endurance race car WITH racing driver visibly standing beside it.
 * - Controlled scroll-linked subtle depth parallax (disabled under prefers-reduced-motion).
 * - Displays genuine live Discord community counts (Total Server Members vs Online Now) directly
 *   from the official Discord API — ZERO invented numbers or fake zero counters.
 */
export function HeroSection({ section, brand, preview, activeMembers }: HeroSectionProps) {
  const isPreview = Boolean(preview);
  const [prefersReducedMotion, setPrefersReducedMotion] = useState(false);
  const [discordStats, setDiscordStats] = useState<DiscordCommunityStats | null>(null);
  const heroRef = useRef<HTMLElement | null>(null);

  const { scrollYProgress } = useScroll({
    target: heroRef,
    offset: ["start start", "end start"],
  });
  const bgParallaxY = useTransform(scrollYProgress, [0, 1], ["0%", "8%"]);

  useEffect(() => {
    if (isPreview) return;
    const mq = window.matchMedia("(prefers-reduced-motion: reduce)");
    setPrefersReducedMotion(mq.matches);
    const handler = (e: MediaQueryListEvent) => setPrefersReducedMotion(e.matches);
    mq.addEventListener("change", handler);
    return () => mq.removeEventListener("change", handler);
  }, [isPreview]);

  useEffect(() => {
    if (isPreview) return;
    let active = true;
    fetchDiscordCommunityStats().then((stats) => {
      if (active) setDiscordStats(stats);
    });
    return () => {
      active = false;
    };
  }, [isPreview]);

  const c = section.content_json as {
    headline?: string;
    subheadline?: string;
    race_label?: string;
    explore_label?: string;
    division_label?: string;
    invite_label?: string;
    member_count?: boolean;
    destinations?: boolean;
    primary_cta?: { label: string; href: string };
    hero_media_type?: "telemetry" | "image" | "video";
    hero_image_url?: string;
    hero_mobile_image_url?: string;
    hero_video_url?: string;
    hero_video_poster_url?: string;
    banner_published?: PublishedBannerConfig | null;
  };

  const publishedBanner =
    c.banner_published && c.banner_published.image_url ? c.banner_published : null;
  const banner = preview?.banner ?? publishedBanner;

  const hasCustomVideo =
    !isPreview && !publishedBanner && c.hero_media_type === "video" && Boolean(c.hero_video_url);

  const desktopImage = banner?.image_url
    ? resolveMediaUrl(banner.image_url)
    : c.hero_media_type === "image" && c.hero_image_url
      ? resolveMediaUrl(c.hero_image_url)
      : (isPreview && c.hero_media_type === "video" && resolveMediaUrl(c.hero_video_poster_url)) ||
        DEFAULT_HERO_PHOTO;

  const mobileImage = banner?.mobile_image_url
    ? resolveMediaUrl(banner.mobile_image_url)
    : c.hero_mobile_image_url
      ? resolveMediaUrl(c.hero_mobile_image_url)
      : desktopImage;

  const focalX = banner?.focal_x ?? 68;
  const focalY = banner?.focal_y ?? 52;
  const zoom = banner?.zoom ?? 1;
  const overlayOpacity =
    banner && typeof banner.overlay_opacity === "number"
      ? Math.max(0.2, Math.min(0.85, banner.overlay_opacity))
      : 0.34;

  const rawHeadline = (c.headline || "").trim();
  const displayHeadline =
    !rawHeadline || rawHeadline.toUpperCase() === "ENGINEERED FOR THE GRID."
      ? "ONE TEAM, ONE TERRITORY"
      : rawHeadline;
  const displaySubheadline =
    (c.subheadline || "").trim() &&
    !(c.subheadline || "").includes("ASRT brings Indian and international sim racers")
      ? (c.subheadline || "").trim()
      : "Engineered for the grid. Built for the racers.";

  const exploreLabel = c.explore_label || c.primary_cta?.label?.trim();
  const discordInviteUrl = brand?.discord_invite_url?.trim() || "";
  const hasDiscordInvite =
    /^https:\/\/(discord\.gg|discord\.com\/invite|discordapp\.com\/invite)\//i.test(
      discordInviteUrl
    );
  const HeroHeadline = isPreview ? motion.h2 : motion.h1;
  const ExploreAction = isPreview ? "span" : "a";
  const raceCtaClass = "group inline-flex items-center gap-3 bg-asrt-accent text-xs font-semibold uppercase tracking-[0.16em] text-white";
  const raceCtaContent = (
    <>
      <span>{c.race_label || "Find a race"}</span>
      <ArrowRight className="h-4 w-4 transition-transform group-hover:translate-x-1" />
    </>
  );

  return (
    <section
      ref={heroRef}
      id={isPreview ? undefined : "hero"}
      aria-label="ASRT Hero"
      className={`relative isolate flex flex-col justify-between overflow-hidden bg-[#07080A] ${isPreview ? "h-full" : "min-h-[92vh] pt-[72px]"}`}
    >
      {/* Full-Bleed Motorsport Photography / Video Background with Controlled Depth Parallax */}
      <motion.div
        aria-hidden="true"
        style={isPreview || prefersReducedMotion ? undefined : { y: bgParallaxY }}
        className={`pointer-events-none absolute inset-x-0 overflow-hidden ${isPreview ? "inset-y-0" : "-inset-y-8"}`}
      >
        {hasCustomVideo && !prefersReducedMotion ? (
          <video
            autoPlay
            muted
            loop
            playsInline
            preload="metadata"
            poster={resolveMediaUrl(c.hero_video_poster_url) || DEFAULT_HERO_PHOTO}
            className="h-full w-full object-cover"
          >
            <source src={resolveMediaUrl(c.hero_video_url)} type="video/mp4" />
          </video>
        ) : (
          <picture className="block h-full w-full">
            {!isPreview && mobileImage !== desktopImage && (
              <source media="(max-width: 767px)" srcSet={mobileImage} />
            )}
            <img
              src={preview?.viewport === "mobile" ? mobileImage : desktopImage}
              alt={
                banner?.alt_text ||
                "ASRT GT3 race car and racing driver on a twilight circuit"
              }
              style={{
                objectPosition: `${focalX}% ${focalY}%`,
                transform: `scale(${zoom})`,
              }}
              className="h-full w-full object-cover transition-transform duration-700"
            />
          </picture>
        )}

        {/* Directional Readability Vignettes — keep driver & GT3 crisp on the right */}
        <div
          className="absolute inset-0 bg-[#07080A]"
          style={{ opacity: overlayOpacity }}
        />
        <div className="absolute inset-0 bg-gradient-to-r from-[#07080A]/94 via-[#07080A]/62 to-transparent" />
        <div className="absolute inset-0 bg-gradient-to-t from-[#07080A] via-transparent to-[#07080A]/45" />
      </motion.div>

      {/* Left-Aligned Editorial Lockup */}
      <div className={`relative z-10 mx-auto flex w-full max-w-7xl flex-1 items-center ${isPreview ? "px-[6cqw]" : "px-5 py-16 sm:px-8 lg:py-24"}`}>
        <div className="max-w-xl">
          <motion.p
            initial={!isPreview && { opacity: 0, y: 10 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.45, ease: MOTORSPORT_EASE }}
            className="asrt-eyebrow"
          >
            ASRT Sim Racing Community
          </motion.p>

          <HeroHeadline
            initial={!isPreview && { opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.58, delay: 0.06, ease: MOTORSPORT_EASE }}
            className={`asrt-display-hero ${isPreview ? "mt-2 break-words text-[clamp(1.25rem,7cqw,5.5rem)]" : "mt-5 text-5xl sm:text-7xl lg:text-[5.5rem]"}`}
          >
            {displayHeadline}
          </HeroHeadline>

          <motion.p
            initial={!isPreview && { opacity: 0, y: 14 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.55, delay: 0.14, ease: MOTORSPORT_EASE }}
            className={`max-w-md font-normal leading-relaxed text-white/82 ${isPreview ? "mt-2 text-[clamp(0.75rem,2.6cqw,1.25rem)]" : "mt-5 text-base sm:text-xl"}`}
          >
            {displaySubheadline}
          </motion.p>

          <motion.div
            initial={!isPreview && { opacity: 0, y: 14 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.55, delay: 0.2, ease: MOTORSPORT_EASE }}
            className={`flex flex-wrap items-center ${isPreview ? "mt-3 gap-2" : "mt-9 gap-4"}`}
          >
            {isPreview ? (
              <span className={`${raceCtaClass} px-3 py-2`}>{raceCtaContent}</span>
            ) : (
              <Link
                href="/racing"
                className={`${raceCtaClass} px-7 py-4 transition-all hover:bg-asrt-accentHover active:scale-[0.985]`}
              >
                {raceCtaContent}
              </Link>
            )}

            {c.destinations !== false && <ExploreAction
              href={isPreview ? undefined : "#explore-asrt"}
              className={`inline-flex items-center border border-white/25 bg-black/40 text-xs font-semibold uppercase tracking-[0.14em] text-white ${isPreview ? "px-3 py-2" : "px-6 py-4 transition-colors hover:border-asrt-gold hover:bg-black/65"}`}
            >
              {exploreLabel && exploreLabel.toLowerCase() !== "find a race" ? exploreLabel : "Explore ASRT"}
            </ExploreAction>}
            <ExploreAction href={isPreview ? undefined : "/sim-shepherds"}
              className="inline-flex items-center gap-2 py-2 text-xs font-semibold uppercase tracking-wider text-asrt-goldLight hover:underline">
              {c.division_label || "Know more about Sim Shepherds"} <ArrowRight className="h-4 w-4" />
            </ExploreAction>
          </motion.div>
        </div>
      </div>

      {/* Live Discord Community Bar — Genuine Official Discord API Counts Only */}
      {!isPreview && <motion.div
        initial={{ opacity: 0, y: 12 }}
        animate={{ opacity: 1, y: 0 }}
        transition={{ duration: 0.6, delay: 0.28, ease: MOTORSPORT_EASE }}
        className="relative z-10 border-t border-white/[0.08] bg-[#07080A]/82 backdrop-blur-md"
      >
        <div className="mx-auto grid max-w-7xl grid-cols-2 gap-6 px-5 py-5 sm:px-8 lg:grid-cols-4 lg:items-center">
          <div>
            <p className="inline-flex items-center gap-1.5 font-mono text-[10px] uppercase tracking-[0.22em] text-asrt-goldLight">
              <DiscordLogo className="h-3 w-3 text-[#9AA5FF]" />
              <span>Discord Members</span>
            </p>
            <div className="mt-1.5 flex items-baseline gap-2">
              {discordStats?.available && discordStats.total_members !== null ? (
                <>
                  <span className="font-display text-3xl font-bold leading-none text-white">
                    {discordStats.total_members}
                  </span>
                  <span className="text-xs text-white/50">Total on server</span>
                </>
              ) : (
                <span className="text-xs text-white/55">
                  {discordStats === null ? "Syncing Discord..." : "Unavailable right now"}
                </span>
              )}
            </div>
          </div>

          <div>
            <p className="font-mono text-[10px] uppercase tracking-[0.22em] text-white/55">
              Online Now
            </p>
            <div className="mt-1.5 flex items-baseline gap-2">
              {discordStats?.available && discordStats.online_members !== null ? (
                <>
                  <span className="inline-flex items-center gap-2 font-display text-3xl font-bold leading-none text-white">
                    <span className="h-2 w-2 rounded-full bg-emerald-400" />
                    {discordStats.online_members}
                  </span>
                  <span className="text-xs text-white/50">Active on Discord</span>
                </>
              ) : (
                <span className="text-xs text-white/45">—</span>
              )}
            </div>
          </div>

          <div>
            <p className="font-mono text-[10px] uppercase tracking-[0.22em] text-asrt-goldLight">
              {c.member_count === false ? "Sim Racing Titles" : "Active ASRT members"}
            </p>
            {c.member_count === false ? <p className="mt-2 text-xs">ACC · LMU · iRacing · AC</p> :
              <p className="mt-1.5 flex flex-wrap items-baseline gap-2 text-xs text-white/70">
                {activeMembers === undefined ? "Unavailable" : <>
                  <span className="font-display text-3xl font-bold leading-none text-white">{activeMembers}</span>
                  Verified drivers
                </>}
              </p>}
          </div>

          <div className="flex items-center lg:justify-end">
            {hasDiscordInvite ? (
              <a
                href={discordInviteUrl}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex items-center gap-2 text-xs font-medium uppercase tracking-[0.14em] text-white/80 transition-colors hover:text-asrt-goldLight"
              >
                <span>{c.invite_label || "Join ASRT Discord"}</span>
                <ArrowUpRight className="h-3.5 w-3.5 text-asrt-gold" />
              </a>
            ) : (
              <span className="font-mono text-[10px] uppercase tracking-wider text-white/45">
                Community Paddock
              </span>
            )}
          </div>
        </div>
      </motion.div>}
    </section>
  );
}
