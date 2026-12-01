import type { NextConfig } from "next";
import path from "node:path";

import obsidianPlugin from "../../integrations/obsidian/manifest.json";

const nextConfig: NextConfig = {
  output: process.env.PIGFIVE_STANDALONE_BUILD === "1" ? "standalone" : undefined,
  outputFileTracingRoot: path.resolve(__dirname, "../.."),
  poweredByHeader: false,
  reactStrictMode: true,
  async redirects() {
    const { id, version } = obsidianPlugin;
    return [{
      source: `/downloads/${id}.zip`,
      destination: `/downloads/${id}-v${version}.zip`,
      permanent: false,
    }];
  },
};

export default nextConfig;
