import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Vercel uses the default output. The Docker image sets NEXT_OUTPUT=standalone
  // to get a self-contained server (.next/standalone/server.js).
  output: process.env.NEXT_OUTPUT === "standalone" ? "standalone" : undefined,
};

export default nextConfig;
