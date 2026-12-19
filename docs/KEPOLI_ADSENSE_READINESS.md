# Kepoli AdSense readiness checklist

Decision (16 Dec 2026): Kepoli content lives in the super-app blog
(`/blog`) so the Kepoli site can apply to AdSense. **No ad code, units
or `ads.txt` until Kepoli is approved on its OWN AdSense account.
Never reuse a shared/other project's AdSense account.**

## Done in code

- [x] `/blog` index + article pages (`/blog/<slug>`), categories,
  6 original FR articles (QR menu, WhatsApp ordering, POS choice,
  cash-on-delivery, menu photos, loyalty) — no copied text, no fake
  testimonials/results.
- [x] `/about` (Kepoli super app), `/contact`,
  `/privacy`, `/terms` reachable from the footer. Legal pages carry an
  honest placeholder note: legal entity is "nothing for now"
  (16 Dec 2026) — no invented entity/ICE/RC/address.
- [x] `sitemap.xml` includes `/blog`, every article, `/about`,
  `/business`; `robots.txt` allows them.
- [x] Article meta/OG + schema.org `Article` JSON-LD per article;
  blog routes are indexable in `useSeoMeta`.
- [x] Brand (19 Dec 2026): Kepoli = everything; driver sub-brand
  "Rihla by Kepoli" (`frontend/src/lib/brand.js`, `backend/config/brand.py`).

## Owner actions before applying

- [ ] Pick/buy the production Kepoli domain and set `VITE_BRAND_DOMAIN`
  / `DJANGO_BRAND_DOMAIN` (fallback `menu.kepoli.app` is a placeholder).
- [ ] Confirm the real support mailbox (`VITE_SUPPORT_EMAIL`;
  fallback `contact@kepoli.app` is a placeholder) and make sure it
  receives mail.
- [ ] Decide the legal entity (currently none) and complete
  privacy/terms/about with the real entity, address and contact.
- [ ] Publish the site on the real domain with HTTPS, check Search
  Console indexing of `/blog` + articles, and let real traffic arrive.
- [ ] Grow the blog beyond the first 6 articles on a steady cadence;
  keep every article original and useful (no thin/AI-spam pages).
- [ ] Apply with a Kepoli-owned AdSense account only after the above;
  add `ads.txt` + ad units only after approval, then re-check policy
  (ad placement, invalid traffic, consent where required).

## Cash billing configuration (related launch items)

- `KEPOLI_CASH_WHATSAPP`: collection WhatsApp number shown to owners
  for cash payment (placeholder until set — the UI says so honestly).
- `KEPOLI_CAPTCHA_SECRET`: optional Turnstile secret; when set, public
  signup requires a captcha token (fail-closed seam in
  `sales/billing_views.py`).
- Trial 14 days (`KEPOLI_TRIAL_DAYS`, legacy name still read), grace
  7 days (`Tenant.GRACE_PERIOD_DAYS`), prices 99 / 149 / 249 MAD.
- Daily cron: `python manage.py enforce_subscriptions --apply`
  (generates cash invoices, applies grace/suspend transitions).
