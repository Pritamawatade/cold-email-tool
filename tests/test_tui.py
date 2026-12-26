from __future__ import annotations

import asyncio
from email import message_from_bytes
from email.policy import default as default_policy
from pathlib import Path

from textual.widgets import Button, DataTable, RichLog, Static

from coldmail.sentlog import load_entries
from coldmail.tui import ColdMailApp, ConfirmScreen, HelpScreen, InfoScreen, SendingScreen


def widget_text(app: ColdMailApp, selector: str) -> str:
    """Text of a widget on the main screen (works even while a modal is open)."""
    content = app.query_one(selector, Static).render()
    return content.plain if hasattr(content, "plain") else str(content)


def active_screen_text(app: ColdMailApp, selector: str) -> str:
    """Text of a widget inside the currently active modal screen."""
    content = app.screen.query_one(selector, Static).render()
    return content.plain if hasattr(content, "plain") else str(content)


def preview_text(app: ColdMailApp) -> str:
    return widget_text(app, "#preview")


def statusbar_text(app: ColdMailApp) -> str:
    return widget_text(app, "#statusbar")


def cell_text(app: ColdMailApp, row: int, column: str) -> str:
    table = app.query_one("#table", DataTable)
    value = table.get_cell(str(row), column)
    return value.plain if hasattr(value, "plain") else str(value)


def log_text(app: ColdMailApp) -> str:
    log = app.screen.query_one("#sending-log", RichLog)
    return "\n".join(strip.text for strip in log.lines)


async def wait_until(pilot, condition, *, timeout: float = 5.0) -> None:
    deadline = asyncio.get_running_loop().time() + timeout
    while not condition():
        if asyncio.get_running_loop().time() > deadline:
            raise AssertionError("condition not met in time")
        await pilot.pause(0.02)


async def test_loads_table_and_previews_highlighted_row(project: Path, fake_smtp: dict) -> None:
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        table = app.query_one("#table", DataTable)
        assert table.row_count == 2
        assert [cell_text(app, i, "sel") for i in (1, 2)] == ["✓", "✓"]
        assert [cell_text(app, i, "status") for i in (1, 2)] == ["ready", "ready"]
        assert cell_text(app, 1, "name") == "Priya Sharma"
        assert cell_text(app, 1, "email") == "hr@acme.test"
        assert cell_text(app, 1, "role") == "mern"
        assert "2 selected / 2 eligible" in statusbar_text(app)
        assert app.query_one("#btn-dry", Button).label == "Dry run (2)"

        topbar = widget_text(app, "#topbar")
        assert "LIVE ENABLED" in topbar
        assert "Test Sender <me@test.test>" in topbar
        assert app.query_one("#problembar", Static).display is False

        text = preview_text(app)
        assert "Priya Sharma  <hr@acme.test>" in text
        assert "Role:    mern" in text
        assert "mern.pdf" in text
        assert "Subject: Application for MERN Developer at Acme Corp" in text
        assert "Hi Priya Sharma," in text
        assert "I am Test Sender and I want to work at Acme Corp in Remote." in text

        await pilot.press("down")
        await pilot.pause()
        text = preview_text(app)
        assert "Rahul Verma" in text
        assert "Subject: AI role at Nova Labs" in text
        assert "ai.pdf" in text
        assert "AI application from Test Sender (+91 00000 00000)." in text

        await pilot.press("up")
        await pilot.pause()
        assert "Priya Sharma" in preview_text(app)


async def test_toggle_and_bulk_selection(project: Path, fake_smtp: dict) -> None:
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("x")
        await pilot.pause()
        assert cell_text(app, 1, "sel") == "·"
        assert cell_text(app, 2, "sel") == "✓"
        assert "1 selected / 2 eligible" in statusbar_text(app)
        assert app.query_one("#btn-dry", Button).label == "Dry run (1)"

        await pilot.press("n")
        await pilot.pause()
        assert [cell_text(app, i, "sel") for i in (1, 2)] == ["·", "·"]
        assert "0 selected / 2 eligible" in statusbar_text(app)
        assert app.query_one("#btn-dry", Button).disabled is True
        assert app.query_one("#btn-send", Button).disabled is True

        await pilot.press("a")
        await pilot.pause()
        assert [cell_text(app, i, "sel") for i in (1, 2)] == ["✓", "✓"]
        assert "2 selected / 2 eligible" in statusbar_text(app)
        assert app.query_one("#btn-dry", Button).disabled is False


