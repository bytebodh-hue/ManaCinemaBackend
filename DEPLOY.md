# Deploying the Mana Cinema API on a Hostinger VPS

The API runs from `/opt/mana-cinema/backend` as its own user (`manacinema`), behind
nginx with HTTPS, using the **same MySQL database and Cloudflare R2 bucket** as now.

```
Phone app ──HTTPS──▶ nginx ──socket──▶ gunicorn (Django) ──▶ MySQL + Cloudflare R2 + Firebase
```

You need: SSH access to the VPS (Ubuntu), a domain or subdomain for the API (e.g.
`api.yourdomain.com`), and a private GitHub repository. Replace these placeholders
everywhere below:

| Placeholder | Example |
| --- | --- |
| `api.example.com` | your API domain |
| `YOUR_GITHUB_USER/mana-cinema-backend` | your repository |
| `72.60.221.198` | your VPS IP |

---

## Part A — On your Mac: push the code to GitHub (once)

1. **Create your local `.env`** (your backend doesn't have one yet; settings no longer
   contain the database password, so local runs need it):

   ```bash
   cd ~/Desktop/Mana-Cinema/manaBcinemaBackend
   cp .env.example .env
   python3 -c "import secrets; print(secrets.token_urlsafe(48))"   # → APP_DATA_KEY
   python3 -c "import secrets; print(secrets.token_urlsafe(64))"   # → DJANGO_SECRET_KEY
   open -e .env
   ```

   Set `DJANGO_DEBUG=True`, `DJANGO_SECRET_KEY`, `DB_PASSWORD`, `DB_HOST`, the R2 values and
   **`APP_DATA_KEY`**. Write `APP_DATA_KEY` down somewhere safe: the server must use the
   **exact same value** (both use the same database), and it must never change.

   Then move any gift cards saved so far (they used the old built-in default) onto it:

   ```bash
   source ../.venv/bin/activate
   python manage.py rekey_gift_cards --old-secret "django-insecure-change-me-in-env"
   python manage.py runserver   # check everything still works
   ```

2. **Create the repository.** On github.com → New repository → name it
   `mana-cinema-backend` → **Private** → Create (no README).

3. **Commit and push:**

   ```bash
   cd ~/Desktop/Mana-Cinema/manaBcinemaBackend
   git init
   git add .
   git status
   ```

   Check that **none** of these are listed: `.env`, `google_client_secret.json`,
   `firebase_service_account.json`, `db.sqlite3`, `.venv/`. (They're in `.gitignore`.)

   ```bash
   git commit -m "Mana Cinema API"
   git branch -M main
   git remote add origin git@github.com:YOUR_GITHUB_USER/mana-cinema-backend.git
   git push -u origin main
   ```

---

## Part B — On the VPS: first-time setup

### 1. Point your domain at the VPS
In your DNS (Hostinger → Domains → DNS, or wherever the domain lives) add an **A record**:
`api` → `72.60.221.198`. It can take a few minutes to work.

### 2. Log in and install the system packages

```bash
ssh root@72.60.221.198
apt update && apt upgrade -y
apt install -y git python3-venv python3-dev nginx certbot python3-certbot-nginx
python3 --version   # 3.10 or newer
```

### 3. Create the app user and folder

```bash
adduser --system --group --home /opt/mana-cinema --shell /bin/bash manacinema
mkdir -p /opt/mana-cinema
chown manacinema:manacinema /opt/mana-cinema
chmod 755 /opt/mana-cinema
```

### 4. Give the server read-only access to your repository (deploy key)

```bash
sudo -u manacinema mkdir -p -m 700 /opt/mana-cinema/.ssh
sudo -u manacinema ssh-keygen -t ed25519 -C "mana-cinema-vps" -f /opt/mana-cinema/.ssh/id_ed25519 -N ""
cat /opt/mana-cinema/.ssh/id_ed25519.pub
```

Copy the printed line. On GitHub: your repo → **Settings → Deploy keys → Add deploy key**,
paste it, leave "Allow write access" **off**, save. Then test (answer `yes` once):

```bash
sudo -u manacinema ssh -T git@github.com
```

It should say "You've successfully authenticated".

### 5. Download the code into /opt

```bash
sudo -u manacinema git clone git@github.com:YOUR_GITHUB_USER/mana-cinema-backend.git /opt/mana-cinema/backend
chmod 755 /opt/mana-cinema/backend
```

### 6. Install the Python packages

```bash
cd /opt/mana-cinema/backend
sudo -u manacinema python3 -m venv .venv
sudo -u manacinema .venv/bin/pip install --upgrade pip
sudo -u manacinema .venv/bin/pip install -r requirements.txt
```

### 7. Copy the secret files from your Mac
These aren't in git. **On your Mac** (new terminal):

```bash
cd ~/Desktop/Mana-Cinema/manaBcinemaBackend
scp google_client_secret.json firebase_service_account.json root@72.60.221.198:/opt/mana-cinema/backend/
```

(If you haven't created `firebase_service_account.json` yet, skip it — pushes stay off
until you add it.) **Back on the VPS:**

```bash
cd /opt/mana-cinema/backend
chown manacinema:manacinema *.json
chmod 600 *.json
```

### 8. Create the production `.env`

```bash
cd /opt/mana-cinema/backend
sudo -u manacinema cp deploy/env.production.example .env
python3 -c "import secrets; print(secrets.token_urlsafe(64))"   # copy this: it's your DJANGO_SECRET_KEY
sudo -u manacinema nano .env
```

Fill in:

- `DJANGO_SECRET_KEY` — the value you just generated (new for the server).
- `DJANGO_ALLOWED_HOSTS=api.example.com` and `DJANGO_CSRF_TRUSTED_ORIGINS=https://api.example.com`
- `DB_PASSWORD` — your MySQL password. `DB_HOST`: if MySQL runs **on this VPS**
  (check with `systemctl status mysql`), keep `127.0.0.1`; otherwise its IP.
- `R2_ACCESS_KEY_ID` / `R2_SECRET_ACCESS_KEY` — same as your Mac's `.env`.
- `APP_DATA_KEY` — **exactly the same** as your Mac's `.env`, or saved gift cards
  can't be read.
- `GOOGLE_REDIRECT_URI=https://api.example.com/api/auth/google/callback/`
- Email settings if you want real password-reset emails.

Save (Ctrl+O, Enter, Ctrl+X), then lock it down:

```bash
chmod 600 .env
```

### 9. Check, migrate, collect static files

```bash
cd /opt/mana-cinema/backend
sudo -u manacinema .venv/bin/python manage.py check --deploy
sudo -u manacinema .venv/bin/python manage.py migrate
sudo -u manacinema .venv/bin/python manage.py collectstatic --noinput
```

`check --deploy` may print 3 warnings (HSTS subdomains/preload, SSL redirect) — those are
expected; nginx handles the redirect. It must not show **errors**. Your existing
admin login keeps working (same database); `createsuperuser` only if you need a new one.

### 10. Start the API as a service

```bash
cp deploy/mana-cinema.service /etc/systemd/system/mana-cinema.service
systemctl daemon-reload
systemctl enable --now mana-cinema
systemctl status mana-cinema        # should say "active (running)"
```

### 11. Set up nginx

```bash
cp deploy/nginx-mana-cinema.conf /etc/nginx/sites-available/mana-cinema
sed -i 's/api.example.com/YOUR_API_DOMAIN/' /etc/nginx/sites-available/mana-cinema
ln -s /etc/nginx/sites-available/mana-cinema /etc/nginx/sites-enabled/mana-cinema
rm -f /etc/nginx/sites-enabled/default
nginx -t && systemctl reload nginx
curl http://YOUR_API_DOMAIN/api/health/      # {"status": "ok", "database": "ok"}
```

### 12. Turn on HTTPS (free Let's Encrypt certificate)

```bash
certbot --nginx -d YOUR_API_DOMAIN --redirect -m you@example.com --agree-tos -n
curl https://YOUR_API_DOMAIN/api/health/
```

Certbot renews automatically. Once HTTPS works, you can set `SECURE_HSTS_SECONDS=31536000`
in `.env` and `systemctl restart mana-cinema`.

### 13. Schedule the daily challenges job

```bash
cp deploy/mana-cinema.cron /etc/cron.d/mana-cinema
chmod 644 /etc/cron.d/mana-cinema
```

Runs every 5 minutes: creates each day's challenges right after midnight IST (and sends
"challenges are live"), and pays prizes when they close. Check: `journalctl -t mana-cinema-cron -n 20`.

