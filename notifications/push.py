"""Sending notifications.

`notify(users, title, body, ...)` adds an entry to each player's in-app inbox and pushes it
to their phones through Firebase Cloud Messaging (FCM). Pushes are sent after the database
transaction commits, in a background thread, so a slow FCM call never delays a request.

Setup: in the Firebase console (project of the app's google-services.json) open
Project settings → Service accounts → Generate new private key, save the JSON next to
manage.py and set FIREBASE_CREDENTIALS_FILE in .env. Without it, inbox entries are still
created and pushes are skipped (logged).
"""

import logging
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from django.conf import settings
from django.db import close_old_connections, transaction

from .models import Notification, PushDevice

log = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="push")
_app = None
BATCH = 500  # FCM multicast limit


def _firebase():
    global _app
    if _app is not None:
        return _app
    path = getattr(settings, "FIREBASE_CREDENTIALS_FILE", "")
    if not path:
        return None
    import firebase_admin
    from firebase_admin import credentials

    p = Path(path)
    p = p if p.is_absolute() else Path(settings.BASE_DIR) / p
    if not p.exists():
        log.warning("FIREBASE_CREDENTIALS_FILE %s not found: push notifications are off", p)
        return None
    try:
        _app = firebase_admin.get_app("mana-cinema")
    except ValueError:
        _app = firebase_admin.initialize_app(credentials.Certificate(str(p)), name="mana-cinema")
    return _app


def configured():
    return _firebase() is not None


def send_to_tokens(tokens, title, body, data=None):
    """Push one message to many tokens. Returns (sent, failed). Tokens FCM reports as
    gone are switched off so they're not retried."""
    tokens = [t for t in dict.fromkeys(tokens) if t]
    if not tokens:
        return 0, 0
    app = _firebase()
    if app is None:
        log.info("Push skipped (Firebase not configured): %s", title)
        return 0, 0
    from firebase_admin import messaging

    payload = {k: str(v) for k, v in (data or {}).items() if v not in (None, "")}
    sent = failed = 0
    dead = []
    for i in range(0, len(tokens), BATCH):
        chunk = tokens[i : i + BATCH]
        message = messaging.MulticastMessage(
            tokens=chunk,
            notification=messaging.Notification(title=title, body=body),
            data=payload,
            android=messaging.AndroidConfig(
                priority="high",
                notification=messaging.AndroidNotification(sound="default", color="#24709C"),
            ),
            apns=messaging.APNSConfig(payload=messaging.APNSPayload(aps=messaging.Aps(sound="default"))),
        )
        try:
            response = messaging.send_each_for_multicast(message, app=app)
        except Exception:
            log.exception("FCM send failed")
            failed += len(chunk)
            continue
        sent += response.success_count
        failed += response.failure_count
        for token, r in zip(chunk, response.responses):
            if not r.success and isinstance(r.exception, (messaging.UnregisteredError, messaging.SenderIdMismatchError)):
                dead.append(token)
    if dead:
        PushDevice.objects.filter(token__in=dead).update(is_active=False)
    return sent, failed


def _push_users(user_ids, title, body, data, broadcast_id=None):
    close_old_connections()
    try:
        tokens = list(PushDevice.objects.filter(user_id__in=user_ids, is_active=True).values_list("token", flat=True))
        sent, failed = send_to_tokens(tokens, title, body, data)
        if broadcast_id:
            from .models import Broadcast

            Broadcast.objects.filter(pk=broadcast_id).update(pushes_sent=sent, pushes_failed=failed)
        return sent, failed
    finally:
        close_old_connections()


def notify(users, title, body, kind=Notification.Kind.ANNOUNCEMENT, route="", broadcast=None):
    """Inbox entry for each user + a push to their phones (after commit)."""
    users = [u for u in users if u is not None and u.is_active]
    if not users:
        return 0
    Notification.objects.bulk_create(
        [Notification(user=u, kind=kind, title=title, body=body, route=route, broadcast=broadcast) for u in users],
        batch_size=1000,
    )
    data = {"route": route, "kind": kind}
    args = ([u.pk for u in users], title, body, data, broadcast.pk if broadcast else None)

    def dispatch():
        if getattr(settings, "PUSH_IN_BACKGROUND", True):
            _pool.submit(_push_users, *args)
        else:
            _push_users(*args)

    transaction.on_commit(dispatch)
    return len(users)


def notify_user(user, title, body, kind=Notification.Kind.ANNOUNCEMENT, route=""):
    return notify([user], title, body, kind, route)
