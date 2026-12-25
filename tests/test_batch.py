from __future__ import annotations

import smtplib
import threading
from email import message_from_bytes
from email.policy import default as default_policy
from pathlib import Path

from coldmail.config import load_config
from coldmail.sentlog import load_entries
from coldmail.service import build_queue, run_batch


def setup(project: Path, contacts_csv: str | None = None):
    if contacts_csv is not None:
        (project / "contacts.csv").write_text(contacts_csv, encoding="utf-8")
    config = load_config(project / "config.toml")
    queue = build_queue(config)
    return config, queue


def test_dry_run_writes_eml_files_and_never_touches_smtp_or_log(project: Path, fake_smtp: dict) -> None:
    config, queue = setup(project)
    events: list[tuple[str, str, str]] = []
    outcome = run_batch(
        config,
        queue.selected_items(),
        dry_run=True,
        on_progress=lambda c, status, detail: events.append((c.email, status, detail)),
    )
    assert outcome.fatal_error is None
    assert outcome.cancelled is False
    assert outcome.dry_run is True
    assert [(r.email, r.ok, r.status) for r in outcome.results] == [
        ("hr@acme.test", True, "previewed"),
        ("careers@nova.test", True, "previewed"),
    ]
    assert fake_smtp["instances"] == []
    assert not (project / "sent_log.jsonl").exists()

    files = sorted((project / "outbox").glob("*.eml"))
    assert [f.name for f in files] == ["001_priya-sharma.eml", "002_rahul-verma.eml"]
    first = message_from_bytes(files[0].read_bytes(), policy=default_policy)
    assert first["To"] == "Priya Sharma <hr@acme.test>"
    assert first["Subject"] == "Application for MERN Developer at Acme Corp"
    parts = list(first.iter_parts())
    assert "I am Test Sender and I want to work at Acme Corp in Remote." in parts[0].get_content()
    assert parts[1].get_filename() == "mern.pdf"
    assert outcome.results[0].detail == "saved outbox/001_priya-sharma.eml"
    assert events[0] == ("hr@acme.test", "sending", "writing preview…")
    assert events[1] == ("hr@acme.test", "previewed", "saved outbox/001_priya-sharma.eml")


def test_live_send_success_logs_each_email(project: Path, fake_smtp: dict) -> None:
    config, queue = setup(project)
    events: list[tuple[str, str]] = []
    outcome = run_batch(
        config,
        queue.selected_items(),
        dry_run=False,
        on_progress=lambda c, status, detail: events.append((c.email, status)),
    )
    assert outcome.fatal_error is None
    assert outcome.cancelled is False
    assert [r.status for r in outcome.results] == ["sent", "sent"]
    assert events == [
        ("hr@acme.test", "sending"),
        ("hr@acme.test", "sent"),
        ("careers@nova.test", "sending"),
        ("careers@nova.test", "sent"),
    ]
    assert len(fake_smtp["instances"]) == 1
    sender = fake_smtp["instances"][0]
    assert sender.login_args == ("me@test.test", "app-password")
    assert [m["to"] for m in sender.sent] == ["hr@acme.test", "careers@nova.test"]
    assert [m["subject"] for m in sender.sent] == ["Application for MERN Developer at Acme Corp", "AI role at Nova Labs"]
    assert sender.quit_called is True

    entries = load_entries(project / "sent_log.jsonl")
    assert [(e["email"], e["status"], e["role"]) for e in entries] == [
        ("hr@acme.test", "sent", "mern"),
        ("careers@nova.test", "sent", "ai"),
    ]
    assert entries[0]["message_id"].startswith("<") and entries[0]["message_id"].endswith("@test.test>")
    assert entries[0]["attachments"] == ["mern.pdf"]
    assert entries[0]["subject"] == "Application for MERN Developer at Acme Corp"

    # A fresh queue now treats both as already sent
    redo = build_queue(load_config(project / "config.toml"))
    assert {c.status for c in redo.contacts} == {"sent"}
    assert redo.selected_items() == []


