import os, time
import jwt, pyotp
from passlib.context import CryptContext
from fastapi import Depends, HTTPException
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

JWT_SECRET = os.getenv("JWT_SECRET", "change-this-secret")
JWT_ISSUER = os.getenv("JWT_ISSUER", "lexintel")
JWT_TTL = int(os.getenv("JWT_TTL", "3600"))

pwd = CryptContext(schemes=["bcrypt"], deprecated="auto")
bearer = HTTPBearer(auto_error=False)

def hash_password(p: str) -> str:
    return pwd.hash(p)

def verify_password(p: str, h: str) -> bool:
    try: return pwd.verify(p, h)
    except: return False

def issue_token(user_id: str, role: str = "user"):
    now = int(time.time())
    payload = {"sub": user_id, "role": role, "iss": JWT_ISSUER, "iat": now, "exp": now + JWT_TTL}
    return jwt.encode(payload, JWT_SECRET, algorithm="HS256")

def decode_token(token: str):
    try:
        return jwt.decode(token, JWT_SECRET, algorithms=["HS256"], issuer=JWT_ISSUER)
    except Exception as e:
        raise HTTPException(401, f"Invalid token: {e}")

async def get_current(creds: HTTPAuthorizationCredentials | None = Depends(bearer)):
    if not creds:
        raise HTTPException(401, "Authorization required")
    payload = decode_token(creds.credentials)
    return {"user_id": payload.get("sub"), "role": payload.get("role","user")}

def totp_new_secret():
    return pyotp.random_base32()

def totp_verify(secret: str, code: str):
    return pyotp.TOTP(secret).verify(code, valid_window=1)
