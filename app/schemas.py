from datetime import date, datetime, time, timezone
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, EmailStr, Field, model_validator


def _as_utc(v: datetime) -> datetime:
    """DB에서 읽은 시각은 시간대 정보가 없는 UTC → UTC로 표시해서 항상 '...Z' 로 내보낸다"""
    return v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v


UtcDT = Annotated[datetime, AfterValidator(_as_utc)]


def avatar(user) -> dict:
    """User → 캐릭터 꾸미기 필드 묶음 (응답 스키마에 **avatar(u) 로 펼쳐 넣기)"""
    return {"character": user.character, "character_face": user.character_face,
            "character_color": user.character_color, "display_name": user.display_name}


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---- auth
class UserCreate(BaseModel):
    name: str = Field(min_length=1, max_length=30)
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class OAuthIn(BaseModel):
    id_token: str = Field(min_length=10, max_length=4096)


class OAuthOut(TokenOut):
    is_new: bool  # 이번 로그인으로 새 계정이 만들어졌는지


Character = Literal["a", "d", "o", "z"]
Choice4 = Annotated[int, Field(ge=1, le=4)]  # 표정·색상: Figma 06의 4가지 중 몇 번째(1~4)


class AvatarFields(BaseModel):
    """캐릭터 꾸미기 정보. 응답에서 사용자가 나오는 곳마다 함께 내려간다 (없으면 null → 프론트 기본값)"""
    character: Character | None = None
    character_face: int | None = None
    character_color: int | None = None
    display_name: str | None = None  # 팀원에게 보이는 이름 (없으면 name 사용)


class UserOut(AvatarFields, ORM):
    id: int
    name: str
    email: EmailStr
    email_verified: bool = True


class ProfileUpdate(BaseModel):
    """보낸 필드만 바뀐다. display_name은 빈 문자열("")이면 지움(→ name 사용)"""
    character: Character | None = None
    character_face: Choice4 | None = None
    character_color: Choice4 | None = None
    display_name: str | None = Field(default=None, max_length=20)


class EmailCodeIn(BaseModel):
    email: EmailStr


class EmailCodeVerifyIn(BaseModel):
    email: EmailStr
    code: str = Field(min_length=4, max_length=10)


class EmailVerifiedOut(BaseModel):
    email: EmailStr
    verified: bool = True


class UserSearchOut(AvatarFields):
    id: int
    name: str
    email: str  # 이메일을 정확히 입력해 찾은 경우가 아니면 일부를 가려서 내려줌


class PasswordResetIn(BaseModel):
    email: EmailStr


class PasswordResetConfirmIn(BaseModel):
    email: EmailStr
    code: str = Field(min_length=4, max_length=10)
    new_password: str = Field(min_length=8, max_length=128)


class FcmTokenIn(BaseModel):
    token: str = Field(min_length=10, max_length=512)


# ---- team
class TeamCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    deadline: date | None = None
    subject: str | None = Field(default=None, max_length=100)


class TeamUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    deadline: date | None = None
    clear_deadline: bool = False
    subject: str | None = Field(default=None, max_length=100)  # 빈 문자열("")이면 지움


class LeaderIn(BaseModel):
    user_id: int


class JoinIn(BaseModel):
    invite_code: str


class MemberOut(AvatarFields):
    user_id: int
    name: str
    role: str
    position: str | None = None


class MemberUpdate(BaseModel):
    position: str | None = Field(default=None, max_length=50)  # 빈 문자열("")이면 지움


class PendingInviteOut(AvatarFields):
    id: int
    user_id: int
    name: str
    status: str = "pending"
    created_at: UtcDT


class TeamOut(BaseModel):
    id: int
    name: str
    invite_code: str
    invite_expires_at: UtcDT | None = None
    deadline: date | None
    subject: str | None = None
    created_at: UtcDT
    max_members: int
    members: list[MemberOut] = []
    pending_invites: list[PendingInviteOut] = []


class InviteMemberPreview(AvatarFields):
    user_id: int
    name: str


class InviteNextDue(BaseModel):
    title: str
    due_date: date