async def test_dry_run_through_confirm_modal_writes_previews(project: Path, fake_smtp: dict) -> None:
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("d")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)
        confirm = app.screen
        assert confirm.dry_run is True
        # Dry run defaults to the Confirm button
        body = str(confirm.query_one("#confirm-body Static").render())
        assert "Nothing is sent" in body
        assert "Priya Sharma <hr@acme.test>" in body
        assert "Rahul Verma <careers@nova.test>" in body
        assert confirm.focused is confirm.query_one("#confirm-ok", Button)

        # Escape cancels without writing anything
        await pilot.press("escape")
        await pilot.pause()
        assert app.screen is not confirm
        assert not (project / "outbox").exists()
        assert not isinstance(app.screen, SendingScreen)

        # Open again and click Confirm
        await pilot.click("#btn-dry")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)
        await pilot.click("#confirm-ok")
        await pilot.pause()
        assert isinstance(app.screen, SendingScreen)
        await app.workers.wait_for_complete()
        await pilot.pause()

        files = sorted((project / "outbox").glob("*.eml"))
        assert [f.name for f in files] == ["001_priya-sharma.eml", "002_rahul-verma.eml"]
        parsed = message_from_bytes(files[0].read_bytes(), policy=default_policy)
        assert parsed["Subject"] == "Application for MERN Developer at Acme Corp"
        assert [p.get_content_type() for p in parsed.iter_parts()] == ["text/plain", "application/pdf"]

        # Nothing was sent and the log is untouched
        assert fake_smtp["instances"] == []
        assert not (project / "sent_log.jsonl").exists()

        # Contacts are still eligible and now marked previewed
        assert all(c.status == "previewed" for c in app.queue.contacts)
        assert all(c.selected for c in app.queue.contacts)
        assert cell_text(app, 1, "status") == "previewed"
        assert "2 previewed" in statusbar_text(app)
        assert "2 selected / 2 eligible" in statusbar_text(app)
        assert "saved outbox/001_priya-sharma.eml" in preview_text(app)

        screen = app.screen
        assert isinstance(screen, SendingScreen)
        assert screen.finished is True
        assert screen.query_one("#sending-close", Button).disabled is False
        assert "Dry run finished: 2 preview file(s) written to outbox/, 0 failed." in log_text(app)
        assert app.focused is screen.query_one("#sending-close", Button)

        await pilot.press("enter")
        await pilot.pause()
        assert not isinstance(app.screen, SendingScreen)
        # focus is back on the table: x still toggles selection
        await pilot.press("x")
        await pilot.pause()
        assert cell_text(app, 1, "sel") == "·"

        # A subsequent context switch to live send from previewed rows works
        await pilot.press("a")
        await pilot.press("s")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)
        assert app.screen.dry_run is False
        await pilot.press("escape")
        await pilot.pause()


async def test_dry_run_button_mouse_click_and_confirm_default(project: Path, fake_smtp: dict) -> None:
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.click("#btn-dry")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)
        # Enter on the default-focused Confirm button starts the dry run
        await pilot.press("enter")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert len(list((project / "outbox").glob("*.eml"))) == 2
        assert isinstance(app.screen, SendingScreen)


