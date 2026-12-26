import type { NextConfig } from "next";

// `next build` writes plain files to out/, which the Python API serves itself: no Node server to pay for.
// `next dev` proxies /api to the Python API so both share one origin.
const dev = process.env.NODE_ENV === "development";

const nextConfig: NextConfig = {
  ...(dev
    ? { rewrites: async () => [{ source: "/api/:path*", destination: `${process.env.API_URL ?? "http://127.0.0.1:8000"}/api/:path*` }] }
    : { output: "export" as const }),
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

export default nextConfig;
