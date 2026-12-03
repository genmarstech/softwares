# Deploying Velora

| Part | Where | Address |
| --- | --- | --- |
| Frontend (Vite + React, `frontend-reusable-modules/velora-software`) | Vercel | `https://getvelora.co.ke`, `https://www.getvelora.co.ke` |
| Backend (this folder) | Docker Compose on the office computer | `https://api.getvelora.co.ke` through Cloudflare Tunnel |

```
browser ─https─> Cloudflare ─tunnel─> cloudflared (host, systemd) ─> 127.0.0.1:8002
                                                                      nginx (web)
                                                   /static/ /media/ ┘    └─> gunicorn (api) ─> Postgres (bookingdb)
                                                                          scheduler ────────┘
```

## Containers

`docker-compose.yml` runs these services:

- **proddb**: the production Postgres 17, on the `velora_proddb_data` volume, with no host port. It uses
  `DB_NAME` / `DB_USER` / `DB_PASSWORD` from `.env.production`. It started on 2026-11-28 as a copy of the
  development database.
- **bookingdb**: the development Postgres for `runserver`, on `velora_bookingdb_data`, published on
  `127.0.0.1:5432` only. Production never reads or writes it.
- **migrate**: runs `migrate` and `collectstatic` on every `up`, then exits. `api` and `scheduler`
  wait for it.
- **api**: gunicorn, 3 workers.
- **web**: nginx. Serves `/static/` and `/media/` (business logos, on the `velora_prod_media` volume;
  `./media` stays the development copy) and
  proxies everything else. It sets `X-Forwarded-Proto` and `X-Forwarded-For` (from
  `CF-Connecting-IP`) itself, so Django (`BEHIND_PROXY=1`) can trust them.
- **scheduler**: `python manage.py run_scheduler`. Runs `process_notifications` and `reconcile_mpesa`
  (M-Pesa payments whose callback never came, docs/PAYMENTS.md) every minute, and
  `send_summary_reports --days 7` once a week (Monday from 07:00 Nairobi). Whether this week's summary
  went out is read from the notifications table, so a restart does not skip or repeat it. This replaces
  the cron entries in the README.

- **backup**: one backup right away, then one every 24 hours, into `./backups`: `velora_<date>.dump`
  (`pg_dump -Fc` of proddb) and `media_<date>.tar.gz` (the logos). It keeps 14 days.

Everything has `restart: unless-stopped`, so the stack comes back after a reboot once Docker starts
(`sudo systemctl enable docker`).

## Settings

Compose reads `.env` first, then `.env.production` on top of it (copy it from `.env.production.example`).
`.env.production` holds what differs in production: `DEBUG=False`, its own `SECRET_KEY`, `ALLOWED_HOSTS`,
`FRONTEND_URL`, `CORS_ALLOWED_ORIGINS`, `CSRF_TRUSTED_ORIGINS`, and the bot tokens.

- Put a value in single quotes if it contains `$`. Compose would otherwise read it as a variable.
- Leave a line out (or commented) instead of empty. An empty value in `.env.production` wipes the one in `.env`.
- Use the exact names the settings read (`RESEND_API_KEY`, `VELORA_EMAIL_FROM`, …). An unknown name is
  silently ignored.
- After editing either file, run `docker compose up -d --force-recreate api scheduler`. `restart` does not
  re-read them.

The site and the API are the same site (`getvelora.co.ke`), so the session cookie works with
`SameSite=Lax`. A Vercel preview URL (`*.vercel.app`) is a different site: it can show public pages but
cannot sign in.

`check --deploy` reports `mail.E001` for the console `MAILERS` backend. Nothing sends through Django's
mailer (email goes through Resend in `notifications/providers.py`), so this can be ignored.

## Run it

```bash
cp .env.production.example .env.production   # fill it in
docker compose up -d --build
docker compose ps                             # api healthy, migrate exited 0
curl -I -H 'Host: api.getvelora.co.ke' http://127.0.0.1:8002/admin/login/
docker compose exec api python manage.py createsuperuser   # only on an empty proddb
```

Update after a merge: `git pull && docker compose up -d --build`.
Logs: `docker compose logs -f api scheduler`.

If port 8002 is taken by a dev `runserver`, stop that first.

## Backups

This computer is the only place production lives, so a dead disk or a stolen laptop loses everything
that is only in `./backups`. Copy the folder somewhere else regularly, for example to an external drive
or to cloud storage. The newest dump plus the newest media tarball is a complete copy.

