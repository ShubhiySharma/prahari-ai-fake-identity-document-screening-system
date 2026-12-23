/*
 * Runtime frontend configuration.
 *
 * Leave this value empty to call /api/* on the same origin. In the recommended
 * Cloudflare Pages setup, the Pages Function in functions/api/[[path]].js
 * proxies /api/* to the FastAPI backend and keeps the API key server-side.
 *
 * scripts/build_frontend_config.mjs can regenerate this file from the
 * PRAHARI_API_BASE build environment variable for direct backend access.
 * Do not put a real API key in this file; anything here is public.
 */
window.PRAHARI_API_BASE = window.PRAHARI_API_BASE || "";
