import secrets
from typing import Literal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import settings
from ..database import get_db
from ..deps import get_current_user
from ..models import Notification, User
from ..schemas import (EmailCodeIn, EmailCodeVerifyIn, EmailVerifiedOut, FcmTokenIn, LoginIn, NotificationOut,
                       OAuthIn, OAuthOut, PasswordResetConfirmIn, PasswordResetIn, ProfileUpdate, TokenOut,
                       UserCreate, UserOut)
from ..security import create_access_token, hash_password, verify_password
from ..services import email_code, google_auth
from ..services.mailer import send_mail

router = APIRouter(tags=["auth"])


@router.post("/auth/register", response_model=UserOut, status_code=201)
def register(body: UserCreate, db: Session = Depends(get_db)):
    email = body.email.lower()
    if db.scalar(select(User).where(User.email == email)):
        raise HTTPException(409, "이미 가입된 이메일입니다")
    user = User(name=body.name.strip(), email=email, password_hash=hash_password(body.password), email_verified=False)
    db.add(user)
    db.commit()
    return user


@router.post("/auth/login", response_model=TokenOut)
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = db.scalar(select(User).where(User.email == body.email.lower()))
    if not user or not verify_password(body.password, user.password_hash):
        raise HTTPException(401, "이메일 또는 비밀번호가 올바르지 않습니다")
    if settings.email_verification_required and not user.email_verified:
        raise HTTPException(403, "이메일 인증이 필요해요")
    return TokenOut(access_token=create_access_token(user.id))


@router.post("/auth/email-code", status_code=204)
def send_signup_code(body: EmailCodeIn, background: BackgroundTasks, db: Session = Depends(get_db)):
    """가입 이메일 인증번호 발송 (회원가입 직후 호출). 가입 여부·인증 여부와 관계없이 항상 204.
    재전송 대기시간(기본 60초) 안에 다시 요청하면 429"""
    email = body.email.lower()
    code = email_code.issue_code(db, email, email_code.SIGNUP)
    user = db.scalar(select(User).where(User.email == email))
    if user and not user.email_verified:
        ttl = settings.email_code_ttl_minutes
        background.add_task(
            send_mail, email, "[ADOZ] 이메일 인증번호",
            f"ADOZ 가입을 환영해요! 이메일 인증번호입니다.\n\n    {code}\n\n{ttl}분 안에 입력해 주세요. "
            "본인이 가입하지 않았다면 이 메일을 무시해도 됩니다.")


@router.post("/auth/email-code/verify", response_model=EmailVerifiedOut)
def verify_signup_code(body: EmailCodeVerifyIn, db: Session = Depends(get_db)):
    """인증번호 확인 → 이메일 인증 완료. 틀리면 400, 만료·횟수 초과면 410"""
    email = body.email.lower()
    email_code.verify_code(db, email, email_code.SIGNUP, body.code)
    user = db.scalar(select(User).where(User.email == email))
    if not user:  # 가입되지 않은 이메일도 '틀린 인증번호'와 똑같이 응답
        raise HTTPException(400, "인증번호가 맞지 않아요")
    user.email_verified = True
    db.commit()
    return EmailVerifiedOut(email=email)