async def test_live_send_flow_is_safe_and_sends_when_confirmed(project: Path, fake_smtp: dict) -> None:
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("s")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)
        confirm = app.screen
        assert confirm.dry_run is False
        body = str(confirm.query_one("#confirm-body Static").render())
        assert "me@test.test" in body
        assert "smtp.test:465" in body
        assert "cannot be unsent" in body
        # Live send defaults to Cancel
        assert confirm.focused is confirm.query_one("#confirm-cancel", Button)

        # Enter on the default-focused Cancel button must NOT send
        await pilot.press("enter")
        await pilot.pause()
        assert not isinstance(app.screen, (ConfirmScreen, SendingScreen))
        assert fake_smtp["instances"] == []

        # Escape also cancels
        await pilot.press("s")
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert fake_smtp["instances"] == []

        # Now confirm with "y"
        await pilot.press("s")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        assert isinstance(app.screen, SendingScreen)
        await app.workers.wait_for_complete()
        await pilot.pause()

        sender = fake_smtp["instances"][0]
        assert sender.login_args == ("me@test.test", "app-password")
        assert [m["to"] for m in sender.sent] == ["hr@acme.test", "careers@nova.test"]
        assert sender.quit_called is True
        entries = load_entries(project / "sent_log.jsonl")
        assert [(e["email"], e["status"]) for e in entries] == [("hr@acme.test", "sent"), ("careers@nova.test", "sent")]

        # UI reflects the result
        assert [cell_text(app, i, "status") for i in (1, 2)] == ["sent", "sent"]
        assert [cell_text(app, i, "sel") for i in (1, 2)] == ["", ""]
        assert app.queue.selected_items() == []
        assert "0 selected / 0 eligible" in statusbar_text(app)
        assert "2 already sent (skipped)" in statusbar_text(app)
        assert app.query_one("#btn-send", Button).disabled is True
        assert "Status: sent — emailed just now — recorded in the sent log" in preview_text(app)
        assert "Live send finished: 2 sent, 0 failed." in log_text(app)

        screen = app.screen
        assert isinstance(screen, SendingScreen)
        await pilot.click("#sending-close")
        await pilot.pause()
        assert not isinstance(app.screen, SendingScreen)

        # Reload keeps them marked sent (from the sent log) and not selectable
        await pilot.press("r")
        await pilot.pause()
        assert [cell_text(app, i, "status") for i in (1, 2)] == ["sent", "sent"]
        assert cell_text(app, 1, "sel") == ""
        assert "Status: sent — already emailed" in preview_text(app)
        await pilot.press("x")
        await pilot.pause()
        assert cell_text(app, 1, "sel") == ""

        # Selecting all never picks already-sent rows
        await pilot.press("a")
        await pilot.pause()
        assert "0 selected / 0 eligible" in statusbar_text(app)


async def test_live_send_blocked_when_dry_run_lock_is_on(project: Path, fake_smtp: dict) -> None:
    (project / "config.toml").write_text(
        (project / "config.toml").read_text(encoding="utf-8").replace("dry_run = false", "dry_run = true"),
        encoding="utf-8",
    )
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        assert "LIVE LOCKED" in widget_text(app, "#topbar")
        await pilot.press("s")
        await pilot.pause()
        assert isinstance(app.screen, InfoScreen)
        body = active_screen_text(app, "#info-text")
        assert "dry_run = false" in body
        assert "SMTP password" not in body or "SMTP password is missing" not in body  # fixture has a password
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, InfoScreen)
        assert fake_smtp["instances"] == []
        assert not (project / "sent_log.jsonl").exists()
        # dry run still works while live is locked
        await pilot.press("d")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)
        await pilot.press("escape")
        await pilot.pause()


async def test_live_send_blocked_when_password_missing(project: Path, fake_smtp: dict, monkeypatch) -> None:
    monkeypatch.delenv("COLDMAIL_SMTP_PASSWORD", raising=False)
    (project / "config.toml").write_text(
        (project / "config.toml").read_text(encoding="utf-8").replace('password = "app-password"\n', ""),
        encoding="utf-8",
    )
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        assert "LIVE ENABLED" in widget_text(app, "#topbar")
        await pilot.press("s")
        await pilot.pause()
        assert isinstance(app.screen, InfoScreen)
        body = active_screen_text(app, "#info-text")
        assert "SMTP password is missing" in body
        assert "COLDMAIL_SMTP_PASSWORD" in body
        await pilot.press("q")  # q closes the info dialog instead of quitting the app
        await pilot.pause()
        assert not isinstance(app.screen, InfoScreen)
        assert app.is_running
        await pilot.press("d")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)
        assert app.screen.dry_run is True


