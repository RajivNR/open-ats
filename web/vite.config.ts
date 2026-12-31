import { defineConfig, type Plugin } from "vite";
import react from "@vitejs/plugin-react";

// The API is proxied rather than called cross-origin. Same-origin in
// development means the session cookie behaves exactly as it will in
// production, where the built assets are served by the same host.
// ATS_API_URL moves the target, which browser tests use to run their own API.
// Declared rather than pulling in @types/node for one variable.
declare const process: { env: Record<string, string | undefined> };
const api = process.env.ATS_API_URL ?? "http://127.0.0.1:8000";
// Set by the browser tests. A dev server that watches the working tree reloads
// every open page when a file is saved, so an edit made while the tests run
// (by a person or a second session) reloaded the page under a test: a blank
// page or a half-filled form wiped mid-step. The tests want the code as it was
// when they started, so they get no watcher and no hot reload.
const frozen = process.env.ATS_DEV_FROZEN === "1";

const JOB_PAGE = /^\/careers\/([^/?#]+)\/jobs\/([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})\/?(?:[?#]|$)/i;

/** JSON that cannot end its script element early; see script_json in src/ats/api/site.py. */
function scriptJson(data: unknown): string {
  return JSON.stringify(data)
    .replace(/</g, "\\u003c").replace(/>/g, "\\u003e").replace(/&/g, "\\u0026")
    .replace(/\u2028/g, "\\u2028").replace(/\u2029/g, "\\u2029");
}

/**
 * Google for Jobs markup in the HTML of a careers job page, as the API sends it
 * when it serves the built app, so what a crawler receives can be checked in
 * development and in browser tests without a production build.
 */
function jobPostingMarkup(): Plugin {
  return {
    name: "ats-job-posting-markup",
    apply: "serve",
    transformIndexHtml: {
      order: "pre",
      async handler(html, context) {
        const match = JOB_PAGE.exec(context.originalUrl ?? context.path);
        if (!match) return html;
        try {
          const response = await fetch(`${api}/api/careers/${match[1]}/jobs/${match[2]}`);
          if (!response.ok) return html;
          const { structured_data: markup } = (await response.json()) as { structured_data: unknown };
          if (!markup) return html;
          return {
            html,
            tags: [{
              tag: "script", attrs: { type: "application/ld+json", id: "job-posting" },
              children: scriptJson(markup), injectTo: "head",
            }],
          };
        } catch {
          // No API yet: the app still adds the markup once it loads.
          return html;
        }
      },
    },
  };
}

export default defineConfig({
  plugins: [react(), jobPostingMarkup()],
  server: {
    port: 5173,
    ...(frozen ? { hmr: false, watch: null } : {}),
    // One prefix, so adding an endpoint never means editing this file. The
    // API is mounted under /api precisely so the frontend can own every other
    // path without collision.
    proxy: {
      "/api": { target: api, changeOrigin: false },
      "/health": { target: api, changeOrigin: false },
      "/openapi.json": { target: api, changeOrigin: false },
    },
  },
});
