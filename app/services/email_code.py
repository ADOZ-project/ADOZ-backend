"""이메일 인증번호 발급·검증 (비밀번호 재설정 / 이후 가입 이메일 인증에도 재사용)

- 6자리 숫자, 해시(HMAC)로만 저장, 유효시간·시도 횟수·재전송 간격 제한
- 이메일이 가입돼 있는지 외부에서 알 수 없도록, 가입 여부와 상관없이 항상 같은 흐름으로 동작한다
"""
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import settings
from ..models import EmailCode
from ..timeutil import utcnow

PASSWORD_RESET = "password_reset"
SIGNUP = "signup"


def _aware(dt: datetime) -> datetime:
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)  # DB에서 읽으면 시간대 정보가 없음(UTC)


def _hash(purpose: str, email: str, code: str) -> str:
    return hmac.new(settings.secret_key.encode(), f"{purpose}:{email}:{code}".encode(), hashlib.sha256).hexdigest()


def issue_code(db: Session, email: str, purpose: str) -> str:
    """새 인증번호를 만들어 저장하고 원문을 돌려준다. 재전송 대기시간 안이면 429"""
    now = utcnow()
    db.execute(delete(EmailCode).where(EmailCode.expires_at < now))  # 만료된 것 정리
    last = db.scalar(select(EmailCode).where(EmailCode.email == email, EmailCode.purpose == purpose)
                     .order_by(EmailCode.id.desc()))
    if last:
        wait = settings.email_code_resend_seconds - (now - _aware(last.created_at)).total_seconds()
        if wait > 0:
            raise HTTPException(429, "잠시 후 다시 요청해 주세요", headers={"Retry-After": str(int(wait) + 1)})
        db.delete(last)
    code = f"{secrets.randbelow(10**6):06d}"
    db.add(EmailCode(email=email, purpose=purpose, code_hash=_hash(purpose, email, code),
                     expires_at=now + timedelta(minutes=settings.email_code_ttl_minutes)))
    db.commit()
    return code


def verify_code(db: Session, email: str, purpose: str, code: str) -> None:
    """맞으면 코드를 소모(삭제)하고 통과. 틀리면 400, 시간이 지났거나 횟수를 넘기면 410"""
    row = db.scalar(select(EmailCode).where(EmailCode.email == email, EmailCode.purpose == purpose)
                    .order_by(EmailCode.id.desc()))
    if not row:
        raise HTTPException(400, "인증번호가 맞지 않아요")
    if _aware(row.expires_at) < utcnow():
        db.delete(row)
        db.commit()
        raise HTTPException(410, "인증번호가 만료되었어요. 새 인증번호를 받아주세요")
    if not hmac.compare_digest(row.code_hash, _hash(purpose, email, code.strip())):
        row.attempts += 1
        if row.attempts >= settings.email_code_max_attempts:
            db.delete(row)
            db.commit()
            raise HTTPException(410, "인증번호를 여러 번 틀렸어요. 새 인증번호를 받아주세요")
        db.commit()
        raise HTTPException(400, "인증번호가 맞지 않아요")
    db.delete(row)
    db.commit()
