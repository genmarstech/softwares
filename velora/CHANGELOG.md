# Velora changelog

Velora follows [semantic versioning](https://semver.org), counted from what business owners see:

- **Major** (3.0.0): something owners should hear about. Shown once in the workspace as
  "What's new", and emailed with `python manage.py announce_release --send`.
- **Minor** (2.1.0): new features that fit how owners already work.
- **Patch** (2.0.1): fixes and polish.

The notes the app shows live in [`releases/catalog.py`](releases/catalog.py). Keep this file in
step with it (a test checks the versions match). How to cut a release: [docs/RELEASES.md](docs/RELEASES.md).

## 4.0.0 · 2026-12-03 · Show off your work

- Our work: owners post photos of their work (caption, optional linked service, show/hide, reorder) from the workspace.
- Booking pages show the photos in a gallery with a full-screen view and "Book this" for linked services.
- Photos are shrunk on upload (1600px + 640px thumbnail) and stripped of location data; plan limits 30 / 60 / 120 per business.
- Fixes: uploaded logos and business details stay saved; onboarding resumes where it was left, across devices (softwares#54, frontend#53).
- Fixes: booking times follow the business's time zone, 12- or 24-hour clock (Settings), open times grouped morning/afternoon/evening/night (softwares#53, frontend#52).

## 3.0.0 · 2026-11-30 · Your team gets their own bookings

- Customers can choose and rebook their favourite team member.
- Team members with a WhatsApp number get a message when a booking is made for them, moved, reassigned or cancelled.
- Each team member has a private link showing only their own appointments (set up on the Team page).
- Owners and managers still see and manage every booking.

## 2.0.0 · 2026-11-30 · Plans, M-Pesa payments and helpful tips

- Plans: Basic, Standard and Premium, with a public Pricing page and a plan step before the workspace opens.
- M-Pesa checkout (STK push) with first-month offer, callbacks and reconciliation.
- Seven free days: owners can skip paying at onboarding and pay later from the workspace.
- Plan & billing page in the workspace, with receipts; reminders on Overview and in the bell before a plan runs out.
- Illustrated good-practice tips beside onboarding, service, hours and settings forms.

## 1.1.0 · 2026-11-29 · A calmer booking page and easier sign-in

- Public booking page restyled (spa look, photos, Continue flow); Manage booking and My bookings match.
- Continue with Google for owners and customers.
- Forgot password for owners and customers.
- Select a business restyled; Default opens the business used last.
- Business creation is faster and safe to retry; logos scaled on upload.
- Dashboard URLs use the business slug.

## 1.0.0 · 2026-11-28 · Velora is live

- Public booking pages at getvelora.co.ke/book/&lt;business&gt;.
- Owner workspace: bookings, customers, services, team, schedule, channels, payments, analytics, notifications, settings.
- Emails to both customer and business on every booking event (Resend).
- WhatsApp (Meta Cloud API) and Telegram booking bots.
- Customer accounts, rebooking and share-your-link setup step.
- Production on Docker behind Cloudflare Tunnel, nightly backups.
