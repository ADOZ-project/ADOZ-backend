import datetime as dt

import pytest

from app.config import settings
from app.services import google_auth
from tests.helpers import signup

EMAIL = "new@adoz.kr"


@pytest.fixture()
def mails(monkeypatch):
    sent = []
    monkeypatch.setattr("app.routers.auth.send_mail", lambda to, subject, body: sent.append((to, subject, body)))
    return sent


def _code(mails) -> str:
    return next(w for w in mails[-1][2].split() if w.isdigit() and len(w) == 6)


def _register(c, email=EMAIL):
    return c.post("/auth/register", json={"name": "새내기", "email": email, "password": "password123"})


def _login(c, email=EMAIL):
    return c.post("/auth/login", json={"email": email, "password": "password123"})


# ------------------------------------------------------------------ 가입 이메일 인증
def test_signup_verification_flow(client, mails, monkeypatch):
    monkeypatch.setattr(settings, "email_verification_required", True)
    r = _register(client)
    assert r.status_code == 201 and r.json()["email_verified"] is False
    r = _login(client)
    assert r.status_code == 403 and r.json()["detail"] == "이메일 인증이 필요해요"  # 인증 전에는 로그인 불가

    assert client.post("/auth/email-code", json={"email": EMAIL}).status_code == 204
    assert len(mails) == 1 and mails[0][0] == EMAIL and "이메일 인증번호" in mails[0][1]
    code = _code(mails)

    wrong = "000000" if code != "000000" else "111111"
    r = client.post("/auth/email-code/verify", json={"email": EMAIL, "code": wrong})
    assert r.status_code == 400 and r.json()["detail"] == "인증번호가 맞지 않아요"
    assert _login(client).status_code == 403

    r = client.post("/auth/email-code/verify", json={"email": EMAIL, "code": code})
    assert r.status_code == 200 and r.json() == {"email": EMAIL, "verified": True}
    tok = _login(client)
    assert tok.status_code == 200
    me = client.get("/me", headers={"Authorization": f"Bearer {tok.json()['access_token']}"}).json()
    assert me["email_verified"] is True
    # 인증번호는 한 번만 쓸 수 있음
    assert client.post("/auth/email-code/verify", json={"email": EMAIL, "code": code}).status_code == 400


def test_verification_not_enforced_by_default(client):
    """기본 설정(EMAIL_VERIFICATION_REQUIRED=false)에서는 기존처럼 가입 즉시 로그인"""
    assert settings.email_verification_required is False
    _register(client)
    assert _login(client).status_code == 200


def test_signup_code_hides_whether_email_exists(client, mails):
    # 가입 안 된 이메일 → 204, 메일은 안 감, 같은 형태의 400
    assert client.post("/auth/email-code", json={"email": "nobody@adoz.kr"}).status_code == 204
    assert mails == []
    assert client.post("/auth/email-code/verify", json={"email": "nobody@adoz.kr", "code": "123456"}).status_code == 400
    # 재전송 대기시간 안에 다시 요청하면 429 (가입 여부와 무관하게 동일)
    r = client.post("/auth/email-code", json={"email": "nobody@adoz.kr"})
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1


def test_already_verified_user_gets_no_mail(client, mails):
    _register(client)
    client.post("/auth/email-code", json={"email": EMAIL})
    client.post("/auth/email-code/verify", json={"email": EMAIL, "code": _code(mails)})
    n = len(mails)
    from app.database import SessionLocal
    from app.models import EmailCode
    with SessionLocal() as db:  # 재전송 대기 건너뛰기
        db.query(EmailCode).delete()
        db.commit()
    assert client.post("/auth/email-code", json={"email": EMAIL}).status_code == 204
    assert len(mails) == n


def test_reset_and_signup_codes_are_separate(client, mails):
    _register(client)
    client.post("/auth/email-code", json={"email": EMAIL})
    signup_code = _code(mails)
    # 가입 인증번호로 비밀번호 재설정은 불가
    r = client.post("/auth/password-reset/confirm", json={"email": EMAIL, "code": signup_code, "new_password": "newpass456"})
    assert r.status_code == 400


# ------------------------------------------------------------------ 구글 로그인
def _fake_google(monkeypatch, **claims):
    base = {"sub": "g-123", "email": "g.user@gmail.com", "email_verified": True, "name": "구글러"}
    base.update(claims)
    monkeypatch.setattr(google_auth, "verify_google_id_token", lambda token, request=None: base)


