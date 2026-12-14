"""구글 ID 토큰 검증 (구글 로그인)

프론트가 구글 로그인 버튼으로 받은 id_token(JWT)을 서버가 직접 검증한다:
서명(구글 공개키) · 발급자(accounts.google.com) · 만료 · audience(우리 OAuth 클라이언트 ID)
"""
from ..config import settings


class GoogleAuthError(Exception):
    pass


class GoogleNotConfigured(GoogleAuthError):
    pass


def client_ids() -> list[str]:
    return [x.strip() for x in (settings.google_client_id or "").split(",") if x.strip()]


def verify_google_id_token(token: str, request=None) -> dict:
    """검증을 통과한 토큰의 claims(sub, email, email_verified, name ...)를 돌려준다.
    실패하면 GoogleAuthError, 클라이언트 ID가 설정되지 않았으면 GoogleNotConfigured.
    request: 테스트에서 구글 서버 대신 쓸 transport (기본은 실제 구글 인증서를 내려받음)"""
    ids = client_ids()
    if not ids:
        raise GoogleNotConfigured("GOOGLE_CLIENT_ID가 설정되지 않았습니다")
    try:
        from google.auth.transport import requests as g_requests
        from google.oauth2 import id_token

        claims = id_token.verify_oauth2_token(token, request or g_requests.Request(), ids if len(ids) > 1 else ids[0])
    except Exception as e:  # 서명·만료·audience 불일치·형식 오류 등
        raise GoogleAuthError(str(e)) from e
    if not claims.get("sub") or not claims.get("email") or not claims.get("email_verified"):
        raise GoogleAuthError("이메일이 확인되지 않은 구글 계정입니다")
    return claims
