import hmac
import secrets
from urllib.parse import urlsplit
from cryptography.fernet import Fernet
from fastapi import HTTPException, Request
from .config import settings

_fernet = Fernet(settings.fernet_key.encode())

def encrypt_text(value: str) -> str:
    return _fernet.encrypt(value.encode()).decode()

def decrypt_text(value: str) -> str:
    return _fernet.decrypt(value.encode()).decode()

def mask_url(value: str) -> str:
    try:
        p = urlsplit(value)
        host = p.hostname or ""
        path = p.path
        if len(path) > 32:
            path = path[:29] + "..."
        return f"{p.scheme}://{host}{path}"
    except Exception:
        return "(hidden)"

def is_admin(request: Request) -> bool:
    return request.session.get("admin") is True

def require_admin(request: Request):
    if not is_admin(request):
        raise HTTPException(status_code=401, detail="Authentication required")

def check_credentials(username: str, password: str) -> bool:
    return hmac.compare_digest(username, settings.admin_username) and hmac.compare_digest(password, settings.admin_password)

def csrf_token(request: Request) -> str:
    token = request.session.get("csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        request.session["csrf"] = token
    return token

def verify_csrf(request: Request, token: str):
    expected = request.session.get("csrf", "")
    if not expected or not hmac.compare_digest(expected, token or ""):
        raise HTTPException(status_code=403, detail="Invalid CSRF token")
