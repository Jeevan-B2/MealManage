from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from db import get_connection, get_current_user

router = APIRouter()


def _notification_dict(notification: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": notification[0],
        "type": None,
        "title": notification[2],
        "message": notification[3],
        "related_id": None,
        "is_read": notification[4],
        "created_at": notification[5],
    }


@router.get("")
def get_notifications(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    with get_connection() as connection:
        notifications = connection.execute(
            """
            SELECT id, user_id, title, message, is_read, created_at
            FROM notifications
            WHERE user_id = %s
            ORDER BY is_read ASC, created_at DESC
            """,
            (current_user["id"],),
        ).fetchall()
        unread_count = connection.execute(
            """
            SELECT COUNT(*)
            FROM notifications
            WHERE user_id = %s AND is_read = FALSE
            """,
            (current_user["id"],),
        ).fetchone()[0]

    return {
        "items": [_notification_dict(notification) for notification in notifications],
        "unread_count": unread_count,
    }


@router.post("/{notification_id}/read")
def mark_notification_read(
    notification_id: int,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    with get_connection() as connection:
        notification = connection.execute(
            """
            SELECT id, user_id, title, message, is_read, created_at
            FROM notifications
            WHERE id = %s
            """,
            (notification_id,),
        ).fetchone()
        if notification is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Notification not found",
            )
        if notification[1] != current_user["id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Notification belongs to another user",
            )

        updated_notification = connection.execute(
            """
            UPDATE notifications
            SET is_read = TRUE
            WHERE id = %s
            RETURNING id, user_id, title, message, is_read, created_at
            """,
            (notification_id,),
        ).fetchone()
        if updated_notification is None:
            raise RuntimeError("Marking notification as read returned no row")

    return _notification_dict(updated_notification)


@router.post("/read-all")
def mark_all_notifications_read(
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, int]:
    with get_connection() as connection:
        result = connection.execute(
            """
            UPDATE notifications
            SET is_read = TRUE
            WHERE user_id = %s AND is_read = FALSE
            """,
            (current_user["id"],),
        )
        updated_count = result.rowcount
    return {"updated": updated_count}
