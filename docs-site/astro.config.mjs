// The openATS documentation site. Starlight, built to static files.
//
// Most guide pages are generated from the repository's docs/ by
// scripts/import-docs.mjs (they land in src/content/docs/from-repo/ and set
// their own slugs); the rest are written here. The API reference is generated
// from src/openapi.json, which scripts/docs_openapi.py writes from the server.
import { defineConfig } from "astro/config";
import starlight from "@astrojs/starlight";
import starlightOpenAPI, { openAPISidebarGroups } from "starlight-openapi";

export default defineConfig({
  site: "https://openats.in",
  base: "/docs",
  outDir: "../website/docs",
  integrations: [
    starlight({
      title: "openATS docs",
      description: "Documentation for openATS, the open source, self-hosted applicant tracking system where people make the decisions.",
      customCss: ["./src/styles/ats.css"],
      components: { Header: "./src/components/DocsHeader.astro" },
      social: [{ icon: "github", label: "GitHub", href: "https://github.com/RajivNR/open-ats" }],
      plugins: [
        starlightOpenAPI([
          {
            base: "api",
            schema: "./src/openapi.json",
            sidebar: { label: "API reference", collapsed: true, operations: { badges: true } },
          },
        ]),
      ],
      sidebar: [
        {
          label: "Start here",
          items: [
            { label: "Introduction", slug: "index" },
            { label: "Quickstart", slug: "quickstart" },
            { label: "First steps after signing in", slug: "getting-started/first-steps" },
            { label: "Tutorial: your first hire", slug: "getting-started/first-hire" },
          ],
        },
        {
          label: "Using openATS",
          collapsed: true,
          items: [
            { label: "How it fits together", slug: "product/overview" },
            { slug: "product/jobs" },
            { slug: "product/candidates" },
            { slug: "product/importing" },
            { slug: "product/interviews" },
            { slug: "product/interview-recordings" },
            { slug: "product/offers" },
            { slug: "product/candidate-portal" },
            { slug: "product/careers-site" },
            { slug: "product/communication" },
            { slug: "product/referrals" },
            { slug: "product/automation" },
            { slug: "product/reports" },
            { slug: "product/ai" },
          ],
        },
        {
          label: "Self-hosting",
          collapsed: true,
          items: [
            { slug: "self-hosting/install" },
              { slug: "self-hosting/beta-checklist" },
            { slug: "self-hosting/backups" },
            { slug: "self-hosting/upgrading" },
            { slug: "self-hosting/options" },
            { slug: "self-hosting/capacity" },
            { slug: "self-hosting/logs-and-errors" },
          ],
        },
        {
          label: "Integrations",
          collapsed: true,
          items: [
            { label: "Overview", slug: "integrations/overview" },
            { slug: "integrations/email" },
            { slug: "integrations/text-messages" },
            { slug: "integrations/slack-and-teams" },
            { slug: "integrations/sso" },
          ],
        },
        {
          label: "Security and privacy",
          collapsed: true,
          items: [
            { label: "Overview", slug: "security/overview" },
            { slug: "security/two-factor" },
            { slug: "security/privacy" },
            { slug: "security/data-protection" },
          ],
        },
        {
          label: "Developers",
          collapsed: true,
          items: [
            { label: "API overview", slug: "developers/api-overview" },
            { slug: "developers/api-keys-and-webhooks" },
            ...openAPISidebarGroups,
          ],
        },
      ],
    }),
  ],
});
