const path = require('path');

// The app imports a token file from mission-control/, outside this folder.
const repoRoot = path.join(__dirname, '../');

/** @type {import('next').NextConfig} */
const nextConfig = {
  distDir: process.env.NEXT_DIST_DIR || '.next',
  output: process.env.NEXT_OUTPUT_MODE,
  outputFileTracingRoot: repoRoot,
  turbopack: { root: repoRoot },
  typescript: {
    ignoreBuildErrors: false,
  },
  images: { unoptimized: true },
};

module.exports = nextConfig;
