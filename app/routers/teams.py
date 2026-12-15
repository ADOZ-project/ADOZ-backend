import logging
import os
import secrets
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..deps import get_current_user, require_member
from ..models import (DONE, AiComment, Comment, ContributionSnapshot, Event, Meeting, Memo, MeetingAgreement, Task, TaskReview,
                      Team, TeamInvite, TeamMember, Upload, User, Utterance)
from ..schemas import (avatar, JoinIn, LeaderIn, MemberOut, MemberUpdate, PendingInviteOut, TeamCreate, TeamOut,
                       TeamUpdate)
from ..services.contribution import record_snapshot
from ..services.notifications import notify_text
from ..services.task_cleanup import delete_task_children
from ..timeutil import as_utc, utcnow

log = logging.getLogger(__name__)
router = APIRouter(tags=["teams"])
_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # 헷갈리는 문자(0,O,1,I) 제외


def _member_out(m: TeamMember) -> MemberOut:
    return MemberOut(user_id=m.user_id, name=m.user.name, role=m.role, position=m.position,
                     **avatar(m.user))


def team_out(db: Session, team: Team) -> TeamOut:
    pending = db.scalars(select(TeamInvite).where(TeamInvite.team_id == team.id, TeamInvite.status == "pending")
                         .order_by(TeamInvite.id)).all()
    return TeamOut(
        id=team.id, name=team.name, invite_code=team.invite_code, invite_expires_at=team.invite_expires_at,
        deadline=team.deadline, subject=team.subject, created_at=team.created_at,
        max_members=settings.max_team_members, members=[_member_out(m) for m in team.members],
        pending_invites=[PendingInviteOut(id=i.id, user_id=i.user_id, name=i.user.name, **avatar(i.user),
                                          created_at=i.created_at) for i in pending])


def _new_invite_code(db: Session) -> str:
    for _ in range(10):
        code = "".join(secrets.choice(_ALPHABET) for _ in range(6))
        if not db.scalar(select(Team.id).where(Team.invite_code == code)):
            return code
    raise HTTPException(500, "초대 코드를 만들지 못했습니다. 다시 시도해 주세요")


def new_invite_expiry():
    return utcnow() + timedelta(days=settings.invite_valid_days)


