import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  output: "standalone",
  poweredByHeader: false,
  images: {
    formats: ["image/avif", "image/webp"],
    unoptimized: true,
  },
  async rewrites() {
    const apiUrl = process.env.API_INTERNAL_URL;
    if (process.env.NETLIFY !== "true" || !apiUrl) return [];

    const upstream = new URL(apiUrl);
    if (
      upstream.protocol !== "https:" ||
      upstream.pathname !== "/api/v1" ||
      upstream.username ||
      upstream.password ||
      upstream.search ||
      upstream.hash
    ) {
      throw new Error("Set API_INTERNAL_URL to the HTTPS API service URL ending in /api/v1.");
    }

    return [{ source: "/api/:path*", destination: `${upstream.origin}/api/:path*` }];
  },
};

export default nextConfig;