class InvitePreviewOut(BaseModel):
    team_name: str
    inviter_name: str  # 초대 링크를 만든 팀장
    member_count: int
    max_members: int
    is_full: bool
    members: list[InviteMemberPreview]
    next_due: InviteNextDue | None
    expires_at: UtcDT | None


class DirectInviteIn(BaseModel):
    user_id: int


class MyInviteOut(BaseModel):
    id: int
    team_id: int
    team_name: str
    inviter_name: str
    created_at: UtcDT


# ---- task
class TaskOut(ORM):
    id: int
    team_id: int
    meeting_id: int | None
    assignee_id: int | None
    assignee_name: str | None
    assignee_name_raw: str | None
    title: str
    due_date: date | None
    difficulty: int
    status: str
    category: str | None = None
    description: str | None = None
    progress: int = 0
    reroll_used: bool = False
    comment_count: int = 0
    completed_at: UtcDT | None
    # 보완 요청을 받은 뒤 다시 제출하기 전까지만 값이 있음
    reject_reason: str | None = None
    rejected_by: int | None = None
    rejected_by_name: str | None = None
    rejected_at: UtcDT | None = None


class TaskCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    assignee_id: int | None = None
    due_date: date | None = None
    difficulty: int = Field(default=2, ge=1, le=3)
    category: str | None = Field(default=None, max_length=20)
    description: str | None = Field(default=None, max_length=200)
    meeting_id: int | None = None  # 확정 전 회의록이면 그 회의의 초안(DRAFT)으로 추가


class RejectIn(BaseModel):
    reason: str | None = Field(default=None, max_length=200)


class TaskUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    due_date: date | None = None
    difficulty: int | None = Field(default=None, ge=1, le=3)
    assignee_id: int | None = None
    status: str | None = None
    clear_due_date: bool = False  # due_date를 null로 비우고 싶을 때
    category: str | None = Field(default=None, max_length=20)  # 빈 문자열("")이면 지움
    description: str | None = Field(default=None, max_length=200)  # 빈 문자열("")이면 지움
    progress: int | None = Field(default=None, ge=0, le=100)  # 담당자·팀장
    reroll: bool | None = None  # 룰렛 다시 돌리기: 할 일마다 1번만 (두 번째는 409)


class UploadOut(ORM):
    id: int
    task_id: int
    user_id: int
    filename: str
    char_count: int
    created_at: UtcDT


# ---- meeting
class MeetingCreate(BaseModel):
    title: str = Field(default="팀 회의", max_length=200)
    raw_text: str = Field(min_length=10, max_length=60000)
    meeting_date: date | None = None


class MeetingBrief(ORM):
    id: int
    title: str
    meeting_date: date
    confirmed: bool
    confirmed_at: UtcDT | None = None
    ai_source: str
    created_by: int                 # 올린 사람 user_id
    created_by_name: str | None = None
    created_at: UtcDT | None = None
    utterance_count: int = 0        # 인식된 발언(줄) 수
    task_count: int = 0             # 이 회의록에서 나온 할 일 수


class SpeakerStat(BaseModel):
    user_id: int | None   # 팀원과 연결 못 한 발언자는 null
    name: str             # 연결됐으면 팀원 실명, 아니면 회의록에 적힌 이름
    count: int            # 발언 횟수(줄 수)
    chars: int            # 발언 글자 수(공백 제외)


class MeetingOut(MeetingBrief):
    team_id: int
    summary: str
    raw_text: str
    speakers: list[SpeakerStat] = []
    agreed_user_ids: list[int] = []
    tasks: list[TaskOut]


class AgreeOut(BaseModel):
    agreed_user_ids: list[int]
    member_count: int


class MeetingPreviewIn(BaseModel):
    raw_text: str = Field(min_length=1, max_length=60000)
    team_id: int | None = None  # 주면 발언자를 팀원과 연결해 user_id를 채워줌


class PreviewTask(BaseModel):
    assignee_name: str | None
    title: str


class PreviewShare(BaseModel):
    user_id: int | None
    name: str
    ratio: float


class MeetingPreviewOut(BaseModel):
    tasks: list[PreviewTask]
    share: list[PreviewShare]


