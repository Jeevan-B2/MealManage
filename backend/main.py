from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

if __package__:
    from .routers import (
        auth,
        deliveries,
        internal,
        meals,
        notifications,
        pauses,
        statements,
        subscriptions,
    )
else:
    from routers import (
        auth,
        deliveries,
        internal,
        meals,
        notifications,
        pauses,
        statements,
        subscriptions,
    )

app = FastAPI(title="MealManage API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router, prefix="/auth", tags=["auth"])
app.include_router(meals.router, prefix="/meals", tags=["meals"])
app.include_router(subscriptions.router, prefix="/subscriptions", tags=["subscriptions"])
app.include_router(deliveries.router, prefix="/deliveries", tags=["deliveries"])
app.include_router(pauses.router, tags=["pauses"])
app.include_router(statements.router, prefix="/statements", tags=["statements"])
app.include_router(statements.payments_router, prefix="/payments", tags=["payments"])
app.include_router(notifications.router, prefix="/notifications", tags=["notifications"])
app.include_router(internal.router, prefix="/internal", tags=["internal"])


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}