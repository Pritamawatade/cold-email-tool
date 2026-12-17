from __future__ import annotations

import smtplib
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture
def project(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A throwaway project directory with config, contacts, templates and resumes."""
    monkeypatch.delenv("COLDMAIL_SMTP_PASSWORD", raising=False)
    (tmp_path / "templates").mkdir()
    (tmp_path / "resumes").mkdir()

    (tmp_path / "templates" / "mern.txt").write_text(
        "Subject: Application for {{role}} at {{company|your company}}\n\n"
        "Hi {{name}},\n\n"
        "I am {{sender_name}} and I want to work at {{company|your company}} in {{location}}.\n\n"
        "Regards,\n{{sender_name}}\n{{sender_email}}\n",
        encoding="utf-8",
    )
    (tmp_path / "templates" / "ai.txt").write_text(
        "Subject: AI role at {{company}}\n\nHi {{name}},\n\nAI application from {{sender_name}} ({{sender_phone}}).\n",
        encoding="utf-8",
    )
    (tmp_path / "resumes" / "mern.pdf").write_bytes(b"%PDF-1.4 mern resume")
    (tmp_path / "resumes" / "ai.pdf").write_bytes(b"%PDF-1.4 ai resume")
    (tmp_path / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "hr@acme.test,Priya Sharma,Acme Corp,MERN,Remote\n"
        "careers@nova.test,Rahul Verma,Nova Labs,AI,Bengaluru\n",
        encoding="utf-8",
    )
    (tmp_path / "config.toml").write_text(
        '[paths]\ncontacts = "contacts.csv"\nsent_log = "sent_log.jsonl"\noutbox = "outbox"\n\n'
        '[smtp]\nhost = "smtp.test"\nport = 465\nsecurity = "ssl"\nusername = "me@test.test"\n'
        'password = "app-password"\n\n'
        '[sender]\nname = "Test Sender"\nemail = "me@test.test"\nphone = "+91 00000 00000"\n\n'
        "[sending]\ndelay_seconds = 0\ndry_run = false\n\n"
        '[roles.mern]\ntemplate = "templates/mern.txt"\nresumes = ["resumes/mern.pdf"]\n'
        'aliases = ["full stack"]\n\n'
        '[roles.ai]\ntemplate = "templates/ai.txt"\nresumes = ["resumes/ai.pdf"]\n',
        encoding="utf-8",
    )
    return tmp_path


@pytest.fixture
def fake_smtp(monkeypatch: pytest.MonkeyPatch) -> dict:
    """Patch smtplib.SMTP / SMTP_SSL with a controllable in-memory fake."""
    state: dict = {
        "instances": [],
        "login_error": None,
        "connect_error": None,
        "recipient_errors": {},
        "disconnect_once": set(),
    }

    class FakeSMTP:
        def __init__(self, host, port, timeout=None, context=None):
            if state["connect_error"] is not None:
                raise state["connect_error"]
            self.host = host
            self.port = port
            self.timeout = timeout
            self.sent = []
            self.login_args = None
            self.quit_called = False
            self.starttls_called = False
            state["instances"].append(self)

        def ehlo(self):
            pass

        def starttls(self, context=None):
            self.starttls_called = True

        def login(self, user, password):
            if state["login_error"] is not None:
                raise state["login_error"]
            self.login_args = (user, password)

        def send_message(self, message, from_addr=None, to_addrs=None):
            recipient = (to_addrs or ["?"])[0]
            if recipient in state["disconnect_once"]:
                state["disconnect_once"].discard(recipient)
                raise smtplib.SMTPServerDisconnected("connection lost")
            if recipient in state["recipient_errors"]:
                raise state["recipient_errors"].pop(recipient)
            self.sent.append(
                {
                    "from": from_addr,
                    "to": recipient,
                    "subject": message["Subject"],
                    "message": message,
                    "raw": message.as_bytes(),
                }
            )

        def quit(self):
            self.quit_called = True

        def close(self):
            pass

    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSMTP)
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)
    return state
