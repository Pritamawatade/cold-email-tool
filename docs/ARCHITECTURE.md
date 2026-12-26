# Architecture and internals

This is the developer reference for `coldmail`. For setup and user-facing
configuration, see `README.md`. For agent rules and current state, see
`AGENTS.md`.

## Module overview

| Module | Key public API | What it does |
| --- | --- | --- |
| `coldmail/config.py` | `ConfigError`, `load_config(path)`, `Config`, `RoleConfig`, `resolve_path()`, `MAX_ATTACHMENT_SIZE` | Parses `config.toml`, validates values, resolves paths relative to the config file's directory, resolves role matching, reports live-send prerequisites |
| `coldmail/contacts.py` | `Contact`, `ContactFile`, `load_contacts(path)`, `normalize_header()`, `is_valid_email()` | Detects CSV/TSV delimiter, normalizes headers, validates required columns and per-row email/role |
| `coldmail/templates.py` | `Template`, `RenderedEmail`, `TemplateError`, `parse_template()`, `load_template()`, `render_template()`, `render_text()`, `sanitize_header()` | Parses templates and replaces placeholders (with optional fallbacks) |
| `coldmail/sentlog.py` | `append_entry()`, `load_entries()`, `sent_emails()`, `now_iso()` | Append-only JSONL log; streaming, tolerant reader |
| `coldmail/mailer.py` | `FatalSendError`, `SmtpSender`, `build_message()`, `write_eml()`, `mime_type_for()`, `display_path()`, `auth_error_message()` | Builds MIME messages, writes dry-run `.eml` files, connects/logs in/sends via SMTP |
| `coldmail/service.py` | `Queue`, `build_queue(config)`, `run_batch(...)`, `BatchOutcome`, `SendResult` | Preflights and renders contacts into a queue; runs dry-run or live batches with progress/cancel |
| `coldmail/cli.py` | `main(argv)`, `build_parser()`, `cmd_check()`, `cmd_preview()`, `run_tui()` | CLI entry point; Rich tables/reporting; lazy TUI import |
| `coldmail/tui.py` | `ColdMailApp`, `ConfirmScreen`, `SendingScreen`, `InfoScreen` | Textual two-pane UI, selection, preview, modals, background worker |
| `coldmail/app.tcss` | — | Textual CSS |

`pyproject.toml` exposes `coldmail = coldmail.cli:main`. Runtime deps are
`textual>=0.80` and `rich>=13.0`; dev deps are `pytest` and `pytest-asyncio`.
Python requirement: `>=3.11`.

## Configuration (`config.py`)

- `load_config()` raises `ConfigError` only when the file is missing, unreadable,
  or invalid TOML. All semantic validation problems are collected in
  `Config.problems` and surfaced by `build_queue()` / CLI / TUI problem bar.
- `Config.base_dir` is the directory containing the config file. Relative paths
  in `[paths]`, templates, and role resumes resolve against it.
- `resolve_path(base_dir, value, restrict_to_base=False)` supports `~` and
  absolute paths. With `restrict_to_base=True` it raises `ValueError` if the
  resolved path escapes `base_dir`; this is used for per-row resume overrides.
- `[paths]`: `contacts` (default `contacts.csv`), `sent_log`
  (`sent_log.jsonl`), `outbox` (`outbox`).
- `[smtp]`:
  - `security`: `ssl` (default port 465), `starttls` (587), or `none` (25).
    Invalid values fall back to `ssl` with a problem.
  - `port`: integer 1..65535, not bool. Invalid falls back to the mode default.
  - `username`: defaults to `[sender] email` if omitted.
  - `password`: optional; env var `COLDMAIL_SMTP_PASSWORD` takes precedence.
    `password_source` records `env COLDMAIL_SMTP_PASSWORD`, `config.toml`, or
    `missing`.
- `[sender]`: `name`, `email`; keys are matched case-insensitively (normalized
  lower-case; conflicting case variants become a problem). Every other
  non-`name`/non-`email` key whose value is a string becomes lowercase
  placeholder `sender_<key>` (keys with non-string values are ignored).
  `sender_context()` also sets `sender_name` and `sender_email`. `email` is
  validated as an address (invalid/multiline values become problems).
- `[smtp] host`/`username` reject whitespace/control characters; invalid path
  values (including unresolvable `~user` paths) become problems instead of
  crashing `load_config()`.
- The config is read as UTF-8 with optional BOM; invalid UTF-8 raises
  `ConfigError`.
