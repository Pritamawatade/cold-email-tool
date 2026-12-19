from __future__ import annotations

import smtplib
from email import message_from_bytes
from email.message import EmailMessage
from email.policy import default as default_policy
from email.utils import parseaddr
from pathlib import Path

import pytest

from coldmail.config import load_config
from coldmail.mailer import FatalSendError, SmtpSender, build_message, display_path, write_eml
from coldmail.templates import RenderedEmail


def make_rendered(project: Path, **overrides) -> RenderedEmail:
    values = dict(
        to_email="hr@acme.test",
        to_name="Priya Sharma",
        role_key="mern",
        subject="Application for MERN at Acme Corp",
        body="Hi Priya Sharma,\n\nI would love to apply.\n\nRegards,\nTest Sender\n",
        attachments=(project / "resumes" / "mern.pdf",),
        template=project / "templates" / "mern.txt",
    )
    values.update(overrides)
    return RenderedEmail(**values)


def test_build_message_headers_body_and_attachment(project: Path) -> None:
    config = load_config(project / "config.toml")
    rendered = make_rendered(project)
    msg = build_message(rendered, config)
    assert isinstance(msg, EmailMessage)
    assert msg["From"] == "Test Sender <me@test.test>"
    assert msg["To"] == "Priya Sharma <hr@acme.test>"
    assert msg["Subject"] == "Application for MERN at Acme Corp"
    assert msg["Message-ID"].endswith("@test.test>")
    assert msg["Date"]
    assert msg.get_content_type() == "multipart/mixed"

    parts = list(msg.iter_parts())
    assert parts[0].get_content_type() == "text/plain"
    assert parts[0].get_content().strip() == rendered.body.strip()
    attachment = parts[1]
    assert attachment.get_content_type() == "application/pdf"
    assert attachment.get_filename() == "mern.pdf"
    assert attachment.get_content() == b"%PDF-1.4 mern resume" or attachment.get_payload(decode=True) == b"%PDF-1.4 mern resume"


def test_build_message_without_name_and_with_multiple_attachments(project: Path, tmp_path: Path) -> None:
    config = load_config(project / "config.toml")
    docx = tmp_path / "cv.docx"
    docx.write_bytes(b"PK fake docx")
    png = tmp_path / "photo.png"
    png.write_bytes(b"\x89PNG fake")
    rendered = make_rendered(
        project,
        to_name="",
        to_email="hr@acme.test",
        attachments=(project / "resumes" / "mern.pdf", docx, png),
    )
    msg = build_message(rendered, config)
    assert msg["To"] == "hr@acme.test"
    parts = list(msg.iter_parts())
    assert [p.get_content_type() for p in parts] == [
        "text/plain",
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "image/png",
    ]
    assert [p.get_filename() for p in parts[1:]] == ["mern.pdf", "cv.docx", "photo.png"]


def test_build_message_sanitizes_header_injection(project: Path) -> None:
    config = load_config(project / "config.toml")
    rendered = make_rendered(
        project,
        to_name="Priya\r\nBcc: evil@x.test",
        subject="Hello\r\nBcc: evil@x.test",
    )
    msg = build_message(rendered, config)
    assert "\n" not in msg["Subject"]
    assert "\r" not in msg["Subject"]
    assert "Bcc" not in msg.keys()
    name, addr = parseaddr(msg["To"])
    assert addr == "hr@acme.test"
    assert "\n" not in name and "\r" not in name


def test_build_message_rejects_attachments_over_the_total_limit(project: Path, monkeypatch) -> None:
    config = load_config(project / "config.toml")
    monkeypatch.setattr("coldmail.mailer.MAX_ATTACHMENT_SIZE", 5)
    with pytest.raises(FatalSendError, match="maximum allowed total size"):
        build_message(make_rendered(project), config)


def test_write_eml_creates_parseable_unicode_message(project: Path) -> None:
    config = load_config(project / "config.toml")
    rendered = make_rendered(
        project,
        to_name="प्रिया शर्मा",
        body="Hi प्रिया,\n\nNamaste — résumé attached.\n",
        subject="Application for MERN at Acme Corp",
    )
    path = write_eml(rendered, config, project / "outbox", index=7)
    assert path.name == "007_contact.eml" or path.name.startswith("007_")
    assert path.parent == project / "outbox"
    parsed = message_from_bytes(path.read_bytes(), policy=default_policy)
    assert parsed["Subject"] == "Application for MERN at Acme Corp"
    assert parseaddr(parsed["To"])[1] == "hr@acme.test"
    parts = list(parsed.iter_parts())
    assert parts[0].get_content_type() == "text/plain"
    assert "Namaste — résumé attached." in parts[0].get_content()
    assert parts[1].get_filename() == "mern.pdf"
    assert parts[1].get_payload(decode=True) == b"%PDF-1.4 mern resume"


