# AGENTS.md — Guide for agents working on coldmail

`coldmail` is a personal, free cold-email job-application tool. It reads contacts
from CSV/TSV, renders a role-specific email template, attaches the mapped resume,
and either writes `.eml` previews (dry run) or sends through Gmail SMTP from a
Textual TUI. A sent log prevents emailing the same address twice.

**Read these before changing behavior:**

1. `AGENTS.md` (this file) — rules and quick orientation
2. `docs/ARCHITECTURE.md` — module contracts, data flow, invariants, gotchas
3. `docs/CONVERSATION_SUMMARY.md` — history of decisions and fixes
4. `README.md` — user-facing setup and configuration reference

## Quick commands

Run everything from the repo root (`/home/pritam/projects/cold-email`):

```bash
uv run coldmail check                 # validate config, contacts, templates, resumes
uv run coldmail preview --index 1     # print one rendered email
uv run coldmail preview --email hr@acme.example
uv run coldmail                       # open the TUI (default command)
uv run pytest -q                      # full test suite (last known: 100 passed)
```

`-c/--config PATH` works before or after the command, e.g.
`uv run coldmail check --config /tmp/opencode/demo/config.toml`.

There is **no CLI send command**. Live sending only happens from the TUI after
the confirmation modal, and only when `dry_run = false`.

## Hard rules

- **Never print, log, read aloud, or commit secrets.** The local `config.toml`
  and `.env` contain the Gmail App Password. They are gitignored. To inspect
  configuration shape, use the tracked `config.example.toml`, not `config.toml`.
- **Keep local/private files ignored.** `config.toml`, `.env`, `contacts.csv`,
  `sent_log.jsonl`, `outbox/`, and `resumes/*.pdf` are personal data and must
  stay untracked. Do not `git add -f` them.
- **Do not flip the live-send safety lock in the user's local `config.toml`.**
  `dry_run = true` is the default and the user's live lock. Tests use throwaway
  configs in `tmp_path`.
- **Never send real email during development or tests.** Use the `fake_smtp`
  fixture / temp project. Do not mutate the repo's `sent_log.jsonl` or `outbox/`.
- **Preserve safety checks** when refactoring: attachment size cap, per-row
  `resume` path restriction, header sanitization, duplicate/sent dedupe,
  live prerequisites, dry-run isolation from SMTP/sent log.
- **Do not silently revert local edits.** The working tree may contain user
  changes (see “Current state”). Check `git status --short` first.
- Keep code style consistent: Python 3.11+, `from __future__ import annotations`,
  dataclasses, type hints, small pure helpers, no new runtime dependency unless
  truly needed (`textual` and `rich` are the only runtime deps).

## Project map

| Path | Responsibility |
| --- | --- |
| `coldmail/config.py` | Load/validate `config.toml`; `Config`, `RoleConfig`, path resolution, role matching, live-send prerequisites |
| `coldmail/contacts.py` | Parse CSV/TSV into `Contact` rows; header normalization; per-row structural validation |
| `coldmail/templates.py` | Parse `Subject:` + body templates; render `{{key}}` / `{{key\|fallback}}`; sanitize headers |
| `coldmail/sentlog.py` | Append-only JSONL sent log; streaming reads; `sent_emails()` |
| `coldmail/mailer.py` | Build MIME messages, write `.eml` previews, SMTP wrapper, MIME types, attachment cap |
| `coldmail/service.py` | `build_queue()` preflight + rendering, `run_batch()` dry-run/live orchestration |
| `coldmail/cli.py` | `coldmail` / `tui` / `check` / `preview` entry points and Rich output |
| `coldmail/tui.py`, `coldmail/app.tcss` | Textual UI, modals, selection, background batch worker, styling |
| `templates/*.txt` | Email templates for nine role families |
| `config.example.toml` | Tracked reference config with all roles and aliases |
| `contacts.example.csv` | Tracked 12-row example covering every role |
| `tests/` | Pytest suite with `project` and `fake_smtp` fixtures |

## Core flow

```
load_config(config.toml)
  -> load_contacts(contacts.csv)
  -> build_queue(config):
       role match -> render template -> resolve/validate attachments
       -> attachment total size check -> duplicate email check -> sent-log dedupe
       -> Contact.status: ready | sent | duplicate | error
  -> TUI (or `check`/`preview` CLI)
       -> selected contacts -> run_batch(dry_run=True)  -> outbox/*.eml, no log
       -> selected contacts -> run_batch(dry_run=False) -> SMTP + sent_log.jsonl
```

## Domain rules to remember

- Contact file requires `email` and `role` columns. Headers are lower-cased and
  spaces/hyphens become underscores. `resume` is an optional per-row override
  (semicolon-separated paths), restricted to inside the config directory.
- Role lookup is **exact, case-insensitive** against role keys and aliases. It
  is not fuzzy or substring matching.