# ---- comment
class CommentIn(BaseModel):
    content: str = Field(min_length=1, max_length=200)
    task_id: int | None = None


class CommentOut(AvatarFields):
    id: int
    team_id: int
    task_id: int | None
    user_id: int
    name: str
    content: str
    created_at: UtcDT


# ---- contribution / notification
class ScoreOut(BaseModel):
    user_id: int
    name: str
    total: float
    speech_share: float
    task_share: float
    upload_share: float
    speech_chars: int
    upload_chars: int
    tasks_assigned: int
    tasks_done: int
    on_time_rate: float | None
    persona: str
    feedback_count: int = 0  # 승인·보완 요청·코멘트를 남긴 횟수
    feedback_share: float = 0.0  # 팀 전체 피드백 중 내 비중 (0~1)
    ai_comment: str = ""


class NotificationOut(ORM):
    id: int
    task_id: int | None
    kind: str
    message: str
    is_read: bool
    created_at: UtcDT


# ---------- 일정 ----------
class EventCreate(BaseModel):
    title: str = Field(min_length=1, max_length=100)
    date: date
    start_time: time | None = None   # "14:00" (없으면 종일)
    end_time: time | None = None
    memo: str | None = Field(default=None, max_length=300)

    @model_validator(mode="after")
    def _check_times(self):
        self.title = self.title.strip()
        if not self.title:
            raise ValueError("제목을 입력해 주세요")
        if self.end_time and not self.start_time:
            raise ValueError("끝나는 시간만 넣을 수는 없어요")
        if self.start_time and self.end_time and self.end_time < self.start_time:
            raise ValueError("끝나는 시간이 시작 시간보다 빨라요")
        if self.memo is not None:
            self.memo = self.memo.strip() or None
        return self


class EventOut(BaseModel):
    id: int
    team_id: int
    team_name: str
    title: str
    date: date
    start_time: str | None   # "HH:MM"
    end_time: str | None
    memo: str | None
    created_by: int
    created_by_name: str | None
    created_at: UtcDT


# ---------- 통합 검색 ----------
class SearchTask(BaseModel):
    id: int
    team_id: int
    team_name: str
    title: str
    category: str | None
    status: str
    assignee_id: int | None
    assignee_name: str | None
    due_date: date | None
    meeting_id: int | None


class SearchMeeting(BaseModel):
    id: int
    team_id: int
    team_name: str
    title: str
    meeting_date: date
    confirmed: bool
    snippet: str   # 검색어가 들어간 부분 앞뒤 (원문 또는 요약에서)


class SearchUpload(BaseModel):
    id: int
    team_id: int
    team_name: str
    task_id: int
    task_title: str
    filename: str
    user_id: int
    uploader_name: str | None
    created_at: UtcDT


class SearchMemo(BaseModel):
    id: int
    team_id: int
    team_name: str
    content: str
    color: str | None
    created_by: int
    created_by_name: str | None
    updated_at: UtcDT


class SearchOut(BaseModel):
    q: str
    tasks: list[SearchTask] = []
    meetings: list[SearchMeeting] = []
    uploads: list[SearchUpload] = []
    memos: list[SearchMemo] = []


# ---------- 퀵메모 ----------
Coord = Annotated[float, Field(ge=-100000, le=100000)]


class MemoCreate(BaseModel):
    content: str = Field(min_length=1, max_length=500)
    color: str | None = Field(default=None, max_length=20)
    x: Coord = 0
    y: Coord = 0


class MemoUpdate(BaseModel):
    """보낸 필드만 바뀐다. 위치(x, y)는 팀원 누구나, 내용·색은 쓴 사람이나 팀장만"""
    content: str | None = Field(default=None, min_length=1, max_length=500)
    color: str | None = Field(default=None, max_length=20)
    x: Coord | None = None
    y: Coord | None = None


class MemoOut(ORM):
    id: int
    team_id: int
    content: str
    color: str | None
    x: float
    y: float
    created_by: int
    created_by_name: str | None = None
    created_at: UtcDT
    updated_at: UtcDT
