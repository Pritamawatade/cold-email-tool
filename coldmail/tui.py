"""Textual terminal UI for coldmail."""

from __future__ import annotations

import threading
from pathlib import Path

from rich.text import Text
from textual import on, work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widgets import Button, DataTable, ProgressBar, RichLog, Static

from .config import Config, ConfigError, load_config
from .contacts import Contact
from .mailer import display_path
from .service import BatchOutcome, Queue, build_queue, run_batch

# Deep-space mission-console palette: obsidian blue base with cyan, violet,
# mint, amber and rose semantic accents.
COLDMAIL_THEME = Theme(
    name="coldmail-neon",
    primary="#22D3EE",
    secondary="#818CF8",
    accent="#A78BFA",
    success="#34D399",
    warning="#FBBF24",
    error="#FB7185",
    foreground="#E6EEF8",
    background="#060B16",
    surface="#0B1324",
    panel="#0F1B30",
    boost="#16294A",
    dark=True,
    luminosity_spread=0.18,
    variables={
        "text": "#E6EEF8",
        "text-muted": "#8FA6C4",
        "text-disabled": "#5F7696",
        "border": "#22D3EE",
        "border-blurred": "#1B3152",
        "surface-active": "#13233D",
        "block-cursor-background": "#0B3B55",
        "block-cursor-foreground": "#F8FAFC",
        "block-hover-background": "#12233D",
        "scrollbar": "#2B4C7E",
        "scrollbar-hover": "#3B82F6",
        "scrollbar-active": "#22D3EE",
        "scrollbar-background": "#081120",
        "button-focus-text-style": "bold reverse",
    },
)

STATUS_STYLES = {
    "ready": "bold #34D399",
    "previewed": "bold #22D3EE",
    "sending": "bold #22D3EE",
    "sent": "dim #7C93B3",
    "failed": "bold #FB7185",
    "duplicate": "bold #FBBF24",
    "error": "bold #FB7185",
}

_IGNORED_KEYS = (
    "escape",
    "q",
    "s",
    "d",
    "a",
    "n",
    "x",
    "r",
    "y",
    "space",
    "j",
    "k",
    "question_mark",
)


def _ignored_bindings(*keys: str) -> list[Binding]:
    return [Binding(key, "ignore", show=False) for key in (keys or _IGNORED_KEYS)]



def _human_size(path: Path) -> str:
    try:
        size = path.stat().st_size
    except OSError:
        return "?"
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    return f"{size / (1024 * 1024):.1f} MB"


def _fmt_duration(seconds: float) -> str:
    seconds = int(round(seconds))
    if seconds < 60:
        return f"{seconds}s"
    minutes, secs = divmod(seconds, 60)
    if minutes < 60:
        return f"{minutes}m {secs:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h {minutes:02d}m"


class ActionButton(Button):
    """A mouse-clickable button that never steals keyboard focus from the table."""

    can_focus = False


class InfoScreen(ModalScreen[None]):
    """Simple message dialog with a Close button."""

    BINDINGS = [
        Binding("escape", "close", "Close", show=False),
        Binding("q", "close", "Close", show=False),
        *_ignored_bindings("s", "d", "x", "a", "n", "r", "y", "space", "j", "k", "question_mark"),
    ]

    DEFAULT_CSS = """
    InfoScreen {
        align: center middle;
        background: #030712 72%;
    }
    InfoScreen > #info-dialog {
        width: 78;
        max-width: 92%;
        height: auto;
        max-height: 85%;
        padding: 1 2;
        background: #0B1426;
        border: heavy #FBBF24;
    }
    InfoScreen #info-title {
        text-style: bold;
        color: #FBBF24;
        margin-bottom: 1;
    }
    InfoScreen #info-body {
        height: auto;
        max-height: 20;
        scrollbar-size: 1 1;
    }
    InfoScreen #info-text {
        height: auto;
        color: #D7E3F4;
    }
    InfoScreen #info-buttons {
        height: auto;
        margin-top: 1;
        align-horizontal: right;
    }
    InfoScreen #info-close {
        min-width: 12;
        background: #0E7490;
        color: #ECFEFF;
        text-style: bold;
    }
    InfoScreen #info-close:hover {
        background: #0891B2;
    }
    """

    def __init__(self, title: str, lines: list[str]) -> None:
        super().__init__()
        self._title = title
        self._lines = lines

    def compose(self) -> ComposeResult:
        body = Text()
        for line in self._lines:
            body.append("▸ ", style="bold #FBBF24")
            body.append(line + "\n", style="#D7E3F4")
        with Vertical(id="info-dialog"):
            yield Static(self._title, id="info-title", markup=False)
            with VerticalScroll(id="info-body"):
                yield Static(body, id="info-text", markup=False)
            with Horizontal(id="info-buttons"):
                yield Button("Close", variant="primary", compact=True, id="info-close")

    def on_mount(self) -> None:
        self.query_one("#info-close", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "info-close":
            self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)

    def action_ignore(self) -> None:
        pass


