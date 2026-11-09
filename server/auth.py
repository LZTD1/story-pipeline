"""Аутентификация по паролю из переменной MYPWD.

Сессии — подписанные HMAC-токены в cookie HttpOnly, ключи хранятся
только на сервере и в браузер не отдаются.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import time
from http.cookies import SimpleCookie

SESSION_TTL = 60 * 60 * 24 * 30      # 30 суток
SESSION_COOKIE = "stp_session"
TOKEN_PREFIX = "v1"                    # версия формата — меняет срок жизни всех сессий


def get_password() -> str:
    """Пароль только из окружения: в settings.json его нет намеренно."""
    return os.environ.get("MYPWD", "").strip()


def _b64(data: bytes) -> str:
    import base64

    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    import base64

    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _sign(payload: str) -> str:
    secret = get_password().encode()
    return hmac.new(secret, payload.encode(), hashlib.sha256).hexdigest()[:32]


def make_token() -> str:
    """Подписанный токен вида v1.<user>.<expiry>.<sig>."""
    payload = f"{TOKEN_PREFIX}.{secrets.token_hex(16)}.{int(time.time()) + SESSION_TTL}"
    return f"{payload}.{_sign(payload)}"


def check_token(token: str) -> bool:
    if not isinstance(token, str) or not token or len(token) > 128 or token.count(".") != 3:
        return False
    version, nonce, expiry, sig = token.split(".")
    if (version != TOKEN_PREFIX or len(nonce) != 32 or
            any(char not in "0123456789abcdef" for char in nonce) or
            not expiry.isascii() or not expiry.isdigit() or
            len(sig) != 32 or any(char not in "0123456789abcdef" for char in sig)):
        return False
    payload = f"{version}.{nonce}.{expiry}"
    if not hmac.compare_digest(sig.encode("ascii"), _sign(payload).encode("ascii")):
        return False
    try:
        return int(expiry) > time.time()
    except ValueError:
        return False


def check_password(candidate: str) -> bool:
    real = get_password()
    if not real or not isinstance(candidate, str) or not candidate:
        return False
    return hmac.compare_digest(candidate.encode("utf-8"), real.encode("utf-8"))


def read_cookie(header: str | None) -> str:
    if not header:
        return ""
    jar = SimpleCookie()
    try:
        jar.load(header)
    except Exception:  # noqa: BLE001 — битый заголовок не должен ронять сервер
        return ""
    morsel = jar.get(SESSION_COOKIE)
    return morsel.value if morsel else ""


def session_cookie(token: str, secure: bool = False) -> str:
    attrs = [
        f"{SESSION_COOKIE}={token}",
        "Path=/",
        "HttpOnly",
        "SameSite=Strict",
        f"Max-Age={SESSION_TTL}",
    ]
    if secure:
        attrs.append("Secure")
    return "; ".join(attrs)


def clear_cookie() -> str:
    return f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0"
