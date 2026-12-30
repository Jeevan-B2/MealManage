from datetime import date, timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from db import get_connection, require_customer

router = APIRouter()


class PauseRequest(BaseModel):
    pause_start: date
    reason: str | None = None


def _get_owned_subscription(
    connection: Any,
    subscription_id: int,
    customer_id: int,
    *,
    for_update: bool = False,
) -> tuple[Any, ...]:
    query = """
        SELECT id, customer_id, start_date, end_date, status, balance, created_at
        FROM subscriptions
        WHERE id = %s AND customer_id = %s
    """
    if for_update:
        query += " FOR UPDATE"
    subscription = connection.execute(query, (subscription_id, customer_id)).fetchone()
    if subscription is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Subscription not found",
        )
    return subscription


def _subscription_dict(subscription: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": subscription[0],
        "customer_id": subscription[1],
        "start_date": subscription[2],
        "end_date": subscription[3],
        "status": subscription[4],
        "balance": subscription[5],
        "created_at": subscription[6],
    }


def _pause_dict(pause: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": pause[0],
        "subscription_id": pause[1],
        "pause_start": pause[2],
        "reason": pause[3],
        "resumed_on": pause[4],
        "terminated_at": pause[5],
        "created_at": pause[6],
    }


@router.post("/subscriptions/{subscription_id}/pause")
def pause_subscription(
    subscription_id: int,
    request: PauseRequest,
    current_user: dict[str, Any] = Depends(require_customer),
) -> dict[str, Any]:
    with get_connection() as connection:
        subscription = _get_owned_subscription(
            connection, subscription_id, current_user["id"], for_update=True
        )
        if subscription[4] != "active":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Only active subscriptions can be paused",
            )

        current_date = connection.execute("SELECT CURRENT_DATE").fetchone()[0]
        if request.pause_start < current_date + timedelta(days=1):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Pause start must be tomorrow or later",
            )
        if subscription[3] is not None and request.pause_start > subscription[3]:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Pause start cannot be after the subscription end date",
            )

        active_pause = connection.execute(
            """
            SELECT id
            FROM subscription_pauses
            WHERE subscription_id = %s
              AND resumed_on IS NULL
              AND terminated_at IS NULL
            LIMIT 1
            FOR UPDATE
            """,
            (subscription_id,),
        ).fetchone()
        if active_pause is not None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="An active pause already exists",
            )

        pause = connection.execute(
            """
            INSERT INTO subscription_pauses (subscription_id, pause_start, reason)
            VALUES (%s, %s, %s)
            RETURNING id, subscription_id, pause_start, reason, resumed_on,
                      terminated_at, created_at
            """,
            (subscription_id, request.pause_start, request.reason),
        ).fetchone()
        if pause is None:
            raise RuntimeError("Pause creation did not return the created pause")
        return _pause_dict(pause)


@router.post("/subscriptions/{subscription_id}/resume")
def resume_subscription(
    subscription_id: int,
    current_user: dict[str, Any] = Depends(require_customer),
) -> dict[str, Any]:
    with get_connection() as connection:
        _get_owned_subscription(
            connection, subscription_id, current_user["id"], for_update=True
        )
        pause = connection.execute(
            """
            SELECT id, subscription_id, pause_start, reason, resumed_on,
                   terminated_at, created_at
            FROM subscription_pauses
            WHERE subscription_id = %s
              AND resumed_on IS NULL
              AND terminated_at IS NULL
            ORDER BY id DESC
            LIMIT 1
            FOR UPDATE
            """,
            (subscription_id,),
        ).fetchone()
        if pause is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No active pause to resume",
            )

        days_into_pause = connection.execute(
            "SELECT CURRENT_DATE - %s + 1",
            (pause[2],),
        ).fetchone()[0]
        if days_into_pause > 10:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Pause has ended — subscription terminated",
            )

        updated_pause = connection.execute(
            """
            UPDATE subscription_pauses
            SET resumed_on = CURRENT_DATE
            WHERE id = %s
            RETURNING id, subscription_id, pause_start, reason, resumed_on,
                      terminated_at, created_at
            """,
            (pause[0],),
        ).fetchone()
        subscription = connection.execute(
            """
            UPDATE subscriptions
            SET end_date = end_date + GREATEST(CURRENT_DATE - %s, 0)
            WHERE id = %s
            RETURNING id, customer_id, start_date, end_date, status, balance,
                      created_at
            """,
            (pause[2], subscription_id),
        ).fetchone()
        if updated_pause is None or subscription is None:
            raise RuntimeError("Pause resume did not return updated records")

        return {
            "subscription": _subscription_dict(subscription),
            "pause": _pause_dict(updated_pause),
        }


@router.get("/subscriptions/{subscription_id}/pause-status")
def get_pause_status(
    subscription_id: int,
    current_user: dict[str, Any] = Depends(require_customer),
) -> dict[str, Any]:
    with get_connection() as connection:
        _get_owned_subscription(connection, subscription_id, current_user["id"])

        current_date = connection.execute("SELECT CURRENT_DATE").fetchone()[0]
        pause = connection.execute(
            """
            SELECT pause_start, resumed_on, terminated_at
            FROM subscription_pauses
            WHERE subscription_id = %s
            ORDER BY id DESC
            LIMIT 1
            """,
            (subscription_id,),
        ).fetchone()
        if pause is not None and pause[1] is None and pause[2] is None:
            current_date = connection.execute("SELECT CURRENT_DATE").fetchone()[0]
            day_number = max((current_date - pause[0]).days + 1, 0)
            return {
                "paused": True,
                "day_number": day_number,
                "days_remaining": max(10 - day_number, 0),
                "terminated": False,
                "pause_start": pause[0],
            }

        return {
            "paused": False,
            "day_number": None,
            "days_remaining": None,
            "terminated": pause is not None and pause[2] is not None,
            "pause_start": pause[0] if pause is not None and pause[2] is not None else None,
        }