def test_recipient_failure_does_not_stop_the_batch(project: Path, fake_smtp: dict) -> None:
    config, queue = setup(project)
    fake_smtp["recipient_errors"]["hr@acme.test"] = smtplib.SMTPRecipientsRefused(
        {"hr@acme.test": (550, b"5.1.1 user unknown")}
    )
    events: list[tuple[str, str, str]] = []
    outcome = run_batch(
        config,
        queue.selected_items(),
        dry_run=False,
        on_progress=lambda c, status, detail: events.append((c.email, status, detail)),
    )
    assert outcome.fatal_error is None
    assert [(r.email, r.ok, r.status) for r in outcome.results] == [
        ("hr@acme.test", False, "failed"),
        ("careers@nova.test", True, "sent"),
    ]
    assert "SMTPRecipientsRefused" in outcome.results[0].detail
    assert ("hr@acme.test", "failed", outcome.results[0].detail) in events
    entries = load_entries(project / "sent_log.jsonl")
    assert [(e["email"], e["status"]) for e in entries] == [("hr@acme.test", "failed"), ("careers@nova.test", "sent")]
    assert entries[0]["error"]
    # the failed address is still selectable on a fresh queue (retry allowed)
    redo = build_queue(load_config(project / "config.toml"))
    statuses = {c.email: c.status for c in redo.contacts}
    assert statuses == {"hr@acme.test": "ready", "careers@nova.test": "sent"}


def test_auth_failure_on_connect_is_fatal_and_logs_nothing(project: Path, fake_smtp: dict) -> None:
    config, queue = setup(project)
    fake_smtp["login_error"] = smtplib.SMTPAuthenticationError(535, b"5.7.8 bad credentials")
    events: list[tuple[str, str]] = []
    outcome = run_batch(
        config,
        queue.selected_items(),
        dry_run=False,
        on_progress=lambda c, status, detail: events.append((c.email, status)),
    )
    assert outcome.results == []
    assert events == []
    assert outcome.fatal_error is not None and "App Password" in outcome.fatal_error
    assert not (project / "sent_log.jsonl").exists()
    assert fake_smtp["instances"][0].quit_called is True


def test_connect_failure_is_fatal(project: Path, fake_smtp: dict) -> None:
    config, queue = setup(project)
    fake_smtp["connect_error"] = OSError("network unreachable")
    outcome = run_batch(config, queue.selected_items(), dry_run=False)
    assert outcome.results == []
    assert outcome.fatal_error is not None and "Could not connect to smtp.test:465" in outcome.fatal_error


def test_missing_live_prerequisites_aborts_before_connecting(project: Path, fake_smtp: dict, monkeypatch) -> None:
    monkeypatch.delenv("COLDMAIL_SMTP_PASSWORD", raising=False)
    (project / "config.toml").write_text(
        (project / "config.toml").read_text(encoding="utf-8").replace('password = "app-password"\n', ""),
        encoding="utf-8",
    )
    config, queue = setup(project)
    outcome = run_batch(config, queue.selected_items(), dry_run=False)
    assert outcome.results == []
    assert outcome.fatal_error is not None and "SMTP password is missing" in outcome.fatal_error
    assert fake_smtp["instances"] == []


def test_cancel_before_start_sends_nothing(project: Path, fake_smtp: dict) -> None:
    config, queue = setup(project)
    cancel = threading.Event()
    cancel.set()
    outcome = run_batch(config, queue.selected_items(), dry_run=False, cancel=cancel)
    assert outcome.cancelled is True
    assert outcome.results == []
    assert fake_smtp["instances"] == []


def test_cancel_during_delay_stops_before_next_email(project: Path, fake_smtp: dict) -> None:
    config, queue = setup(project)
    cancel = threading.Event()

    def on_progress(contact, status, detail):
        if status == "sent":
            cancel.set()

    outcome = run_batch(config, queue.selected_items(), dry_run=False, delay=30, cancel=cancel, on_progress=on_progress)
    assert outcome.cancelled is True
    assert [(r.email, r.status) for r in outcome.results] == [("hr@acme.test", "sent")]
    assert [m["to"] for m in fake_smtp["instances"][0].sent] == ["hr@acme.test"]
    entries = load_entries(project / "sent_log.jsonl")
    assert [(e["email"], e["status"]) for e in entries] == [("hr@acme.test", "sent")]


def test_delay_is_awaited_between_emails_but_not_after_the_last(project: Path, fake_smtp: dict) -> None:
    import time

    config, queue = setup(project)
    started = time.monotonic()
    outcome = run_batch(config, queue.selected_items(), dry_run=False, delay=0.15)
    elapsed = time.monotonic() - started
    assert [r.status for r in outcome.results] == ["sent", "sent"]
    assert elapsed >= 0.14
    assert elapsed < 2.0  # one delay between two emails, not two delays