Restore into an empty proddb:

```bash
docker compose stop api scheduler web
docker exec -i velora_prod_db sh -c 'dropdb -U "$DB_USER" "$DB_NAME" && createdb -U "$DB_USER" "$DB_NAME"'
docker exec -i velora_prod_db sh -c 'pg_restore -U "$DB_USER" -d "$DB_NAME" --no-owner --exit-on-error' < backups/velora_<date>.dump
docker compose run --rm --no-deps -v "$PWD/backups:/b:ro" --entrypoint sh migrate -c 'tar -xzf /b/media_<date>.tar.gz -C /app/media'
docker compose up -d
```

Try a restore once before you need one.

## Logos and photos

Uploaded logos live in the `prod_media` Docker volume (mounted at `/app/media` in the API and served by
nginx at `/media/`). The volume survives `docker compose up -d --build` and `down`, but **not**
`docker compose down -v`, `docker volume prune`, or `reset_velora` without `--keep-media`. Never use `-v`
on this stack.

Set `VELORA_API_URL=https://api.getvelora.co.ke` in `.env.production`: every logo address is built from
it, so the site always gets an https link on the API's own domain.

To check that every logo a business uploaded is still on disk:

```bash
docker compose exec api python manage.py check_media
```

It lists any business whose logo file is missing. Put those back from the newest `backups/media_*.tar.gz`
(the last command of the restore above), or ask the owner to upload it again in Settings.

## Starting again from empty

`reset_velora` deletes every account, business, booking, payment and logo, and keeps the schema.
Plans and release notes live in code, so nothing needs seeding afterwards. Back up first; the
`before-reset_` names keep these files out of the 14-day clean-up:

```bash
stamp=$(date +%F_%H%M)
docker exec velora_prod_db sh -c 'pg_dump -U "$DB_USER" -d "$DB_NAME" -Fc' > backups/before-reset_$stamp.dump
docker compose exec -T api tar -czf - -C /app/media . > backups/before-reset_media_$stamp.tar.gz
docker compose exec api python manage.py reset_velora          # dry run: shows what would go
docker compose exec api python manage.py reset_velora --yes    # deletes it
```

Restoring one of those dumps works like any other (above). Anyone signed in when it runs is signed
out, because their account no longer exists. No admin login survives; `createsuperuser` makes one.

## Cloudflare

The computer already runs a locally managed tunnel (`/etc/cloudflared/config.yml`, tunnel
`85c2e244-…`) for `api.genmars.co.ke`. Velora joins it:

1. In `/etc/cloudflared/config.yml`, before the final `- service: http_status:404`:
   ```yaml
     - hostname: api.getvelora.co.ke
       service: http://127.0.0.1:8002
   ```
   then `sudo systemctl restart cloudflared`.
2. DNS in the `getvelora.co.ke` zone: `CNAME api → 85c2e244-da77-4d11-b9c2-12d23b13a126.cfargotunnel.com`,
   **proxied**. Do not use `cloudflared tunnel route dns`: its `cert.pem` belongs to genmars.co.ke.
3. Vercel's records (`A @ 76.76.21.21`, `CNAME www cname.vercel-dns.com`, or whatever Vercel shows)
   must be **DNS only**.
4. SSL/TLS → Edge Certificates → **Always Use HTTPS** on.

## Vercel

Import `genmarstech/frontend-reusable-modules`, root directory `velora-software`, framework Vite.
Environment variables (Production; they are read at build time, so redeploy after changing them):

```
VITE_API_URL=https://api.getvelora.co.ke/
VITE_SITE_URL=https://getvelora.co.ke
```

Add the domains `getvelora.co.ke` and `www.getvelora.co.ke` (redirect www to the apex).

## Bots and email

- Telegram: `docker compose exec api python manage.py telegram_webhook --url https://api.getvelora.co.ke`
- WhatsApp (Meta app > WhatsApp > Configuration): Callback URL
  `https://api.getvelora.co.ke/bots/whatsapp/webhook/`, Verify token = `WHATSAPP_VERIFY_TOKEN`,
  subscribe to `messages`.
- Resend: email is sent from `info@getvelora.co.ke`, set by `VELORA_EMAIL_FROM` and `RESEND_API_KEY` in
  `.env.production`. Nothing sends until `getvelora.co.ke` is verified in Resend (Domains → add it, then put
  its DNS records in Cloudflare as **DNS only**). Until
  then sends fail and the scheduler retries them (5, 15, 45 minutes), then marks them failed.