async def test_failed_recipient_stays_selected_for_retry(project: Path, fake_smtp: dict) -> None:
    import smtplib

    fake_smtp["recipient_errors"]["hr@acme.test"] = smtplib.SMTPRecipientsRefused(
        {"hr@acme.test": (550, b"5.1.1 user unknown")}
    )
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("s")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert [cell_text(app, i, "status") for i in (1, 2)] == ["failed", "sent"]
        assert [cell_text(app, i, "sel") for i in (1, 2)] == ["✓", ""]
        assert "1 selected / 1 eligible" in statusbar_text(app)
        assert "1 already sent (skipped)" in statusbar_text(app)
        assert "1 failed (retryable)" in statusbar_text(app)
        assert "Live send finished: 1 sent, 1 failed." in log_text(app)
        assert "SMTPRecipientsRefused" in log_text(app)
        assert "SMTPRecipientsRefused" in preview_text(app)
        assert "failed" in preview_text(app)

        # Close the summary and retry: only the failed one is attempted again
        screen = app.screen
        assert isinstance(screen, SendingScreen)
        await pilot.click("#sending-close")
        await pilot.pause()
        await pilot.press("s")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert [cell_text(app, i, "status") for i in (1, 2)] == ["sent", "sent"]
        # A fresh connection was opened and only the failed address was retried
        assert len(fake_smtp["instances"]) == 2
        assert [m["to"] for m in fake_smtp["instances"][0].sent] == ["careers@nova.test"]
        assert [m["to"] for m in fake_smtp["instances"][1].sent] == ["hr@acme.test"]
        entries = load_entries(project / "sent_log.jsonl")
        assert [(e["email"], e["status"]) for e in entries] == [
            ("hr@acme.test", "failed"),
            ("careers@nova.test", "sent"),
            ("hr@acme.test", "sent"),
        ]


async def test_smtp_login_failure_stops_batch_and_keeps_selection(project: Path, fake_smtp: dict) -> None:
    import smtplib

    fake_smtp["login_error"] = smtplib.SMTPAuthenticationError(535, b"5.7.8 bad credentials")
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("s")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert isinstance(app.screen, SendingScreen)
        text = log_text(app)
        assert "Stopped early:" in text
        assert "App Password" in text
        assert "stay selected" in text
        # Nothing sent, nothing logged, everything untouched and still selected
        assert fake_smtp["instances"][0].sent == []
        assert not (project / "sent_log.jsonl").exists()
        assert [c.status for c in app.queue.contacts] == ["ready", "ready"]
        assert [c.selected for c in app.queue.contacts] == [True, True]
        assert "2 selected / 2 eligible" in statusbar_text(app)


async def test_cancel_during_batch_leaves_remaining_rows_selected(project: Path, fake_smtp: dict) -> None:
    (project / "config.toml").write_text(
        (project / "config.toml").read_text(encoding="utf-8").replace("delay_seconds = 0", "delay_seconds = 30"),
        encoding="utf-8",
    )
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("s")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        assert isinstance(app.screen, SendingScreen)

        # Wait until the first email went out and the app is waiting before the second
        await wait_until(pilot, lambda: app.queue.contacts[0].status == "sent")
        await pilot.click("#sending-cancel")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()

        assert [c.status for c in app.queue.contacts] == ["sent", "ready"]
        assert [c.selected for c in app.queue.contacts] == [False, True]
        assert [m["to"] for m in fake_smtp["instances"][0].sent] == ["hr@acme.test"]
        entries = load_entries(project / "sent_log.jsonl")
        assert [(e["email"], e["status"]) for e in entries] == [("hr@acme.test", "sent")]
        text = log_text(app)
        assert "Cancelled:" in text
        assert "Live send finished: 1 sent, 0 failed." in text
        assert cell_text(app, 1, "status") == "sent"
        assert cell_text(app, 2, "status") == "ready"
        assert "1 selected / 1 eligible" in statusbar_text(app)
        assert "1 already sent (skipped)" in statusbar_text(app)