@router.post("/auth/oauth/{provider}", response_model=OAuthOut)
def oauth_login(provider: Literal["google", "apple"], body: OAuthIn, db: Session = Depends(get_db)):
    """간편 로그인: 프론트가 받은 id_token을 서버가 검증해 로그인(없으면 가입). 현재는 google만 지원"""
    if provider == "apple":
        raise HTTPException(501, "애플 로그인은 아직 지원하지 않아요")
    try:
        claims = google_auth.verify_google_id_token(body.id_token)
    except google_auth.GoogleNotConfigured:
        raise HTTPException(503, "구글 로그인이 아직 설정되지 않았어요")
    except google_auth.GoogleAuthError:
        raise HTTPException(401, "구글 로그인에 실패했어요")

    sub, email = claims["sub"], claims["email"].lower()
    user = db.scalar(select(User).where(User.google_sub == sub))
    is_new = False
    if not user:
        user = db.scalar(select(User).where(User.email == email))  # 같은 이메일로 이미 가입했다면 계정을 연결
        if user:
            user.google_sub = sub
        else:
            name = (claims.get("name") or email.split("@")[0]).strip()[:30] or "사용자"
            # 구글 전용 계정: 아무도 모르는 임의 비밀번호 (나중에 비밀번호 재설정으로 직접 정할 수 있음)
            user = User(name=name, email=email, password_hash=hash_password(secrets.token_urlsafe(32)),
                        google_sub=sub)
            db.add(user)
            is_new = True
    user.email_verified = True  # 구글이 확인한 이메일
    db.commit()
    return OAuthOut(access_token=create_access_token(user.id), is_new=is_new)


@router.post("/auth/password-reset", status_code=204)
def password_reset(body: PasswordResetIn, background: BackgroundTasks, db: Session = Depends(get_db)):
    """비밀번호 재설정 인증번호 메일 발송. 가입 여부와 관계없이 항상 204 (가입 여부 노출 방지).
    재전송 대기시간(기본 60초) 안에 다시 요청하면 429"""
    email = body.email.lower()
    code = email_code.issue_code(db, email, email_code.PASSWORD_RESET)
    if db.scalar(select(User.id).where(User.email == email)):
        ttl = settings.email_code_ttl_minutes
        background.add_task(
            send_mail, email, "[ADOZ] 비밀번호 재설정 인증번호",
            f"ADOZ 비밀번호 재설정 인증번호입니다.\n\n    {code}\n\n{ttl}분 안에 입력해 주세요. "
            "본인이 요청하지 않았다면 이 메일을 무시해도 됩니다.")


@router.post("/auth/password-reset/confirm", status_code=204)
def password_reset_confirm(body: PasswordResetConfirmIn, db: Session = Depends(get_db)):
    """인증번호 확인 후 새 비밀번호로 변경. 틀리면 400, 만료·횟수 초과면 410"""
    email = body.email.lower()
    email_code.verify_code(db, email, email_code.PASSWORD_RESET, body.code)
    user = db.scalar(select(User).where(User.email == email))
    if not user:  # 가입되지 않은 이메일도 '틀린 인증번호'와 똑같이 응답
        raise HTTPException(400, "인증번호가 맞지 않아요")
    user.password_hash = hash_password(body.new_password)
    db.commit()


@router.get("/me", response_model=UserOut)
def me(user: User = Depends(get_current_user)):
    return user


@router.patch("/me", response_model=UserOut)
def update_me(body: ProfileUpdate, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """내 프로필 수정: 캐릭터 몸통·표정·색상, 팀원에게 보이는 이름. 보낸 필드만 바뀐다"""
    if body.character is not None:
        user.character = body.character
    if body.character_face is not None:
        user.character_face = body.character_face
    if body.character_color is not None:
        user.character_color = body.character_color
    if body.display_name is not None:
        user.display_name = body.display_name.strip() or None  # ""이면 지움 → name 사용
    db.commit()
    return user


@router.put("/me/fcm-token", status_code=204)
def set_fcm_token(body: FcmTokenIn, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    user.fcm_token = body.token
    db.add(user)
    db.commit()


@router.get("/me/notifications", response_model=list[NotificationOut])
def my_notifications(unread_only: bool = False, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    q = select(Notification).where(Notification.user_id == user.id).order_by(Notification.id.desc()).limit(100)
    if unread_only:
        q = q.where(Notification.is_read.is_(False))
    return db.scalars(q).all()


@router.post("/me/notifications/read", status_code=204)
def mark_read(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    for n in db.scalars(select(Notification).where(Notification.user_id == user.id, Notification.is_read.is_(False))):
        n.is_read = True
    db.commit()