- `[sending]`:
  - `delay_seconds`: finite number >= 0, default 20.
  - `smtp_timeout`: finite number > 0, default 30, passed to SMTP connect.
  - `dry_run`: bool, default `true` (live-send safety lock).
- `[roles.<key>]`: each role is a table with:
  - `template`: required non-empty string path.
  - `resumes`: non-empty list of string paths.
  - `aliases`: optional list of strings.
  - `default_skills`: optional list of strings; built-in role defaults are used
    when omitted for known role keys.
  - Role keys are lower-cased; duplicate keys (case-insensitive), duplicate
    alias/name collisions across roles, missing template/resume/contacts files
    become problems.
- `role_for(value)` matches a contact's `role` exactly, case-insensitively,
  against role keys and aliases. First configured match wins (collisions are
  reported as problems).
- `sender_context()` + per-row field merge happen in `service.build_queue()`.

## Contacts (`contacts.py`)

- Files are read as UTF-8 with optional BOM (`utf-8-sig`); invalid UTF-8 or
  CSV parse errors (for example an over-limit field) return a `ContactFile`
  problem instead of raising.
- Delimiter: `.tsv`/`.tab` extension forces tab; otherwise `csv.Sniffer` tries
  `,`, `;`, `\t`; falls back to comma.
- Blank rows are skipped. Header cells are normalized via
  `lower().strip()`, whitespace/hyphens -> `_`, then strip `_`.
  Example: `Job Link` -> `job_link`.
- Duplicate normalized headers: later column is ignored and a problem is added.
- Required columns: `email`, `role`. Missing them returns a `ContactFile` with a
  problem and zero contacts.
- Each non-blank data row becomes a `Contact` (1-based `index` for display, CSV
  `row_number` from `reader.line_num`). Short rows are padded with empty strings.
- `resume` cell: split on `;`, trimmed, empty pieces dropped, stored as
  `resume_override: tuple[str, ...]`. Multiple files are supported.
- `skills` cell: split on `;`, trimmed, and joined for rendering. Empty or absent
  cells use the matched role's `default_skills`.
- Structural errors set `contact.status = "error"` and `status_detail` for empty
  email or invalid email (ASCII local/domain, one `@`, dotted domain, length and
  dot-placement checks; rejects whitespace, control characters and address
  separators like `,`/`;`). A blank role is left for queue building to resolve
  to the configured `software` role.
- `Contact.selectable` is true only for `ready`, `previewed`, `failed`.
  `display_name` is `name` or fallback `email`.

## Templates (`templates.py`)

- Templates are read as UTF-8 with optional BOM (`utf-8-sig`); invalid UTF-8
  raises `TemplateError`.
- Format: first non-empty line must be `Subject: ...` (case-insensitive
  `subject:`), followed by the body. Empty template, bad first line, or empty
  subject raise `TemplateError`.
- Placeholder regex:
  `\{\{\s*([A-Za-z0-9_]+)\s*(?:\|\s*([^{}]*?)\s*)?\}\}`.
  Keys are lower-cased. Subject + body placeholders are collected into:
  - `keys`: all keys used.
  - `required_keys`: keys written without a `|fallback`.
- Rendering rules in `render_text`:
  - Key present with non-empty value -> value (stripped).
  - Key present but empty:
    - has fallback -> fallback;
    - no fallback -> renders empty and adds key to `empty` (a warning).
  - Key missing:
    - has fallback -> fallback;
    - no fallback -> left literally and added to `unresolved` (row error).
- `render_template()` renders subject and body, dedupes unresolved/empty lists,
  sanitizes subject with `sanitize_header()` (replaces control characters with
  spaces, collapses all whitespace including newlines to single spaces, strips
  ends — prevents header injection), and ensures the body ends with `\n`.
- `RenderedEmail` carries recipient, role key, rendered subject/body,
  attachment `Path` tuple, template path, and warnings.

> Note: `config.example.toml` points every role at `templates/mern.txt`; other
> role-specific templates remain as optional examples. The shared template uses
> `{{pune_interview|}}`. See “Pune interview placeholder” below.

## Queue building (`service.build_queue`)

`build_queue(config)` returns `Queue(config, headers, contacts, problems)`.

Order of work:

1. Load contacts; merge `config.problems` + contact file problems, preserving
   insertion order with duplicates removed.
