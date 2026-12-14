"""메일 발송 (SMTP). smtp_host가 없으면 실제로 보내지 않고 로그에만 남긴다(개발용)"""
import logging
import smtplib
from email.message import EmailMessage

from ..config import settings

log = logging.getLogger("adoz.mail")


def send_mail(to: str, subject: str, body: str) -> None:
    """실패해도 예외를 밖으로 던지지 않는다 (BackgroundTasks에서 실행되므로 요청 응답에 영향 없음)"""
    if not settings.smtp_host:
        log.warning("[MAIL-DEV] SMTP 미설정 → 메일을 보내지 않고 로그로 대체합니다.\n  to=%s\n  subject=%s\n%s", to, subject, body)
        return
    sender = settings.mail_from or settings.smtp_user
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = sender, to, subject
    msg.set_content(body)
    try:
        if settings.smtp_port == 465:
            smtp = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=15)
        else:
            smtp = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=15)
            smtp.starttls()
        with smtp:
            if settings.smtp_user:
                smtp.login(settings.smtp_user, settings.smtp_password or "")
            smtp.send_message(msg)
    except Exception:
        log.exception("메일 발송 실패 (to=%s)", to)