### 14. Firewall

```bash
ufw allow OpenSSH
ufw allow "Nginx Full"
ufw allow from YOUR_HOME_IP to any port 3306   # only if your Mac must reach MySQL directly
ufw enable
ufw status
```

Allow **OpenSSH before enabling**, or you'll lock yourself out. Hostinger's panel also has
a firewall (VPS → Security → Firewall); keep 22, 80 and 443 open there.

### 15. Point everything at the new address

- **Google Cloud** → Credentials → your Web OAuth client → Authorized redirect URIs → add
  `https://YOUR_API_DOMAIN/api/auth/google/callback/`.
- **Mobile app**: set `EXPO_PUBLIC_API_URL=https://YOUR_API_DOMAIN` (in `.env.local` for
  local builds, or in `eas.json` under each build profile's `env` for EAS builds), then rebuild.
- **Admin**: `https://YOUR_API_DOMAIN/admin/`

---

## Part C — Every update after that

On your Mac:

```bash
cd ~/Desktop/Mana-Cinema/manaBcinemaBackend
git add . && git commit -m "Describe the change" && git push
```

On the VPS:

```bash
ssh root@72.60.221.198
sudo bash /opt/mana-cinema/backend/deploy/update.sh
```

It pulls the code, installs packages, checks the config, runs migrations, collects static
files, restarts the API and runs a health check.

---

## Troubleshooting

| Problem | Look at / fix |
| --- | --- |
| Any error | `journalctl -u mana-cinema -n 100 --no-pager` |
| 502 Bad Gateway | API not running: `systemctl status mana-cinema`; then the log above |
| 400 Bad Request | Domain missing from `DJANGO_ALLOWED_HOSTS` in `.env`; restart after editing |
| Admin login says "CSRF verification failed" | `DJANGO_CSRF_TRUSTED_ORIGINS=https://YOUR_API_DOMAIN` |
| Admin has no styling | Run `collectstatic` again; check `ls /opt/mana-cinema/backend/staticfiles` |
| "Set DJANGO_SECRET_KEY" / "Set APP_DATA_KEY" on start | `.env` missing, incomplete or not readable by `manacinema` |
| Gift card numbers show empty | `APP_DATA_KEY` differs from the one the cards were saved with |
| Can't connect to MySQL | `DB_HOST`/`DB_PASSWORD` in `.env`; `systemctl status mysql` |
| nginx errors | `tail -50 /var/log/nginx/error.log` |
| Health check | `curl https://YOUR_API_DOMAIN/api/health/` |

Restart after changing `.env`: `systemctl restart mana-cinema`.
