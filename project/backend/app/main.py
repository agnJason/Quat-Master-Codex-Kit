"""FastAPI application entry point."""

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import market, strategy, data_status, backtest, signals, paper, chat, ema_t
from app.models.paper_trading import init_paper_tables
from app.core.database import init_db
from app.core.scheduler import start_scheduler, get_scheduler_status

app = FastAPI(
    title="Quat Master",
    description="Quantitative Trading Strategy Dashboard",
    version="0.1.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(market.router)
app.include_router(strategy.router)
app.include_router(data_status.router)
app.include_router(backtest.router)
app.include_router(signals.router)
app.include_router(paper.router)
app.include_router(chat.router)
app.include_router(ema_t.router)


@app.on_event("startup")
async def startup():
    init_db()
    init_paper_tables()
    start_scheduler()


@app.get("/api/health")
def health():
    return {"status": "ok", "service": "quat-master"}


@app.get("/api/scheduler/status")
def scheduler_status():
    """Get scheduler job status."""
    return get_scheduler_status()