2. Parse/preflight each configured role template once (cached per path). Parse
   errors become queue problems. For every template `required_keys`, check that
   the key exists in contacts headers, `sender_context()`, or the computed
   `skills` field; otherwise add a problem explaining how to add the column or a
   fallback.
3. Compute `sent_emails(config.sent_log)` (set of lower-cased addresses with a
   `status == "sent"` log entry).
4. For each contact in order:
   - Structural `error` from contacts parsing: keep error, deselect.
   - Duplicate email (case-insensitive) within the contacts file: mark
     `duplicate`, detail “duplicate of an earlier row”, deselect. First row wins.
   - Role lookup: blank role or common generic developer title falls back to
     `[roles.software]` when configured; otherwise an unknown role -> `error`,
     detail lists configured roles, deselect.
   - Load template (cached); template error -> `error`, deselect.
   - **Pune interview placeholder:** if `re.search(r"\bpune\b", location,
     re.IGNORECASE)`, `pune_interview` is
     `"I also live in Pune. so I am available for face to face interviews as
     well."`, else `""`. It is merged into the render context after contact
     fields, so it overrides any contact column of the same name. This is
     injected in `service.build_queue()`.
   - Context = `contact.fields`, then `sender_context()` (so an untrusted contact
     column cannot spoof `sender_*` identity), then the display role
     (shorthand expanded with `ROLE_TITLES`, `Software Developer` when blank), normalized skills, and
     `pune_interview`. A row's semicolon-separated skills override role defaults.
     (All contact columns are available as placeholders.)
   - Render template. Empty rendered subject -> `error`. Any unresolved
     placeholder -> `error` listing the missing keys, deselect.
   - Attachments:
     - If `resume_override`: resolve each path with `restrict_to_base=True`;
       escape -> `error`, deselect.
     - Else use `role.resumes`.
     - Empty list -> `error`.
     - Missing file(s) -> `error` listing them.
     - `stat()` failure -> `error`.
     - Sum of file sizes > `MAX_ATTACHMENT_SIZE` (25 MB) -> `error` with
       “attachments total X MB, over the 25 MB limit”, deselect.
   - Warnings from empty cells (no fallback) are copied to `contact.warnings`.
   - Build `RenderedEmail` and assign `contact.rendered`.
   - If email is in sent-log set -> `sent` (“already emailed — listed in …”),
     deselect. Else `ready`, select.

Queue helpers:

- `counts()` starts from the known statuses and counts contacts per status.
- `selected_items()` returns contacts where `selectable and selected`.

`MAX_ATTACHMENT_SIZE` lives in `config.py` and is imported by `service.py` and
`mailer.py`. Tests monkeypatch both module attributes, so keep reading the
constant from the module at call time.

## Batch sending (`service.run_batch`)

Signature:

```python
run_batch(config, contacts, *, dry_run, on_progress=None, cancel=None, delay=None) -> BatchOutcome
```

Only contacts with `rendered is not None` are considered. `on_progress` is
called as `(contact, status, detail)` with status `sending`, `sent`, `failed`,
or `previewed`. `cancel` is a `threading.Event`. `BatchOutcome` holds `results`
(`SendResult` with `index`, `email`, `name`, `ok`, `status`, `detail`),
`fatal_error`, `cancelled`, `dry_run`.

### Dry run (`dry_run=True`)

- Never constructs `SmtpSender`, never touches the sent log.
- For each item until cancelled: calls `write_eml()` to write
  `<outbox>/<index:03d>_<slug>.eml`; on `FatalSendError` or `OSError`, marks that
  row `failed` and continues to the next row. Otherwise emits `previewed` with
  the saved path.
- `write_eml()` builds the message **before** creating the outbox directory, so
  a failed message build does not create an empty outbox.
- No throttling delay in dry run.

### Live run (`dry_run=False`)

1. If already cancelled before start -> cancelled outcome.
2. Check `config.live_problems(include_lock=True)` (dry-run lock, host, username,
   password, valid sender email). Any problem aborts with `fatal_error` before
   connecting. (The TUI also checks this before showing the confirmation modal.)
3. Create `SmtpSender(config)` and `connect()`. Connection/login failure is a
   `FatalSendError` -> outcome `fatal_error`, nothing logged.
