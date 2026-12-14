from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user, require_member
from ..models import DRAFT, TODO, Meeting, MeetingAgreement, Task, TeamMember, User, Utterance
from ..schemas import (AgreeOut, MeetingBrief, MeetingCreate, MeetingOut, MeetingPreviewIn, MeetingPreviewOut,
                       PreviewShare, PreviewTask)
from ..services import ai, parser
from ..services.contribution import record_snapshot
from ..services.notifications import notify
from ..services.task_cleanup import delete_task_children
from ..timeutil import today_kst, utcnow

router = APIRouter(tags=["meetings"])


def agreed_user_ids(db: Session, meeting: Meeting) -> list[int]:
    """배분 결과에 동의한 팀원 (지금 팀원인 사람만)"""
    ids = db.scalars(select(MeetingAgreement.user_id).where(MeetingAgreement.meeting_id == meeting.id)
                     .order_by(MeetingAgreement.id)).all()
    members = set(db.scalars(select(TeamMember.user_id).where(TeamMember.team_id == meeting.team_id)))
    return [i for i in ids if i in members]


def reset_agreements(db: Session, meeting_id: int | None) -> None:
    """배분 내용이 바뀌면 이전 동의는 무효 → 다시 동의받는다"""
    if meeting_id is not None:
        db.execute(delete(MeetingAgreement).where(MeetingAgreement.meeting_id == meeting_id))


def _meeting_out(db: Session, m: Meeting) -> MeetingOut:
    return MeetingOut(id=m.id, team_id=m.team_id, title=m.title, meeting_date=m.meeting_date, confirmed=m.confirmed,
                      confirmed_at=m.confirmed_at, ai_source=m.ai_source, summary=m.summary,
                      utterance_count=len(m.utterances), agreed_user_ids=agreed_user_ids(db, m),
                      tasks=list(m.tasks))


def _team_names(db: Session, team_id: int) -> tuple[dict[int, str], dict[int, str | None]]:
    """팀원 실명 {user_id: name}, 닉네임 {user_id: display_name}"""
    users = db.scalars(select(User).join(TeamMember, TeamMember.user_id == User.id).where(TeamMember.team_id == team_id)).all()
    return {u.id: u.name for u in users}, {u.id: u.display_name for u in users}


