# Conversation summary and project history

This file records what was discussed and done across the coldmail working
sessions, so the next agent inherits the decisions and context. It is a summary,
not a specification: use `README.md` for user-facing behavior and
`docs/ARCHITECTURE.md` for the current implementation contract.

## What the project is

`coldmail` is a personal, free cold-email job-application tool in Python 3.12
(requires >=3.11), managed with `uv`, with a Textual TUI and Rich CLI. It reads
contacts from CSV/TSV, renders a shared email template with role-specific skills
and resumes, previews the rendered email, and can either write `.eml` previews
(dry run) or send through Gmail SMTP (App Password) with throttling and a sent
log to avoid duplicates.

Core user requirements agreed during the work:

- Gmail SMTP using an App Password (env var `COLDMAIL_SMTP_PASSWORD` or
  `[smtp] password` in `config.toml`).
- CSV/TSV input with fields `name`, `role`, `location`, `company`; extra columns
  and `[sender]` extras supported in templates; optional per-row `resume`
  override; optional per-row semicolon-separated `skills`.
- Preview + confirm before sending, dry run, sent-log dedupe, throttling.
- Role-based template/resume mapping.
- Resume filenames:
  `pritam_awatade_software_engineer.pdf`, `pritam_awatade_software_tester.pdf`,
  `pritam_awatade_automation_engineer.pdf`, `pritam_awatade_dotNet_developer.pdf`,
  `pritam_awatade_network_engineer.pdf`, `pritam_awatade_SRE.pdf`.

## Chronological work

### 1. Core library, TUI, CLI, docs, tests

Built the initial project:

- Core modules: `config`, `contacts`, `templates`, `sentlog`, `mailer`, `service`.
- Textual TUI with two-pane queue/preview, selection, confirm/info/progress
  modals, dry-run and live send, cancel, reload, error states.
- CLI: `coldmail` (TUI), `coldmail check`, `coldmail preview --index/--email`,
  with `--config` accepted before or after the command.
- Tests covering core behavior, fake-SMTP batch behavior, CLI output, and
  headless TUI flows.
- README documentation, `config.example.toml`, `contacts.example.csv`, nine
  templates, and screenshots under `docs/`.

Decisions:

- Single command `uv run coldmail`.
- `dry_run = true` is the default and acts as a live-send safety lock; the TUI
  top bar shows `LIVE LOCKED (dry_run = true)`.
- Progressive hardening: header sanitisation, dedupe, live prerequisites, and
  atomic-ish sent-log behavior.
- No CLI send command; live sending only through the TUI confirmation modal.

### 2. Role families and resume mapping

Extended role handling and templates so the six uploaded resumes map to role
families:

| Role key | Aliases include | Resume |
| --- | --- | --- |
| `mern` | full stack, react, node, ... | `resumes/pritam_awatade_software_engineer.pdf` |
| `ai` | ml, machine learning, genai, ... | `resumes/pritam_awatade_software_engineer.pdf` |
| `python` | python engineer, backend, django, fastapi, ... | `resumes/pritam_awatade_software_engineer.pdf` |
| `software` | software engineer, developer, sde, java, ... | `resumes/pritam_awatade_software_engineer.pdf` |
| `tester` | sap, worksoft, qa, manual testing, ... | `resumes/pritam_awatade_software_tester.pdf` |
| `automation` | selenium, playwright, sdet, test automation, ... | `resumes/pritam_awatade_automation_engineer.pdf` |
| `sre` | site reliability, devops, production support, ... | `resumes/pritam_awatade_SRE.pdf` |
| `dotnet` | .net, c#, asp.net, ... | `resumes/pritam_awatade_dotNet_developer.pdf` |
| `network` | network engineer, ccna, nms, ... | `resumes/pritam_awatade_network_engineer.pdf` |

Added templates for `software`, `tester`, `automation`, `sre`, `dotnet`, and
`network`; updated example config/contacts/tests/README. Role matching is exact
and case-insensitive against role keys and aliases (no substring matching).
Committed and pushed as `76ac4b1`.

### 3. Gmail App Password in config

The user asked to move/use the Gmail App Password in `config.toml` rather than
only `.env`. Done:

- `.env` is now gitignored.
- Local `config.toml` (gitignored, not committed) stores the 16-character App
  Password under `[smtp] password` with spaces removed.
- Precedence remains: env `COLDMAIL_SMTP_PASSWORD` overrides `config.toml`.
- `coldmail check` reports `Password: from config.toml` with no missing-password
  warning.
- Local `config.toml` sender details set to Pritam Awatade
  (`Pritamawatade.work@gmail.com`, phone, GitHub), `dry_run = true`.
- Committed `.gitignore` update as `95a29c2`.

**Security reminder:** never print or commit `config.toml`/`.env`; the password
is secret. They are intentionally ignored.

### 4. Uncommitted-changes check

The user asked whether there were uncommitted changes. At that moment:

- Working tree was clean on branch `security-audit-fixes` at `1922e2a`.
- `main` was still at `95a29c2`; `security-audit-fixes` was ahead by that commit
  and synced with its remote.
- Ignored local files (`.env`, `config.toml`, `contacts.csv`, resume PDFs,
  `sent_log.jsonl`) were present but do not count as uncommitted changes.

### 5. Review and merge of the security/performance branch