async def test_invalid_rows_are_shown_but_cannot_be_selected_or_sent(project: Path, fake_smtp: dict) -> None:
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "good@acme.test,Good Person,Acme,MERN,Remote\n"
        "bad@acme.test,Bad Role,Acme,Blockchain,Remote\n"
        "not-an-email,Bad Email,Acme,MERN,Remote\n"
        "GOOD@acme.test,Duplicate,Acme,AI,Remote\n"
        "old@acme.test,Already Sent,Acme,MERN,Remote\n",
        encoding="utf-8",
    )
    from coldmail.sentlog import append_entry

    append_entry(project / "sent_log.jsonl", {"email": "old@acme.test", "role": "mern", "subject": "x", "status": "sent"})
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        table = app.query_one("#table", DataTable)
        assert table.row_count == 5
        assert [cell_text(app, i, "status") for i in range(1, 6)] == ["ready", "error", "error", "duplicate", "sent"]
        assert [cell_text(app, i, "sel") for i in range(1, 6)] == ["✓", "", "", "", ""]
        assert "1 selected / 1 eligible" in statusbar_text(app)
        assert "1 already sent (skipped)" in statusbar_text(app)
        assert "2 errors" in statusbar_text(app)
        assert "1 duplicates" in statusbar_text(app)

        # Highlighting the unknown-role row shows the error reason
        await pilot.press("down")
        await pilot.pause()
        text = preview_text(app)
        assert "unknown role 'Blockchain'" in text
        assert "cannot be sent" in text
        assert "blockchain" in text.lower()

        # x does nothing on a non-selectable row; a only selects the ready row
        await pilot.press("x")
        await pilot.pause()
        assert cell_text(app, 2, "sel") == ""
        await pilot.press("n")
        await pilot.press("a")
        await pilot.pause()
        assert [cell_text(app, i, "sel") for i in range(1, 6)] == ["✓", "", "", "", ""]

        # Only the valid row is emailed
        await pilot.press("s")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert [m["to"] for m in fake_smtp["instances"][0].sent] == ["good@acme.test"]
        assert "Live send finished: 1 sent, 0 failed." in log_text(app)


async def test_reload_picks_up_file_changes(project: Path, fake_smtp: dict) -> None:
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        assert app.query_one("#table", DataTable).row_count == 2

        (project / "contacts.csv").write_text(
            "email,name,company,role,location\n"
            "a@x.test,Alpha,Acme,MERN,Remote\n"
            "b@x.test,Beta,Acme,AI,Remote\n"
            "c@x.test,Gamma,Acme,MERN,Remote\n",
            encoding="utf-8",
        )
        await pilot.press("r")
        await pilot.pause()
        table = app.query_one("#table", DataTable)
        assert table.row_count == 3
        assert "3 selected / 3 eligible" in statusbar_text(app)
        assert "Alpha" in preview_text(app)

        # Fixing a broken config file recovers on reload
        (project / "templates" / "ai.txt").write_text("not a template\n", encoding="utf-8")
        await pilot.press("r")
        await pilot.pause()
        assert app.query_one("#problembar", Static).display is True
        assert "Role 'ai'" in widget_text(app, "#problembar")
        assert "2 selected / 2 eligible" in statusbar_text(app)
        assert "1 errors" in statusbar_text(app)

        (project / "templates" / "ai.txt").write_text(
            "Subject: AI role at {{company}}\n\nHi {{name}},\n\nAI application from {{sender_name}} ({{sender_phone}}).\n",
            encoding="utf-8",
        )
        await pilot.press("r")
        await pilot.pause()
        assert app.query_one("#problembar", Static).display is False
        assert "3 selected / 3 eligible" in statusbar_text(app)