4. Reuse one connection for all messages:
   - Build message (`build_message()`), capture `Message-ID`.
   - Send via `sender.send(message, to_email)`.
   - On `smtplib.SMTPServerDisconnected`, reconnect once and retry the same
     message.
   - `FatalSendError` (e.g. attachment limit) or `SMTPAuthenticationError` stops
     the batch (fatal error).
   - Other `SMTPException`/`OSError` for a recipient logs a `failed` entry and
     continues with next contact.
   - Success: appends a `sent` entry to the sent log with timestamp, email, role,
     subject, status, message_id, attachments; emits `sent`. If the log write
     fails after the SMTP send, the result is still reported `sent` but the
     batch stops with a `fatal_error` explaining the log failure (avoiding a
     resend).
   - Between successful sends (not after the last item), waits via
     `cancel.wait(sleep_for)` where `sleep_for` is `delay` if given else
     `config.delay_seconds`. Rows that fail with a per-recipient error skip the
     delay because they `continue`.
5. `sender.close()` always runs in `finally`.

## Mailer (`mailer.py`)

- `FatalSendError` = error that should stop the whole batch / fail a row in dry
  run.
- `display_path(path, base)` returns path relative to base when possible, else
  absolute.
- `mime_type_for(path)`: explicit map for `.pdf`, `.doc`, `.docx`, `.png`,
  `.jpg`, `.jpeg`; then `mimetypes.guess_type`; fallback
  `application/octet-stream`.
- `_slug(rendered)`: lowercase name with non-alphanumerics collapsed to `-`;
  truncates to 80 characters; falls back to email local part; final fallback
  `contact`. Used in `.eml` names.
- `build_message(rendered, config)`:
  - `From`: `formataddr(sender_name, sender_email)` (or bare email).
  - `To`: `formataddr(to_name, to_email)` if name present.
  - `Subject`, `Date`, unique `Message-ID` with sender's domain.
  - `sanitize_header()` applied to From name/email, To name/email, Subject, and
    attachment filenames (control characters removed, whitespace collapsed).
  - Text body + attachments. Before reading each attachment, `stat()` and add
    to a running total; if total > `MAX_ATTACHMENT_SIZE`, raise
    `FatalSendError`. Keeps attachment bytes out of memory when over limit.
- `write_eml(rendered, config, outbox_dir, *, index=0)`:
  - Builds message first, then `mkdir(parents=True, exist_ok=True)`, writes
    `<index:03d>_<slug>.eml` (or `<slug>.eml` when index=0).
- `SmtpSender`:
  - `timeout = config.smtp_timeout`.
  - `connect()`: `SMTP_SSL` with default SSL context when `security == "ssl"`;
    otherwise plain `SMTP`, `ehlo()`, and for `starttls` `starttls(context=...)`
    + `ehlo()`. Logs in only when `smtp_username` is set. Auth failure -> helpful
    App Password message wrapped in `FatalSendError`; connection/SSL errors also
    become `FatalSendError`.
  - `close()` calls `quit()` then `close()` fallback; ignores SMTP/OS errors.
  - `reconnect()` closes then connects again.
  - `send()` raises `FatalSendError` if not connected; otherwise
    `send_message(message, from_addr=config.from_email, to_addrs=[to_email])`.

## Sent log (`sentlog.py`)

- JSONL, one record per line, appended with `{"timestamp": now_iso(), **entry}`
  using UTF-8, flush on write. Parent dir created if needed.
- `_iter_entries()` streams line by line; missing/unreadable files yield
  nothing; invalid UTF-8 bytes are replaced so a corrupted line cannot crash
  queue building; blank lines and invalid JSON lines are skipped; non-dict JSON
  is skipped.
- `sent_emails(path)`: set of lower-cased `.strip()` emails from entries where
  the case-insensitive status is `"sent"`. Failed entries intentionally do not
  block future sends.
- Sent entries include `email`, `role`, `subject`, `status`, `message_id`,
  `attachments`. Failed entries include `error`, `message_id`, and no
  attachments.
- Deduping is address-based, not per-role or per-subject.

## CLI (`cli.py`)

Commands:

- `coldmail [tui] [-c PATH]`: opens `ColdMailApp(config_path)`. If config file is
  missing, prints copy instructions and returns 2. TUI module import is lazy.
- `coldmail check [-c PATH]`: loads config + builds queue, prints Rich summary
  (config, contacts, sender, SMTP, password source, sent-log count, outbox, live
  lock, pacing), roles table, queue problems, live prerequisites, and contacts
  table with status/role/attachments/notes/warnings. Exit codes: `2` for config
  load error, `1` if any queue problem or error/failed rows, `0` if all good.
