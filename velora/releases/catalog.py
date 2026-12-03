"""Velora's versions and release notes, in one place.

Velora uses semantic versioning (MAJOR.MINOR.PATCH), as seen by the businesses that use it:

- MAJOR: a change owners should hear about (a new way of working, something they must act on).
  Shown once in the workspace as "What's new", and can be emailed with
  ``python manage.py announce_release``.
- MINOR: new features that fit how owners already work. Listed on the What's new page.
- PATCH: fixes and small polish. Listed on the What's new page.

To cut a release, add an entry at the TOP of RELEASES, add the same version to CHANGELOG.md,
and set the frontend's package.json "version" to match. See docs/RELEASES.md.

Notes are written for business owners, not developers: what changed for them, in plain words.
A highlight's ``page`` is a dashboard page (``plan`` opens /dashboard/<business>/plan).
"""

from dataclasses import dataclass, field
from datetime import date

MAJOR, MINOR, PATCH = 'major', 'minor', 'patch'

# Announcements started with this release. Earlier ones are history, never shown as new.
ANNOUNCEMENTS_FROM = (2, 0, 0)


@dataclass(frozen=True)
class Highlight:
    title: str
    body: str
    page: str = ''          # dashboard page to open, e.g. "plan", "settings"
    action: str = ''        # button label for that page


@dataclass(frozen=True)
class Release:
    version: str
    date: date
    title: str
    summary: str
    highlights: tuple = field(default_factory=tuple)

    @property
    def parts(self):
        return parse(self.version)

    @property
    def kind(self):
        major, minor, patch = self.parts
        if minor == 0 and patch == 0:
            return MAJOR
        return PATCH if patch else MINOR

    @property
    def announce(self):
        """Major releases are told to owners: once in the workspace, and by email if sent."""
        return self.kind == MAJOR and self.parts >= ANNOUNCEMENTS_FROM

    def as_dict(self):
        return {
            'version': self.version,
            'date': self.date.isoformat(),
            'kind': self.kind,
            'title': self.title,
            'summary': self.summary,
            'highlights': [
                {'title': h.title, 'body': h.body, 'page': h.page, 'action': h.action} for h in self.highlights
            ],
        }


def parse(version):
    """'2.1.0' -> (2, 1, 0). Raises ValueError for anything else."""
    parts = str(version).strip().lstrip('v').split('.')
    if len(parts) != 3 or not all(p.isdigit() for p in parts):
        raise ValueError(f'Not a MAJOR.MINOR.PATCH version: {version!r}')
    return tuple(int(p) for p in parts)