def test_display_path_relative_and_outside(project: Path) -> None:
    assert display_path(project / "resumes" / "mern.pdf", project) == "resumes/mern.pdf"
    assert display_path(Path("/etc/hosts"), project) == "/etc/hosts"


def test_smtp_sender_ssl_connect_and_login(project: Path, fake_smtp: dict) -> None:
    config = load_config(project / "config.toml")
    sender = SmtpSender(config)
    sender.connect()
    instance = fake_smtp["instances"][0]
    assert (instance.host, instance.port) == ("smtp.test", 465)
    assert instance.timeout == 30.0
    assert instance.login_args == ("me@test.test", "app-password")
    assert instance.starttls_called is False

    rendered = make_rendered(project)
    sender.send(build_message(rendered, config), rendered.to_email)
    assert len(instance.sent) == 1
    assert instance.sent[0]["to"] == "hr@acme.test"
    assert instance.sent[0]["from"] == "me@test.test"
    sender.close()
    assert instance.quit_called is True
    with pytest.raises(FatalSendError, match="Not connected"):
        sender.send(build_message(rendered, config), rendered.to_email)


def test_smtp_sender_uses_configured_timeout(project: Path, fake_smtp: dict) -> None:
    config = load_config(project / "config.toml")
    config.smtp_timeout = 7.5
    sender = SmtpSender(config)
    assert sender.timeout == 7.5
    sender.connect()
    assert fake_smtp["instances"][0].timeout == 7.5
    sender.close()


def test_smtp_sender_starttls(project: Path, fake_smtp: dict) -> None:
    config = load_config(project / "config.toml")
    config.smtp_security = "starttls"
    config.smtp_port = 587
    sender = SmtpSender(config)
    sender.connect()
    instance = fake_smtp["instances"][0]
    assert (instance.host, instance.port) == ("smtp.test", 587)
    assert instance.starttls_called is True
    assert instance.login_args == ("me@test.test", "app-password")
    sender.close()


def test_smtp_sender_auth_failure_is_fatal_with_helpful_message(project: Path, fake_smtp: dict) -> None:
    config = load_config(project / "config.toml")
    fake_smtp["login_error"] = smtplib.SMTPAuthenticationError(535, b"5.7.8 Username and Password not accepted")
    sender = SmtpSender(config)
    with pytest.raises(FatalSendError) as excinfo:
        sender.connect()
    message = str(excinfo.value)
    assert "SMTP login failed for me@test.test@smtp.test" in message
    assert "App Password" in message
    assert fake_smtp["instances"][0].quit_called is True


def test_smtp_sender_connect_failure_is_fatal(project: Path, fake_smtp: dict) -> None:
    config = load_config(project / "config.toml")
    fake_smtp["connect_error"] = OSError("network unreachable")
    sender = SmtpSender(config)
    with pytest.raises(FatalSendError, match="Could not connect to smtp.test:465"):
        sender.connect()


def test_build_message_sanitizes_sender_email_and_attachment_filename(project: Path) -> None:
    config = load_config(project / "config.toml")
    config.from_email = "me@test.test\r\nBcc: evil@x.test"
    weird = project / "resumes" / "cv\r\nBcc: evil@x.test.pdf"
    weird.write_bytes(b"%PDF weird")
    rendered = make_rendered(project, attachments=(weird,))
    msg = build_message(rendered, config)
    assert "\n" not in msg["From"] and "\r" not in msg["From"]
    assert "Bcc" not in msg.keys()
    parts = list(msg.iter_parts())
    assert parts[1].get_filename() == "cv Bcc: evil@x.test.pdf"


def test_write_eml_truncates_very_long_contact_names(project: Path) -> None:
    config = load_config(project / "config.toml")
    rendered = make_rendered(project, to_name="x" * 300)
    path = write_eml(rendered, config, project / "outbox", index=3)
    assert path.is_file()
    assert len(path.name) <= 4 + 80 + 4
