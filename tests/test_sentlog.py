from __future__ import annotations

from pathlib import Path

from coldmail.sentlog import append_entry, load_entries, sent_emails


def test_missing_file_is_empty(tmp_path: Path) -> None:
    assert load_entries(tmp_path / "log.jsonl") == []
    assert sent_emails(tmp_path / "log.jsonl") == set()


def test_append_and_read_entries(tmp_path: Path) -> None:
    log = tmp_path / "nested" / "sent_log.jsonl"
    append_entry(log, {"email": "A@X.test", "role": "mern", "subject": "s", "status": "sent", "message_id": "<1@x>"})
    append_entry(log, {"email": "b@x.test", "role": "ai", "subject": "s", "status": "failed", "error": "boom"})
    append_entry(log, {"email": "c@x.test", "role": "ai", "subject": "s", "status": "sent"})
    append_entry(log, {"email": "a@x.test", "role": "ai", "subject": "s", "status": "failed", "error": "retry"})

    entries = load_entries(log)
    assert len(entries) == 4
    assert all("timestamp" in entry for entry in entries)
    assert entries[0]["email"] == "A@X.test"
    assert sent_emails(log) == {"a@x.test", "c@x.test"}


def test_malformed_lines_are_ignored(tmp_path: Path) -> None:
    log = tmp_path / "sent_log.jsonl"
    log.write_text('not json\n\n[1,2]\n{"email":"a@x.test","status":"sent"}\n{broken\n', encoding="utf-8")
    assert sent_emails(log) == {"a@x.test"}
    assert len(load_entries(log)) == 1


def test_invalid_utf8_sent_log_does_not_crash_and_status_is_case_insensitive(tmp_path: Path) -> None:
    log = tmp_path / "sent_log.jsonl"
    log.write_bytes(
        b'{"email":"A@X.test","status":"SENT"}\n'
        b'\xff\xfe broken line\n'
        b'{"email":"b@x.test","status":"sent"}\n'
    )
    assert sent_emails(log) == {"a@x.test", "b@x.test"}
