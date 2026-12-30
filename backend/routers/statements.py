from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

from db import get_connection, get_current_user, require_customer, require_owner

router = APIRouter()
payments_router = APIRouter()


class RefundRequest(BaseModel):
    statement_id: int


def _statement_dict(statement: tuple[Any, ...]) -> dict[str, Any]:
    return {
        "id": statement[0],
        "subscription_id": statement[1],
        "period_start": statement[2],
        "period_end": statement[3],
        "meals_delivered": statement[4],
        "amount": statement[5],
        "refund_status": statement[6],
        "balance_remaining": statement[7],
        "generated_at": statement[8],
    }


def _get_statement_with_customer(
    connection: Any,
    statement_id: int,
    *,
    for_update: bool = False,
) -> tuple[Any, ...]:
    query = """
        SELECT st.id, st.subscription_id, st.period_start, st.period_end,
               st.meals_delivered, st.amount, st.refund_status,
               st.balance_remaining, st.generated_at, s.customer_id
        FROM statements AS st
        JOIN subscriptions AS s ON s.id = st.subscription_id
        WHERE st.id = %s
    """
    if for_update:
        query += " FOR UPDATE OF st"
    statement = connection.execute(query, (statement_id,)).fetchone()
    if statement is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Statement not found",
        )
    return statement


@router.post("/generate")
def generate_statements(
    current_user: dict[str, Any] = Depends(require_owner),
) -> dict[str, int]:
    with get_connection() as connection:
        connection.execute("CALL generate_statements()")
        generated_count = connection.execute(
            """
            SELECT COUNT(*)
            FROM statements
            WHERE period_start = (
                DATE_TRUNC('month', CURRENT_DATE) - INTERVAL '1 month'
            )::DATE
              AND period_end = (
                DATE_TRUNC('month', CURRENT_DATE) - INTERVAL '1 day'
            )::DATE
            """
        ).fetchone()[0]
    return {"generated": generated_count}


@router.get("/me")
def get_my_statements(
    current_user: dict[str, Any] = Depends(require_customer),
) -> list[dict[str, Any]]:
    with get_connection() as connection:
        statements = connection.execute(
            """
            SELECT st.id, st.subscription_id, st.period_start, st.period_end,
                   st.meals_delivered, st.amount, st.refund_status,
                   st.balance_remaining, st.generated_at
            FROM statements AS st
            JOIN subscriptions AS s ON s.id = st.subscription_id
            WHERE s.customer_id = %s
            ORDER BY st.period_start DESC, st.id DESC
            """,
            (current_user["id"],),
        ).fetchall()
    return [_statement_dict(statement) for statement in statements]


@router.get("/{statement_id}")
def get_statement(
    statement_id: int,
    current_user: dict[str, Any] = Depends(get_current_user),
) -> dict[str, Any]:
    with get_connection() as connection:
        statement = _get_statement_with_customer(connection, statement_id)

    if (
        current_user["role"] == "customer"
        and statement[9] != current_user["id"]
    ):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Statement belongs to another customer",
        )
    return _statement_dict(statement)


@payments_router.post("/refund")
def refund_statement(
    request: RefundRequest,
    current_user: dict[str, Any] = Depends(require_customer),
) -> dict[str, Any]:
    with get_connection() as connection:
        statement = _get_statement_with_customer(
            connection, request.statement_id, for_update=True
        )
        if statement[9] != current_user["id"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Statement belongs to another customer",
            )
        if statement[6] != "pending" or statement[7] <= 0:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Statement is not eligible for a refund",
            )

        payment_id, current_year = connection.execute(
            """
            SELECT nextval(pg_get_serial_sequence('payments', 'id')),
                   EXTRACT(YEAR FROM CURRENT_DATE)::INTEGER
            """
        ).fetchone()
        reference = f"REF-{current_year}-{payment_id:04d}"
        refund = connection.execute(
            """
            INSERT INTO payments (
                id, subscription_id, amount, payment_method,
                payment_reference, status, paid_at
            )
            VALUES (%s, %s, %s, 'upi', %s, 'success', CURRENT_TIMESTAMP)
            RETURNING id, subscription_id, amount, payment_method,
                      payment_reference, status, paid_at, created_at
            """,
            (
                payment_id,
                statement[1],
                -statement[7],
                reference,
            ),
        ).fetchone()
        updated_statement = connection.execute(
            """
            UPDATE statements
            SET refund_status = 'refunded', balance_remaining = 0
            WHERE id = %s
            RETURNING id, subscription_id, period_start, period_end,
                      meals_delivered, amount, refund_status,
                      balance_remaining, generated_at
            """,
            (request.statement_id,),
        ).fetchone()
        if refund is None or updated_statement is None:
            raise RuntimeError("Refund did not return the updated records")

        return {
            "refund": {
                "id": refund[0],
                "subscription_id": refund[1],
                "amount": refund[2],
                "payment_method": refund[3],
                "payment_reference": refund[4],
                "status": refund[5],
                "paid_at": refund[6],
                "created_at": refund[7],
            },
            "statement": _statement_dict(updated_statement),
        }


@payments_router.get("/me")
def get_my_payments(
    current_user: dict[str, Any] = Depends(require_customer),
) -> list[dict[str, Any]]:
    with get_connection() as connection:
        payments = connection.execute(
            """
            SELECT p.id, p.subscription_id, p.amount, p.payment_method,
                   p.payment_reference, p.status, p.paid_at, p.created_at
            FROM payments AS p
            JOIN subscriptions AS s ON s.id = p.subscription_id
            WHERE s.customer_id = %s
            ORDER BY p.created_at DESC, p.id DESC
            """,
            (current_user["id"],),
        ).fetchall()
    return [
        {
            "id": payment[0],
            "subscription_id": payment[1],
            "amount": payment[2],
            "payment_method": payment[3],
            "payment_reference": payment[4],
            "status": payment[5],
            "paid_at": payment[6],
            "created_at": payment[7],
        }
        for payment in payments
    ]
