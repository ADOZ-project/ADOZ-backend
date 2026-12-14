"""초대: 링크 미리보기(로그인 전), 이메일/닉네임으로 직접 초대, 받은 초대 수락·거절"""
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..deps import get_current_user, require_member
from ..models import DONE, DRAFT, Task, Team, TeamInvite, TeamMember, User
from ..schemas import (DirectInviteIn, InviteMemberPreview, InviteNextDue, InvitePreviewOut, MyInviteOut,
                       PendingInviteOut, TeamOut)
from ..services.notifications import notify_text
from ..timeutil import as_utc, today_kst, utcnow
from .teams import team_out

router = APIRouter(tags=["invites"])


@router.get("/invites/{invite_code}", response_model=InvitePreviewOut)
def preview_invite(invite_code: str, db: Session = Depends(get_db)):
    """초대 링크 미리보기 — 로그인 없이 호출. 없는 코드 404 · 만료 410.
    정원이 찼어도 200이며 is_full=true (화면에 '8 / 8명'을 보여주기 위함)"""
    team = db.scalar(select(Team).where(Team.invite_code == invite_code.strip().upper()))
    if not team:
        raise HTTPException(404, "초대 코드가 올바르지 않습니다")
    if team.invite_expires_at and as_utc(team.invite_expires_at) < utcnow():
        raise HTTPException(410, "초대 링크가 만료되었어요")
    leader = next((m for m in team.members if m.role == "leader"), None)
    nxt = db.scalar(select(Task).where(Task.team_id == team.id, Task.status.notin_([DRAFT, DONE]),
                                       Task.due_date.is_not(None), Task.due_date >= today_kst())
                    .order_by(Task.due_date, Task.id))
    return InvitePreviewOut(
        team_name=team.name, inviter_name=leader.user.name if leader else "", member_count=len(team.members),
        max_members=settings.max_team_members, is_full=len(team.members) >= settings.max_team_members,
        members=[InviteMemberPreview(user_id=m.user_id, name=m.user.name, character=m.user.character)
                 for m in team.members],
        next_due=InviteNextDue(title=nxt.title, due_date=nxt.due_date) if nxt else None,
        expires_at=team.invite_expires_at)


@router.post("/teams/{team_id}/invites", response_model=PendingInviteOut, status_code=201)
def invite_user(team_id: int, body: DirectInviteIn, user: User = Depends(get_current_user),
                db: Session = Depends(get_db)):
    """검색으로 찾은 사용자에게 팀 초대를 보냄 (팀원 누구나). 상대에게 알림이 가고 팀 정보에 pending으로 표시.
    이미 팀원 409 · 이미 초대함 409 · 정원 초과 403"""
    require_member(db, team_id, user)
    target = db.get(User, body.user_id)
    if not target or target.id == user.id:
        raise HTTPException(422, "초대할 수 없는 사용자입니다")
    team = db.get(Team, team_id)
    if any(m.user_id == target.id for m in team.members):
        raise HTTPException(409, "이미 팀원이에요")
    if len(team.members) >= settings.max_team_members:
        raise HTTPException(403, "팀이 꽉 찼어요")
    inv = db.scalar(select(TeamInvite).where(TeamInvite.team_id == team_id, TeamInvite.user_id == target.id))
    if inv and inv.status == "pending":
        raise HTTPException(409, "이미 초대했어요")
    if inv:  # 예전에 거절했거나 나간 사람을 다시 초대
        inv.status, inv.invited_by = "pending", user.id
    else:
        inv = TeamInvite(team_id=team_id, user_id=target.id, invited_by=user.id)
        db.add(inv)
    db.flush()
    notify_text(db, target.id, "invited", f"{user.name} 님이 '{team.name}' 팀에 초대했어요.")
    db.commit()
    return PendingInviteOut(id=inv.id, user_id=target.id, name=target.name, character=target.character,
                            created_at=inv.created_at)


def _my_pending(db: Session, invite_id: int, user: User) -> TeamInvite:
    inv = db.get(TeamInvite, invite_id)
    if not inv or inv.user_id != user.id or inv.status != "pending":
        raise HTTPException(404, "받은 초대를 찾을 수 없어요")
    return inv


@router.get("/me/invites", response_model=list[MyInviteOut])
def my_invites(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """내가 받은 초대 (수락 대기중)"""
    invs = db.scalars(select(TeamInvite).where(TeamInvite.user_id == user.id, TeamInvite.status == "pending")
                      .order_by(TeamInvite.id.desc())).all()
    return [MyInviteOut(id=i.id, team_id=i.team_id, team_name=i.team.name, inviter_name=i.inviter.name,
                        created_at=i.created_at) for i in invs]


@router.post("/me/invites/{invite_id}/accept", response_model=TeamOut)
def accept_invite(invite_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """초대 수락 → 팀 참여. 정원이 찼으면 403"""
    inv = _my_pending(db, invite_id, user)
    team = inv.team
    if not any(m.user_id == user.id for m in team.members):
        if len(team.members) >= settings.max_team_members:
            raise HTTPException(403, "팀이 꽉 찼어요")
        team.members.append(TeamMember(user_id=user.id, role="member"))
        notify_text(db, inv.invited_by, "invite_accepted", f"{user.name} 님이 '{team.name}' 팀 초대를 수락했어요.")
    inv.status = "accepted"
    db.commit()
    return team_out(db, team)


@router.post("/me/invites/{invite_id}/decline", status_code=204)
def decline_invite(invite_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    inv = _my_pending(db, invite_id, user)
    inv.status = "declined"
    db.commit()
