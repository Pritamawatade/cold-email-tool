"""Build the validated send queue and run batches (dry-run or live)."""

from __future__ import annotations

import re
import smtplib
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .config import Config, MAX_ATTACHMENT_SIZE, resolve_path
from .contacts import Contact, load_contacts
from .mailer import (
    FatalSendError,
    SmtpSender,
    auth_error_message,
    build_message,
    display_path,
    write_eml,
)
from .sentlog import append_entry, sent_emails
from .templates import RenderedEmail, Template, TemplateError, load_template, render_template


# Expand shorthand in the message while preserving explicitly supplied job titles.
ROLE_TITLES = {
    "mern": "MERN Developer",
    "mern stack": "MERN Stack Developer",
    "full stack": "Full Stack Developer",
    "react": "React Developer",
    "node": "Node.js Developer",
    "node.js": "Node.js Developer",
    "nodejs": "Node.js Developer",
    "ai": "AI Engineer",
    "ml": "Machine Learning Engineer",
    "machine learning": "Machine Learning Engineer",
    "genai": "Generative AI Engineer",
    "generative ai": "Generative AI Engineer",
    "applied ai": "Applied AI Engineer",
    "ai/ml": "AI/ML Engineer",
    "artificial intelligence": "AI Engineer",
    "python": "Python Developer",
    "backend": "Backend Developer",
    "django": "Django Developer",
    "fastapi": "FastAPI Developer",
    "software": "Software Developer",
    "developer": "Software Developer",
    "sde": "Software Development Engineer",
    "java": "Java Developer",
    "tester": "Software Tester",
    "sap": "SAP Tester",
    "sap testing": "SAP Tester",
    "sap test automation": "SAP Test Automation Engineer",
    "sap qa": "SAP QA Engineer",
    "worksoft": "Worksoft Certify Tester",
    "worksoft certify": "Worksoft Certify Tester",
    "certify": "Worksoft Certify Tester",
    "qa": "QA Engineer",
    "quality assurance": "Quality Assurance Engineer",
    "manual testing": "Manual Tester",
    "functional testing": "Functional Tester",
    "automation": "Automation Engineer",
    "automation testing": "Test Automation Engineer",
    "test automation": "Test Automation Engineer",
    "qa automation": "QA Automation Engineer",
    "selenium": "Selenium Automation Engineer",
    "selenium automation": "Selenium Automation Engineer",
    "playwright": "Playwright Automation Engineer",
    "playwright automation": "Playwright Automation Engineer",
    "sdet": "Software Development Engineer in Test",
    "sdet automation": "Software Development Engineer in Test",
    "sre": "Site Reliability Engineer",
    "site reliability": "Site Reliability Engineer",
    "devops": "DevOps Engineer",
    "production support": "Production Support Engineer",
    "observability": "Observability Engineer",
    "dotnet": ".NET Developer",
    "dot net": ".NET Developer",
    ".net": ".NET Developer",
    "dotnet developer": ".NET Developer",
    "dot net developer": ".NET Developer",
    "dotnet engineer": ".NET Engineer",
    "c#": "C# Developer",
    "asp.net": "ASP.NET Developer",
    "asp.net core": "ASP.NET Core Developer",
    "network": "Network Engineer",
    "networking": "Network Engineer",
    "network support": "Network Support Engineer",
    "ccna": "Network Engineer",
    "nms": "Network Management Engineer",
}


@dataclass
class Queue:
    config: Config
    headers: list[str]
    contacts: list[Contact]
    problems: list[str]

    def counts(self) -> dict[str, int]:
        counts = {"ready": 0, "previewed": 0, "failed": 0, "sent": 0, "duplicate": 0, "error": 0, "sending": 0}
        for contact in self.contacts:
            counts[contact.status] = counts.get(contact.status, 0) + 1
        return counts

    def selected_items(self) -> list[Contact]:
        return [contact for contact in self.contacts if contact.selectable and contact.selected]


