/** @type {import('next').NextConfig} */
const nextConfig = {
  // Cloud Run containers use the minimal standalone server output. Build-time
  // type errors intentionally fail the build; production must not mask them.
  output: 'standalone',
  images: {
    unoptimized: true,
  },
  async headers() {
    return [
      {
        source: '/((?!_next/static|_next/image|favicon.ico).*)',
        headers: [
          {
            key: 'Cache-Control',
            value: 'public, max-age=0, must-revalidate',
          },
        ],
      },
      {
        source: '/:path*',
        headers: [
          {
            key: 'X-Content-Type-Options',
            value: 'nosniff',
          },
          {
            key: 'X-Frame-Options',
            value: 'SAMEORIGIN',
          },
          {
            key: 'Referrer-Policy',
            value: 'strict-origin-when-cross-origin',
          },
          {
            key: 'Permissions-Policy',
            value: 'camera=(), microphone=(), geolocation=()',
          },
          {
            key: 'Strict-Transport-Security',
            value: 'max-age=31536000; includeSubDomains',
          },
        ],
      },
    ]
  },
  async rewrites() {
    // Browser calls stay on this origin. Set PLANPROOF_API_URL to the public API
    // before `next build`. The old Cloud Run default is offline.
    const apiTarget = process.env.PLANPROOF_API_URL || 'http://127.0.0.1:8000'
    return [
      {
        source: '/v1/:path*',
        destination: `${apiTarget}/v1/:path*`,
      },
      {
        source: '/health/:path*',
        destination: `${apiTarget}/health/:path*`,
      },
    ]
  },
}

export default nextConfig
