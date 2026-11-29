# Sign in with Google

Business owners (on `/login` and `/register`) and customers (on a business's
booking link) can sign in with Google. The code is `identity/google.py` (talking
to Google), `identity/views.py` (start, callback, owners) and
`customers/services.py` (customers).

## Setting it up

1. Google Cloud Console > APIs & Services > Credentials > the OAuth client
   (type "Web application").
2. **Authorized JavaScript origins**: the frontend addresses.

   ```
   https://getvelora.co.ke
   https://www.getvelora.co.ke
   http://localhost:5173
   ```

3. **Authorized redirect URIs**: the API's callback. It is on the API, not the
   frontend, because the session cookie belongs to the API's address; a callback
   anywhere else signs the person in on a cookie the app never reads.

   ```
   https://api.getvelora.co.ke/idn/api/auth/google/callback/
   http://localhost:8000/idn/api/auth/google/callback/
   http://localhost:8002/idn/api/auth/google/callback/
   ```

   The trailing slash matters: Google compares the address exactly.

4. Put the client ID and secret in `.env.production` (and `.env` for local
   development), never in git:

   ```
   GOOGLE_CLIENT_ID=....apps.googleusercontent.com
   GOOGLE_CLIENT_SECRET='...'
   ```

   Then `docker compose up -d --build`. With either value empty, the endpoints
   404 and the frontend hides the button. The frontend asks the server
   (`google_sign_in` on `idn/api/auth/me/` and `cu/session/`), so there is no
   frontend setting.

5. While the OAuth consent screen is in "Testing", only the test users listed
   there can sign in. Publish it to let everyone in.

## How accounts are matched

- **Owners** are matched by email, which is unique and which Google has
  verified. An unknown email creates an owner with no password, who lands on
  business set-up like any new sign-up. They can set a password later with
  "Forgot password".
- **Customers** are known by phone number, which Google does not give. A Google
  sign-in finds the account it was linked to before (`google_sub`), or the one
  account with that email. Otherwise (a new customer, or one email on several
  accounts) the customer is asked for their name and WhatsApp number once. A
  number that already belongs to another account is refused, so a Google
  account cannot claim a stranger's number.
- Google must say the email is verified, and switched-off accounts stay out.

Refusals come back to the frontend as `?google_error=` `cancelled`, `expired`,
`unverified`, `inactive` or `failed`; `velora-software/src/lib/api/google.ts` in the frontend repo has the
wording for each.