class ConfirmScreen(ModalScreen[bool]):
    """Asks for confirmation before a dry run or a live send."""

    BINDINGS = [
        Binding("escape", "cancel", "Cancel", show=False),
        Binding("n", "cancel", "Cancel", show=False),
        Binding("q", "cancel", "Cancel", show=False),
        Binding("y", "confirm", "Confirm", show=False),
        *_ignored_bindings("s", "d", "a", "x", "r", "space", "j", "k", "question_mark"),
    ]

    DEFAULT_CSS = """
    ConfirmScreen {
        align: center middle;
        background: #030712 72%;
    }
    ConfirmScreen > #confirm-dialog {
        width: 78;
        max-width: 94%;
        height: auto;
        max-height: 88%;
        padding: 1 2;
        background: #0B1426;
        border: heavy #22D3EE;
    }
    ConfirmScreen > #confirm-dialog.dry {
        border: heavy #34D399;
    }
    ConfirmScreen > #confirm-dialog.live {
        border: heavy #FB7185;
    }
    ConfirmScreen #confirm-title {
        text-style: bold;
        margin-bottom: 1;
    }
    ConfirmScreen #confirm-title.live {
        color: #FB7185;
    }
    ConfirmScreen #confirm-title.dry {
        color: #34D399;
    }
    ConfirmScreen #confirm-body {
        height: auto;
        max-height: 20;
        scrollbar-size: 1 1;
    }
    ConfirmScreen #confirm-body Static {
        color: #D7E3F4;
    }
    ConfirmScreen #confirm-buttons {
        height: auto;
        margin-top: 1;
        align-horizontal: right;
    }
    ConfirmScreen #confirm-buttons Button {
        margin-left: 1;
        min-width: 12;
        text-style: bold;
    }
    ConfirmScreen #confirm-cancel {
        background: #12233D;
        color: #D7E3F4;
        border: none;
    }
    ConfirmScreen #confirm-cancel:hover {
        background: #1E3A5F;
    }
    ConfirmScreen #confirm-ok {
        background: #0E7490;
        color: #ECFEFF;
        border: none;
    }
    ConfirmScreen #confirm-ok:hover {
        background: #0891B2;
    }
    ConfirmScreen #confirm-ok.-error {
        background: #9F1239;
        color: #FFE4E6;
    }
    ConfirmScreen #confirm-ok.-error:hover {
        background: #BE123C;
    }
    """

    def __init__(self, config: Config, items: list[Contact], *, dry_run: bool) -> None:
        super().__init__()
        self.config = config
        self.items = items
        self.dry_run = dry_run

    def compose(self) -> ComposeResult:
        cfg = self.config
        count = len(self.items)
        noun = "email" if count == 1 else "emails"
        outbox = display_path(cfg.outbox_dir, cfg.base_dir)
        lines: list[str] = []

        if self.dry_run:
            title = f"Dry run: {count} {noun}"
            lines.append(f"Writes {count} preview .eml file(s) to {outbox}/.")
            lines.append("Nothing is sent and the sent log is not changed.")
            lines.append("")
            lines.append("Files for:")
        else:
            title = f"Send {count} live {noun}?"
            lines.append(f"From:    {cfg.from_name} <{cfg.from_email}>")
            lines.append(f"Via:     {cfg.smtp_host}:{cfg.smtp_port} as {cfg.smtp_username}")
            total_wait = max(0.0, cfg.delay_seconds * (count - 1))
            lines.append(f"Pacing:  {cfg.delay_seconds:g}s between emails (about {_fmt_duration(total_wait)} of waiting)")
            lines.append("Live emails cannot be unsent and are recorded in the sent log.")
            lines.append("")
            lines.append("Recipients:")

        for contact in self.items[:8]:
            rendered = contact.rendered
            if self.dry_run:
                lines.append(f"  {contact.index:03d}_{contact.display_name} <{contact.email}>  →  {outbox}/")
            else:
                attachments = ", ".join(path.name for path in rendered.attachments) if rendered else "?"
                lines.append(
                    f"  {contact.display_name} <{contact.email}>  [{contact.role_key or contact.role_raw}]  + {attachments}"
                )
        if count > 8:
            lines.append(f"  … and {count - 8} more")
        lines.append("")
        lines.append("Press y to confirm, Esc to cancel.")

        confirm_label = "Confirm dry run" if self.dry_run else "Send live now"
        with Vertical(id="confirm-dialog", classes="dry" if self.dry_run else "live"):
            yield Static(
                title,
                id="confirm-title",
                classes="dry" if self.dry_run else "live",
                markup=False,
            )
            with VerticalScroll(id="confirm-body"):
                yield Static("\n".join(lines), markup=False)
            with Horizontal(id="confirm-buttons"):
                yield Button("Cancel", id="confirm-cancel", compact=True)
                yield Button(
                    confirm_label,
                    id="confirm-ok",
                    variant="primary" if self.dry_run else "error",
                    compact=True,
                )

    def on_mount(self) -> None:
        # Safer default: live sends start with focus on Cancel, dry runs on Confirm.
        target = "#confirm-ok" if self.dry_run else "#confirm-cancel"
        self.query_one(target, Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss(event.button.id == "confirm-ok")

    def action_confirm(self) -> None:
        self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)

    def action_ignore(self) -> None:
        pass


