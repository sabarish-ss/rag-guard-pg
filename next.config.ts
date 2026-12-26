import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  outputFileTracingIncludes: {
    "/api/**": ["./evals/latest_report.json", "./sql/schema.sql"],
  },
};

export default nextConfig;
