# Releases and "What's new"

Velora has one product version, `MAJOR.MINOR.PATCH`, counted from what business owners notice.

| Bump | When | What owners get |
| --- | --- | --- |
| Major (3.0.0) | A change owners should hear about: a new way of working, or something they must act on | A "What's new" window once in the workspace, and an email if you send one |
| Minor (2.1.0) | New features that fit how owners already work | Listed on the public What's new page (/whats-new) |
| Patch (2.0.1) | Fixes and polish | Listed on the What's new page |

## Where it lives

- `releases/catalog.py`: every version and its notes. The API, the workspace window, the
  /whats-new page and the email all read from here. Write notes for owners, in plain words.
- `CHANGELOG.md`: the same versions, for the team. A test fails if the two disagree.
- Frontend `velora-software/package.json` `"version"`: shown in the workspace sidebar and the site footer.
- Frontend `src/components/WelcomeTour.tsx`: the tour a new owner gets once, on their first visit to the
  workspace, instead of release notes (`welcomed` on `OwnerReleaseState`; finishing it marks every
  release up to now as read). When a major release adds something an owner would want on day one,
  add a step there too.

## Cutting a release

1. Add the release at the top of `RELEASES` in `releases/catalog.py` (version, date, title, summary,
   two to four highlights; a highlight's `page` is a dashboard page such as `plan` or `team`).
2. Add the same version at the top of `CHANGELOG.md`.
3. Set the frontend `package.json` version to match.
4. Merge both PRs. Vercel deploys the frontend. On the server: `git pull && docker compose up -d --build` in `velora/`.
5. Tag it: `git tag v3.0.0 && git push origin v3.0.0` (or create a GitHub release with that tag).

Owners who signed in before the release see the window once, on their next visit to the workspace.
People who sign up after a release never see it as new.

## Emailing a major release

Run inside the API container on the server (`docker compose exec api ...`):

```bash
python manage.py announce_release                         # dry run: who would get it
python manage.py announce_release --test you@example.com  # one sample to yourself
python manage.py announce_release --send                  # everyone who has not had it
```

- Goes to active owners of at least one business, from `VELORA_EMAIL_FROM` (info@getvelora.co.ke) via Resend.
- Each owner gets each release once (`ReleaseEmail`), so it is safe to run again after a failure.
- Each email has a "Stop update emails" link (the /email-preferences page) and a one-click
  List-Unsubscribe header. Set `VELORA_API_URL=https://api.getvelora.co.ke` in `.env.production`
  so the one-click unsubscribe reaches the API; without it the header points at the web page.
- Only major releases can be sent, unless you add `--force`.