def build_queue(config: Config) -> Queue:
    problems: list[str] = []
    contact_file = load_contacts(config.contacts_file)
    problems.extend(config.problems)
    problems.extend(contact_file.problems)
    problems = list(dict.fromkeys(problems))

    sender_ctx = config.sender_context()
    headers = set(contact_file.headers)
    template_cache: dict[Path, Template | TemplateError] = {}
    computed_keys = {"pune_interview", "skills"}

    def get_template(path: Path) -> Template:
        if path not in template_cache:
            try:
                template_cache[path] = load_template(path)
            except TemplateError as exc:
                template_cache[path] = exc
        cached = template_cache[path]
        if isinstance(cached, TemplateError):
            raise cached
        return cached

    # Preflight each role's template once: parse errors and missing CSV columns
    # become queue-level problems (each affected contact is still marked as an error).
    if contact_file.headers:
        for role in config.roles.values():
            try:
                template = get_template(role.template)
            except TemplateError as exc:
                problems.append(f"Role '{role.key}': {exc}")
                continue
            missing = sorted(
                k for k in template.required_keys if k not in headers and k not in sender_ctx and k not in computed_keys
            )
            for key in missing:
                problems.append(
                    f"Role '{role.key}': {role.template.name} uses {{{{{key}}}}} but the contacts file has no "
                    f"'{key}' column and it is not set in [sender] — add the column or write {{{{{key}|fallback}}}}"
                )

    sent = sent_emails(config.sent_log)
    sent_log_label = display_path(config.sent_log, config.base_dir)
    seen: set[str] = set()

    for contact in contact_file.contacts:
        email_key = contact.email.lower()
        if contact.status == "error":
            contact.selected = False
            continue
        if email_key in seen:
            contact.status = "duplicate"
            contact.status_detail = "duplicate of an earlier row"
            contact.selected = False
            continue
        seen.add(email_key)

        role = config.role_for(contact.role_raw)
        if role is None:
            known = ", ".join(sorted(config.roles)) or "none"
            contact.status = "error"
            if not contact.role_raw:
                contact.status_detail = (
                    f"no role provided and no [roles.software] default is configured "
                    f"(configured roles: {known})"
                )
            else:
                contact.status_detail = f"unknown role '{contact.role_raw}' (configured roles: {known})"
            contact.selected = False
            continue
        contact.role_key = role.key

        try:
            template = get_template(role.template)
        except TemplateError as exc:
            contact.status = "error"
            contact.status_detail = str(exc)
            contact.selected = False
            continue

        pune_interview = (
            "I also live in Pune. so I am available for face to face interviews as well."
            if re.search(r"\bpune\b", contact.location, re.IGNORECASE)
            else ""
        )
        skills = [skill.strip() for skill in contact.fields.get("skills", "").split(";") if skill.strip()]
        if len(skills) > 3:
            contact.status = "error"
            contact.status_detail = "skills column accepts at most three semicolon-separated values"
            contact.selected = False
            continue
        if not skills:
            skills = list(role.default_skills)
        if not skills:
            contact.status = "error"
            contact.status_detail = (
                f"no skills provided and no default skills are configured for role '{role.key}'"
            )
            contact.selected = False
            continue
        context = {
            **contact.fields,
            **sender_ctx,
            "role": ROLE_TITLES.get(contact.role_raw.lower(), contact.role_raw or "Software Developer"),
            "skills": ", ".join(skills),
            "pune_interview": pune_interview,
        }
        subject, body, unresolved, empty = render_template(template, context)
        if not subject:
            contact.status = "error"
            contact.status_detail = "rendered subject is empty"
            contact.selected = False
            continue
        if unresolved:
            missing_text = ", ".join("{{" + key + "}}" for key in unresolved)
            contact.status = "error"
            contact.status_detail = f"template uses {missing_text} but no value is available for this row"
            contact.selected = False
            continue

        if contact.resume_override:
            try:
                attachments = [
                    resolve_path(config.base_dir, value, restrict_to_base=True)
                    for value in contact.resume_override
                ]
            except (ValueError, OSError, RuntimeError) as exc:
                contact.status = "error"
                contact.status_detail = str(exc)
                contact.selected = False
                continue
        else:
            attachments = list(role.resumes)
        if not attachments:
            contact.status = "error"
            contact.status_detail = "no resume attached or configured"
            contact.selected = False
            continue
        missing_files = [path for path in attachments if not path.is_file()]
        if missing_files:
            names = ", ".join(display_path(path, config.base_dir) for path in missing_files)
            contact.status = "error"
            contact.status_detail = f"resume file not found: {names}"
            contact.selected = False
            continue
        try:
            attachment_bytes = sum(path.stat().st_size for path in attachments)
        except OSError as exc:
            contact.status = "error"
            contact.status_detail = f"could not read resume file: {exc}"
            contact.selected = False
            continue
        if attachment_bytes > MAX_ATTACHMENT_SIZE:
            limit_mb = MAX_ATTACHMENT_SIZE // (1024 * 1024)
            contact.status = "error"
            contact.status_detail = (
                f"attachments total {attachment_bytes / (1024 * 1024):.1f} MB, "
                f"over the {limit_mb} MB limit"
            )
            contact.selected = False
            continue

        contact.warnings = tuple(
            f"'{key}' is empty in the contacts file and the template has no fallback" for key in empty
        )
        contact.rendered = RenderedEmail(
            to_email=contact.email,
            to_name=contact.name,
            role_key=role.key,
            subject=subject,
            body=body,
            attachments=tuple(attachments),
            template=template.path,
            warnings=contact.warnings,
        )

        if email_key in sent:
            contact.status = "sent"
            contact.status_detail = f"already emailed — listed in {sent_log_label}"
            contact.selected = False
        else:
            contact.status = "ready"
            contact.status_detail = ""
            contact.selected = True

    return Queue(config=config, headers=contact_file.headers, contacts=contact_file.contacts, problems=problems)


# --------------------------------------------------------------------------- sending

