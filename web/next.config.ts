import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // "standalone" produces a self-contained server in .next/standalone,
  // which keeps the Docker runtime image small (no full node_modules).
  output: "standalone",
  reactStrictMode: true,
};

export default nextConfig;
