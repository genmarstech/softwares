# Velora admin console and support tickets

The admin console lives at `/admin` on the site (frontend). It is only for accounts with
**staff status** (`is_staff`). The API under `ops/admin/` refuses everyone else (403).

Make someone a team member: `python manage.py createsuperuser`, or in the console
(Owners & team > open the account > "Make Velora team", superusers only).

## What is traced

| What | Where it comes from | Console page |
|---|---|---|
| Browser crashes, unhandled promise errors, failed API calls (5xx, timeouts, offline) | `src/lib/errorReporting.ts` posts to `ops/errors/report/` | Errors |
| Server exceptions and anything logged at ERROR (notifications, M-Pesa, bots) | `ops.errors.DatabaseErrorHandler` on the root logger | Errors |
| Requests Velora turned down (400, 402, 403, 404 on known routes, 409, 429...) | `ops.middleware.TraceMiddleware` | Errors (Rejected requests) |
| Every create / change / delete of accounts, businesses, services, team, hours, bookings, customers, plans, payments, early access links, channel settings, tickets, with a before/after diff | model signals in `ops/audit.py` | Activity log |
| Log ins, log outs, failed log ins, rate-limit blocks, messages that failed | auth signals, middleware | Activity log |
| Red flags (failed or stuck payments, late or failed messages, crashes, repeated failed log ins, booking spam, owners stuck in set up, no opening hours, tickets without a reply...) | `ops/flags.py`, worked out live | Red flags |

Errors are grouped by fingerprint: one bug is one row with a count; the latest 50
occurrences are kept. A resolved error that happens again opens itself ("came back").

Passwords, tokens and onboarding drafts are never written to the activity log.

## Support tickets

Owners open tickets from **Support** in their dashboard (`/dashboard/<slug>/support`, or
`/support`, which also works for owners still setting up). The team answers in the console;
replies can be internal team notes. Emails:

- New ticket or owner reply: to `VELORA_SUPPORT_EMAILS` (comma-separated), or every active
  staff account when it is empty. A reply goes to the assignee if there is one.
- Team reply: to the owner, with a link back to the ticket.

## Managing

- Pause a business's booking page (customers see "This booking page is paused"), with a reason.
- Deactivate / reactivate an account (ends their sessions), log someone out everywhere.
- Give or end early access, make or revoke early access links (same as `manage.py early_access`).
- Send a failed message again.

Every one of these is itself written to the activity log.

Keep the tables small: `python manage.py prune_ops --days 365` (monthly is plenty).
