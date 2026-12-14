import Link from "next/link";
import React from "react";
import { ArrowUpRight, Mail } from "lucide-react";

import { AsrtBrandMark } from "@/components/ui/AsrtBrandMark";
import { DiscordLogo, InstagramLogo, YouTubeLogo } from "@/components/ui/BrandLogos";
import type { BrandSettings } from "@/types/platform";

interface FooterProps {
  brand: BrandSettings;
}

const EXCLUDED_PLATFORMS = new Set(["x", "twitter", "x / twitter", "tiktok"]);

function SocialGlyph({ platform }: { platform: string }) {
  const p = platform.toLowerCase();
  if (p.includes("discord")) return <DiscordLogo className="h-3.5 w-3.5 text-[#9AA5FF]" />;
  if (p.includes("instagram")) return <InstagramLogo className="h-3.5 w-3.5 text-asrt-goldLight" />;
  if (p.includes("youtube")) return <YouTubeLogo className="h-3.5 w-3.5 text-asrt-accent" />;
  return null;
}

export function Footer({ brand }: FooterProps) {
  const year = new Date().getUTCFullYear();
  const approvedPublicEmail = brand.public_contact_json?.approved_public_email?.trim() || "";
  const discordInviteUrl = brand.discord_invite_url?.trim() || "";
  const hasDiscordInvite =
    /^https:\/\/(discord\.gg|discord\.com\/invite|discordapp\.com\/invite)\//i.test(
      discordInviteUrl
    );

  // Strictly exclude Twitter/X and TikTok from public channels
  const cleanSocials = (brand.social_links_json || []).filter((s) => {
    const p = (s.platform || "").trim().toLowerCase();
    const l = (s.label || "").trim().toLowerCase();
    return (
      !EXCLUDED_PLATFORMS.has(p) &&
      !EXCLUDED_PLATFORMS.has(l) &&
      !p.includes("twitter") &&
      !l.includes("twitter") &&
      !p.includes("discord")
    );
  });

  return (
    <footer className="border-t border-white/[0.07] bg-[#050608] text-white/55">
      <div className="mx-auto max-w-7xl px-5 py-12 sm:px-8">
        <div className="grid gap-10 md:grid-cols-2 lg:grid-cols-12">
          {/* Brand Column */}
          <div className="lg:col-span-4">
            <Link href="/" className="inline-flex items-center" aria-label="ASRT Home">
              <AsrtBrandMark
                src={brand.logo_url || undefined}
                className="h-8"
              />
            </Link>
            <p className="mt-4 max-w-xs text-xs leading-relaxed text-white/55">
              {brand.tagline || "Engineered for the grid. Built for the racers."}
            </p>
            {approvedPublicEmail && (
              <p className="mt-3 inline-flex items-center gap-2 font-mono text-xs text-white/75">
                <Mail className="h-3.5 w-3.5 text-asrt-gold" />
                <a href={`mailto:${approvedPublicEmail}`} className="hover:text-white">
                  {approvedPublicEmail}
                </a>
              </p>
            )}
          </div>

          {/* Platform */}
          <div className="lg:col-span-3">
            <h3 className="font-mono text-[10px] font-semibold uppercase tracking-[0.22em] text-asrt-goldLight">
              Platform
            </h3>
            <ul className="mt-3.5 grid grid-cols-2 gap-y-2 text-xs">
              <li>
                <Link href="/drivers" className="transition-colors hover:text-white">
                  Drivers
                </Link>
              </li>
              <li>
                <Link href="/sim-shepherds" className="transition-colors hover:text-white">
                  Sim Shepherds
                </Link>
              </li>
              <li>
                <Link href="/racing" className="transition-colors hover:text-white">
                  Racing &amp; Events
                </Link>
              </li>
              <li>
                <Link href="/news" className="transition-colors hover:text-white">
                  News
                </Link>
              </li>
              {brand.pit_shop_public_enabled !== false && (
                <li>
                  <Link href="/pit-shop" className="transition-colors hover:text-white">
                    Pit Shop
                  </Link>
                </li>
              )}
              <li>
                <Link href="/contact" className="transition-colors hover:text-white">
                  Get in Touch
                </Link>
              </li>
            </ul>
          </div>

          {/* Partnerships */}
          <div className="lg:col-span-2">
            <h3 className="font-mono text-[10px] font-semibold uppercase tracking-[0.22em] text-asrt-goldLight">
              Ecosystem
            </h3>
            <ul className="mt-3.5 space-y-2 text-xs">
              <li>
                <Link href="/partners" className="transition-colors hover:text-white">
                  Official Partners
                </Link>
              </li>
              <li>
                <Link href="/collaborators" className="transition-colors hover:text-white">
                  Collaborators
                </Link>
              </li>
              <li>
                <Link href="/sponsors" className="transition-colors hover:text-white">
                  Sponsors
                </Link>
              </li>
            </ul>
          </div>

          {/* Official Channels (Discord, Instagram, YouTube — strictly NO Twitter/X or TikTok) */}
          <div className="lg:col-span-3">
            <h3 className="font-mono text-[10px] font-semibold uppercase tracking-[0.22em] text-asrt-goldLight">
              Channels
            </h3>
            <ul className="mt-3.5 space-y-2 text-xs">
              {hasDiscordInvite && (
                <li>
                  <a
                    href={discordInviteUrl}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="inline-flex items-center gap-2 text-white/85 transition-colors hover:text-asrt-goldLight"
                  >
                    <DiscordLogo className="h-3.5 w-3.5 text-[#9AA5FF]" />
                    <span>ASRT Discord</span>
                    <ArrowUpRight className="h-3 w-3 opacity-60" />
                  </a>
                </li>
              )}
              {cleanSocials.map((social) => {
                const safeUrl =
                  social.url &&
                  (social.url.startsWith("https://") || social.url.startsWith("http://"))
                    ? social.url
                    : "";
                return (
                  <li key={social.platform}>
                    {safeUrl ? (
                      <a
                        href={safeUrl}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-2 text-white/80 transition-colors hover:text-white"
                      >
                        <SocialGlyph platform={social.platform} />
                        <span>{social.label}</span>
                        <ArrowUpRight className="h-3 w-3 opacity-60" />
                      </a>
                    ) : (
                      <span className="inline-flex items-center gap-2 text-white/60">
                        <SocialGlyph platform={social.platform} />
                        <span>{social.label}</span>
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          </div>
        </div>

        {/* Compact Governance Bar */}
        <div className="mt-10 flex flex-col items-start justify-between gap-3 border-t border-white/[0.06] pt-6 text-[11px] sm:flex-row sm:items-center">
          <p className="font-mono uppercase tracking-wider text-white/60">
            &copy; {year} {brand.copyright_text || "ASRT."}
          </p>
          <div className="flex flex-wrap items-center gap-5 font-mono uppercase tracking-wider text-white/60">
            <Link href="/privacy" className="hover:text-white">
              Privacy
            </Link>
            <Link href="/terms" className="hover:text-white">
              Terms
            </Link>
          </div>
        </div>
      </div>
    </footer>
  );
}
