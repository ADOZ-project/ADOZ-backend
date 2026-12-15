"""팀 일정(캘린더)"""
from datetime import date, timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user, require_member
from ..models import Event, Team, TeamMember, User
from ..schemas import EventCreate, EventOut
from ..timeutil import today_kst

router = APIRouter(tags=["events"])
MAX_RANGE_DAYS = 366


def _hhmm(t) -> str | None:
    return t.strftime("%H:%M") if t else None


def _outs(db: Session, events: list[Event]) -> list[EventOut]:
    teams = {t.id: t.name for t in db.scalars(select(Team).where(Team.id.in_({e.team_id for e in events})))}
    users = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_({e.created_by for e in events})))}
    return [EventOut(id=e.id, team_id=e.team_id, team_name=teams.get(e.team_id, ""), title=e.title, date=e.date,
                     start_time=_hhmm(e.start_time), end_time=_hhmm(e.end_time), memo=e.memo,
                     created_by=e.created_by, created_by_name=users.get(e.created_by), created_at=e.created_at)
            for e in events]


@router.get("/me/events", response_model=list[EventOut])
def my_events(date_from: date | None = Query(None, alias="from"), date_to: date | None = Query(None, alias="to"),
              team_id: int | None = None, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """내가 속한 모든 팀의 일정 (from~to, 양 끝 포함). 둘 다 없으면 이번 달(한국 날짜). team_id로 한 팀만"""
    if date_from is None and date_to is None:
        today = today_kst()
        date_from = today.replace(day=1)
        date_to = (date_from + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    elif date_from is None or date_to is None:
        date_from = date_to = date_from or date_to  # 하나만 주면 그 하루
    if date_to < date_from:
        raise HTTPException(422, "to가 from보다 빠릅니다")
    if (date_to - date_from).days >= MAX_RANGE_DAYS:
        raise HTTPException(422, "한 번에 1년까지만 조회할 수 있습니다")
    if team_id is not None:
        require_member(db, team_id, user)
        team_ids = [team_id]
    else:
        team_ids = list(db.scalars(select(TeamMember.team_id).where(TeamMember.user_id == user.id)))
    if not team_ids:
        return []
    events = db.scalars(select(Event).where(Event.team_id.in_(team_ids), Event.date >= date_from, Event.date <= date_to)
                        .order_by(Event.date, Event.start_time.is_(None).desc(), Event.start_time, Event.id)).all()
    return _outs(db, list(events))


@router.post("/teams/{team_id}/events", response_model=EventOut, status_code=201)
def create_event(team_id: int, body: EventCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """일정 추가 (팀원 누구나)"""
    require_member(db, team_id, user)
    e = Event(team_id=team_id, created_by=user.id, title=body.title, date=body.date, start_time=body.start_time,
              end_time=body.end_time, memo=body.memo)
    db.add(e)
    db.commit()
    return _outs(db, [e])[0]


@router.delete("/events/{event_id}", status_code=204)
def delete_event(event_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """일정 삭제 (만든 사람 또는 팀장)"""
    e = db.get(Event, event_id)
    if not e:
        raise HTTPException(404, "일정을 찾을 수 없습니다")
    member = require_member(db, e.team_id, user)
    if e.created_by != user.id and member.role != "leader":
        raise HTTPException(403, "만든 사람이나 팀장만 삭제할 수 있습니다")
    db.delete(e)
    db.commit()
