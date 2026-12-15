"""메일 발송.
- BREVO_API_KEY가 있으면 Brevo HTTPS API로 보낸다 (Railway 무료·Hobby 요금제는 SMTP 포트가 막혀 있음)
- 없으면 SMTP. smtp_host도 없으면 실제로 보내지 않고 로그에만 남긴다(개발용)
"""
import logging
import smtplib
from email.message import EmailMessage
from email.utils import formataddr

import requests

from ..config import settings

log = logging.getLogger("adoz.mail")
BREVO_URL = "https://api.brevo.com/v3/smtp/email"


def _send_brevo(to: str, subject: str, body: str) -> None:
    sender = settings.mail_from or settings.smtp_user
    if not sender:
        raise RuntimeError("MAIL_FROM(보내는 사람 이메일)이 비어 있습니다")
    r = requests.post(
        BREVO_URL,
        headers={"api-key": settings.brevo_api_key, "accept": "application/json", "content-type": "application/json"},
        json={"sender": {"name": settings.mail_from_name, "email": sender}, "to": [{"email": to}],
              "subject": subject, "textContent": body},
        timeout=15,
    )
    if r.status_code >= 300:
        raise RuntimeError(f"Brevo 응답 {r.status_code}: {r.text[:300]}")


def _send_smtp(to: str, subject: str, body: str) -> None:
    sender = settings.mail_from or settings.smtp_user
    msg = EmailMessage()
    msg["From"] = formataddr((settings.mail_from_name, sender)) if sender else sender
    msg["To"], msg["Subject"] = to, subject
    msg.set_content(body)
    if settings.smtp_port == 465:
        smtp = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15)
    else:
        smtp = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15)
        smtp.starttls()
    with smtp:
        if settings.smtp_user:
            smtp.login(settings.smtp_user, settings.smtp_password or "")
        smtp.send_message(msg)


def send_mail(to: str, subject: str, body: str) -> None:
    """실패해도 예외를 밖으로 던지지 않는다 (BackgroundTasks에서 실행되므로 요청 응답에 영향 없음)"""
    if not settings.brevo_api_key and not settings.smtp_host:
        log.warning("[MAIL-DEV] 메일 설정 없음 → 메일을 보내지 않고 로그로 대체합니다.\n  to=%s\n  subject=%s\n%s",
                    to, subject, body)
        return
    try:
        if settings.brevo_api_key:
            _send_brevo(to, subject, body)
        else:
            _send_smtp(to, subject, body)
        log.info("메일 발송 완료 (to=%s, via=%s)", to, "brevo" if settings.brevo_api_key else "smtp")
    except Exception:
        log.exception("메일 발송 실패 (to=%s)", to)