async def test_missing_config_shows_friendly_error_state(tmp_path: Path) -> None:
    app = ColdMailApp(tmp_path / "does-not-exist.toml")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        assert app.queue is None
        assert "no configuration loaded" in widget_text(app, "#topbar")
        assert app.query_one("#problembar", Static).display is True
        assert "Config file not found" in widget_text(app, "#problembar")
        text = preview_text(app)
        assert "Cannot load configuration" in text
        assert "config.example.toml" in text
        assert app.query_one("#table", DataTable).row_count == 0
        assert app.query_one("#btn-send", Button).disabled is True
        assert "No contacts loaded" in statusbar_text(app)

        # Actions are inert instead of crashing
        await pilot.press("d")
        await pilot.press("s")
        await pilot.press("x")
        await pilot.press("r")
        await pilot.pause()
        assert app.is_running
        assert app.screen is app.screen_stack[0]


async def test_broken_toml_shows_error_state(project: Path) -> None:
    (project / "config.toml").write_text("[smtp\nhost = ", encoding="utf-8")
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(120, 36)) as pilot:
        await pilot.pause()
        assert "not valid TOML" in widget_text(app, "#problembar")
        assert "Cannot load configuration" in preview_text(app)
        assert app.is_running


async def test_keyboard_navigation_and_select_aliases(project: Path, fake_smtp: dict) -> None:
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        assert app.theme == "coldmail-neon"

        # j / k are alternative navigation keys that still update the preview.
        await pilot.press("j")
        await pilot.pause()
        assert "Rahul Verma" in preview_text(app)
        await pilot.press("k")
        await pilot.pause()
        assert "Priya Sharma" in preview_text(app)

        # Space and Enter toggle the same selection as x.
        await pilot.press("space")
        await pilot.pause()
        assert cell_text(app, 1, "sel") == "·"
        assert cell_text(app, 2, "sel") == "✓"
        await pilot.press("space")
        await pilot.pause()
        assert cell_text(app, 1, "sel") == "✓"
        await pilot.press("enter")
        await pilot.pause()
        assert cell_text(app, 1, "sel") == "·"
        assert "1 selected / 2 eligible" in statusbar_text(app)


async def test_help_overlay_opens_and_closes_with_keyboard(project: Path, fake_smtp: dict) -> None:
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("question_mark")
        await pilot.pause()
        assert isinstance(app.screen, HelpScreen)
        assert "KEYBOARD COMMAND DECK" in active_screen_text(app, "#help-text")
        assert "Dry run selected rows" in active_screen_text(app, "#help-text")

        # q closes the overlay instead of quitting the app; focus returns to the table.
        await pilot.press("q")
        await pilot.pause()
        assert app.is_running
        assert not isinstance(app.screen, HelpScreen)
        assert app.focused is app.query_one("#table", DataTable)

        # ? also toggles the overlay closed, and Esc closes it too.
        await pilot.press("question_mark")
        await pilot.pause()
        assert isinstance(app.screen, HelpScreen)
        await pilot.press("question_mark")
        await pilot.pause()
        assert not isinstance(app.screen, HelpScreen)

        await pilot.press("question_mark")
        await pilot.pause()
        assert isinstance(app.screen, HelpScreen)
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, HelpScreen)
        assert app.focused is app.query_one("#table", DataTable)


async def test_live_send_shortcut_on_empty_selection_notifies(project: Path, fake_smtp: dict) -> None:
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        await pilot.press("n")
        await pilot.press("s")
        await pilot.pause()
        assert not isinstance(app.screen, (ConfirmScreen, SendingScreen, InfoScreen))
        await pilot.press("d")
        await pilot.pause()
        assert not isinstance(app.screen, ConfirmScreen)
        assert fake_smtp["instances"] == []


async def test_markup_like_contact_data_does_not_crash_table(project: Path, fake_smtp: dict) -> None:
    (project / "templates" / "mern.txt").write_text(
        "Subject: Hi {{name}}\n\nBody {{name}} at {{company}}\n",
        encoding="utf-8",
    )
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "hr@acme.test,[/],[bold],MERN,Remote\n",
        encoding="utf-8",
    )
    app = ColdMailApp(project / "config.toml")
    async with app.run_test(size=(140, 40)) as pilot:
        await pilot.pause()
        assert app.query_one("#table", DataTable).row_count == 1
        assert cell_text(app, 1, "name") == "[/]"
        assert "Subject: Hi [/]" in preview_text(app)
