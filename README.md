# Mana Cinema backend (Django + MySQL)

**Deploying to the VPS:** see [DEPLOY.md](DEPLOY.md).

REST API for the Mana Cinema app plus the Django admin dashboard. Admins (superusers)
manage everything in `/admin/`. There is no admin area inside the app.

## Setup

Needs Python 3.10+ (Django 5.2 LTS, which supports MySQL 8.0).

```bash
cd manaBcinemaBackend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
# .env already holds the MySQL + Google settings; see .env.example for every option.
```

Create the database once on the MySQL server (if it doesn't exist yet):

```sql
CREATE DATABASE mana_cinema CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
```

Then:

```bash
python manage.py migrate
python manage.py seed_content      # 30 starter quiz levels + daily challenge setup (safe to re-run)
python manage.py createsuperuser   # your admin login for /admin/
python manage.py runserver 0.0.0.0:8000
```

The MySQL server must accept connections from wherever Django runs
(firewall on port 3306 and a MySQL user allowed from that host).

## Google Sign-In

The OAuth client comes from `google_client_secret.json` (the "web" client JSON from
Google Cloud Console). In Google Cloud Console → APIs & Services → Credentials → that
client, add this **Authorized redirect URI**:

- local development: `http://localhost:8000/api/auth/google/callback/`
- production: `https://<your-domain>/api/auth/google/callback/`

Google does not accept bare IP addresses (like `http://72.60.221.198:8000`) as redirect
URIs, so production needs a domain with HTTPS. Put the same URL in
`GOOGLE_REDIRECT_URI` in `.env` when running behind a proxy. Also add your test
accounts under "OAuth consent screen → Test users" while the app is in testing.

Flow: the app opens `/api/auth/google/start/` in a browser, Google sends the user back
to `/api/auth/google/callback/`, the server swaps the code using the client secret,
then redirects to the app (`manacinema://auth/google?ticket=…`); the app swaps the
ticket for its API token. A Google account is linked to an existing account with the
same verified email.

## Question images (Cloudflare R2)

Questions can have an optional picture, e.g. "guess the character" levels: in
**Quiz → Questions** upload the image, leave the question empty (it becomes
"Who is this character?") and put four names as the answers. Uploads are checked (JPG,
PNG, WebP or GIF, up to 8 MB), resized to 1280 px, converted to WebP and stored in the R2
bucket under `mana-cinema/questions/`. Replacing or deleting a question removes the old file.

Set these in `.env` (without `R2_BUCKET`, images are saved in `./media` for local testing):

```
R2_BUCKET=byte-bodh
R2_ENDPOINT_URL=https://<account-id>.r2.cloudflarestorage.com
R2_ACCESS_KEY_ID=...
R2_SECRET_ACCESS_KEY=...
R2_PUBLIC_URL=https://pub-<id>.r2.dev
```

The bucket needs public access turned on (the r2.dev URL or a custom domain) so the app
can load images. The API returns each unlocked level's `image` URL (or `null`).

## Daily challenges

Two challenges are created every day from the two **Challenge templates**: they open at
00:00 IST and close at 12:00 IST (`DAILY_CHALLENGE_START` / `DAILY_CHALLENGE_END` in
`.env`). Every player gets their **own** 10 questions, drawn at random from all active
**level questions** (Quiz → Questions) when they start, in their own order and with the
four answers shuffled. So a second account can't be fed "Q3 is option C", and one
player's two challenges on the same day don't repeat a question. Add levels and they're
used by challenges too. Players get one attempt; questions are served one at a time
and timed on the server (15 s each). Ranking: most correct answers first; equal scores go
to the player with less total time. Every challenge has its own board in the app's
Leaderboard tab (`GET /api/challenges/history/` lists them).
When a challenge closes, 1st / 2nd / 3rd get 200 / 150 / 100 coins automatically.

- Edit a template to change future days (title, icon, question count, timer, prizes). Edit a **Daily challenge** to change one day: title, start/end
  time, prizes and questions per player. Times in the admin are IST.
- Creation and prize payment happen on demand when the app or the admin loads challenges.
  As a safety net, also run `python manage.py daily_challenges` from cron every 5 minutes.
- To retire a level, untick "is active": it stops appearing in levels and new draws.

## Redemptions and gift cards

There's no reward catalog. A player with at least 1,500 coins taps Redeem, which holds
1,500 coins (`MIN_REDEEM_COINS`). In **Rewards → Redemptions**, open the request and either:

- **Approve**: choose any gift card worth ₹20 to ₹80 (`GIFT_CARD_MIN_INR` / `GIFT_CARD_MAX_INR`):
  pick the brand (PhonePe, Flipkart, Amazon Pay, Google Play, or Other with a name),
  enter its value, number, PIN and expiry, set status to Approved and save. You can also
  pick a card you added earlier under Gift cards.
- **Reject**: set status to Rejected with a reason; the coins are refunded.

Card numbers and PINs are encrypted in the database with `GIFT_CARD_ENCRYPTION_KEY`.
The admin only ever sees the last 4 digits; the player sees the full number and PIN in
the Wallet, copies them and redeems the card in the PhonePe / Flipkart app.

## Invites (referral codes)

Every player has a 7-character invite code (Account → Invite Friends). A new player can
enter it when signing up, or within 7 days (useful after Google sign-in). When the new
player has cleared 5 levels, the inviter gets **100 coins** ("Referral bonus") and the
new player **50 coins** ("Welcome bonus"); both appear in Wallet → History. All four
numbers are in `.env` (`REFERRAL_*`).

Not allowed: your own code, a second code, a code from an account that has signed in on
the same device. If the two accounts later share a device before the reward is due, the
referral is marked Blocked instead of paid. See **Players → Referrals** in the admin.

## Accounts per device

At most 3 different accounts (`MAX_ACCOUNTS_PER_DEVICE`) can sign in on one device; a 4th
gets "This device has already been used with 3 Mana Cinema accounts". The app sends a
device ID (Android ID / iOS vendor ID / a saved random ID on web) in `X-Device-Id`; only a
keyed hash is stored. Admin accounts are exempt. To free a slot, open the player (or
**Players → Devices**) and delete that device row.

## Push notifications (Firebase Cloud Messaging)

1. Firebase console → the project of the app's `google-services.json` (`mana-cinema-afe97`) →
   Project settings → **Service accounts** → **Generate new private key**.
2. Save the file next to `manage.py` as `firebase_service_account.json` (git-ignored) and set
   `FIREBASE_CREDENTIALS_FILE=firebase_service_account.json` in `.env`. Restart the server.

The app registers each phone's FCM token after sign-in (`POST /api/notifications/devices/`).
Every notification also lands in the player's in-app inbox (bell icon on Home).

**Sent automatically:** gift card approved / rejected, daily challenge prize won, referral
and welcome bonuses, and "Today's daily challenges are live" when the day's challenges are
created (run `python manage.py daily_challenges` from cron at 00:00 IST so it goes out at
midnight; `PUSH_ANNOUNCE_CHALLENGES=False` turns it off).

**From the admin:** Notifications → **Broadcasts** → Add. Write the title and message, pick
the screen it opens and who gets it (all players, active in the last 7 days, or selected
players). Paste a token into "Test first" and click **Save and send test** to try it on your
own phone, then **Save and send to players**. Devices lists every registered phone, with
a "send a test" action.

**Testing:** development builds print `[FCM] token: …` in the Metro console. Send to it with
`python manage.py send_test_push --token <token>` (or `--email player@example.com`).
Tokens FCM reports as uninstalled are switched off automatically.

## Password reset emails

Forgot password emails a 6-digit code (valid 15 minutes). Without `EMAIL_HOST` the
email is printed in the `runserver` terminal. For Gmail set `EMAIL_HOST=smtp.gmail.com`,
`EMAIL_HOST_USER` and an App Password in `EMAIL_HOST_PASSWORD`.

## API

All endpoints are under `/api/` and take/return JSON. Send `Authorization: Token <token>`
except where marked public, and `X-Device-Id` on sign-in requests.

| Method | Path | Notes |
| --- | --- | --- |
| POST | `auth/register/` | public · `{name, email, password, referral_code?}` → `{token, user}` |
| POST | `auth/login/` | public · `{email, password}` → `{token, user}` |
| POST | `auth/logout/` | revokes the token |
| POST | `auth/password/forgot/` | public · `{email}` emails a code |
| POST | `auth/password/reset/` | public · `{email, code, new_password}` → `{token, user}` |
| POST | `auth/password/change/` | `{current_password, new_password}` → new `{token, user}` (signs out other devices) |
| GET | `auth/google/start/?redirect_uri=` | public · browser redirect to Google |
| GET | `auth/google/callback/` | public · Google redirects here |
| POST | `auth/google/exchange/` | public · `{ticket}` → `{token, user}` |
| POST | `auth/google/` | public · `{id_token}` from a native Google SDK → `{token, user}` |
| GET / PATCH / DELETE | `me/` | profile: `name, email, phone, city, favouriteMovie` |
| GET | `referrals/` | your code, friends invited and their progress, coins earned |
| POST | `referrals/apply/` | `{code}`: add an invite code within 7 days of joining |
| GET | `notifications/` | inbox: `{unread, items}` |
| POST | `notifications/read/` | `{ids: [..]}` or `{all: true}` |
| POST / DELETE | `notifications/devices/` | register / remove this phone's FCM `{token, platform, app_version}` |
| GET | `levels/` | levels in order with status `done` / `current` / `locked` |
| POST | `levels/<n>/answer/` | `{option: 0-3}` → `{correct, coinsEarned, balance, next}` |
| GET | `wallet/` | balance, coin history, redemption requests |
| GET / POST | `redemptions/` | POST (no body) holds 1,500 coins until an admin approves with a gift card or rejects |
| GET | `leaderboard/?period=daily\|weekly\|allTime` | ranked by coins earned |
| GET | `challenges/` | today's two challenges with status and your result |
| POST | `challenges/<id>/start/` | begin (or resume) your one attempt → first question |
| POST | `challenges/<id>/answer/` | `{question_id, option: 0-3 or null}` → next question or final score |
| GET | `challenges/<id>/results/` | standings; `final` once prizes are paid |

## Admin dashboard (`/admin/`)

- **Quiz → Questions**: one question = one level; levels unlock in level-number order.
- **Rewards → Redemptions / Gift cards**: approve a request by typing the gift card you
  chose (any brand, ₹20–₹80). Rejecting needs a reason and refunds the coins automatically.
- **Users**: players with their coins, level progress and coin history.
- **Coin transactions → Add**: give bonus coins or correct a balance.

## Tests

```bash
DB_ENGINE=sqlite python manage.py test user
```