class SendingScreen(ModalScreen[None]):
    """Progress dialog shown while a dry run or live batch is running."""

    BINDINGS = _ignored_bindings()

    DEFAULT_CSS = """
    SendingScreen {
        align: center middle;
        background: #030712 72%;
    }
    SendingScreen > #sending-dialog {
        width: 86;
        max-width: 94%;
        height: auto;
        max-height: 92%;
        padding: 1 2;
        background: #0B1426;
        border: heavy #22D3EE;
    }
    SendingScreen > #sending-dialog.live {
        border: heavy #FB7185;
    }
    SendingScreen #sending-title {
        text-style: bold;
        color: #22D3EE;
        margin-bottom: 1;
    }
    SendingScreen #sending-title.complete {
        color: #34D399;
    }
    SendingScreen #sending-title.stopped {
        color: #FBBF24;
    }
    SendingScreen #sending-current {
        height: auto;
        color: #8FA6C4;
        margin-bottom: 1;
    }
    SendingScreen #sending-progress {
        margin-bottom: 1;
    }
    SendingScreen #sending-progress Bar > .bar--bar {
        color: #22D3EE;
        background: #12233D;
    }
    SendingScreen #sending-progress Bar > .bar--complete {
        color: #34D399;
        background: #12233D;
    }
    SendingScreen #sending-log {
        height: 10;
        background: #07101F;
        color: #D7E3F4;
        border: round #1B3152;
        padding: 0 1;
        margin-bottom: 1;
        scrollbar-size: 1 1;
    }
    SendingScreen #sending-buttons {
        height: auto;
        align-horizontal: right;
    }
    SendingScreen #sending-buttons Button {
        margin-left: 1;
        min-width: 12;
        text-style: bold;
    }
    SendingScreen #sending-cancel {
        background: #9F1239;
        color: #FFE4E6;
        border: none;
    }
    SendingScreen #sending-cancel:hover {
        background: #BE123C;
    }
    SendingScreen #sending-close {
        background: #0E7490;
        color: #ECFEFF;
        border: none;
    }
    SendingScreen #sending-close:hover {
        background: #0891B2;
    }
    """

    def __init__(self, total: int, dry_run: bool) -> None:
        super().__init__()
        self.total = total
        self.dry_run = dry_run
        self.completed = 0
        self.finished = False

    def compose(self) -> ComposeResult:
        title = "Dry run in progress" if self.dry_run else "Sending emails"
        with Vertical(id="sending-dialog", classes="dry" if self.dry_run else "live"):
            yield Static(title, id="sending-title", markup=False)
            yield Static("Starting…", id="sending-current", markup=False)
            yield ProgressBar(total=self.total, show_eta=False, id="sending-progress")
            yield RichLog(id="sending-log", markup=False, wrap=True, auto_scroll=True)
            with Horizontal(id="sending-buttons"):
                yield Button("Cancel", id="sending-cancel", variant="error", compact=True)
                yield Button("Close", id="sending-close", compact=True, disabled=True)

    def on_mount(self) -> None:
        self.query_one("#sending-cancel", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "sending-cancel":
            if not self.finished:
                app = self.app
                if isinstance(app, ColdMailApp):
                    app.cancel_batch()
                self.query_one("#sending-cancel", Button).disabled = True
                self.query_one("#sending-current", Static).update("Cancelling after the current step…")
        elif event.button.id == "sending-close":
            self.dismiss(None)

    def action_ignore(self) -> None:
        pass

    def set_current(self, text: str) -> None:
        self.query_one("#sending-current", Static).update(text)

    def add_line(self, text: str) -> None:
        self.query_one("#sending-log", RichLog).write(text)
        self.completed = min(self.completed + 1, self.total)
        self.query_one("#sending-progress", ProgressBar).update(progress=self.completed)

    def finish(self, summary: list[str], *, complete: bool, heading: str) -> None:
        self.finished = True
        title = self.query_one("#sending-title", Static)
        title.update(heading)
        title.set_classes("complete" if complete else "stopped")
        log = self.query_one("#sending-log", RichLog)
        if log.lines:
            log.write("─" * 40)
        for line in summary:
            log.write(line)
        if complete:
            self.query_one("#sending-progress", ProgressBar).update(progress=self.total)
            self.query_one("#sending-current", Static).update("Finished — review the summary, then close this window.")
        else:
            self.query_one("#sending-current", Static).update("Stopped — review the message above, then close this window.")
        self.query_one("#sending-cancel", Button).disabled = True
        close = self.query_one("#sending-close", Button)
        close.disabled = False
        close.focus()


class HelpScreen(ModalScreen[None]):
    """Keyboard-first cheat sheet for every action in the console."""

    BINDINGS = [
        Binding("escape", "close", "Close", show=False),
        Binding("q", "close", "Close", show=False),
        Binding("question_mark", "close", "Close", show=False),
        *_ignored_bindings("s", "d", "x", "a", "n", "r", "y", "space", "j", "k"),
    ]

    DEFAULT_CSS = """
    HelpScreen {
        align: center middle;
        background: #030712 72%;
    }
    HelpScreen > #help-dialog {
        width: 84;
        max-width: 94%;
        height: auto;
        max-height: 90%;
        padding: 1 2;
        background: #0B1426;
        border: heavy #22D3EE;
    }
    HelpScreen #help-title {
        text-style: bold;
        color: #22D3EE;
        margin-bottom: 1;
    }
    HelpScreen #help-body {
        height: auto;
        max-height: 26;
        scrollbar-size: 1 1;
    }
    HelpScreen #help-text {
        height: auto;
    }
    HelpScreen #help-buttons {
        height: auto;
        margin-top: 1;
        align-horizontal: right;
    }
    HelpScreen #help-close {
        min-width: 14;
        background: #0E7490;
        color: #ECFEFF;
        border: none;
        text-style: bold;
    }
    HelpScreen #help-close:hover {
        background: #0891B2;
    }
    """

    def compose(self) -> ComposeResult:
        body = Text()
        body.append("◆ KEYBOARD COMMAND DECK\n", style="bold #22D3EE")
        body.append("  Every coldmail action is available without touching the mouse.\n\n", style="#8FA6C4")

        def section(title: str) -> None:
            body.append(f"  {title}\n", style="bold #A78BFA")

        def row(keys: str, description: str) -> None:
            body.append("  ")
            body.append(keys.ljust(24), style="bold #22D3EE")
            body.append(description + "\n", style="#D7E3F4")

        section("NAVIGATE")
        row("↑ / ↓  or  k / j", "Move through contacts")
        row("Home / End", "Jump to first / last contact")
        row("PgUp / PgDn", "Move a page at a time")
        body.append("\n")
        section("SELECT")
        row("Space / Enter / x", "Toggle highlighted row")
        row("a", "Select all eligible rows")
        row("n", "Clear selection")
        body.append("\n")
        section("ACTIONS")
        row("d", "Dry run selected rows → outbox/*.eml")
        row("s", "Send live (confirmation required)")
        row("r", "Reload config, contacts, templates and sent log")
        row("?", "Open or close this keyboard guide")
        row("Ctrl+P", "Open the command palette")
        row("q", "Quit coldmail")
        body.append("\n")
        section("DIALOGS")
        row("y / Enter", "Confirm the focused action")
        row("Esc / n / q", "Cancel, close, or go back")
        body.append("\n")
        body.append("  Safety: dry runs never send or change the sent log.\n", style="#FBBF24")
        body.append("  Live sending stays locked while dry_run = true.\n", style="#FBBF24")

        with Vertical(id="help-dialog"):
            yield Static("Keyboard shortcut guide", id="help-title", markup=False)
            with VerticalScroll(id="help-body"):
                yield Static(body, id="help-text", markup=False)
            with Horizontal(id="help-buttons"):
                yield Button("Got it", id="help-close")

    def on_mount(self) -> None:
        self.query_one("#help-close", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        if event.button.id == "help-close":
            self.dismiss(None)

    def action_close(self) -> None:
        self.dismiss(None)

    def action_ignore(self) -> None:
        pass


class ColdMailApp(App[None]):
    """Two-pane TUI: contact queue on the left, rendered email preview on the right."""

    CSS_PATH = "app.tcss"
    TITLE = "coldmail"

    BINDINGS = [
        Binding("s", "send_live", "Send live", show=False),
        Binding("d", "dry_run", "Dry run", show=False),
        Binding("space", "toggle_select", "Select", show=False),
        Binding("x", "toggle_select", "Select", show=False),
        Binding("a", "select_all", "All", show=False),
        Binding("n", "select_none", "None", show=False),
        Binding("j", "cursor_down", "Down", show=False),
        Binding("k", "cursor_up", "Up", show=False),
        Binding("r", "reload", "Reload", show=False),
        Binding("question_mark", "show_help", "Help", show=False),
        Binding("q", "quit", "Quit", show=False),
    ]

    def __init__(self, config_path: Path | str = "config.toml") -> None:
        super().__init__()
        self.register_theme(COLDMAIL_THEME)
        self.theme = COLDMAIL_THEME.name
        self.config_path = Path(config_path)
        self.config: Config | None = None
        self.queue: Queue | None = None
        self.fatal_error: str | None = None
        self._cancel_event: threading.Event | None = None
        self._batch_running = False

    # ------------------------------------------------------------------ layout

    def compose(self) -> ComposeResult:
        yield Static(id="topbar", markup=False)
        yield Static(id="problembar", markup=False)
        with Horizontal(id="main"):
            with Vertical(id="left"):
                yield Static(id="queue-head", markup=False)
                yield DataTable(id="table", cursor_type="row", zebra_stripes=True, cell_padding=0)
                with Horizontal(id="actions"):
                    yield ActionButton("Dry run", id="btn-dry", compact=True)
                    yield ActionButton("Send live", id="btn-send", compact=True, variant="error")
                    yield ActionButton("Reload", id="btn-reload", compact=True)
                    yield ActionButton("Quit", id="btn-quit", compact=True)
            with Vertical(id="preview-panel"):
                yield Static(id="preview-head", markup=False)
                with VerticalScroll(id="right"):
                    yield Static(id="preview", markup=False)
        yield Static(id="statusbar", markup=False)
        yield Static(self._build_commandbar(), id="commandbar", markup=False)

    def on_mount(self) -> None:
        table = self.query_one("#table", DataTable)
        table.add_column("SEL", key="sel", width=4)
        table.add_column("#", key="num", width=3)
        table.add_column("STATUS", key="status", width=10)
        table.add_column("NAME", key="name", width=14)
        table.add_column("EMAIL", key="email", width=28)
        table.add_column("ROLE", key="role", width=10)
        table.focus()
        self._reload_state()

    @staticmethod
    def _build_commandbar() -> Text:
        text = Text()
        items = (
            ("↑↓", "Move"),
            ("space/x", "Select"),
            ("a", "All"),
            ("n", "None"),
            ("d", "Dry run"),
            ("s", "Send live"),
            ("r", "Reload"),
            ("?", "Keys"),
            ("q", "Quit"),
        )
        text.append(" ")
        for index, (key, label) in enumerate(items):
            if index:
                text.append("  ")
            text.append(f" {key} ", style="bold #06121F on #22D3EE")
            text.append(f" {label}", style="#AFC4DF")
        return text

    # ------------------------------------------------------------------ state

    def _reload_state(self) -> None:
        try:
            config = load_config(self.config_path)
        except ConfigError as exc:
            self.fatal_error = str(exc)
            self.config = None
            self.queue = None
        else:
            self.fatal_error = None
            self.config = config
            self.queue = build_queue(config)
        self._populate_table(reset_cursor=True)
        self._refresh_chrome()

    def _populate_table(self, *, reset_cursor: bool = False, fallback_row: int | None = None) -> None:
        table = self.query_one("#table", DataTable)
        highlighted: str | None = None
        if not reset_cursor and table.row_count:
            try:
                cell_key = table.coordinate_to_cell_key(table.cursor_coordinate)
                highlighted = str(cell_key.row_key.value)
            except Exception:
                highlighted = None

        contacts = self.queue.contacts if self.queue is not None else []
        table.clear()
        for contact in contacts:
            table.add_row(
                self._sel_cell(contact),
                Text(str(contact.index), style="#8FA6C4"),
                self._status_cell(contact),
                Text(contact.display_name, style="bold #E6EEF8"),
                Text(contact.email, style="#B8CCE6"),
                Text(contact.role_key or contact.role_raw or "—", style="#A78BFA"),
                key=str(contact.index),
            )

        if not contacts:
            self._show_preview(None)
            return
        row_index = 0
        if highlighted is not None:
            for i, contact in enumerate(contacts):
                if str(contact.index) == highlighted:
                    row_index = i
                    break
        if fallback_row is not None and highlighted is None:
            row_index = max(0, min(fallback_row, len(contacts) - 1))
        table.move_cursor(row=row_index, animate=False)
        self._show_preview(contacts[row_index])

    def _sel_cell(self, contact: Contact) -> Text:
        if not contact.selectable:
            return Text("")
        if contact.selected:
            return Text("✓", style="bold #22D3EE")
        return Text("·", style="#5F7696")

    def _status_cell(self, contact: Contact) -> Text:
        return Text(contact.status, style=STATUS_STYLES.get(contact.status, ""))

    def _update_row(self, contact: Contact) -> None:
        table = self.query_one("#table", DataTable)
        key = str(contact.index)
        try:
            table.update_cell(key, "sel", self._sel_cell(contact), update_width=False)
            table.update_cell(key, "status", self._status_cell(contact), update_width=False)
        except Exception:
            return
        current = self._current_contact()
        if current is not None and current.index == contact.index:
            self._show_preview(contact)

    def _current_contact(self) -> Contact | None:
        if self.queue is None or not self.queue.contacts:
            return None
        table = self.query_one("#table", DataTable)
        row = table.cursor_row
        if 0 <= row < len(self.queue.contacts):
            return self.queue.contacts[row]
        return None

    # ------------------------------------------------------------------ chrome

    def _refresh_chrome(self) -> None:
        self._refresh_queue_head()
        self._refresh_topbar()
        self._refresh_problembar()
        self._refresh_statusbar()
        self._refresh_buttons()

    def _refresh_queue_head(self) -> None:
        head = self.query_one("#queue-head", Static)
        text = Text()
        text.append(" ▸ ", style="bold #22D3EE")
        text.append("OUTBOUND QUEUE", style="bold #E6EEF8")
        if self.queue is not None:
            counts = self.queue.counts()
            eligible = counts.get("ready", 0) + counts.get("previewed", 0) + counts.get("failed", 0)
            selected = len(self.queue.selected_items())
            text.append(f"   {len(self.queue.contacts)} rows", style="#8FA6C4")
            text.append(f"  ·  {selected} selected", style="#22D3EE" if selected else "#5F7696")
            if eligible:
                text.append(f"  ·  {eligible} eligible", style="#34D399")
        head.update(text)

    def _refresh_topbar(self) -> None:
        bar = self.query_one("#topbar", Static)
        if self.config is None:
            text = Text()
            text.append("◆ COLDMAIL", style="bold #22D3EE")
            text.append("  //  no configuration loaded\n", style="#8FA6C4")
            text.append("  Fix config.toml or pass --config PATH, then press r to reload.", style="#5F7696")
            bar.update(text)
            return
        cfg = self.config
        text = Text()
        text.append("◆ COLDMAIL", style="bold #22D3EE")
        text.append("  //  OUTREACH CONSOLE", style="bold #A78BFA")
        text.append("     ")
        if cfg.dry_run:
            text.append("  LIVE LOCKED  ", style="bold #1C1917 on #FBBF24")
            text.append("  dry_run = true", style="#8FA6C4")
        else:
            text.append("  LIVE ENABLED  ", style="bold #FFF1F2 on #BE123C")
            text.append("  dry_run = false", style="#8FA6C4")
        text.append("\n")
        text.append("  SENDER  ", style="bold #8FA6C4")
        text.append(f"{cfg.from_name} <{cfg.from_email}>", style="bold #F8FAFC")
        text.append("    SOURCE  ", style="bold #8FA6C4")
        text.append(display_path(cfg.contacts_file, cfg.base_dir), style="#C7D7EC")
        bar.update(text)

    def _refresh_problembar(self) -> None:
        bar = self.query_one("#problembar", Static)
        problems: list[str] = []
        if self.fatal_error:
            problems = [" ".join(line.strip() for line in self.fatal_error.splitlines() if line.strip())]
        elif self.queue is not None:
            problems = self.queue.problems
        if not problems:
            bar.display = False
            return
        bar.display = True
        text = Text()
        text.append(" ⚠ ", style="bold #FBBF24")
        text.append(problems[0], style="bold #FDE68A")
        if len(problems) > 1:
            text.append(f"   (+{len(problems) - 1} more — run `coldmail check` for details)", style="#D6B25E")
        bar.update(text)

    def _refresh_statusbar(self) -> None:
        bar = self.query_one("#statusbar", Static)
        if self.queue is None:
            message = (
                " No contacts loaded — fix the problem above, then press r to reload"
                if self.fatal_error
                else " Loading…"
            )
            bar.update(Text(message, style="#8FA6C4"))
            return
        counts = self.queue.counts()
        eligible = counts.get("ready", 0) + counts.get("previewed", 0) + counts.get("failed", 0)
        selected = len(self.queue.selected_items())
        parts: list[tuple[str, str]] = [
            (f"{selected} selected / {eligible} eligible", "bold #22D3EE" if selected else "#8FA6C4")
        ]
        if counts.get("sent"):
            parts.append((f"{counts['sent']} already sent (skipped)", "#7C93B3"))
        if counts.get("previewed"):
            parts.append((f"{counts['previewed']} previewed", "bold #22D3EE"))
        if counts.get("failed"):
            parts.append((f"{counts['failed']} failed (retryable)", "bold #FB7185"))
        if counts.get("error"):
            parts.append((f"{counts['error']} errors", "bold #FB7185"))
        if counts.get("duplicate"):
            parts.append((f"{counts['duplicate']} duplicates", "bold #FBBF24"))
        text = Text()
        text.append(" ◆ ", style="bold #22D3EE")
        for index, (part, style) in enumerate(parts):
            if index:
                text.append("  ·  ", style="#36506F")
            text.append(part, style=style)
        # Keep the plain text readable for notifications/copying and tests.
        bar.update(text)

    def _refresh_buttons(self) -> None:
        selected = len(self.queue.selected_items()) if self.queue is not None else 0
        self.query_one("#btn-dry", Button).label = f"Dry run ({selected})"
        self.query_one("#btn-send", Button).label = f"Send live ({selected})"
        blocked = self._batch_running or self.queue is None or selected == 0
        self.query_one("#btn-dry", Button).disabled = blocked
        self.query_one("#btn-send", Button).disabled = blocked

    # ------------------------------------------------------------------ preview

    def _show_preview(self, contact: Contact | None) -> None:
        self.query_one("#preview", Static).update(self._build_preview(contact))
        self._refresh_preview_head(contact)

    def _refresh_preview_head(self, contact: Contact | None) -> None:
        head = self.query_one("#preview-head", Static)
        text = Text()
        text.append(" ◆ ", style="bold #22D3EE")
        text.append("MAIL PREVIEW", style="bold #E6EEF8")
        if contact is not None and self.queue is not None:
            text.append(f"   #{contact.index:02d}", style="bold #A78BFA")
            text.append(f" / {len(self.queue.contacts):02d}", style="#8FA6C4")
            if contact.role_key:
                text.append("   ·   ", style="#36506F")
                text.append(contact.role_key.upper(), style="bold #A78BFA")
        elif self.fatal_error:
            text.append("   ·   CONFIG ERROR", style="bold #FB7185")
        else:
            text.append("   ·   NO ROW SELECTED", style="#8FA6C4")
        head.update(text)

    def _build_preview(self, contact: Contact | None) -> Text:
        text = Text()
        if self.fatal_error:
            text.append("Cannot load configuration", style="bold #FB7185")
            text.append("  //  CONFIG ERROR\n\n", style="bold #FB7185")
            for line in self.fatal_error.splitlines():
                text.append(line + "\n", style="#D7E3F4")
            text.append("\nFix the problem, then press r to reload.", style="#8FA6C4")
            return text
        if self.queue is None:
            return text
        if contact is None:
            if self.queue.problems:
                text.append("Problems\n\n", style="bold #FBBF24")
                for number, problem in enumerate(self.queue.problems, start=1):
                    text.append(f"{number}. {problem}\n\n", style="#FDE68A")
            else:
                text.append("No contacts loaded.\n\n", style="bold #E6EEF8")
            text.append(
                "The contacts file needs columns: email, role, name, company, location (extra columns are fine).\n",
                style="#8FA6C4",
            )
            text.append("Edit your files, then press r to reload.\n", style="#8FA6C4")
            return text

        cfg = self.queue.config
        text.append(f"#{contact.index}  ", style="bold #22D3EE")
        text.append(contact.display_name, style="bold #F8FAFC")
        text.append(f"  <{contact.email}>\n", style="#8FA6C4")
        text.append("Status: ", style="bold #8FA6C4")
        text.append(contact.status, style=STATUS_STYLES.get(contact.status, ""))
        if contact.status_detail:
            detail_style = "bold #FB7185" if contact.status in ("error", "failed") else "#8FA6C4"
            text.append(f" — {contact.status_detail}", style=detail_style)
        text.append("\n")
        if not contact.name:
            text.append("⚠ no name in this row\n", style="#FBBF24")
        for warning in contact.warnings:
            text.append(f"⚠ {warning}\n", style="#FBBF24")

        rendered = contact.rendered
        if rendered is None:
            text.append("\nThis row cannot be sent until the problem above is fixed.\n", style="#8FA6C4")
            raw = ", ".join(f"{key}={value!r}" for key, value in contact.fields.items())
            text.append(f"\nRaw row: {raw}\n", style="#8FA6C4")
            return text

        text.append("\n")
        to_name = rendered.to_name.strip()
        text.append("To:      ", style="bold #8FA6C4")
        text.append(
            f"{to_name} <{rendered.to_email}>\n" if to_name else f"{rendered.to_email}\n",
            style="#E6EEF8",
        )
        text.append("Role:    ", style="bold #8FA6C4")
        text.append(rendered.role_key, style="bold #A78BFA")
        if rendered.template is not None:
            text.append("  ·  ", style="#36506F")
            text.append(f"template: {display_path(rendered.template, cfg.base_dir)}", style="#8FA6C4")
        text.append("\n")
        text.append("Attach:  ", style="bold #8FA6C4")
        text.append(
            ", ".join(f"{path.name} ({_human_size(path)})" for path in rendered.attachments) + "\n",
            style="#D7E3F4",
        )
        text.append("─" * 46 + "\n", style="#1B3152")
        text.append("Subject: ", style="bold #22D3EE")
        text.append(rendered.subject + "\n\n", style="bold #F8FAFC")
        text.append(rendered.body.rstrip() + "\n", style="#D7E3F4")
        return text

    # ------------------------------------------------------------------ events

    @on(DataTable.RowHighlighted)
    def _row_highlighted(self, event: DataTable.RowHighlighted) -> None:
        if self.queue is None:
            return
        try:
            index = int(event.row_key.value) if event.row_key.value is not None else None
        except (TypeError, ValueError):
            index = None
        if index is None:
            return
        for contact in self.queue.contacts:
            if contact.index == index:
                self._show_preview(contact)
                return

    @on(DataTable.RowSelected)
    def _row_selected(self, event: DataTable.RowSelected) -> None:
        event.stop()
        self.action_toggle_select()

    @on(Button.Pressed)
    def _button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        event.stop()
        if button_id == "btn-dry":
            self.action_dry_run()
        elif button_id == "btn-send":
            self.action_send_live()
        elif button_id == "btn-reload":
            self.action_reload()
        elif button_id == "btn-quit":
            self.exit()

    # ------------------------------------------------------------------ actions

    def action_reload(self) -> None:
        if self._batch_running:
            return
        self._reload_state()
        self.query_one("#table", DataTable).focus()

    def action_quit(self) -> None:
        self.exit()

    def action_cursor_down(self) -> None:
        if self._batch_running:
            return
        self.query_one("#table", DataTable).action_cursor_down()

    def action_cursor_up(self) -> None:
        if self._batch_running:
            return
        self.query_one("#table", DataTable).action_cursor_up()

    def action_show_help(self) -> None:
        if self._batch_running:
            return
        self.push_screen(
            HelpScreen(),
            lambda _result: self.query_one("#table", DataTable).focus(),
        )

    def _selected_ready(self) -> list[Contact]:
        if self.queue is None:
            return []
        return [contact for contact in self.queue.selected_items() if contact.rendered is not None]

    def action_toggle_select(self) -> None:
        if self._batch_running:
            return
        contact = self._current_contact()
        if contact is None or not contact.selectable:
            return
        contact.selected = not contact.selected
        self._update_row(contact)
        self._refresh_statusbar()
        self._refresh_buttons()

    def action_select_all(self) -> None:
        self._set_all_selected(True)

    def action_select_none(self) -> None:
        self._set_all_selected(False)

    def _set_all_selected(self, value: bool) -> None:
        if self.queue is None or self._batch_running:
            return
        for contact in self.queue.contacts:
            if contact.selectable:
                contact.selected = value
                self._update_row(contact)
        self._refresh_statusbar()
        self._refresh_buttons()

    def action_dry_run(self) -> None:
        if self._batch_running or self.queue is None or self.fatal_error:
            return
        items = self._selected_ready()
        if not items:
            self.notify(
                "Nothing selected. Use Space or x to select rows (a = all, n = none).",
                severity="warning",
                markup=False,
            )
            return

        def on_result(confirmed: bool | None) -> None:
            self.query_one("#table", DataTable).focus()
            if confirmed:
                self._start_batch(items, dry_run=True)

        self.push_screen(ConfirmScreen(self.queue.config, items, dry_run=True), on_result)

    def action_send_live(self) -> None:
        if self._batch_running or self.fatal_error or self.config is None or self.queue is None:
            return
        problems = self.config.live_problems(include_lock=True)
        if problems:
            self.push_screen(
                InfoScreen("Live sending is not available yet", problems),
                lambda _result: self.query_one("#table", DataTable).focus(),
            )
            return
        items = self._selected_ready()
        if not items:
            self.notify(
                "Nothing selected. Use Space or x to select rows (a = all, n = none).",
                severity="warning",
                markup=False,
            )
            return

        def on_result(confirmed: bool | None) -> None:
            self.query_one("#table", DataTable).focus()
            if confirmed:
                self._start_batch(items, dry_run=False)

        self.push_screen(ConfirmScreen(self.config, items, dry_run=False), on_result)

    # ------------------------------------------------------------------ batch

    def cancel_batch(self) -> None:
        if self._cancel_event is not None:
            self._cancel_event.set()

    def _active_sending_screen(self) -> SendingScreen | None:
        try:
            screen = self.screen
        except Exception:
            return None
        return screen if isinstance(screen, SendingScreen) else None

    def _start_batch(self, items: list[Contact], *, dry_run: bool) -> None:
        if self._batch_running or self.config is None:
            return
        self._batch_running = True
        self._cancel_event = threading.Event()
        self._refresh_buttons()
        self.push_screen(SendingScreen(len(items), dry_run))
        self._batch_worker(items, dry_run)

    @work(thread=True, exclusive=True, group="batch", exit_on_error=False)
    def _batch_worker(self, items: list[Contact], dry_run: bool) -> None:
        config = self.config
        cancel = self._cancel_event
        if config is None or cancel is None:
            return

        def progress(contact: Contact, status: str, detail: str) -> None:
            self.call_from_thread(self._on_progress, contact, status, detail)

        try:
            outcome = run_batch(config, items, dry_run=dry_run, on_progress=progress, cancel=cancel)
        except Exception as exc:  # keep the UI alive no matter what
            outcome = BatchOutcome(fatal_error=f"Unexpected error: {type(exc).__name__}: {exc}", dry_run=dry_run)
        try:
            self.call_from_thread(self._on_batch_done, outcome, dry_run)
        except RuntimeError:
            pass  # app is shutting down

    def _on_progress(self, contact: Contact, status: str, detail: str) -> None:
        screen = self._active_sending_screen()
        if status == "sending":
            if screen is not None:
                verb = "Writing preview for" if screen.dry_run else "Sending to"
                screen.set_current(f"{verb} {contact.display_name} <{contact.email}>…")
            return

        if status == "sent":
            contact.status = "sent"
            contact.status_detail = "emailed just now — recorded in the sent log"
            contact.selected = False
        elif status == "previewed":
            contact.status = "previewed"
            contact.status_detail = detail
            contact.selected = True
        elif status == "failed":
            contact.status = "failed"
            contact.status_detail = detail
            contact.selected = True

        self._update_row(contact)
        if screen is not None:
            who = f"{contact.display_name} <{contact.email}>"
            if status == "sent":
                line = f"✓ sent  {who}"
            elif status == "previewed":
                line = f"✓ {who} → {detail}"
            elif status == "failed":
                line = f"✗ failed  {who} — {detail}"
            else:
                line = f"{status}  {who}"
            screen.add_line(line)
            if status == "sent" and self.config is not None and screen.completed < screen.total:
                screen.set_current(f"Sent. Waiting {self.config.delay_seconds:g}s before the next email…")
            elif status == "previewed":
                screen.set_current(f"Wrote {detail}")
        self._refresh_statusbar()
        self._refresh_buttons()

    def _on_batch_done(self, outcome: BatchOutcome, dry_run: bool) -> None:
        self._batch_running = False
        self._cancel_event = None
        ok_count = sum(1 for result in outcome.results if result.ok)
        failed_count = len(outcome.results) - ok_count
        complete = not outcome.cancelled and outcome.fatal_error is None and failed_count == 0

        lines: list[str] = []
        if dry_run and self.config is not None:
            outbox = display_path(self.config.outbox_dir, self.config.base_dir)
            lines.append(f"Dry run finished: {ok_count} preview file(s) written to {outbox}/, {failed_count} failed.")
            lines.append("No email was sent and the sent log is unchanged.")
        else:
            lines.append(f"Live send finished: {ok_count} sent, {failed_count} failed.")
        if outcome.cancelled:
            lines.append("Cancelled: remaining selected emails were not attempted and are still selected.")
        if outcome.fatal_error:
            lines.append(f"Stopped early: {outcome.fatal_error}")
        if outcome.cancelled or outcome.fatal_error:
            lines.append("Unaffected selected rows stay selected so you can retry when ready.")
        if failed_count:
            lines.append("Failed rows are marked 'failed' and stay selected — send again to retry them.")

        if outcome.fatal_error:
            heading = "Batch stopped"
        elif outcome.cancelled:
            heading = "Batch cancelled"
        elif dry_run:
            heading = "Dry run finished"
        else:
            heading = "Live send finished"
        screen = self._active_sending_screen()
        if screen is not None:
            screen.finish(lines, complete=complete, heading=heading)

        self._refresh_statusbar()
        self._refresh_buttons()
        current = self._current_contact()
        self._show_preview(current)

        if outcome.fatal_error:
            self.notify(outcome.fatal_error, title="Batch stopped", severity="error", timeout=12, markup=False)
        elif dry_run:
            self.notify(
                f"Dry run: {ok_count} preview(s) written, {failed_count} failed.",
                severity="information" if failed_count == 0 else "warning",
                markup=False,
            )
        else:
            self.notify(
                f"Sent {ok_count} email(s), {failed_count} failed."
                + (" Cancelled." if outcome.cancelled else ""),
                severity="information" if complete else "warning",
                markup=False,
            )