ProgressCallback = Callable[[Contact, str, str], None]
"""Called as on_progress(contact, status, detail) with status in
'sending' | 'sent' | 'failed' | 'previewed'."""


@dataclass
class SendResult:
    index: int
    email: str
    name: str
    ok: bool
    status: str  # "sent" | "previewed" | "failed"
    detail: str = ""


@dataclass
class BatchOutcome:
    results: list[SendResult] = field(default_factory=list)
    fatal_error: str | None = None
    cancelled: bool = False
    dry_run: bool = False


def run_batch(
    config: Config,
    contacts: list[Contact],
    *,
    dry_run: bool,
    on_progress: ProgressCallback | None = None,
    cancel: threading.Event | None = None,
    delay: float | None = None,
) -> BatchOutcome:
    """Write preview .eml files (dry_run=True) or actually send emails (dry_run=False).

    Live sends are throttled by `delay` seconds (default: config.delay_seconds) between
    messages. Successful sends and failures are appended to the sent log; dry runs
    never touch the log. A fatal error (bad login, no connection) stops the batch and
    is reported in BatchOutcome.fatal_error; contacts not attempted stay untouched.
    """
    items = [contact for contact in contacts if contact.rendered is not None]
    progress: ProgressCallback = on_progress or (lambda contact, status, detail: None)
    cancel = cancel or threading.Event()
    sleep_for = 0.0 if dry_run else (config.delay_seconds if delay is None else max(0.0, delay))
    outcome = BatchOutcome(dry_run=dry_run)

    if dry_run:
        for contact in items:
            if cancel.is_set():
                outcome.cancelled = True
                break
            assert contact.rendered is not None
            progress(contact, "sending", "writing preview…")
            try:
                path = write_eml(contact.rendered, config, config.outbox_dir, index=contact.index)
            except FatalSendError as exc:
                detail = str(exc)
                progress(contact, "failed", detail)
                outcome.results.append(SendResult(contact.index, contact.email, contact.name, False, "failed", detail))
                continue
            except OSError as exc:
                detail = f"could not write preview: {exc}"
                progress(contact, "failed", detail)
                outcome.results.append(SendResult(contact.index, contact.email, contact.name, False, "failed", detail))
                continue
            detail = f"saved {display_path(path, config.base_dir)}"
            progress(contact, "previewed", detail)
            outcome.results.append(SendResult(contact.index, contact.email, contact.name, True, "previewed", detail))
        return outcome

    if cancel.is_set():
        outcome.cancelled = True
        return outcome

    prerequisites = config.live_problems(include_lock=True)
    if prerequisites:
        outcome.fatal_error = "; ".join(prerequisites)
        return outcome

    sender = SmtpSender(config)
    try:
        try:
            sender.connect()
        except FatalSendError as exc:
            outcome.fatal_error = str(exc)
            return outcome

        for position, contact in enumerate(items):
            if cancel.is_set():
                outcome.cancelled = True
                break
            assert contact.rendered is not None
            progress(contact, "sending", "")
            message_id = ""
            try:
                message = build_message(contact.rendered, config)
                message_id = str(message.get("Message-ID", ""))
                try:
                    sender.send(message, contact.rendered.to_email)
                except smtplib.SMTPServerDisconnected:
                    sender.reconnect()
                    sender.send(message, contact.rendered.to_email)
            except FatalSendError as exc:
                outcome.fatal_error = str(exc)
                break
            except smtplib.SMTPAuthenticationError as exc:
                outcome.fatal_error = auth_error_message(config, exc)
                break
            except (smtplib.SMTPException, OSError) as exc:
                detail = f"{type(exc).__name__}: {exc}"
                try:
                    append_entry(
                        config.sent_log,
                        {
                            "email": contact.email,
                            "role": contact.role_key,
                            "subject": contact.rendered.subject,
                            "status": "failed",
                            "error": detail,
                            "message_id": message_id,
                        },
                    )
                except OSError as log_exc:
                    detail += f" (could not write sent log: {log_exc})"
                outcome.results.append(SendResult(contact.index, contact.email, contact.name, False, "failed", detail))
                progress(contact, "failed", detail)
                continue

            log_error: OSError | None = None
            try:
                append_entry(
                    config.sent_log,
                    {
                        "email": contact.email,
                        "role": contact.role_key,
                        "subject": contact.rendered.subject,
                        "status": "sent",
                        "message_id": message_id,
                        "attachments": [path.name for path in contact.rendered.attachments],
                    },
                )
            except OSError as exc:
                log_error = exc
            detail = f"email sent but could not write sent log: {log_error}" if log_error else ""
            outcome.results.append(SendResult(contact.index, contact.email, contact.name, True, "sent", detail))
            progress(contact, "sent", detail)
            if log_error is not None:
                outcome.fatal_error = f"Sent to {contact.email} but could not write sent log: {log_error}"
                break
            if position < len(items) - 1:
                cancel.wait(sleep_for)
    finally:
        sender.close()

    return outcome
