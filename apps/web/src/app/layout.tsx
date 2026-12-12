import type { Metadata } from "next";
import localFont from "next/font/local";
import React from "react";

import { Footer } from "@/components/layout/Footer";
import { MotionConfigWrapper } from "@/components/layout/MotionConfigWrapper";
import { Navbar } from "@/components/layout/Navbar";
import { PlatformSessionProvider } from "@/components/layout/OwnerPreviewContext";
import { PageTransitionWrapper } from "@/components/layout/PageTransitionWrapper";
import { fetchHomePageData } from "@/lib/api";

import "./globals.css";

const barlowCondensed = localFont({
  src: [
    { path: "./fonts/barlow-condensed-latin-600-normal.woff2", weight: "600" },
    { path: "./fonts/barlow-condensed-latin-700-normal.woff2", weight: "700" },
    { path: "./fonts/barlow-condensed-latin-800-normal.woff2", weight: "800" },
  ],
  variable: "--font-display",
  display: "swap",
});

const plusJakartaSans = localFont({
  src: "./fonts/plus-jakarta-sans-latin-wght-normal.woff2",
  weight: "400 700",
  variable: "--font-body",
  display: "swap",
});

const jetbrainsMono = localFont({
  src: "./fonts/jetbrains-mono-latin-wght-normal.woff2",
  weight: "400 600",
  variable: "--font-mono",
  display: "swap",
  adjustFontFallback: false,
});

export const dynamic = "force-dynamic";

export const metadata: Metadata = {
  title: "ASRT — Indian & International Sim Racing Community",
  description:
    "ASRT brings Indian and international sim racers together across Assetto Corsa Competizione, Le Mans Ultimate, and iRacing.",
};

export default async function RootLayout({
  children,
}: Readonly<{
  children: React.ReactNode;
}>) {
  const { data } = await fetchHomePageData();
  const b = data.brand;

  const cssVariables = {
    "--asrt-bg": b.background_color,
    "--asrt-surface": b.surface_color,
    "--asrt-surface-elevated": b.surface_elevated_color,
    "--asrt-accent": b.accent_color,
    "--asrt-accent-hover": b.accent_hover_color,
    "--asrt-text": b.text_color,
    "--asrt-text-muted": b.muted_text_color,
  } as React.CSSProperties;

  return (
    <html
      lang="en"
      style={cssVariables}
      className={`${barlowCondensed.variable} ${plusJakartaSans.variable} ${jetbrainsMono.variable}`}
    >
      <body className="min-h-screen bg-asrt-bg text-asrt-text antialiased selection:bg-asrt-accent selection:text-white">
        <MotionConfigWrapper>
          <PlatformSessionProvider>
            <a
              href="#main-content"
              className="sr-only focus:not-sr-only focus:fixed focus:left-4 focus:top-4 focus:z-[100] focus:bg-asrt-accent focus:px-4 focus:py-2 focus:font-mono focus:text-xs focus:uppercase focus:text-white"
            >
              Skip to content
            </a>
            <Navbar
              brand={b}
              navigation={data.navigation}
              pitShopFeatured={data.verified_stats.pit_shop_has_current_offers === true}
            />
            <main id="main-content">
              <PageTransitionWrapper>{children}</PageTransitionWrapper>
            </main>
            <Footer brand={b} />
          </PlatformSessionProvider>
        </MotionConfigWrapper>
      </body>
    </html>
  );
}
