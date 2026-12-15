import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import settings
from .database import Base, SessionLocal, engine
from .migrate import ensure_columns
from .routers import auth, comments, events, invites, meetings, memos, reports, search, tasks, teams, users
from .services.notifications import run_daily_reminders
from .timeutil import KST

logging.basicConfig(level=logging.INFO)


def _reminder_job():
    with SessionLocal() as db:
        n = run_daily_reminders(db)
        logging.getLogger("adoz").info("daily reminders sent: %s", n)


def _backfill_invite_expiry(db) -> None:
    """초대 만료 기능 도입 전에 만든 팀은 만료일이 비어 있다 → 업데이트 시점부터 기본 기간만큼 부여"""
    from datetime import timedelta

    from sqlalchemy import select

    from .models import Team
    from .timeutil import utcnow

    teams = db.scalars(select(Team).where(Team.invite_expires_at.is_(None))).all()
    for t in teams:
        t.invite_expires_at = utcnow() + timedelta(days=settings.invite_valid_days)
    if teams:
        db.commit()


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(engine)  # 새 테이블 생성
    ensure_columns(engine, Base.metadata)  # 기존 테이블에 새로 생긴 컬럼 추가 (운영에서는 Alembic 권장)
    with SessionLocal() as db:
        _backfill_invite_expiry(db)
    scheduler = None
    if settings.scheduler_enabled:
        from apscheduler.schedulers.background import BackgroundScheduler

        scheduler = BackgroundScheduler(timezone=KST)
        scheduler.add_job(_reminder_job, "cron", hour=settings.reminder_hour, minute=0)
        scheduler.start()
    yield
    if scheduler:
        scheduler.shutdown(wait=False)


app = FastAPI(title="ADOZ API", version="0.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origin_list, allow_methods=["*"], allow_headers=["*"],
                   expose_headers=["Content-Disposition"])  # CORS_ORIGINS로 제한
for r in (auth.router, users.router, teams.router, invites.router, meetings.router, tasks.router,
          comments.router, reports.router, events.router, search.router, memos.router):
    app.include_router(r)


@app.get("/health")
def health():
    return {"status": "ok"}