- `coldmail preview (-c PATH) (--index N | --email ADDRESS)`: prints header,
  status, warnings, From/To/Subject/Attachments/Template, then body. Exit codes:
  `2` config error, `1` not found or row cannot render, `0` success.
- `coldmail add [-c PATH]`: prompts for an email, then uses a keyboard-selectable
  inline arrow-key role list (without launching a separate full-screen app) and
  editable name/company fields prefilled from the email address.
  It asks for location and skills, confirms the row, validates email/role/skills
  and duplicate addresses, then atomically writes the row to the contacts file.
  Missing standard columns are added while preserving existing rows and custom
  columns.
- `-c/--config` works before or after the subcommand (the subcommand option uses
  `argparse.SUPPRESS` as default so it doesn't clobber the top-level value).
- `--index` and `--email` are mutually exclusive and required for `preview`.

## TUI (`tui.py`, `app.tcss`)

- Theme: `COLDMAIL_THEME` (registered in `ColdMailApp.__init__`, active as
  `theme = "coldmail-neon"`) is a deep-space palette: obsidian background,
  cyan primary, violet accent, mint/amber/rose semantic states. `app.tcss`
  styles the bordered topbar, bordered queue/preview panels, table cursor/rows,
  action dock, status bar and keycap command bar; modal screens style
  themselves in their `DEFAULT_CSS`.
- `ColdMailApp` bindings: `s` send live, `d` dry run, `space` and `x` toggle
  select, `a` select all, `n` select none, `j`/`k` cursor down/up, `r` reload,
  `question_mark` (`?`) help guide, `q` quit. `DataTable.RowSelected` (Enter)
  also toggles selection. Buttons: Dry run, Send live, Reload, Quit (mouse
  only; `ActionButton.can_focus = False`).
- Layout: topbar (brand, sender, contacts path, LIVE LOCKED / LIVE ENABLED),
  problem bar (first problem + count hint, hidden when none), main row with
  left queue panel (`#queue-head`, DataTable SEL/#/STATUS/NAME/EMAIL/ROLE,
  action dock) and right preview panel (`#preview-head`, scrollable `#preview`),
  status bar, keycap command bar. Table uses `cell_padding=0` with explicit
  widths so all six columns fit at 120 columns; preview/table widths are 62/38.
- `_build_commandbar()` renders the always-visible shortcut keycaps.
  `HelpScreen` is a modal keyboard cheat sheet (opens with `?`, closes with
  `Esc`/`q`/`?` or its Got it button) and returns focus to the table.
- `_reload_state()` reloads config + queue on mount and on `r`; keeps
  highlighted row by contact index where possible.
- Selecting rows: selection is stored on `Contact.selected`; `_sel_cell()` shows
  styled `✓`/`·` only for selectable rows. `_status_cell()` and preview status
  use `STATUS_STYLES` (Rich `Text`, never markup).
- Dry run (`d` or button): if selection empty -> notification; otherwise pushes
  `ConfirmScreen(config, items, dry_run=True)`; confirming starts batch.
- Live send (`s` or button): first checks `config.live_problems(include_lock=True)`;
  if any, shows `InfoScreen` explaining blockers (including dry-run lock). Empty
  selection notifies. Otherwise shows confirmation modal and starts on confirm.
- `ConfirmScreen`: lists recipients, shows dry-run/live mode with amber/green
  vs rose accents; Enter confirms, Esc cancels; destructive styling for live.
- `_start_batch()` sets `_batch_running`, creates a `threading.Event` cancel
  token, pushes `SendingScreen(total, dry_run)`, and starts a Textual thread
  worker (`@work(thread=True, exclusive=True, group="batch", exit_on_error=False)`).
  Worker calls `run_batch()` with progress marshaled via `call_from_thread`; any
  unexpected exception becomes `BatchOutcome(fatal_error="Unexpected error: ...")`
  so the UI doesn't crash. Completion marshaled back to `_on_batch_done`.
- Progress handling (`_on_progress`):
  - `sending` updates current line.
  - `sent` sets status sent, detail “emailed just now — recorded in the sent
    log”, deselects.
  - `previewed` sets status previewed, detail = saved path, keeps selected.
  - `failed` sets status failed, detail = error, keeps selected for retry.
  - Updates row, modal log, status bar, button states. During live wait, current
    line shows delay countdown message.
- Done handling (`_on_batch_done`): summary lines explaining dry-run vs live,
  cancellation, fatal errors, failed-row retryability; modal finishes; current
  preview refreshes; toast notification. Rows not attempted remain selected.
- `cancel_batch()` sets the event (used by SendingScreen cancel button/key).
- `SendingScreen` ignores normal app bindings while active and offers Cancel;
  modal screens explicitly ignore app shortcuts (including `?`, `j`, `k`,
  `space`) so shortcuts never fire behind a dialog.
- The UI must remain responsive; never do blocking SMTP/template work on the
  event loop.

## Security and safety invariants

1. **Live lock:** `[sending] dry_run = true` blocks live send in TUI with an
   explanatory modal. Only the TUI can send live.
2. **Password handling:** env `COLDMAIL_SMTP_PASSWORD` overrides config; empty
   means missing. Never log/print the password; CLI only shows its source.
3. **Header injection:** `sanitize_header()` strips control characters and
   collapses CR/LF/TAB and whitespace on subject, recipient name/email, sender
   name/email, and attachment filenames; template rendering sanitizes the
   subject. Config validates sender email and SMTP host/username characters.
4. **Path traversal:** per-row `resume` overrides must resolve inside the config
   directory; `../`, absolute outside paths, and unresolvable paths become row
   errors. (Role resumes in config are trusted config paths and are not
   restricted.)
5. **Attachment size:** 25 MB total per message, checked during queue build and
   again at message build. Test monkeypatching of `MAX_ATTACHMENT_SIZE` works via
   module attributes.
6. **No accidental sends in dry run:** dry-run path never constructs the SMTP
   sender and never appends to the sent log. It writes only `.eml` files under
   the configured outbox. `run_batch(dry_run=False)` itself also refuses when
   `config.dry_run` is true.
7. **Dedupe:** duplicate addresses in one contacts file are skipped after the
   first (case-insensitively); addresses with a successful sent-log entry
   (case-insensitively) are marked `sent` and deselected.
8. **Fatal vs per-row failures:** authentication/connect/fatal build errors stop
   a live batch; recipient-level SMTP errors mark that row failed, log `failed`,
   and continue. A single disconnect during `send` gets one reconnect+retry.
9. **TUI/CLI resilience:** exceptions in the worker are surfaced as fatal errors;
   config load errors show a friendly error state, not a crash. User-controlled
   text is rendered as literal Rich `Text`/`markup=False` so source data such as
   `[/]` cannot trigger Rich `MarkupError`.

## Extending the project

### New role

1. Add `[roles.<key>]` block in `config.example.toml` with template, resumes,
   aliases, and `default_skills`.
2. Point it at the shared `templates/mern.txt` or add a role-specific template
   starting with `Subject: ...`; use only placeholders available from contacts,
   `[sender]`, or computed values, or provide fallbacks.
3. Add a sample row to `contacts.example.csv` if it should be exercised by the
   example test.
4. Update README role/resume mapping table if it's a new resume family.
5. Run `uv run pytest -q` (`test_example_config_is_valid_and_free_of_problems`
   and `test_check_example_project_passes_with_no_problems` cover the tracked
   example files).

### New placeholder source

- Contact columns are automatically available; document the reserved fields.
- Config-wide values belong in `[sender]` -> `sender_<key>` via
  `Config.sender_context()`.
- Special computed placeholders (like `pune_interview`) belong in
  `build_queue()` context construction; if templates make them required without
  fallback, remember the preflight only knows contact headers + sender context,
  so either use a fallback or extend preflight checks.

### New config key

Add parsing + validation with safe fallback in `config.py`, include in `Config`,
document in `config.example.toml` and `README.md`, and add tests in
`tests/test_config.py` (valid, invalid fallback, boundary values).

### New send behavior

Keep `run_batch()`'s contract: dry-run isolation, progress statuses, cancellation,
fatal vs row-level errors, sent-log semantics. Add tests to
`tests/test_batch.py` using `project` and `fake_smtp`.

## Known quirks

- `pune_interview` is hard-coded in `service.py` and remains in the shared
  template for Pune opportunities.
- `check` counts any `failed` row as an error exit even though failed rows are
  retryable in the TUI.
- Sent-log dedupe never expires; to resend to an address you must remove/edit the
  corresponding `sent` line in `sent_log.jsonl` (local, gitignored).
- `resume` override splits on semicolons, so file paths containing `;` are not
  supported in that cell.
