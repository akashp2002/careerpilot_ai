# pyrefly: ignore [missing-import]
from slowapi import Limiter
# pyrefly: ignore [missing-import]
from slowapi.util import get_remote_address
from fastapi import Request
from jose import jwt, JWTError

from app.core.security import ALGORITHM, SECRET_KEY

def client_ip(request: Request) -> str:
    """The visitor's address.

    Behind nginx every request comes from this machine. Uvicorn already puts
    the address nginx saw (the last one in X-Forwarded-For) in
    request.client; X-Real-IP is for a proxy that sends only that. Both are
    believed only from this machine, and the first address in X-Forwarded-For
    never is: the visitor can write anything there.
    """
    peer = get_remote_address(request)
    if peer in ("127.0.0.1", "::1"):
        return request.headers.get("x-real-ip", "").strip() or peer
    return peer


def login_key(request: Request) -> str:
    """By address even with a token attached, so that having accounts doesn't
    give more tries at someone else's password."""
    return f"login-ip:{client_ip(request)}"


def get_user_id_or_ip(request: Request) -> str:
    """
    Custom key function for rate limiting.
    Uses the authenticated user ID if a valid JWT is present,
    otherwise falls back to the remote IP address.
    """
    auth_header = request.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ")[1]
        try:
            payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
            user_id = payload.get("sub")
            if user_id:
                return f"user:{user_id}"
        except JWTError:
            # Token is invalid or expired, fallback to IP
            pass
            
    # Fallback to IP address for unauthenticated requests
    return client_ip(request)

limiter = Limiter(key_func=get_user_id_or_ip)