@router.post("/teams", response_model=TeamOut, status_code=201)
def create_team(body: TeamCreate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    team = Team(name=body.name.strip(), deadline=body.deadline, subject=(body.subject or "").strip() or None,
                invite_code=_new_invite_code(db), invite_expires_at=new_invite_expiry())
    team.members.append(TeamMember(user_id=user.id, role="leader"))
    db.add(team)
    db.commit()
    return team_out(db, team)


@router.post("/teams/join", response_model=TeamOut)
def join_team(body: JoinIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """초대 코드로 참여. 없는 코드 404 · 이미 참여 409 · 만료된 코드 410 · 정원 초과 403"""
    team = db.scalar(select(Team).where(Team.invite_code == body.invite_code.strip().upper()))
    if not team:
        raise HTTPException(404, "초대 코드가 올바르지 않습니다")
    if any(m.user_id == user.id for m in team.members):
        raise HTTPException(409, "이미 참여한 팀입니다")
    if team.invite_expires_at and as_utc(team.invite_expires_at) < utcnow():
        raise HTTPException(410, "초대 링크가 만료되었어요")
    if len(team.members) >= settings.max_team_members:
        raise HTTPException(403, "팀이 꽉 찼어요")
    team.members.append(TeamMember(user_id=user.id, role="member"))
    db.commit()
    return team_out(db, team)


@router.get("/teams", response_model=list[TeamOut])
def my_teams(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    teams = db.scalars(select(Team).join(TeamMember).where(TeamMember.user_id == user.id)).all()
    return [team_out(db, t) for t in teams]


@router.get("/teams/{team_id}", response_model=TeamOut)
def get_team(team_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    require_member(db, team_id, user)
    return team_out(db, db.get(Team, team_id))


@router.post("/teams/{team_id}/invite-code/renew", response_model=TeamOut)
def renew_invite_code(team_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """초대 코드를 새로 만들고 유효기간을 다시 부여 (팀장). 이전 코드는 즉시 쓸 수 없게 됨"""
    _require_leader(db, team_id, user)
    team = db.get(Team, team_id)
    team.invite_code, team.invite_expires_at = _new_invite_code(db), new_invite_expiry()
    db.commit()
    return team_out(db, team)


def _require_leader(db: Session, team_id: int, user: User) -> TeamMember:
    member = require_member(db, team_id, user)
    if member.role != "leader":
        raise HTTPException(403, "팀장만 할 수 있습니다")
    return member


@router.patch("/teams/{team_id}", response_model=TeamOut)
def update_team(team_id: int, body: TeamUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """팀 이름·마감일 수정 (팀장)"""
    _require_leader(db, team_id, user)
    team = db.get(Team, team_id)
    if body.name is not None:
        team.name = body.name.strip()
    if body.deadline is not None:
        team.deadline = body.deadline
    if body.clear_deadline:
        team.deadline = None
    if body.subject is not None:
        team.subject = body.subject.strip() or None
    db.commit()
    return team_out(db, team)


@router.post("/teams/{team_id}/leader", response_model=TeamOut)
def transfer_leader(team_id: int, body: LeaderIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """팀장 위임"""
    me = _require_leader(db, team_id, user)
    target = db.scalar(select(TeamMember).where(TeamMember.team_id == team_id, TeamMember.user_id == body.user_id))
    if not target:
        raise HTTPException(422, "팀원이 아닌 사용자입니다")
    me.role, target.role = "member", "leader"
    db.commit()
    return team_out(db, db.get(Team, team_id))


@router.patch("/teams/{team_id}/members/{user_id}", response_model=MemberOut)
def update_member(team_id: int, user_id: int, body: MemberUpdate, user: User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    """팀원 역할 설명(position) 수정 — 본인 또는 팀장"""
    me = require_member(db, team_id, user)
    if user_id != user.id and me.role != "leader":
        raise HTTPException(403, "다른 팀원의 역할은 팀장만 수정할 수 있습니다")
    target = db.scalar(select(TeamMember).where(TeamMember.team_id == team_id, TeamMember.user_id == user_id))
    if not target:
        raise HTTPException(404, "팀원이 아닙니다")
    if body.position is not None:
        target.position = body.position.strip() or None
    db.commit()
    return _member_out(target)


@router.delete("/teams/{team_id}/members/{user_id}", status_code=204)
def remove_member(team_id: int, user_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """팀 나가기(본인) 또는 내보내기(팀장). 끝나지 않은 할 일은 미배정으로 돌려 팀장이 다시 배정"""
    me = require_member(db, team_id, user)
    if user_id != user.id and me.role != "leader":
        raise HTTPException(403, "다른 팀원을 내보내는 것은 팀장만 가능합니다")
    target = db.scalar(select(TeamMember).where(TeamMember.team_id == team_id, TeamMember.user_id == user_id))
    if not target:
        raise HTTPException(404, "팀원이 아닙니다")
    others = db.scalar(select(func.count(TeamMember.id)).where(TeamMember.team_id == team_id, TeamMember.user_id != user_id))
    if target.role == "leader" and others:
        raise HTTPException(409, "팀장은 다른 팀원에게 팀장을 위임한 뒤 나갈 수 있습니다")
    for t in db.scalars(select(Task).where(Task.team_id == team_id, Task.assignee_id == user_id, Task.status != DONE)):
        t.assignee_id = None
    db.delete(target)
    db.commit()
    record_snapshot(db, team_id)


@router.delete("/teams/{team_id}", status_code=204)
def delete_team(team_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """팀 삭제 (팀장만). 회의·할 일·업로드 파일·코멘트·기여도 기록까지 전부 지우고 되돌릴 수 없음.
    다른 팀원에게는 '팀이 삭제됐어요' 알림을 남긴다."""
    _require_leader(db, team_id, user)
    team = db.get(Team, team_id)
    others = [uid for uid in db.scalars(select(TeamMember.user_id).where(TeamMember.team_id == team_id))
              if uid != user.id]
    team_name = team.name

    task_ids = list(db.scalars(select(Task.id).where(Task.team_id == team_id)))
    meeting_ids = list(db.scalars(select(Meeting.id).where(Meeting.team_id == team_id)))
    file_paths = list(db.scalars(select(Upload.path).where(Upload.team_id == team_id)))

    # 외래키 순서대로: 자식 → 부모
    delete_task_children(db, task_ids)
    for model in (Comment, TaskReview, Upload, ContributionSnapshot, AiComment, TeamInvite, Event, Memo):
        db.execute(delete(model).where(model.team_id == team_id))
    db.execute(delete(Task).where(Task.team_id == team_id))
    if meeting_ids:
        db.execute(delete(MeetingAgreement).where(MeetingAgreement.meeting_id.in_(meeting_ids)))
        db.execute(delete(Utterance).where(Utterance.meeting_id.in_(meeting_ids)))
    db.execute(delete(Meeting).where(Meeting.team_id == team_id))
    db.execute(delete(TeamMember).where(TeamMember.team_id == team_id))
    db.execute(delete(Team).where(Team.id == team_id))
    for uid in others:
        notify_text(db, uid, "team_deleted", f"팀장이 '{team_name}' 팀을 삭제했어요.")
    db.commit()

    # DB 정리가 끝난 뒤 실제 파일 삭제 (실패해도 응답은 성공)
    for path in file_paths:
        try:
            os.remove(path)
        except OSError:
            log.warning("업로드 파일 삭제 실패: %s", path)
