import hmac
import os

from fastapi import APIRouter, Header, HTTPException, status

from db import get_connection

router = APIRouter()


@router.post("/process-pauses")
def process_pauses(
    internal_token: str | None = Header(default=None, alias="X-Internal-Token"),
) -> dict[str, str]:
    expected_token = os.getenv("INTERNAL_TOKEN")
    if (
        not expected_token
        or not internal_token
        or not hmac.compare_digest(
            internal_token.encode("utf-8"),
            expected_token.encode("utf-8"),
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Invalid internal token",
        )

    connection = get_connection()
    try:
        connection.execute("CALL process_pauses();")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    return {"status": "ok"}
