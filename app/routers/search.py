"""통합 검색 (할 일·회의록·자료)"""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user, require_member
from ..models import DRAFT, Meeting, Memo, Task, Team, TeamMember, Upload, User
from ..schemas import SearchMeeting, SearchMemo, SearchOut, SearchTask, SearchUpload

router = APIRouter(tags=["search"])
LIMIT = 30


def _snippet(q: str, *texts: str, width: int = 40) -> str:
    """검색어가 처음 나오는 곳 앞뒤 width글자. 없으면 첫 부분"""
    ql = q.lower()
    for t in texts:
        if not t:
            continue
        i = t.lower().find(ql)
        if i >= 0:
            start, end = max(0, i - width), min(len(t), i + len(q) + width)
            s = " ".join(t[start:end].split())
            return ("…" if start > 0 else "") + s + ("…" if end < len(t) else "")
    first = next((t for t in texts if t), "")
    s = " ".join(first[: width * 2].split())
    return s + ("…" if len(first) > width * 2 else "")


@router.get("/search", response_model=SearchOut)
def search(q: str = Query(..., max_length=100), team_id: int | None = None,
           type: Literal["task", "meeting", "upload", "memo"] | None = None,
           user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """내가 속한 팀 안에서 검색. type을 주면 그 종류만, 없으면 4종류 모두. 종류마다 최신순 최대 30개"""
    q = q.strip()
    if not q:
        raise HTTPException(422, "검색어를 입력해 주세요")
    if team_id is not None:
        require_member(db, team_id, user)
        team_ids = [team_id]
    else:
        team_ids = list(db.scalars(select(TeamMember.team_id).where(TeamMember.user_id == user.id)))
    out = SearchOut(q=q)
    if not team_ids:
        return out
    teams = {t.id: t.name for t in db.scalars(select(Team).where(Team.id.in_(team_ids)))}

    if type in (None, "task"):
        rows = db.scalars(select(Task).where(
            Task.team_id.in_(team_ids), Task.status != DRAFT,
            or_(Task.title.contains(q, autoescape=True), Task.description.contains(q, autoescape=True),
                Task.category.contains(q, autoescape=True))).order_by(Task.id.desc()).limit(LIMIT)).all()
        out.tasks = [SearchTask(id=t.id, team_id=t.team_id, team_name=teams[t.team_id], title=t.title,
                                category=t.category, status=t.status, assignee_id=t.assignee_id,
                                assignee_name=t.assignee.name if t.assignee else None, due_date=t.due_date,
                                meeting_id=t.meeting_id) for t in rows]

    if type in (None, "meeting"):
        rows = db.scalars(select(Meeting).where(
            Meeting.team_id.in_(team_ids),
            or_(Meeting.title.contains(q, autoescape=True), Meeting.summary.contains(q, autoescape=True),
                Meeting.raw_text.contains(q, autoescape=True))).order_by(Meeting.id.desc()).limit(LIMIT)).all()
        out.meetings = [SearchMeeting(id=m.id, team_id=m.team_id, team_name=teams[m.team_id], title=m.title,
                                      meeting_date=m.meeting_date, confirmed=m.confirmed,
                                      snippet=_snippet(q, m.raw_text, m.summary, m.title)) for m in rows]

    if type in (None, "upload"):
        rows = db.execute(select(Upload, Task.title, User.name).join(Task, Task.id == Upload.task_id)
                          .outerjoin(User, User.id == Upload.user_id)
                          .where(Upload.team_id.in_(team_ids), Upload.filename.contains(q, autoescape=True))
                          .order_by(Upload.id.desc()).limit(LIMIT)).all()
        out.uploads = [SearchUpload(id=u.id, team_id=u.team_id, team_name=teams[u.team_id], task_id=u.task_id,
                                    task_title=title, filename=u.filename, user_id=u.user_id, uploader_name=name,
                                    created_at=u.created_at) for u, title, name in rows]

    if type in (None, "memo"):
        rows = db.execute(select(Memo, User.name).outerjoin(User, User.id == Memo.created_by)
                          .where(Memo.team_id.in_(team_ids), Memo.content.contains(q, autoescape=True))
                          .order_by(Memo.updated_at.desc(), Memo.id.desc()).limit(LIMIT)).all()
        out.memos = [SearchMemo(id=m.id, team_id=m.team_id, team_name=teams[m.team_id], content=m.content,
                                color=m.color, created_by=m.created_by, created_by_name=name,
                                updated_at=m.updated_at) for m, name in rows]
    return out
