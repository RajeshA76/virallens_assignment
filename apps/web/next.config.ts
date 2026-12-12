import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Workspace package ships TS source; let Next compile it.
  transpilePackages: ["@app/shared"],
  // Dev only: browsers (and WSL port forwarding) often open the app as 127.0.0.1 rather than
  // localhost. Next blocks its dev scripts for any other host, which leaves the page stuck loading.
  allowedDevOrigins: ["127.0.0.1"],
  cacheComponents: true,
  partialPrefetching: true,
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
