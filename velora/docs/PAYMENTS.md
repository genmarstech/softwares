# Plans and M-Pesa payments

Owners create an account, choose a plan and pay for it by M-Pesa before the workspace
opens (the pricing doc, "Velora pricing tiers and onboarding requirements"). The code is in
the `billing` app.

## Plans

| | Basic | Standard | Premium |
| --- | --- | --- | --- |
| KES per month | 400 | 750 | 1,000 |
| First month for a new owner | 400 | 350 | 350 |
| Businesses | 2 | 5 | 10 |
| Team members per business | 5 | 15 | 30 |

The numbers live in `billing/plans.py` and nowhere else on the server. The public Pricing
page asks `GET /billing/plans/` for them, so changing a limit there needs no frontend deploy.
Standard and Premium limits are the doc's suggestions.

- One plan covers all of an owner's businesses. A month is 30 days.
- After it runs out the workspace keeps working for 3 more days, then every owner page answers
  `402 subscription_required` and the frontend sends the owner to the plan page. Public booking
  pages keep working, so clients are never turned away because of a late renewal.
- Paying for the plan you are on adds 30 days to what is left. Paying for another plan starts it
  today, and the unused days of the old one are carried over at their value (15 days of Basic
  become 8 days of Standard).
- Going over a limit answers `403 plan_limit` with a sentence that names the next plan up. The
  count is taken under a lock, so two tabs cannot both slip under it.

### Skipping payment at onboarding

An owner still chooses a plan, but may press "Skip for now" instead of paying
(`POST /billing/trial/`). The plan then runs free for 7 days (`TRIAL_DAYS`), once per owner,
with its limits. The workspace shows a reminder and a Plan & billing page to pay from;
paying during the free days starts the paid month when they end, so nothing is lost. When the
days run out without a payment, the workspace closes (402) like an unpaid plan.

### First-month offer

Standard and Premium cost KES 350 for the first month, once per owner. It is remembered in
`FirstMonthOffer` by the M-Pesa number that paid, the email and the account, and the row outlives
the account, so a second account paying from the same number, or one whose profile has that
number, pays the full price. Someone with a new email and a different M-Pesa number cannot be
told apart from a new owner.

The plan page shows the price for the number typed in, and the payment request carries that
price. If it no longer holds, nothing is charged and the answer is `409 price_changed` with the
real amount.

### Owners from before the paywall

Migration `billing/0002` gives every owner who already had a business 14 days on the cheapest
plan that fits what they run. It is not a payment, so the first-month offer is still theirs.

### Early access (friends, family, early testers)

The Velora team can let an owner use every feature without paying. While it lasts the
subscription's state is `early_access`, the workspace opens with no plan step, Premium's
limits apply, and the dashboard shows an "Early access" label. It can have an end date or
none. When it ends the owner is back on whatever they had paid for, or the plan page.

Two ways to give it:

- **To an existing owner:** admin, Billing > Subscriptions. Open the owner (or add a row for
  them), tick *Early access*, and set *Early access until* if it should end. The list also has
  actions "Give early access (no end date)", "for 90 days" and "Remove early access".
- **A sign-up link:** admin, Billing > Early access links > Add. Set who it is for, when the
  link stops working (*Expires at*), how many owners can use it (*Max uses*), and how long
  each owner's early access lasts from the day they join (*Access days*; empty = no end).
  Save, then copy the link (`https://getvelora.co.ke/early-access/<code>`). Tick *Revoked* (or
  use the list action) to switch a link off at once; owners who already joined keep their
  early access until its own end date.

The link's page says signing up with it costs nothing. The code is kept in the browser
through sign-up (email or Google, or logging in to an existing account) and redeemed with
`POST billing/early-access/claim/ {code}` before the plan step. A link counts once per owner.

From the command line (prod: `docker compose exec api python manage.py ...`):

```
python manage.py early_access link "Friends & family" --valid-days 14 --max-uses 20 --access-days 90
python manage.py early_access grant someone@example.com [--days 90]
python manage.py early_access remove someone@example.com
python manage.py early_access list
```

## How a payment works

```
Pay pressed ─> POST /billing/checkout/ ─> row written (pending) ─> STK push ─> prompt on the phone
                                                                                  │
   Safaricom ─> POST /billing/stk/hook/<secret>/  (normal path) ──────────────────┤
   browser polls GET /billing/payments/<id>/ ─> STK query after 20s, every 10s ───┤ first one
   scheduler runs reconcile_mpesa every minute ─> STK query ──────────────────────┘ settles it
                                                                                  │
                                    paid (30 days added once) / cancelled / failed / expired
```

What makes it hold up:

- **No double prompts.** Each press of Pay carries a `request_id`; a retry after a dropped
  connection gets the first payment back. While a prompt is open (3 minutes), another press is
  refused with `409 payment_in_progress` and the page carries on waiting for the first one.
- **No double months.** The payment row is locked while it is settled and `applied` is set in the
  same transaction, so repeated callbacks, or a callback racing a status check, add the month once.
  Receipt numbers are unique.
- **Lost callbacks.** If the tunnel is down or Cloudflare challenges Safaricom, the status checks
  (from the open page and from the scheduler) ask Safaricom directly and settle the payment.
- **Late success.** If the page has given up (expired after 3 minutes) and the money arrives
  anyway, the plan still switches on.
- **Timeouts sending the push** are never resent, since the prompt may already be on the phone. The
  payment waits for its callback, which is matched by phone and amount.
- **Every callback is stored** in `MpesaCallback`, matched or not, so a payment that matched
  nothing can be found in the admin (Plans and payments → Mpesa callbacks).
- Cancelled, wrong PIN, not enough balance and phone unreachable each get their own message.

Daraja does not sign callbacks. The callback address carries a secret (derived from
`SECRET_KEY`, or `MPESA_CALLBACK_SECRET`); a wrong one is a 404. Changing `SECRET_KEY` changes the
address, which is fine because it is sent with every push.

## Settings

All in `.env` (never commit it):

| Name | What |
| --- | --- |
| `MPESA_BASE_URL` | `https://sandbox.safaricom.co.ke` or `https://api.safaricom.co.ke` |
| `MPESA_CONSUMER_KEY`, `MPESA_CONSUMER_SECRET` | From the Daraja app |
| `MPESA_CONSUMER_PASSKEY` | The Lipa na M-Pesa Online passkey Safaricom emailed |
| `MPESA_SHORT_CODE` | PayBill number, or for Buy Goods the store (head office) number |
| `MPESA_TILL_NUMBER` | Buy Goods only: the till that receives the money |
| `MPESA_TRANSACTION_TYPE` | `CustomerPayBillOnline` or `CustomerBuyGoodsOnline` |
| `MPESA_CALLBACK_BASE_URL` | Optional. Empty means "the address the request came in on", which is `https://api.getvelora.co.ke` behind the tunnel |
| `VELORA_PAYWALL` | `0` turns the paywall off (it is off under `manage.py test`) |

STK push needs no callback registration with Safaricom: the address goes with each push. It must
be reachable from the internet over https, and Cloudflare must not put a challenge in front of
`/billing/stk/hook/` (check Security → WAF / Bot Fight Mode if callbacks never arrive; payments
still settle through the status checks, just slower).

## Checking it

```bash
docker compose exec api python manage.py mpesa_check   # asks Safaricom for a token; charges nothing
```

The first real payment is best made by an owner account of your own, on Basic, from your own
phone. Watch it in the admin under Plans and payments.
