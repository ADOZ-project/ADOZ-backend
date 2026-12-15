"""팀 퀵메모(포스트잇) 보드"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user, require_member
from ..models import Memo, User
from ..schemas import MemoCreate, MemoOut, MemoUpdate
from ..timeutil import utcnow

router = APIRouter(tags=["memos"])


def _outs(db: Session, memos: list[Memo]) -> list[MemoOut]:
    names = {u.id: u.name for u in db.scalars(select(User).where(User.id.in_({m.created_by for m in memos})))}
    return [MemoOut.model_validate(m).model_copy(update={"created_by_name": names.get(m.created_by)}) for m in memos]


def _get(db: Session, memo_id: int, user: User) -> tuple[Memo, bool]:
    """(메모, 쓴 사람이거나 팀장인지)"""
    m = db.get(Memo, memo_id)
    if not m:
        raise HTTPException(404, "메모를 찾을 수 없습니다")
    member = require_member(db, m.team_id, user)
    return m, (m.created_by == user.id or member.role == "leader")


@router.get("/teams/{team_id}/memos", response_model=list[MemoOut])
def list_memos(team_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """팀 메모 전체 (오래된 순 = 아래에 깔리는 순서)"""
    require_member(db, team_id, user)
    return _outs(db, list(db.scalars(select(Memo).where(Memo.team_id == team_id).order_by(Memo.id))))


@router.post("/teams/{team_id}/memos", response_model=MemoOut, status_code=201)
def create_memo(team_id: int, body: MemoCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    require_member(db, team_id, user)
    content = body.content.strip()
    if not content:
        raise HTTPException(422, "내용을 입력해 주세요")
    m = Memo(team_id=team_id, created_by=user.id, content=content, color=body.color, x=body.x, y=body.y)
    db.add(m)
    db.commit()
    return _outs(db, [m])[0]


@router.patch("/memos/{memo_id}", response_model=MemoOut)
def update_memo(memo_id: int, body: MemoUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m, can_edit = _get(db, memo_id, user)
    fields = body.model_dump(exclude_unset=True)
    if ({"content", "color"} & fields.keys()) and not can_edit:
        raise HTTPException(403, "내용과 색은 쓴 사람이나 팀장만 바꿀 수 있습니다")
    if "content" in fields:
        content = (body.content or "").strip()
        if not content:
            raise HTTPException(422, "내용을 입력해 주세요")
        m.content = content
    if "color" in fields:
        m.color = body.color
    if body.x is not None:
        m.x = body.x
    if body.y is not None:
        m.y = body.y
    m.updated_at = utcnow()
    db.commit()
    return _outs(db, [m])[0]


@router.delete("/memos/{memo_id}", status_code=204)
def delete_memo(memo_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m, can_edit = _get(db, memo_id, user)
    if not can_edit:
        raise HTTPException(403, "쓴 사람이나 팀장만 삭제할 수 있습니다")
    db.delete(m)
    db.commit()
