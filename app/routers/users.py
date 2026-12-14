from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user, require_member
from ..models import TeamMember, User
from ..schemas import UserSearchOut

router = APIRouter(tags=["users"])


def _mask_email(email: str) -> str:
    local, _, domain = email.partition("@")
    return f"{local[:2] if len(local) > 2 else local[:1]}***@{domain}"


@router.get("/users/search", response_model=list[UserSearchOut])
def search_users(q: str = Query(min_length=2, max_length=100), team_id: int | None = None,
                 user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """팀원 초대용 사용자 검색: 이름(일부 일치) 또는 이메일(정확히 일치). 최대 10명.
    개인정보 보호를 위해 이메일을 정확히 입력해 찾은 경우가 아니면 이메일 일부를 가려서 내려준다.
    team_id를 주면(그 팀의 팀원만 가능) 이미 팀원인 사람은 결과에서 뺀다."""
    q = q.strip()
    cond = or_(User.name.contains(q, autoescape=True), func.lower(User.email) == q.lower())
    stmt = select(User).where(cond, User.id != user.id)
    if team_id is not None:
        require_member(db, team_id, user)
        stmt = stmt.where(User.id.not_in(select(TeamMember.user_id).where(TeamMember.team_id == team_id)))
    found = db.scalars(stmt.order_by(User.name, User.id).limit(10)).all()
    return [UserSearchOut(id=u.id, name=u.name, character=u.character,
                          email=u.email if u.email.lower() == q.lower() else _mask_email(u.email)) for u in found]
