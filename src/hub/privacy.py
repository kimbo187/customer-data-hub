"""Personal numbers never leave this module in readable form.

Staging only sees a token: the same person always gets the same token, whichever way the
number was written, but the token cannot be turned back without the keys. This is
pseudonymisation, not anonymisation, so the data is still personal data under the GDPR.
"""

import base64
import hashlib
import hmac
import re
from datetime import date

from cryptography.fernet import Fernet

MIN_SECRET_LENGTH = 32


def normalize_personal_number(value: str, today: date) -> str | None:
    """Return the 12-digit form, or None if the number is not valid.

    Accepts 199001012385, 19900101-2385, 900101-2385 and 900101+2385 (over 100 years old).
    Coordination numbers, where 60 is added to the day, are valid too.
    """
    match = re.fullmatch(r"(\d{2})?(\d{6})([-+ ]?)(\d{4})", value.strip())
    if not match:
        return None
    century, birth, separator, last_four = match.groups()
    digits = birth + last_four
    if not _has_valid_checksum(digits):
        return None
    if century:
        return century + digits if _birth_date(century, birth, today) else None

    candidates = [c for c in ("20", "19", "18") if _birth_date(c, birth, today)]
    if separator == "+":
        candidates = [
            c for c in candidates if today.year - _birth_date(c, birth, today).year >= 100
        ]
    return candidates[0] + digits if candidates else None


def _has_valid_checksum(digits: str) -> bool:
    total = 0
    for index, digit in enumerate(digits):
        product = int(digit) * (2 if index % 2 == 0 else 1)
        total += product // 10 + product % 10
    return total % 10 == 0


def _birth_date(century: str, birth: str, today: date) -> date | None:
    day = int(birth[4:])
    try:
        born = date(int(century + birth[:2]), int(birth[2:4]), day - 60 if day > 60 else day)
    except ValueError:
        return None
    return born if born <= today else None


class Protector:
    """Tokenises personal numbers and encrypts data, with two separate secrets."""

    def __init__(self, token_secret: str, encryption_secret: str):
        for name, secret in (("token", token_secret), ("encryption", encryption_secret)):
            if len(secret) < MIN_SECRET_LENGTH:
                raise ValueError(
                    f"the {name} secret must be at least {MIN_SECRET_LENGTH} characters"
                )
        self._token_key = token_secret.encode()
        key = hashlib.sha256(encryption_secret.encode()).digest()
        self._fernet = Fernet(base64.urlsafe_b64encode(key))

    def token(self, personal_number: str) -> str:
        return hmac.new(self._token_key, personal_number.encode(), hashlib.sha256).hexdigest()

    def encrypt(self, data: bytes) -> bytes:
        return self._fernet.encrypt(data)

    def decrypt(self, data: bytes) -> bytes:
        return self._fernet.decrypt(data)
