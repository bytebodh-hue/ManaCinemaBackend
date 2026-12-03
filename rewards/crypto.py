"""Encryption for gift card numbers and PINs.

They are stored encrypted (Fernet: AES-128-CBC + HMAC-SHA256). A keyed hash of the card
number is kept separately so duplicates can be detected and an exact number searched
without decrypting anything.

Key: GIFT_CARD_ENCRYPTION_KEY in .env (make one with
`python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`).
Several comma-separated keys are allowed for rotation: the first encrypts, all decrypt.
Normally the key is derived from APP_DATA_KEY (settings), which must be the same on every
machine that uses the database. Back it up: lost key = lost card details.
"""

import base64
import hashlib
import hmac
import re
from functools import lru_cache

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from django.conf import settings


def derive(info: bytes, secret: str | None = None) -> bytes:
    secret = secret if secret is not None else settings.APP_DATA_KEY
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=b"mana-cinema", info=info).derive(secret.encode())


_derive = derive


@lru_cache(maxsize=1)
def _fernet():
    keys = [k.strip() for k in (getattr(settings, "GIFT_CARD_ENCRYPTION_KEY", "") or "").split(",") if k.strip()]
    if not keys:
        keys = [base64.urlsafe_b64encode(_derive(b"gift-card-encryption")).decode()]
    return MultiFernet([Fernet(k) for k in keys])


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    if not token:
        return ""
    try:
        return _fernet().decrypt(token.encode()).decode()
    except InvalidToken:
        return ""  # wrong / missing key: never crash a page over it


def normalise_number(number: str) -> str:
    return re.sub(r"[\s-]", "", number or "").upper()


def fernet_for_secret(secret: str) -> Fernet:
    """The gift card Fernet a given APP_DATA_KEY / old secret would produce."""
    return Fernet(base64.urlsafe_b64encode(derive(b"gift-card-encryption", secret)))


def number_hash(number: str, secret: str | None = None) -> str:
    key = derive(b"gift-card-number-hash", secret)
    return hmac.new(key, normalise_number(number).encode(), hashlib.sha256).hexdigest()