def test_disconnect_mid_send_reconnects_and_retries_once(project: Path, fake_smtp: dict) -> None:
    config, queue = setup(project)
    fake_smtp["disconnect_once"].add("hr@acme.test")
    outcome = run_batch(config, queue.selected_items(), dry_run=False)
    assert outcome.fatal_error is None
    assert [r.status for r in outcome.results] == ["sent", "sent"]
    assert len(fake_smtp["instances"]) == 2
    first, second = fake_smtp["instances"]
    assert first.quit_called is True
    assert first.sent == []
    assert [m["to"] for m in second.sent] == ["hr@acme.test", "careers@nova.test"]
    assert [e["email"] for e in load_entries(project / "sent_log.jsonl")] == ["hr@acme.test", "careers@nova.test"]


def test_auth_error_reported_per_message_stops_remaining(project: Path, fake_smtp: dict) -> None:
    config, queue = setup(project)
    fake_smtp["recipient_errors"]["hr@acme.test"] = smtplib.SMTPAuthenticationError(535, b"bad")
    outcome = run_batch(config, queue.selected_items(), dry_run=False)
    assert outcome.results == []
    assert outcome.fatal_error is not None and "App Password" in outcome.fatal_error
    assert not (project / "sent_log.jsonl").exists()


def test_contacts_without_rendered_email_are_ignored(project: Path, fake_smtp: dict) -> None:
    config, queue = setup(project)
    broken = queue.contacts[0]
    broken.rendered = None
    outcome = run_batch(config, queue.contacts, dry_run=False)
    assert [r.email for r in outcome.results] == ["careers@nova.test"]
    assert [m["to"] for m in fake_smtp["instances"][0].sent] == ["careers@nova.test"]


def test_dry_run_cancel(project: Path, fake_smtp: dict) -> None:
    config, queue = setup(project)
    cancel = threading.Event()
    seen = []

    def on_progress(contact, status, detail):
        seen.append((contact.email, status))
        if status == "previewed":
            cancel.set()

    outcome = run_batch(config, queue.selected_items(), dry_run=True, cancel=cancel, on_progress=on_progress)
    assert outcome.cancelled is True
    assert [r.email for r in outcome.results] == ["hr@acme.test"]
    assert len(list((project / "outbox").glob("*.eml"))) == 1


def test_dry_run_reports_oversized_attachment_as_failed_row(project: Path, fake_smtp: dict, monkeypatch) -> None:
    config, queue = setup(project)
    # Simulate a file that grew past the limit after the queue was built.
    monkeypatch.setattr("coldmail.mailer.MAX_ATTACHMENT_SIZE", 5)
    events: list[tuple[str, str]] = []
    outcome = run_batch(
        config,
        queue.selected_items(),
        dry_run=True,
        on_progress=lambda c, status, detail: events.append((c.email, status)),
    )
    assert outcome.fatal_error is None
    assert [(r.email, r.ok, r.status) for r in outcome.results] == [
        ("hr@acme.test", False, "failed"),
        ("careers@nova.test", False, "failed"),
    ]
    assert all("maximum allowed total size" in r.detail for r in outcome.results)
    assert ("hr@acme.test", "failed") in events
    assert fake_smtp["instances"] == []
    assert not list((project / "outbox").glob("*.eml"))


def test_run_batch_respects_dry_run_lock(project: Path, fake_smtp: dict) -> None:
    config, queue = setup(project)
    config.dry_run = True
    outcome = run_batch(config, queue.selected_items(), dry_run=False)
    assert outcome.results == []
    assert outcome.fatal_error is not None and "dry_run = false" in outcome.fatal_error
    assert fake_smtp["instances"] == []


def test_successful_send_stops_cleanly_if_sent_log_cannot_be_written(project: Path, fake_smtp: dict, monkeypatch) -> None:
    config, queue = setup(project)

    def broken_append(*args, **kwargs):
        raise OSError("disk full")

    monkeypatch.setattr("coldmail.service.append_entry", broken_append)
    outcome = run_batch(config, queue.selected_items(), dry_run=False)
    assert [(r.email, r.ok, r.status) for r in outcome.results] == [("hr@acme.test", True, "sent")]
    assert outcome.fatal_error is not None and "could not write sent log" in outcome.fatal_error
    assert [m["to"] for m in fake_smtp["instances"][0].sent] == ["hr@acme.test"]
