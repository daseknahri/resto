// Heavy28-A: navigations the service worker must NOT answer with the
// SPA shell. Without a denylist, a full-page navigation to an API URL,
// a media/PDF file, Django admin, robots/sitemap or a build asset was
// served cached index.html (wrong content, broken downloads/admin).
// SPA routes are extensionless paths (/owner/orders, /admin-console,
// /order/<slug>, /blog/<slug>); backend/file paths are prefixed or
// carry a file extension, so the two sets do not overlap. Keep in sync
// with backend URL prefixes (/api/, /api-auth/, /media/, /static/,
// /admin/) — see vite.config.js dev proxy for the API prefixes.
export const NAVIGATION_DENYLIST = [
  /^\/api\//,
  /^\/api-auth\//,
  /^\/media\//,
  /^\/static\//,
  /^\/admin\//,
  /^\/assets\//,
  /^\/sw\.js$/,
  /\.(?:pdf|json|xml|txt|webmanifest|png|jpe?g|gif|svg|ico|webp|avif|css|js|map|woff2?)$/,
];
