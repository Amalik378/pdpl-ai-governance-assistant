/** @type {import('next').NextConfig} */
const nextConfig = {
  // Produces a small self-contained server in .next/standalone for the Docker image.
  output: "standalone",
};

export default nextConfig;