- Role-to-resume mapping (see `config.example.toml`):

  | Role key | Resume |
  | --- | --- |
  | `mern`, `ai`, `python`, `software` | `resumes/pritam_awatade_software_engineer.pdf` |
  | `tester` | `resumes/pritam_awatade_software_tester.pdf` |
  | `automation` | `resumes/pritam_awatade_automation_engineer.pdf` |
  | `sre` | `resumes/pritam_awatade_SRE.pdf` |
  | `dotnet` | `resumes/pritam_awatade_dotNet_developer.pdf` |
  | `network` | `resumes/pritam_awatade_network_engineer.pdf` |

- Template placeholders: `{{contact_column}}`, `{{sender_<key>}}` (from extra
  `[sender]` keys), and `{{key|fallback}}`. Missing required placeholder = row
  error. Present-but-empty with no fallback = warning, rendered blank.
- Per-row injected placeholder: `pune_interview`. If `location` matches the word
  `Pune` (case-insensitive), it renders a Pune interview sentence; otherwise it
  is empty. The MERN template uses `{{pune_interview|}}` (optional).
- Contact statuses: `ready`, `previewed`, `failed`, `duplicate`, `sent`, `error`,
  plus transient `sending` in the UI. Only `ready`, `previewed`, `failed` are
  selectable. `failed` and `previewed` stay selectable for retry/re-run.
- Sent-log dedupe only counts entries with `status == "sent"`. Failed attempts
  are logged but do not block a later resend.
- Attachment limit is **25 MB total** per email (`MAX_ATTACHMENT_SIZE` in
  `config.py`). Checked in both `build_queue` and `build_message`.
- Live sends require: `dry_run = false`, SMTP host, SMTP username/password, sender
  email. Password resolution: env `COLDMAIL_SMTP_PASSWORD` wins over
  `[smtp] password` in `config.toml`.
- SMTP timeout comes from `[sending] smtp_timeout` (finite, > 0; default 30s).

## Testing notes

- Tests live in `tests/`. Fixtures in `tests/conftest.py`:
  - `project`: isolated temp dir with config, contacts, templates, resumes, and
    cleared `COLDMAIL_SMTP_PASSWORD`.
  - `fake_smtp`: patches `smtplib.SMTP` and `SMTP_SSL`; tracks instances, sent
    messages, login args, timeout, and injectable errors.
- TUI tests use Textual's `app.run_test(size=(140, 40))` pilot.
- Tests monkeypatch `coldmail.service.MAX_ATTACHMENT_SIZE` and
  `coldmail.mailer.MAX_ATTACHMENT_SIZE`; keep those constants referenced
  dynamically (module attribute, not a copied default arg) so the tests work.
- Add/adjust tests for every behavior change. `tests/test_cli.py::test_check_example_project_passes_with_no_problems`
  validates the tracked example config/contacts against templates and resumes.
- Run `uv run pytest -q` and `git diff --check` before committing.

## Common tasks

- **Add/change a role family:** update `config.example.toml` (`[roles.<key>]`),
  add/edit `templates/<key>.txt`, cover aliases, update `README.md`, and make sure
  the example project test still passes. Local `config.toml` is user-owned.
- **Change config schema:** add validation in `config.py`, safe fallback values,
  docs in `config.example.toml` and `README.md`, and tests in
  `tests/test_config.py`.
- **Change rendering/placeholders:** update `templates.py`, `build_queue`
  preflight logic if needed, and tests in `tests/test_queue.py` /
  `tests/test_templates.py`.
- **Change send behavior:** update `service.py`/`mailer.py` and tests in
  `tests/test_batch.py` / `tests/test_mailer.py`; keep dry-run and live paths
  isolated.
- **UI changes:** update `tui.py` (and `app.tcss`), tests in `tests/test_tui.py`.
  Batch work runs in a Textual worker thread and marshals UI updates with
  `call_from_thread`.

## Git workflow

- Default branch: `main`, remote `origin`
  (`https://github.com/Pritamawatade/cold-email-tool.git`).
- Before finishing: run tests, check `git status --short`, and do not stage ignored
  personal files. Commit only intended source/docs/template changes, then push if
  asked.
- The security audit branch `security-audit-fixes` was merged into `main` at
  `a3de9e3`; its follow-up fix commit is `bc1be72`. Both local and remote branches
  exist; `main` also contains later commit `75b94f0`.

## Current state (as of 2026-12-17, after this docs pass)

- Branch `main`, synced with `origin/main` at `75b94f0` (“Update MERN cold email
  template”), before committing these new docs.
- Uncommitted user edit present: `templates/mern.txt` greeting is changed from
  `Hi Team,` to `Hi {{name}},`. Do not revert unless asked.
- New agent docs added: `AGENTS.md`, `docs/ARCHITECTURE.md`,
  `docs/CONVERSATION_SUMMARY.md`; `README.md` links to them.
- `tests/test_templates.py` was adjusted during the docs pass so the example
  template test only asserts template-driven content (name/company when the
  template actually uses those keys). The old test hard-coded
  `Application for ...` subjects and failed against the personalized MERN
  template.
- Test status at last run: `uv run pytest -q` -> **100 passed**.
- Local private files present but gitignored: `config.toml` (has sender details +
  App Password, `dry_run = true`), `.env`, `contacts.csv`, `sent_log.jsonl`,
  `resumes/*.pdf`.
