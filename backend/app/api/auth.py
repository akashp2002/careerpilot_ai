import uuid
from datetime import timedelta
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from pydantic import BaseModel, EmailStr

from app.core.database import get_db
from app.models.db_models import User, CandidateProfile
from app.core.security import (
    verify_password,
    get_password_hash,
    create_access_token,
    get_current_user,
    ACCESS_TOKEN_EXPIRE_MINUTES
)
from app.demo.guests import GUEST_EMAIL_DOMAIN, create_guest, guest_key, guest_status
from app.core.rate_limit import limiter
from fastapi import Request

router = APIRouter(prefix="/api/auth", tags=["auth"])


class UserCreate(BaseModel):
    email: EmailStr
    password: str


class Token(BaseModel):
    access_token: str
    token_type: str


@router.post("/guest", response_model=Token)
@limiter.limit("10/hour", key_func=guest_key)
async def start_guest(request: Request, db: AsyncSession = Depends(get_db)):
    """A private demo account with a sample resume, deleted after 24 hours
    (see app/demo/guests.py)."""
    _, token = await create_guest(db)
    return {"access_token": token, "token_type": "bearer"}


@router.get("/me")
async def me(current_user: User = Depends(get_current_user)):
    """Who is signed in; for a demo guest, what's left of the allowance."""
    return {
        "email": None if current_user.is_guest else current_user.email,
        "is_guest": bool(current_user.is_guest),
        "guest": guest_status(current_user),
    }


@router.post("/register", response_model=Token)
async def register(user: UserCreate, db: AsyncSession = Depends(get_db)):
    if user.email.lower().endswith("@" + GUEST_EMAIL_DOMAIN):
        raise HTTPException(status_code=400, detail="Use your own email address.")
    # Check if user already exists
    result = await db.execute(select(User).where(User.email == user.email))
    if result.scalar_one_or_none():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Email already registered"
        )
        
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
@limiter.limit("5/minute")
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