def test_google_login_creates_account(client, monkeypatch):
    _fake_google(monkeypatch)
    r = client.post("/auth/oauth/google", json={"id_token": "x" * 20})
    assert r.status_code == 200
    body = r.json()
    assert body["is_new"] is True and body["token_type"] == "bearer" and body["access_token"]
    me = client.get("/me", headers={"Authorization": f"Bearer {body['access_token']}"}).json()
    assert me["name"] == "구글러" and me["email"] == "g.user@gmail.com" and me["email_verified"] is True
    # 두 번째는 같은 계정으로 로그인
    r2 = client.post("/auth/oauth/google", json={"id_token": "x" * 20}).json()
    assert r2["is_new"] is False
    me2 = client.get("/me", headers={"Authorization": f"Bearer {r2['access_token']}"}).json()
    assert me2["id"] == me["id"]
    # 구글 전용 계정은 임의 비밀번호라 비밀번호 로그인은 불가
    assert client.post("/auth/login", json={"email": "g.user@gmail.com", "password": "password123"}).status_code == 401


def test_google_login_links_existing_email(client, monkeypatch):
    monkeypatch.setattr(settings, "email_verification_required", True)
    client.post("/auth/register", json={"name": "기존", "email": "g.user@gmail.com", "password": "password123"})
    _fake_google(monkeypatch, sub="g-999")
    r = client.post("/auth/oauth/google", json={"id_token": "x" * 20}).json()
    assert r["is_new"] is False
    me = client.get("/me", headers={"Authorization": f"Bearer {r['access_token']}"}).json()
    assert me["name"] == "기존" and me["email_verified"] is True  # 구글이 이메일을 확인했으므로 인증 완료 처리
    assert client.post("/auth/login", json={"email": "g.user@gmail.com", "password": "password123"}).status_code == 200


def test_google_login_errors(client, monkeypatch):
    # 클라이언트 ID 미설정 → 503
    monkeypatch.setattr(settings, "google_client_id", None)
    assert client.post("/auth/oauth/google", json={"id_token": "x" * 20}).status_code == 503
    # 토큰 검증 실패 → 401
    monkeypatch.setattr(settings, "google_client_id", "cid.apps.googleusercontent.com")
    r = client.post("/auth/oauth/google", json={"id_token": "not-a-jwt-at-all"})
    assert r.status_code == 401 and r.json()["detail"] == "구글 로그인에 실패했어요"
    # 애플은 아직 지원하지 않음 / 알 수 없는 provider는 422
    assert client.post("/auth/oauth/apple", json={"id_token": "x" * 20}).status_code == 501
    assert client.post("/auth/oauth/kakao", json={"id_token": "x" * 20}).status_code == 422


def test_google_token_verification_with_real_jwt(monkeypatch):
    """구글 서버 대신 가짜 인증서를 돌려주는 transport로, 서명·audience·만료 검증이 실제로 동작하는지 확인"""
    import json
    import time

    import jwt
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "test")])
    now = dt.datetime.now(dt.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - dt.timedelta(days=1)).not_valid_after(now + dt.timedelta(days=1))
            .sign(key, hashes.SHA256()))
    pem = cert.public_bytes(serialization.Encoding.PEM).decode()
    priv = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())

    class Resp:
        status = 200
        data = json.dumps({"kid1": pem}).encode()

    transport = lambda url, method="GET", body=None, headers=None, timeout=None, **kw: Resp()  # noqa: E731

    cid = "my-client-id.apps.googleusercontent.com"
    monkeypatch.setattr(settings, "google_client_id", cid)

    def make(**over):
        claims = {"iss": "https://accounts.google.com", "aud": cid, "sub": "123", "email": "a@gmail.com",
                  "email_verified": True, "iat": int(time.time()), "exp": int(time.time()) + 600}
        claims.update(over)
        return jwt.encode(claims, priv, algorithm="RS256", headers={"kid": "kid1"})

    ok = google_auth.verify_google_id_token(make(), transport)
    assert ok["sub"] == "123" and ok["email"] == "a@gmail.com"
    for bad in (make(aud="someone-elses-client-id"),       # 다른 서비스용 토큰
                make(exp=int(time.time()) - 600),          # 만료
                make(iss="https://evil.example.com"),      # 발급자 불일치
                make(email_verified=False),                # 이메일 미확인
                make()[:-5] + "AAAAA"):                    # 서명 변조
        with pytest.raises(google_auth.GoogleAuthError):
            google_auth.verify_google_id_token(bad, transport)
    monkeypatch.setattr(settings, "google_client_id", f"other-id,{cid}")  # 여러 ID 중 하나면 통과
    assert google_auth.verify_google_id_token(make(), transport)["sub"] == "123"


# ------------------------------------------------------------------ 프로필(캐릭터)
def test_patch_me_character(client):
    h = signup(client, "국다인", "a@x.com")
    assert client.get("/me", headers=h).json()["character"] is None
    r = client.patch("/me", json={"character": "d"}, headers=h)
    assert r.status_code == 200 and r.json()["character"] == "d"
    assert client.patch("/me", json={"character": "x"}, headers=h).status_code == 422
    assert client.get("/me", headers=h).json()["character"] == "d"
