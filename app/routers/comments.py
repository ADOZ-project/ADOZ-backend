"""팀 퀵 피드백 & 코멘트"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user, require_member
from ..models import Comment, Task, User
from ..schemas import CommentIn, CommentOut

router = APIRouter(tags=["comments"])


def _out(c: Comment) -> CommentOut:
    return CommentOut(id=c.id, team_id=c.team_id, task_id=c.task_id, user_id=c.user_id, name=c.user.name,
                      character=c.user.character, content=c.content, created_at=c.created_at)


@router.get("/teams/{team_id}/comments", response_model=list[CommentOut])
def list_comments(team_id: int, task_id: int | None = None, user: User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    """팀 코멘트 최신순(최대 100개). task_id를 주면 그 할 일의 코멘트만, 안 주면 팀 전체(task_id가 null이면 팀 공용)"""
    require_member(db, team_id, user)
    q = select(Comment).where(Comment.team_id == team_id).order_by(Comment.id.desc()).limit(100)
    if task_id is not None:
        q = q.where(Comment.task_id == task_id)
    return [_out(c) for c in db.scalars(q)]


@router.post("/teams/{team_id}/comments", response_model=CommentOut, status_code=201)
def create_comment(team_id: int, body: CommentIn, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    require_member(db, team_id, user)
    if body.task_id is not None:
        task = db.get(Task, body.task_id)
        if not task or task.team_id != team_id:
            raise HTTPException(404, "할 일을 찾을 수 없습니다")
    c = Comment(team_id=team_id, task_id=body.task_id, user_id=user.id, content=body.content.strip())
    if not c.content:
        raise HTTPException(422, "내용을 입력해 주세요")
    db.add(c)
    db.commit()
    return _out(c)
