from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "sqlite:///./adoz.db"
    # 쉼표로 여러 개. 비워두면 모든 주소 허용(개발용)
    cors_origins: str = ""

    @property
    def cors_origin_list(self) -> list[str]:
        items = [o.strip().rstrip("/") for o in self.cors_origins.split(",") if o.strip()]
        return items or ["*"]

    @field_validator("database_url")
    @classmethod
    def _normalize_database_url(cls, v: str) -> str:
        """클라우드(Railway 등)가 주는 mysql://... 주소를 그대로 붙여넣어도 동작하게 보정:
        PyMySQL 드라이버 지정 + 한글이 깨지지 않도록 utf8mb4"""
        if v.startswith("mysql://"):
            v = "mysql+pymysql://" + v[len("mysql://"):]
        if v.startswith("mysql+pymysql://") and "charset=" not in v:
            v += ("&" if "?" in v else "?") + "charset=utf8mb4"
        return v
    secret_key: str = "dev-secret-change-me"
    access_token_expire_minutes: int = 60 * 24 * 7

    # OpenAI 호환 API (Groq 등은 base_url만 바꿔서 사용)
    openai_api_key: str | None = None
    openai_model: str = "gpt-5-mini"
    openai_base_url: str | None = None
    ai_provider: str = "openai"  # 회의록 ai_source에 기록되는 이름

    # 메일 발송 (SMTP). smtp_host가 비어 있으면 메일 대신 서버 로그에 인증번호를 출력(개발용)
    smtp_host: str | None = None
    smtp_port: int = 587  # 587 = STARTTLS, 465 = SSL
    smtp_user: str | None = None
    smtp_password: str | None = None
    mail_from: str | None = None  # 보내는 사람 이메일. 비우면 smtp_user 사용
    mail_from_name: str = "ADOZ"
    # Brevo 메일 API 키. 있으면 SMTP 대신 HTTPS(443)로 보냄 → SMTP 포트를 막는 클라우드(Railway 무료·Hobby)에서도 발송 가능
    brevo_api_key: str | None = None

    # 이메일 인증번호
    email_code_ttl_minutes: int = 10
    email_code_max_attempts: int = 5
    email_code_resend_seconds: int = 60

    # 가입 이메일 인증: True면 인증을 마치지 않은 계정은 로그인할 수 없다 (프론트 연동 후 켜기)
    email_verification_required: bool = False

    # 구글 로그인: 구글 클라우드 콘솔에서 만든 'OAuth 클라이언트 ID'(웹). 여러 개면 쉼표로 구분. 비우면 구글 로그인 비활성
    google_client_id: str | None = None

    # 팀
    max_team_members: int = 8
    invite_valid_days: int = 7

    storage_dir: str = "./storage"
    font_path: str | None = None

    scheduler_enabled: bool = True
    reminder_hour: int = 9

    # 기여도 가중치 (합이 1일 필요는 없음 - 자동 정규화)
    score_w_speech: float = 0.3
    score_w_task: float = 0.4
    score_w_upload: float = 0.3


settings = Settings()