The user asked to compare `main` and the security/performance audit branch, check
for errors/bugs/working features, then merge and push.

What the branch contained (commit `1922e2a`):

- Configurable `SMTP timeout` via `[sending] smtp_timeout` (validated finite and
  > 0), propagated to SMTP connects.
- 25 MB attachment size limit before reading files into memory.
- Per-row `resume` overrides restricted to inside the project/config directory
  (`resolve_path(..., restrict_to_base=True)`), rejecting `../` and outside
  absolute paths.
- Streaming sent-log reads instead of loading whole files.
- Config example and README updates.

Review found and fixed two edge-case bugs on the branch (`bc1be72`):

1. **Dry-run crash on oversized attachments.** `build_message()` can raise
   `FatalSendError` from `write_eml()`; the dry-run loop now catches it and marks
   that row `failed` instead of letting the crash escape.
2. **Size limit only checked per file at send time.** `build_queue()` now sums
   attachment sizes and marks the row an error before selection/sending;
   `build_message()` now enforces a cumulative total as a safety net.
   `write_eml()` now builds the message before creating the outbox directory, so
   a failed message build does not leave an empty outbox behind.

Tests added for: `smtp_timeout` config/validation and propagation, total
attachment limit, dry-run handling of oversized attachments, resume-override
path escape rejection. Test suite reached **100 passed**.

Verification before merge:

- `uv run pytest -q` -> 100 passed.
- `git diff --check` clean, `python -m compileall coldmail` clean.
- Manual scenario in a temp project: 26 MB resume and outside-path resume
  override both became clear row errors; a valid row stayed ready.
- Example 12-contact project passed `coldmail check` with all roles ready.
- Merged to `main` as `a3de9e3` (`Merge security and performance audit fixes`)
  and pushed both `main` and `security-audit-fixes`.

### 6. After the merge

Commit `75b94f0` (“Update MERN cold email template”) changed:

- `templates/mern.txt` into a personalized MERN email (mentions IBM, 1+ years
  experience, notice period, 1-week join, portfolio link, etc.).
- `coldmail/service.py` to inject a `pune_interview` placeholder: when the row's
  `location` matches the word `Pune` (case-insensitive), it renders
  “I also live in Pune and if you want i am open for face to face interview as
  well”; otherwise empty. The template uses `{{pune_interview|}}`.

At the time of writing the working tree, in addition to the docs added here, has
an uncommitted edit in `templates/mern.txt` changing the greeting from
`Hi Team,` to `Hi {{name}},`. That edit belongs to the user; do not revert it
without asking.

During the docs pass, the full test suite exposed one failure caused by that
personalized template: `tests/test_templates.py::test_sample_templates_render_cleanly_with_example_contacts`
assumed every sample template used an `Application for ...` subject and
mentioned the company. It was adjusted to assert only template-driven content
(`name`/`company` are checked when present in the template's keys), so it passes
with both the personalized MERN template and the generic ones while still
checking clean rendering with no unresolved/empty placeholders. `README.md` now
points agents to these docs.

## Verification status (latest)

- `uv run pytest -q`: **100 passed** (last run before docs).
- `coldmail check` with the tracked example project: all 12 contacts ready, no
  problems.
- Working tree: clean except the intentional `templates/mern.txt` greeting edit,
  the `tests/test_templates.py` assertion adjustment described above, the
  `README.md` agent-docs pointer, and the new documentation files.
- Branch `main` at `75b94f0`, synced with `origin/main`.

## Important decisions and rationale

- **Security branch review was not rubber-stamped:** existing tests passed, but
  edge cases (dry-run exception path, cumulative size limit, empty outbox) needed
  fixes and regression tests before merging.
- **Attachment cap is total per email, not per file**, matching real SMTP/mailbox
  limits and preventing multi-file overages.
- **Per-row resume paths are untrusted CSV input**, so they are confined to the
  project directory. Role resume paths in `config.toml` are trusted config.
- **Dry-run never touches SMTP or sent log**; previews are `.eml` files under
  outbox. This is tested and should remain an invariant.
- **Failed rows stay selected** for retry; **previewed rows stay selected** so a
  dry run can be followed by a live send.
- **Sent log only counts `status == "sent"`** for dedupe; failed attempts are
  logged for diagnosis but don't block retries.
- **Live lock remains on locally** (`dry_run = true`). Tests use temp configs with
  `dry_run = false` and fake SMTP, never real sending.
- **Password may live in local `config.toml`** at the user's request, but env
  override is retained and the file stays gitignored.

## Known caveats / open notes

- The shared `templates/mern.txt` email and `pune_interview` logic are
  user-specific. The email copy was generalized across roles at the user's
  request; keep the Pune behavior unless explicitly asked to change it.
- Local `contacts.csv`, `sent_log.jsonl`, and resumes reflect real usage and are
  private/ignored.
- CLI `check` exits non-zero on any `failed` row even though failed rows are
  retryable in the TUI.
- Dedupe is permanent for a given address until a `"sent"` line is removed from
  `sent_log.jsonl`.
- `resume` override cells are semicolon-separated, so paths containing `;` are not
  supported there.

## Where to look next

- Agent rules/current state: `AGENTS.md`
- Implementation contracts and extension guide: `docs/ARCHITECTURE.md`
- User setup/troubleshooting: `README.md`