@router.post("/meetings/preview", response_model=MeetingPreviewOut)
def preview_meeting(body: MeetingPreviewIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """회의 중 실시간 화면용 미리보기: 저장하지 않고, AI도 쓰지 않는 규칙 기반으로 할 일 후보와 발언 점유율을 계산.
    team_id를 주면 발언자·담당자를 팀원과 연결해 user_id를 채운다"""
    members: dict[int, str] = {}
    nicks: dict[int, str | None] = {}
    if body.team_id is not None:
        require_member(db, body.team_id, user)
        members, nicks = _team_names(db, body.team_id)
    utts = parser.parse_utterances(body.raw_text)
    names = list(members.values()) or sorted({sp for sp, _ in utts})

    tasks = []
    for it in ai.analyze_rule(body.raw_text, names, today_kst()).action_items:
        uid = parser.match_member(it.assignee, members, nicks)
        tasks.append(PreviewTask(assignee_name=members[uid] if uid else it.assignee, title=it.task[:300]))

    chars: dict[tuple[int | None, str], int] = {}
    for sp, content in utts:
        uid = parser.match_member(sp, members, nicks)
        key = (uid, members[uid] if uid else sp)
        chars[key] = chars.get(key, 0) + parser.count_chars(content)
    total = sum(chars.values())
    share = [PreviewShare(user_id=uid, name=name, ratio=round(n / total, 3))
             for (uid, name), n in sorted(chars.items(), key=lambda kv: -kv[1])] if total else []
    return MeetingPreviewOut(tasks=tasks, share=share)


@router.post("/teams/{team_id}/meetings", response_model=MeetingOut, status_code=201)
def create_meeting(team_id: int, body: MeetingCreate, user: User = Depends(get_current_user),
                   db: Session = Depends(get_db)):
    """회의록 텍스트 → 화자별 발언 저장 + AI 요약/할 일 추출(초안). 확정은 /meetings/{id}/confirm"""
    require_member(db, team_id, user)
    members, nicks = _team_names(db, team_id)
    mdate = body.meeting_date or today_kst()

    meeting = Meeting(team_id=team_id, created_by=user.id, title=body.title.strip() or "팀 회의",
                      raw_text=body.raw_text, meeting_date=mdate)
    for speaker, content in parser.parse_utterances(body.raw_text):
        meeting.utterances.append(Utterance(speaker_name=speaker, content=content,
                                            user_id=parser.match_member(speaker, members, nicks),
                                            char_count=parser.count_chars(content)))
    analysis = ai.analyze_meeting(body.raw_text, list(members.values()), mdate)
    meeting.summary, meeting.ai_source = analysis.summary, analysis.source
    db.add(meeting)
    db.flush()

    for it in analysis.action_items:
        uid = parser.match_member(it.assignee, members, nicks)
        db.add(Task(team_id=team_id, meeting_id=meeting.id, assignee_id=uid, assignee_name_raw=it.assignee,
                    title=it.task[:300], due_date=it.due_date, difficulty=min(3, max(1, it.difficulty)),
                    status=DRAFT))
    db.commit()
    record_snapshot(db, team_id)
    db.refresh(meeting)
    return _meeting_out(db, meeting)


@router.get("/teams/{team_id}/meetings", response_model=list[MeetingBrief])
def list_meetings(team_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    require_member(db, team_id, user)
    return db.scalars(select(Meeting).where(Meeting.team_id == team_id).order_by(Meeting.id.desc())).all()


@router.get("/meetings/{meeting_id}", response_model=MeetingOut)
def get_meeting(meeting_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    m = db.get(Meeting, meeting_id)
    if not m:
        raise HTTPException(404, "회의록을 찾을 수 없습니다")
    require_member(db, m.team_id, user)
    return _meeting_out(db, m)


@router.post("/meetings/{meeting_id}/agree", response_model=AgreeOut)
def agree_meeting(meeting_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """배분 결과에 동의 (팀원 각자 호출, 여러 번 호출해도 한 번으로 취급). 배분 내용이 바뀌면 동의가 초기화됨.
    확정(/confirm)은 동의 여부와 상관없이 가능하므로, '모두 동의했는지'는 프론트가 agreed_user_ids로 판단"""
    m = db.get(Meeting, meeting_id)
    if not m:
        raise HTTPException(404, "회의록을 찾을 수 없습니다")
    require_member(db, m.team_id, user)
    if m.confirmed:
        raise HTTPException(409, "이미 확정된 회의록이에요")
    if not db.scalar(select(MeetingAgreement.id).where(MeetingAgreement.meeting_id == m.id,
                                                      MeetingAgreement.user_id == user.id)):
        db.add(MeetingAgreement(meeting_id=m.id, user_id=user.id))
        db.commit()
    member_count = len(db.scalars(select(TeamMember.id).where(TeamMember.team_id == m.team_id)).all())
    return AgreeOut(agreed_user_ids=agreed_user_ids(db, m), member_count=member_count)


@router.post("/meetings/{meeting_id}/confirm", response_model=MeetingOut)
def confirm_meeting(meeting_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """초안 할 일을 확정하여 각 담당자 대시보드에 배정하고 알림을 보냄. (담당자 미정 초안은 먼저 PATCH로 지정)"""
    m = db.get(Meeting, meeting_id)
    if not m:
        raise HTTPException(404, "회의록을 찾을 수 없습니다")
    require_member(db, m.team_id, user)
    drafts = [t for t in m.tasks if t.status == DRAFT]
    unassigned = [t.id for t in drafts if t.assignee_id is None]
    if unassigned:
        raise HTTPException(409, {"message": "담당자가 정해지지 않은 할 일이 있습니다", "task_ids": unassigned})
    for t in drafts:
        t.status = TODO
        notify(db, t.assignee_id, "assigned", t)
    m.confirmed = True
    m.confirmed_at = m.confirmed_at or utcnow().replace(microsecond=0)  # MySQL DATETIME은 초 단위
    db.commit()
    return _meeting_out(db, m)


@router.delete("/meetings/{meeting_id}", status_code=204)
def delete_meeting(meeting_id: int, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """회의록 삭제(작성자 또는 팀장). 발언·초안은 함께 삭제되고, 이미 확정된 할 일은 회의 연결만 끊고 유지"""
    m = db.get(Meeting, meeting_id)
    if not m:
        raise HTTPException(404, "회의록을 찾을 수 없습니다")
    member = require_member(db, m.team_id, user)
    if m.created_by != user.id and member.role != "leader":
        raise HTTPException(403, "회의록은 작성자 또는 팀장만 삭제할 수 있습니다")
    drafts = [t for t in m.tasks if t.status == DRAFT]
    delete_task_children(db, [t.id for t in drafts])
    for t in list(m.tasks):
        if t.status == DRAFT:
            db.delete(t)
        else:
            t.meeting_id = None
    db.execute(delete(MeetingAgreement).where(MeetingAgreement.meeting_id == m.id))
    team_id = m.team_id
    db.delete(m)
    db.commit()
    record_snapshot(db, team_id)
