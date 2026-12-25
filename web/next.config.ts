import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // "standalone" produces a self-contained server in .next/standalone,
  // which keeps the Docker runtime image small (no full node_modules).
  output: "standalone",
  reactStrictMode: true,
  devIndicators: false, // keeps the Next.js badge out of demo screenshots
};

export default nextConfig;