# Newest first.
RELEASES = (
    Release(
        version='4.0.0',
        date=date(2026, 12, 3),
        title='Show off your work',
        summary='Your booking page can now show your best work. Post photos of finished looks, add a short '
                'caption and link each one to the service it shows, so customers can see what they are '
                'booking and book it straight from the photo. This update also fixes saved logos, '
                'setup progress and booking times.',
        highlights=(
            Highlight(
                'Post your work',
                'Add photos of your best braids, nails, cuts or treatments on the new Our work page. '
                'They appear on your booking page, newest first, in the order you choose.',
                page='work', action='Add your first photos',
            ),
            Highlight(
                'Book straight from a photo',
                'Link a photo to a service and customers get a “Book this” button right under it.',
                page='work', action='Open Our work',
            ),
            Highlight(
                'Your logo and details stay saved',
                'Logos you upload no longer disappear after you log out and back in, and every detail '
                'you enter shows in your workspace. If you close the tab while setting up, Velora takes '
                'you back to the step you were on.',
                page='settings', action='Check your details',
            ),
            Highlight(
                'Times that match your business',
                'Booking links, confirmations and reminders use your business’s time zone, in 12-hour '
                'or 24-hour time (your choice in Settings), with open times grouped into morning, '
                'afternoon, evening and night.',
                page='settings', action='Choose your clock',
            ),
        ),
    ),
    Release(
        version='3.0.0',
        date=date(2026, 11, 30),
        title='Your team gets their own bookings',
        summary='Customers can pick their favourite stylist or makeup artist and rebook them in one tap. '
                'Each team member now gets a WhatsApp message when a booking is made for them, moved, '
                'reassigned or cancelled, and has a private link that shows only their own appointments. '
                'Owners still see and manage every booking.',
        highlights=(
            Highlight(
                'Rebook your favourite',
                'Customers can choose the person they love, like their favourite makeup artist, '
                'and book them again every time in one tap.',
                page='bookings', action='See your bookings',
            ),
            Highlight(
                'WhatsApp alerts for your team',
                'Add a team member’s WhatsApp number and they hear straight away when a booking is made '
                'for them, moved, reassigned or cancelled.',
                page='team', action='Add WhatsApp numbers',
            ),
            Highlight(
                'Each person sees their own day',
                'Every team member gets a private link that shows only their own appointments. '
                'Set it up on the Team page.',
                page='team', action='Open Team',
            ),
            Highlight(
                'You still see everything',
                'Owners and managers keep the full picture: every booking, every team member, as before.',
            ),
        ),
    ),
    Release(
        version='2.0.0',
        date=date(2026, 11, 30),
        title='Plans, M-Pesa payments and helpful tips',
        summary='Velora now has simple monthly plans you pay for with M-Pesa, a week free to start, '
                'and tips beside your forms so your booking page looks its best.',
        highlights=(
            Highlight(
                'Choose the plan that fits',
                'Basic, Standard and Premium, compared side by side on the new Pricing page. '
                'Pay from your phone with an M-Pesa prompt, no card needed.',
                page='plan', action='See your plan',
            ),
            Highlight(
                'Seven free days to start',
                'Not ready to pay yet? Pick a plan and use it free for a week, then pay when you are ready.',
            ),
            Highlight(
                'Plan & billing in your workspace',
                'See your plan, when it renews and your M-Pesa receipts in one place. '
                'Velora reminds you a few days before it runs out, so bookings never stop.',
                page='plan', action='Open Plan & billing',
            ),
            Highlight(
                'Tips as you set up',
                'Illustrated tips beside your profile, services and opening hours show what a great '
                'booking page looks like.',
                page='services', action='Review your services',
            ),
        ),
    ),
    Release(
        version='1.1.0',
        date=date(2026, 11, 29),
        title='A calmer booking page and easier sign-in',
        summary='A fresh look for the page your customers book on, and quicker ways to sign in.',
        highlights=(
            Highlight('A new booking page',
                      'Photos, clear steps and a Continue button that walks customers from service to time '
                      'to details. Manage booking and My bookings match it.'),
            Highlight('Continue with Google',
                      'You and your customers can sign in with a Google account, no new password to remember.'),
            Highlight('Forgot password',
                      'Owners and customers can reset a forgotten password from the sign-in page by email.'),
            Highlight('Select a business, restyled',
                      'Your businesses at a glance, with the one you opened last ready to go.'),
        ),
    ),
    Release(
        version='1.0.0',
        date=date(2026, 11, 28),
        title='Velora is live',
        summary='Online bookings for salons, barbershops, spas and beauty studios, at getvelora.co.ke.',
        highlights=(
            Highlight('Your own booking page',
                      'Share getvelora.co.ke/book/your-business and customers book any time, day or night.'),
            Highlight('Your workspace',
                      'Bookings, customers, services, team, opening hours, payments and analytics in one place.'),
            Highlight('Emails on every booking',
                      'You and your customer both hear about every booking, change and cancellation.'),
            Highlight('WhatsApp and Telegram',
                      'Customers can book and get reminders in the chat apps they already use.'),
            Highlight('Customer accounts',
                      'Regulars can save their details and rebook in a couple of taps.'),
        ),
    ),
)

CURRENT = RELEASES[0]
VERSION = CURRENT.version


def get_release(version):
    try:
        wanted = parse(version)
    except ValueError:
        return None
    return next((r for r in RELEASES if r.parts == wanted), None)


def newer_than(version):
    """Releases after ``version`` (newest first). Everything when version is empty or unknown."""
    try:
        floor = parse(version) if version else (-1, -1, -1)
    except ValueError:
        floor = (-1, -1, -1)
    return [r for r in RELEASES if r.parts > floor]
