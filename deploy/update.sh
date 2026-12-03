#!/usr/bin/env bash
# Deploy the latest code: run on the server after every `git push`.
#   sudo /opt/mana-cinema/backend/deploy/update.sh
set -euo pipefail

APP_DIR=/opt/mana-cinema/backend
APP_USER=manacinema
run() { sudo -u "$APP_USER" -H bash -c "cd $APP_DIR && $*"; }

echo "==> Pulling latest code"
run "git pull --ff-only"

echo "==> Installing Python packages"
run ".venv/bin/pip install --quiet --upgrade pip && .venv/bin/pip install --quiet -r requirements.txt"

echo "==> Checking configuration"
run ".venv/bin/python manage.py check --deploy --fail-level ERROR"

echo "==> Applying database migrations"
run ".venv/bin/python manage.py migrate --noinput"

echo "==> Collecting static files"
run ".venv/bin/python manage.py collectstatic --noinput -v 0"

echo "==> Restarting the API"
systemctl restart mana-cinema
sleep 3
systemctl --no-pager --lines=0 status mana-cinema | head -3

echo "==> Health check"
HOST=$(grep -E '^DJANGO_ALLOWED_HOSTS=' "$APP_DIR/.env" | cut -d= -f2 | cut -d, -f1)
curl -fsS --unix-socket /run/mana-cinema/gunicorn.sock "http://$HOST/api/health/" && echo
echo "Done."
