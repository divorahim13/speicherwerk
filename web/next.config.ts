import type { NextConfig } from "next";

const config: NextConfig = {
  async rewrites() {
    const backend = process.env.SPEICHERWERK_API_ORIGIN ?? "http://127.0.0.1:8008";
    return [
      { source: "/v1/:path*", destination: `${backend}/v1/:path*` },
      { source: "/auth/:path*", destination: `${backend}/auth/:path*` },
    ];
  },
};
export default config;
