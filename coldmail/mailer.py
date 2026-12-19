"""Build MIME messages, write dry-run .eml files and talk SMTP."""

from __future__ import annotations

import mimetypes
import re
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, formatdate, make_msgid
from pathlib import Path

from .config import Config, MAX_ATTACHMENT_SIZE
from .templates import RenderedEmail, sanitize_header

_EXTRA_TYPES = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
}


class FatalSendError(Exception):
    """An error that should stop the whole batch (bad login, cannot connect, ...)."""


def display_path(path: Path, base: Path) -> str:
    try:
        return str(path.resolve().relative_to(base.resolve()))
    except ValueError:
        return str(path)


def mime_type_for(path: Path) -> tuple[str, str]:
    ctype = _EXTRA_TYPES.get(path.suffix.lower()) or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    maintype, _, subtype = ctype.partition("/")
    return maintype, subtype or "octet-stream"


def _slug_part(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")


def _slug(rendered: RenderedEmail) -> str:
    slug = _slug_part(rendered.to_name or "")
    if not slug:
        slug = _slug_part(rendered.to_email.split("@")[0])
    return slug[:80].rstrip("-") or "contact"


def build_message(rendered: RenderedEmail, config: Config) -> EmailMessage:
    message = EmailMessage()
    sender_email = sanitize_header(config.from_email) or "you@localhost"
    from_name = sanitize_header(config.from_name)
    message["From"] = formataddr((from_name, sender_email)) if from_name else sender_email
    to_name = sanitize_header(rendered.to_name)
    to_email = sanitize_header(rendered.to_email)
    message["To"] = formataddr((to_name, to_email)) if to_name else to_email
    message["Subject"] = sanitize_header(rendered.subject)
    message["Date"] = formatdate(localtime=True)
    domain = sender_email.partition("@")[2] or "localhost"
    message["Message-ID"] = make_msgid(domain=domain)
    message.set_content(rendered.body)
    total_size = 0
    for path in rendered.attachments:
        # Security: validate attachment size before reading into memory
        try:
            size = path.stat().st_size
        except OSError as exc:
            raise FatalSendError(f"Cannot stat attachment {path}: {exc}") from None
        total_size += size
        if total_size > MAX_ATTACHMENT_SIZE:
            raise FatalSendError(
                f"Attachments exceed the maximum allowed total size of {MAX_ATTACHMENT_SIZE} bytes "
                f"(reached {total_size} bytes at {path.name})"
            )
        maintype, subtype = mime_type_for(path)
        filename = sanitize_header(path.name) or "attachment"
        message.add_attachment(path.read_bytes(), maintype=maintype, subtype=subtype, filename=filename)
    return message


def write_eml(rendered: RenderedEmail, config: Config, outbox_dir: Path, *, index: int = 0) -> Path:
    """Write the exact message that would be sent as a .eml file and return its path."""
    message = build_message(rendered, config)
    outbox_dir.mkdir(parents=True, exist_ok=True)
    name = f"{index:03d}_{_slug(rendered)}.eml" if index else f"{_slug(rendered)}.eml"
    path = outbox_dir / name
    path.write_bytes(message.as_bytes())
    return path


def auth_error_message(config: Config, exc: smtplib.SMTPAuthenticationError) -> str:
    return (
        f"SMTP login failed for {config.smtp_username}@{config.smtp_host}: "
        f"{exc.smtp_code} {exc.smtp_error!r}. For Gmail, use a 16-character App Password "
        "(Google Account -> Security -> 2-Step Verification -> App passwords), not your normal password."
    )


class SmtpSender:
    """Thin synchronous SMTP wrapper. One connection is reused for a whole batch."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.timeout = config.smtp_timeout
        self._smtp: smtplib.SMTP | None = None

    def connect(self) -> None:
        cfg = self.config
        try:
            if cfg.smtp_security == "ssl":
                smtp: smtplib.SMTP = smtplib.SMTP_SSL(
                    cfg.smtp_host,
                    cfg.smtp_port,
                    timeout=self.timeout,
                    context=ssl.create_default_context(),
                )
            else:
                smtp = smtplib.SMTP(cfg.smtp_host, cfg.smtp_port, timeout=self.timeout)
            self._smtp = smtp
            if cfg.smtp_security != "ssl":
                smtp.ehlo()
                if cfg.smtp_security == "starttls":
                    smtp.starttls(context=ssl.create_default_context())
                    smtp.ehlo()
            if cfg.smtp_username:
                smtp.login(cfg.smtp_username, cfg.smtp_password or "")
        except smtplib.SMTPAuthenticationError as exc:
            self.close()
            raise FatalSendError(auth_error_message(cfg, exc)) from None
        except (smtplib.SMTPException, OSError, ssl.SSLError, ValueError, UnicodeError) as exc:
            self.close()
            raise FatalSendError(f"Could not connect to {cfg.smtp_host}:{cfg.smtp_port}: {exc}") from None

    def close(self) -> None:
        smtp, self._smtp = self._smtp, None
        if smtp is None:
            return
        try:
            smtp.quit()
        except (smtplib.SMTPException, OSError):
            try:
                smtp.close()
            except OSError:
                pass

    def reconnect(self) -> None:
        self.close()
        self.connect()

    def send(self, message: EmailMessage, to_email: str) -> None:
        if self._smtp is None:
            raise FatalSendError("Not connected to the SMTP server")
        recipient = sanitize_header(to_email)
        sender = sanitize_header(self.config.from_email)
        self._smtp.send_message(message, from_addr=sender, to_addrs=[recipient])
