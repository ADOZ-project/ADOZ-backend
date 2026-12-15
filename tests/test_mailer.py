import smtplib

from app.config import settings
from app.services import mailer


class _Resp:
    def __init__(self, code, text=""):
        self.status_code, self.text = code, text


def test_brevo_used_when_key_set(monkeypatch):
    sent = {}

    def fake_post(url, headers, json, timeout):
        sent.update(url=url, headers=headers, json=json)
        return _Resp(201)

    monkeypatch.setattr(settings, "brevo_api_key", "xkeysib-test")
    monkeypatch.setattr(settings, "mail_from", "adoz.team@gmail.com")
    monkeypatch.setattr(settings, "smtp_host", "smtp.gmail.com")
    monkeypatch.setattr(mailer.requests, "post", fake_post)
    monkeypatch.setattr(smtplib, "SMTP", lambda *a, **k: (_ for _ in ()).throw(AssertionError("SMTP 쓰면 안 됨")))
    mailer.send_mail("user@x.com", "[ADOZ] 이메일 인증번호", "123456")
    assert sent["url"] == mailer.BREVO_URL
    assert sent["headers"]["api-key"] == "xkeysib-test"
    assert sent["json"]["sender"] == {"name": "ADOZ", "email": "adoz.team@gmail.com"}
    assert sent["json"]["to"] == [{"email": "user@x.com"}] and "123456" in sent["json"]["textContent"]


def test_brevo_error_is_logged_not_raised(monkeypatch, caplog):
    monkeypatch.setattr(settings, "brevo_api_key", "bad")
    monkeypatch.setattr(settings, "mail_from", "adoz.team@gmail.com")
    monkeypatch.setattr(mailer.requests, "post", lambda *a, **k: _Resp(401, '{"code":"unauthorized"}'))
    mailer.send_mail("user@x.com", "s", "b")  # 예외 없이 끝나야 함
    assert "메일 발송 실패" in caplog.text


def test_no_config_logs_only(monkeypatch, caplog):
    monkeypatch.setattr(settings, "brevo_api_key", None)
    monkeypatch.setattr(settings, "smtp_host", None)
    mailer.send_mail("user@x.com", "s", "654321")
    assert "654321" in caplog.text
