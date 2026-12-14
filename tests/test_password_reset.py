from datetime import timedelta

import pytest
from sqlalchemy import select

from app.database import SessionLocal
from app.models import EmailCode
from app.timeutil import utcnow

EMAIL = "dain@adoz.kr"
OLD, NEW = "oldpass123", "newpass456"


@pytest.fixture()
def mails(monkeypatch):
    """실제 메일 대신 발송 내용을 모아둔다"""
    sent = []
    monkeypatch.setattr("app.routers.auth.send_mail", lambda to, subject, body: sent.append((to, subject, body)))
    return sent


def _code(mails) -> str:
    body = mails[-1][2]
    return next(w for w in body.split() if w.isdigit() and len(w) == 6)


def _register(c, email=EMAIL):
    assert c.post("/auth/register", json={"name": "국다인", "email": email, "password": OLD}).status_code == 201


def _confirm(c, code, email=EMAIL, pw=NEW):
    return c.post("/auth/password-reset/confirm", json={"email": email, "code": code, "new_password": pw})


def _login(c, pw, email=EMAIL):
    return c.post("/auth/login", json={"email": email, "password": pw})


def _age_row(**kw):
    """저장된 인증번호의 시각을 조작 (만료·재전송 대기 테스트용)"""
    with SessionLocal() as db:
        row = db.scalar(select(EmailCode).order_by(EmailCode.id.desc()))
        for k, v in kw.items():
            setattr(row, k, v)
        db.commit()


def test_reset_flow(client, mails):
    _register(client)
    r = client.post("/auth/password-reset", json={"email": EMAIL})
    assert r.status_code == 204 and r.content == b""
    assert len(mails) == 1 and mails[0][0] == EMAIL and "인증번호" in mails[0][1]
    code = _code(mails)

    wrong = "000000" if code != "000000" else "111111"
    r = _confirm(client, wrong)
    assert r.status_code == 400 and r.json()["detail"] == "인증번호가 맞지 않아요"
    assert _login(client, OLD).status_code == 200  # 아직 바뀌지 않음

    assert _confirm(client, code).status_code == 204
    assert _login(client, OLD).status_code == 401
    assert _login(client, NEW).status_code == 200
    assert _confirm(client, code, pw="another789").status_code == 400  # 한 번 쓴 코드는 재사용 불가
    assert _login(client, NEW).status_code == 200


def test_code_is_stored_hashed(client, mails):
    _register(client)
    client.post("/auth/password-reset", json={"email": EMAIL})
    code = _code(mails)
    with SessionLocal() as db:
        row = db.scalar(select(EmailCode))
        assert code not in row.code_hash and len(row.code_hash) == 64


def test_email_is_case_insensitive(client, mails):
    _register(client)
    assert client.post("/auth/password-reset", json={"email": "DAIN@adoz.KR"}).status_code == 204
    assert _confirm(client, _code(mails), email="Dain@ADOZ.kr").status_code == 204
    assert _login(client, NEW).status_code == 200


def test_unknown_email_looks_identical(client, mails):
    """가입되지 않은 이메일도 같은 응답 → 가입 여부를 알아낼 수 없음. 메일은 실제로 가지 않음"""
    ghost = "ghost@adoz.kr"
    assert client.post("/auth/password-reset", json={"email": ghost}).status_code == 204
    assert mails == []
    r = _confirm(client, "123456", email=ghost)
    assert r.status_code == 400 and r.json()["detail"] == "인증번호가 맞지 않아요"
    # 대기시간 제한도 가입 여부와 무관하게 똑같이 적용
    r = client.post("/auth/password-reset", json={"email": ghost})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) > 0


def test_resend_cooldown(client, mails):
    _register(client)
    assert client.post("/auth/password-reset", json={"email": EMAIL}).status_code == 204
    r = client.post("/auth/password-reset", json={"email": EMAIL})
    assert r.status_code == 429 and len(mails) == 1
    old = _code(mails)

    _age_row(created_at=utcnow() - timedelta(seconds=61))  # 대기시간 경과
    assert client.post("/auth/password-reset", json={"email": EMAIL}).status_code == 204
    assert len(mails) == 2
    new = _code(mails)
    if new != old:  # 새 코드가 발급되면 이전 코드는 무효
        assert _confirm(client, old).status_code == 400
    assert _confirm(client, new).status_code == 204


def test_expired_code_returns_410(client, mails):
    _register(client)
    client.post("/auth/password-reset", json={"email": EMAIL})
    code = _code(mails)
    _age_row(expires_at=utcnow() - timedelta(minutes=1))
    r = _confirm(client, code)
    assert r.status_code == 410 and "만료" in r.json()["detail"]
    assert _login(client, OLD).status_code == 200  # 비밀번호는 그대로


def test_too_many_wrong_attempts_invalidate_code(client, mails):
    _register(client)
    client.post("/auth/password-reset", json={"email": EMAIL})
    code = _code(mails)
    wrong = "000000" if code != "000000" else "111111"
    statuses = [_confirm(client, wrong).status_code for _ in range(5)]
    assert statuses == [400, 400, 400, 400, 410]
    assert _confirm(client, code).status_code == 400  # 맞는 코드도 이미 무효화됨 → 새로 받아야 함
    assert _login(client, OLD).status_code == 200


def test_validation(client, mails):
    _register(client)
    assert client.post("/auth/password-reset", json={"email": "not-an-email"}).status_code == 422
    client.post("/auth/password-reset", json={"email": EMAIL})
    assert _confirm(client, _code(mails), pw="short").status_code == 422  # 새 비밀번호 8자 미만
    assert _confirm(client, _code(mails)).status_code == 204  # 검증 실패는 코드를 소모하지 않음
