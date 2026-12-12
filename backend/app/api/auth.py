import uuid
from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel, EmailStr

from app.core.accounts import delete_account
from app.core.database import get_db
from app.models.db_models import User, CandidateProfile
from app.core.security import (
    verify_password,
    get_password_hash,
    create_access_token,
    get_current_user,
    ACCESS_TOKEN_EXPIRE_MINUTES
)
from sqlalchemy.exc import IntegrityError

from app.demo.guests import GUEST_EMAIL_DOMAIN, create_guest, guest_key, guest_status, keep_as_account, signup_key
from app.core.rate_limit import limiter, login_key
from fastapi import Request

router = APIRouter(prefix="/api/auth", tags=["auth"])


class UserCreate(BaseModel):
    email: EmailStr
    password: str


MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 200


def _check_new_password(password: str) -> None:
    """For new accounts only: people with a shorter one can still sign in."""
    if len(password) < MIN_PASSWORD_LENGTH:
        raise HTTPException(status_code=400, detail=f"Use a password of at least {MIN_PASSWORD_LENGTH} characters.")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise HTTPException(status_code=400, detail=f"Use a password of at most {MAX_PASSWORD_LENGTH} characters.")


class Token(BaseModel):
    access_token: str
    token_type: str


class KeptDemo(Token):
    kept_resume: bool  # False: the demo only had the sample resume, so the account starts clean


async def _check_new_email(db: AsyncSession, email: str) -> None:
    if email.lower().endswith("@" + GUEST_EMAIL_DOMAIN):
        raise HTTPException(status_code=400, detail="Use your own email address.")
    if (await db.execute(select(User).where(User.email == email))).scalar_one_or_none():
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered")


def _session_token(user: User) -> str:
    return create_access_token(data={"sub": user.id}, expires_delta=timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES))


@router.post("/guest", response_model=Token)
@limiter.limit("10/hour", key_func=guest_key)
async def start_guest(request: Request, db: AsyncSession = Depends(get_db)):
    """A private demo account with a sample resume, deleted after 24 hours
    (see app/demo/guests.py)."""
    _, token = await create_guest(db)
    return {"access_token": token, "token_type": "bearer"}


@router.post("/guest/keep", response_model=KeptDemo)
@limiter.limit("5/minute")
async def keep_demo(
    request: Request,
    user: UserCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """A demo guest creating an account: the guest becomes the account, so
    their own resume, searches and ratings carry over (see keep_as_account)."""
    if not current_user.is_guest:
        raise HTTPException(status_code=400, detail="You already have an account.")
    _check_new_password(user.password)
    await _check_new_email(db, user.email)
    graph = getattr(request.app.state, "graph", None)
    try:
        kept = await keep_as_account(db, current_user, user.email, user.password,
                                     getattr(graph, "checkpointer", None))
    except IntegrityError:  # the same email registered a moment ago
        await db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered")
    return {"access_token": _session_token(current_user), "token_type": "bearer", "kept_resume": kept}


@router.get("/me")
async def me(current_user: User = Depends(get_current_user)):
    """Who is signed in; for a demo guest, what's left of the allowance."""
    return {
        "email": None if current_user.is_guest else current_user.email,
        "is_guest": bool(current_user.is_guest),
        "guest": guest_status(current_user),
    }


class DeleteAccount(BaseModel):
    password: str


@router.post("/delete-account", status_code=status.HTTP_204_NO_CONTENT)
@limiter.limit("5/minute")
async def delete_my_account(
    request: Request,
    payload: DeleteAccount,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Deletes the account, resume, searches and ratings for good. Asks for
    the password, so an unlocked computer isn't enough."""
    if current_user.is_guest:
        raise HTTPException(status_code=400, detail="The demo is deleted by itself after 24 hours.")
    if not verify_password(payload.password, current_user.hashed_password):
        # Not a 401, which tells the app the login has expired
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="That password isn't right.")
    await delete_account(db, current_user, getattr(request.app.state, "runner", None))


@router.post("/register", response_model=Token)
@limiter.limit("20/hour", key_func=signup_key)  # an office or college can share one address
async def register(request: Request, user: UserCreate, db: AsyncSession = Depends(get_db)):
    _check_new_password(user.password)
    await _check_new_email(db, user.email)

    user_id = str(uuid.uuid4())
    hashed_password = get_password_hash(user.password)
    
    new_user = User(
        id=user_id,
        email=user.email,
        hashed_password=hashed_password
    )
    db.add(new_user)
    
    # Optional: Automatically create a blank candidate profile
    # so we don't have foreign key issues if they search jobs without a resume.
    # Alternatively, you can create the profile when they upload their first resume.
    
    await db.commit()
    
    # Automatically log them in after registration
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": new_user.id}, expires_delta=access_token_expires
    )
    
    return {"access_token": access_token, "token_type": "bearer"}


@router.post("/login", response_model=Token)
@limiter.limit("5/minute", key_func=login_key)
async def login(request: Request, form_data: OAuth2PasswordRequestForm = Depends(), db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == form_data.username))
    user = result.scalar_one_or_none()
    
    if not user or not verify_password(form_data.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
        
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(
        data={"sub": user.id}, expires_delta=access_token_expires
    )
    
    return {"access_token": access_token, "token_type": "bearer"}
