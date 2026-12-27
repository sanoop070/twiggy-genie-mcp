import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
import jwt
from fastapi import Depends, HTTPException, Header
from sqlalchemy.orm import Session
from .db import get_db
from .models import User, CITY_COORDS, new_id

JWT_SECRET = os.getenv("JWT_SECRET", "twiggy-genie-dev-secret-change-in-prod-2026")
JWT_ALG = "HS256"
TOKEN_TTL_DAYS = 7


def hash_password(password: str) -> str:
    salt = secrets.token_hex(8)
    digest = hashlib.sha256(f"{salt}:{password}".encode("utf-8")).hexdigest()
    return f"{salt}${digest}"


def verify_password(password: str, stored: str) -> bool:
    if not stored or "$" not in stored:
        return False
    salt, expected = stored.split("$", 1)
    actual = hashlib.sha256(f"{salt}:{password}".encode("utf-8")).hexdigest()
    return secrets.compare_digest(actual, expected)


def create_token(user_id: str) -> str:
    now = datetime.now(timezone.utc)
    payload = {
        "sub": user_id,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(days=TOKEN_TTL_DAYS)).timestamp()),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALG)


def decode_token(token: str) -> str:
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALG])
        uid = payload.get("sub")
        if not uid:
            raise ValueError("Missing sub")
        return uid
    except Exception as exc:
        raise HTTPException(status_code=401, detail=f"Invalid or expired bearer token: {exc}")


def resolve_user_from_token(token: str, db: Session) -> User:
    uid = decode_token(token)
    user = db.query(User).filter(User.id == uid).first()
    if not user:
        raise HTTPException(status_code=401, detail="User not found for token")
    return user


def get_current_user(
    authorization: Optional[str] = Header(default=None),
    db: Session = Depends(get_db),
) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Authorization: Bearer <token> header")
    token = authorization.split(" ", 1)[1].strip()
    return resolve_user_from_token(token, db)


def create_eval_user(
    db: Session,
    diet: str = "veg",
    allergens: Optional[list[str]] = None,
    city: str = "Bengaluru",
    budget: int = 500,
) -> tuple[User, str]:
    diet_clean = (diet or "veg").lower().strip()
    if diet_clean not in ("veg", "jain", "eggetarian", "nonveg"):
        diet_clean = "veg"
    lat, lng = CITY_COORDS.get(city, CITY_COORDS["Bengaluru"])
    uid = new_id("U_EVAL_")
    user = User(
        id=uid,
        email=f"{uid.lower()}@eval.twiggy.local",
        name=f"Eval User ({diet_clean})",
        diet=diet_clean,
        allergens=[a.lower().strip() for a in (allergens or []) if a],
        city=city or "Bengaluru",
        address=f"{city or 'Bengaluru'} Center",
        lat=lat,
        lng=lng,
        budget=int(budget or 500),
        is_eval_user=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user, create_token(user.id)
