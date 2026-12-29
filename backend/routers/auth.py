from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from psycopg.errors import UniqueViolation

if __package__:
    from db import (
        create_access_token,
        get_connection,
        get_current_user,
        hash_password,
        verify_password,
    )
else:
    from db import (
        create_access_token,
        get_connection,
        get_current_user,
        hash_password,
        verify_password,
    )

router = APIRouter()


class RegistrationRequest(BaseModel):
    name: str
    phone: str
    email: str
    password: str
    role: Literal["customer", "owner"]
    address: str | None = None


class LoginRequest(BaseModel):
    email: str
    password: str


@router.post("/register")
def register(request: RegistrationRequest) -> dict[str, object]:
    try:
        with get_connection() as connection:
            user = connection.execute(
                """
                INSERT INTO users (full_name, phone, email, password_hash, role, address)
                VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, full_name, email, role
                """,
                (
                    request.name,
                    request.phone,
                    request.email,
                    hash_password(request.password),
                    request.role,
                    request.address,
                ),
            ).fetchone()
    except UniqueViolation as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email is already registered",
        ) from exc

    if user is None:
        raise RuntimeError("User registration did not return the created user")

    return {
        "id": user[0],
        "name": user[1],
        "email": user[2],
        "role": user[3],
    }


@router.post("/login")
def login(request: LoginRequest) -> dict[str, object]:
    with get_connection() as connection:
        user = connection.execute(
            """
            SELECT id, full_name, email, password_hash, role
            FROM users
            WHERE email = %s
            """,
            (request.email,),
        ).fetchone()

    if user is None or not verify_password(request.password, user[3]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )

    token = create_access_token(
        subject=user[0],
        expires_delta=timedelta(days=7),
        claims={"role": user[4]},
    )
    return {
        "token": token,
        "user": {
            "id": user[0],
            "name": user[1],
            "email": user[2],
            "role": user[4],
        },
    }


@router.get("/me")
def get_me(
    current_user: dict[str, object] = Depends(get_current_user),
) -> dict[str, object]:
    with get_connection() as connection:
        user = connection.execute(
            "SELECT address FROM users WHERE id = %s",
            (current_user["id"],),
        ).fetchone()

    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User no longer exists",
            headers={"WWW-Authenticate": "Bearer"},
        )

    return {
        "id": current_user["id"],
        "name": current_user["full_name"],
        "email": current_user["email"],
        "role": current_user["role"],
        "address": user[0],
    }
