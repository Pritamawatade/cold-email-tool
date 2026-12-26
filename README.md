# coldmail

A personal cold-email tool for job applications. Keep your contacts in one CSV/TSV file, one shared plain-text email template, and one resume per role. `coldmail` renders each email with the right name, company, role, location, skills and resume attached, shows you everything in a terminal UI, and sends the whole batch through your Gmail account — carefully, with confirmation, pacing and a sent log so you never email the same person twice.

![coldmail TUI](docs/screenshot.png)

It is free, runs entirely on your machine, uses only the Python standard library plus [Textual](https://textual.textualize.io/) for the UI, and has no tracking pixels, no external services and no analytics.

---

## Features

- **Contacts from CSV or TSV** — `email` and the `role` header are required; `name`, `company`, `location` and any extra columns are available in templates. A blank role defaults to the software-engineering role when configured.
- **One shared email template** — all configured roles use the same plain-text template; role-specific default skills and resumes remain mapped separately.
- **Per-contact skills** — enter up to three technologies in the optional `skills` CSV column, separated by semicolons. When blank, coldmail uses that role's configured defaults.
- **Right resume per role** — the software engineer resume for MERN/AI/Python/general software roles, the Java developer resume for Java roles, the tester resume for SAP/Worksoft Certify, the automation resume for Selenium/Playwright, plus SRE, .NET and network resumes. All mapped in the config, with an optional per-row `resume` override (single file or several separated by `;`).
- **Preview everything first** — a two-pane TUI: contact queue on the left, fully rendered email (To, Subject, body, attachments) on the right.
- **Dry run** — writes the exact messages that would be sent as `.eml` files in `outbox/`, touching neither SMTP nor the sent log. Open them in any mail client to check.
- **Safe live sending**
  - Live sending is **locked by default** (`dry_run = true` in the config) until you turn the lock off.
  - Every batch requires confirmation; the live-send dialog defaults to **Cancel**, lists the recipients, sender, SMTP server and pacing, and reminds you emails cannot be unsent.
  - Pacing between sends (default 20s) and a **Cancel** button that stops after the current step.
  - **Sent log** (`sent_log.jsonl`) — addresses already emailed are skipped automatically, even if they reappear in the contacts file. Failed sends are logged and stay selected for retry.
  - Per-recipient failures don't stop the batch; a login/connection failure stops it immediately with a clear message and leaves the rest selected.
- **Validation** — `coldmail check` and the TUI flag unknown roles, missing resumes, broken templates, missing placeholders, invalid/duplicate emails and missing SMTP settings before anything is sent.
- **CLI helpers** — `coldmail add` interactively saves a contact, `coldmail check`, and `coldmail preview --index N` / `--email addr`.

---

## Requirements

- Python **3.11+** and [uv](https://docs.astral.sh/uv/) (recommended; `pip` works too).
- For **live** sending only: a **Gmail account with 2-Step Verification** and a **Google App Password**.
- Dry runs, previews and `check` work offline with no account at all.

---

## Quick start

Run these from the project folder:

```bash
# 1. Install dependencies into .venv (creates uv.lock on first run)
uv sync

# 2. Create your private files (all of these are gitignored)
cp config.example.toml config.toml
cp contacts.example.csv contacts.csv

# 3. Put your resumes where config.toml expects them
#    resumes/pritam_awatade_software_engineer.pdf
#    resumes/pritam_awatade_software_tester.pdf
#    resumes/pritam_awatade_automation_engineer.pdf
#    resumes/pritam_awatade_dotNet_developer.pdf
#    resumes/pritam_awatade_network_engineer.pdf
#    resumes/pritam_awatade_SRE.pdf

# 4. Edit config.toml (your name, email, SMTP settings, roles)
#    Edit contacts.csv (recipients)
#    Edit templates/mern.txt (the shared email wording)

# 5. Validate everything and read the report
uv run coldmail check

# 6. Open the TUI
uv run coldmail
```

`uv run coldmail` works from the folder containing `config.toml`. Elsewhere, point at it explicitly: `uv run coldmail --config /path/to/config.toml` (with `uv run --project /path/to/cold-email`), or install the command with `uv tool install --editable .` and then run `coldmail` from anywhere.

If you prefer plain pip: `python -m venv .venv && . .venv/bin/activate && pip install -e . && coldmail check`.

---

## Setting up Gmail (for live sending)

1. Enable **2-Step Verification** on your Google account: <https://myaccount.google.com/security>.
2. Create an **App Password** at <https://myaccount.google.com/apppasswords> (choose "Mail" / "Other"). Google shows a 16-character password like `abcd efgh ijkl mnop`.
3. Give it to coldmail — either as an environment variable (recommended):

   ```bash
   export COLDMAIL_SMTP_PASSWORD="abcd efgh ijkl mnop"
   ```

   or in `config.toml` (gitignored) under `[smtp]`:

   ```toml
   password = "abcd efgh ijkl mnop"
   ```

   The environment variable wins if both are set.

4. Make sure `[smtp] username`, `[sender] email` and `[smtp] host/port/security` are correct. Defaults are already Gmail's: `smtp.gmail.com`, port `465`, `security = "ssl"`, username defaults to `[sender] email`.

Your **normal Google password will not work** — that's what App Passwords are for. If login fails, coldmail tells you exactly this.

> **Gmail limits:** a free Gmail account can send to roughly 500 recipients per day (Google Workspace about 2,000). Use the preview/dry run, keep batches modest, and send yourself a test first. Cold outreach from a brand-new Gmail account can be throttled or land in spam — see [Deliverability tips](#deliverability--safety-tips).

---

## Contacts file

A CSV (or TSV/`.tab`, or semicolon-separated) file with a header row. Example (`contacts.example.csv`):

```csv
email,name,company,role,location,skills
hr@acme.example,Priya Sharma,Acme Corp,MERN,Bengaluru,React; TypeScript
careers@nova.example,Rahul Verma,Nova Labs,AI,Remote,
hiring@bright.example,Meera Nair,"Bright, Inc.",Python Engineer,Pune,Python; FastAPI
qa@enterprise.example,Sana Kulkarni,Enterprise Apps,SAP Tester,Pune,
automation@selenium.example,Arjun Rao,Selenium Labs,Playwright,Remote,
sre@cloud.example,Karan Mehta,CloudScale,Site Reliability Engineer,Bengaluru,
dotnet@product.example,Vikram Shah,ProductSoft,.NET Developer,Pune,
```

| Column | Required | Purpose |
| --- | --- | --- |
| `email` | ✅ | Recipient address. Must look like an email address. Duplicates (case-insensitive) after the first row are marked `duplicate` and skipped. |
| `role` | ✅ header; row may be blank | Selects the template and resume. Matched case-insensitively against `[roles.<key>]` and its `aliases`. A blank role uses `[roles.software]` when configured. Common generic titles such as frontend/backend developer, web developer, MERN stack developer, Node developer, and React developer fall back to the software role unless explicitly mapped. Also available as `{{role}}`. |
| `name` | recommended | Used for `{{name}}`, the `To:` display name, and the dry-run file name. |
| `company` | recommended | Used for `{{company}}`. |
| `location` | recommended | Used for `{{location}}`. |
| `skills` | optional | Up to three semicolon-separated technologies for this contact, e.g. `React; TypeScript; Next.js`. If blank or omitted, the role's `default_skills` are used. |
| `resume` | optional | Overrides the role's resume list for this row. Relative to the config file's folder; separate multiple files with `;`, e.g. `resumes/pritam_awatade_software_engineer.pdf; resumes/portfolio.pdf`. |
| anything else | optional | Any other column (e.g. `job_link`, `job_title`, `source`) becomes a placeholder `{{column_name}}`. |

Details:

- Header names are normalised: lower-cased, spaces/hyphens → underscores (`Job Link` → `job_link`). A duplicate header column is ignored with a warning.
- Fully blank rows are skipped; cells are trimmed. Extra columns in the header are fine even if no template uses them.
- Rows with a missing/invalid email are shown as `error` rows in the TUI, but never block the other rows. A blank role uses the configured `software` role; if no `[roles.software]` exists, that row is an error.
- For safety, a per-row `resume` override must resolve **inside the project folder** (the folder containing `config.toml`); absolute paths or `../` paths outside it are rejected as row errors.
- Attachments are limited to 25 MB total per email (checked before anything is sent or written to the outbox).
- Files are read as UTF-8 (a BOM is fine). Quoted fields with commas and Unicode names work.

### Resume mapping

The example config maps the resume files in `resumes/` to role families, so the right variant is attached automatically:

| Role keys / aliases | Template | Resume |
| --- | --- | --- |
| `mern`, `ai`, `python`, `software` — MERN, full stack, React, Node, AI/ML, GenAI, Python, backend, general developer, SDE | `mern.txt` | `pritam_awatade_software_engineer.pdf` |
| `java` — Java, Java Developer, Java Engineer | `mern.txt` | `pritam_awatade_java_developer.pdf` |
| `tester` — SAP, SAP Tester, Worksoft, Worksoft Certify, QA, manual/functional testing | `mern.txt` | `pritam_awatade_software_tester.pdf` |
| `automation` — Selenium, Playwright, test automation, QA automation, SDET | `mern.txt` | `pritam_awatade_automation_engineer.pdf` |
| `sre` — SRE, site reliability engineer, DevOps, production support, observability | `mern.txt` | `pritam_awatade_SRE.pdf` |
| `dotnet` — .NET, C#, ASP.NET, dot net developer | `mern.txt` | `pritam_awatade_dotNet_developer.pdf` |
| `network` — network engineer, networking, CCNA, NMS | `mern.txt` | `pritam_awatade_network_engineer.pdf` |

Each role also has a `default_skills` list in `config.toml`; the shared template uses those when the row's `skills` cell is blank. The built-in defaults are taken from the existing role-specific template highlights. To change a role's defaults, edit its `default_skills = [...]` line. To attach a different resume, edit `resumes = [...]`; a row can still override it with `resume`.

---

## Templates

The example configuration points every role to the shared `templates/mern.txt` (the path is configurable). It is a UTF-8 text file:

```text
Subject: Application for {{role}} at {{company|your company}} in {{location|your area}}

Hi {{name|there}},

I came across the opening for {{role}} at {{company|your company}} in {{location|your area}} and would like to apply.

I'm {{sender_name}}, currently working at IBM with 1+ years of experience.
My work has involved {{skills}}.

I am serving my notice period and can join within 1 week.
I solved more than 400 DSA questions, built and deployed 2 AI projects, and
have had 10k+ site visits.

Proof of work: https://pritam.tech/

I attached my resume for your reference. I'd welcome a quick chat about how I
can contribute to {{company|your company}}.

Best regards,
{{sender_name}}
{{sender_email}}
{{sender_phone}}
```

Rules:

- The **first non-empty line must be `Subject: ...`** (case-insensitive). Everything after it is the plain-text body. Plain text is intentional: it's what cold outreach should be.
- **Job titles** — `{{role}}` expands shorthand in the subject and body. For example, `dotnet` becomes “.NET Developer”, `software` becomes “Software Developer” and `react` becomes “React Developer”. A specific title such as “Software Engineer” keeps its wording.
- **Placeholders:** `{{name}}`, `{{company}}`, `{{role}}`, `{{location}}`, `{{skills}}`, any contact column, and sender fields:
  - `{{sender_name}}` and `{{sender_email}}` from `[sender]`.
  - Every other key in `[sender]` becomes `{{sender_<key>}}` (e.g. `phone` → `{{sender_phone}}`, `github` → `{{sender_github}}`).
  - Keys are case-insensitive and spaces inside the braces are fine: `{{ Name }}`.
- **Fallbacks:** `{{company|your company}}` uses the fallback when the value is missing *or* empty. `{{job_link|}}` is an explicit blank fallback. A fallback containing a comma or other characters is fine (it may not contain `{` or `}`).
- **Missing value, no fallback:** if the column doesn't exist at all and isn't a sender field or computed field (`skills`), the row is marked `error`; the template preflight also lists the missing column in the problem bar. `skills` comes from the contact row or the role's defaults.
- **Header safety:** newlines in values are collapsed to spaces in the Subject and display names, so a stray newline in the CSV can't inject headers.
- Sender placeholders only exist when the key is present and non-empty in `[sender]`; give them a fallback if they're optional.

The repo also retains role-specific template samples (`ai.txt`, `python.txt`, `software.txt`, `tester.txt`, `automation.txt`, `sre.txt`, `dotnet.txt`, `network.txt`). They are not used by the example config; point a role at one if you want to customize its wording instead of using the shared template.

### Adding or renaming a role

1. Create `templates/data.txt` (first line `Subject: ...`, placeholders in the body).
2. Put the resume at `resumes/pritam_awatade_data_engineer.pdf`.
3. Add a block to `config.toml`:

   ```toml
   [roles.data]
   template = "templates/data.txt"
   resumes = ["resumes/pritam_awatade_data_engineer.pdf"]
   default_skills = ["SQL", "Python", "dbt"]
   aliases = ["data engineer", "data analyst", "data scientist"]
   ```

4. Use any of `data`, `Data`, `data engineer`, `Data Analyst` in the CSV's `role` column.

Role names and aliases are case-insensitive; an alias used by two roles is reported as a config problem. Contacts with an unknown role are errors and list the configured roles.

---

## Configuration (`config.toml`)

Copy `config.example.toml` → `config.toml` and edit. `config.toml` is gitignored. All relative paths are resolved against the folder containing `config.toml`.

```toml
[paths]
contacts = "contacts.csv"       # CSV/TSV with one row per recipient
sent_log = "sent_log.jsonl"     # append-only record of send attempts
outbox = "outbox"               # dry-run .eml files are written here

[smtp]
host = "smtp.gmail.com"
port = 465                      # defaults: 465 for ssl, 587 for starttls, 25 for none
security = "ssl"                # "ssl" | "starttls" | "none"
username = "you@gmail.com"      # defaults to [sender] email
# password = "abcd efgh ijkl mnop"   # or export COLDMAIL_SMTP_PASSWORD=...

[sender]
name = "Your Name"
email = "you@gmail.com"
phone = "+91 90000 00000"       # optional -> {{sender_phone}}
github = "https://github.com/you"  # optional -> {{sender_github}}

[sending]
delay_seconds = 20              # pause between live sends (dry runs have no delay)
smtp_timeout = 30               # SMTP connection timeout in seconds
dry_run = true                  # true = live sending locked (safety lock)

[roles.mern]
template = "templates/mern.txt"
resumes = ["resumes/pritam_awatade_software_engineer.pdf"]
aliases = ["full stack", "mern stack", "react"]

[roles.tester]
template = "templates/tester.txt"
resumes = ["resumes/pritam_awatade_software_tester.pdf"]
aliases = ["sap", "worksoft certify", "qa"]
```

The full set of ten role blocks (software, Java, tester, automation, SRE, .NET, network, MERN, AI, Python) lives in `config.example.toml`.

| Key | Default | Notes |
| --- | --- | --- |
| `[paths] contacts` | `contacts.csv` | Contacts file. Missing file is reported as a problem. |
| `[paths] sent_log` | `sent_log.jsonl` | Created on the first live send. |
| `[paths] outbox` | `outbox` | Created on the first dry run. |
| `[smtp] host` | — | Required for live sending. |
| `[smtp] port` | by `security` | 465 / 587 / 25 for ssl / starttls / none. |
| `[smtp] security` | `ssl` | `ssl` uses `SMTP_SSL`; `starttls` upgrades a plain connection; `none` is plain SMTP. |
| `[smtp] username` | `[sender] email` | Account used to log in. |
| `[smtp] password` | — | App Password. Overridden by `COLDMAIL_SMTP_PASSWORD`. Prefer the env var. |
| `[sender] name` | — | Display name in `From:` and `{{sender_name}}`. |
| `[sender] email` | — | `From:` address and `{{sender_email}}`. Keep it the same as the Gmail account (or a verified "Send mail as" alias). |
| `[sender] <key>` | — | Any extra key becomes `{{sender_<key>}}`. Non-string values are ignored. |
| `[sending] delay_seconds` | `20` | Seconds between live sends (not after the last one). `0` disables pacing. |
| `[sending] smtp_timeout` | `30` | SMTP connection timeout in seconds; must be finite and greater than zero. |
| `[sending] dry_run` | `true` | **Safety lock**: while `true`, the TUI's "Send live" explains how to unlock and refuses to send. Dry run always works. |
| `[roles.<key>] template` | — | Path to the template file. |
| `[roles.<key>] resumes` | — | One or more resume files attached to every contact of this role (unless the row's `resume` column overrides it). |
| `[roles.<key>] aliases` | `[]` | Extra case-insensitive names accepted in the CSV's `role` column. |

Config values are validated: wrong types, invalid security mode/port, missing role sections or aliases shared by two roles become problems listed by `coldmail check` and in the TUI's yellow problem bar. When something is invalid, sensible safe defaults are used (`ssl`, port 465, `dry_run = true`, 20s delay, 30s SMTP timeout).

### Unlocking live sending

1. Set `dry_run = false` under `[sending]` in `config.toml`.
2. Make sure `COLDMAIL_SMTP_PASSWORD` (or `[smtp] password`) is set.
3. Press `r` in the TUI (or restart it). The top bar changes from `LIVE LOCKED` (yellow) to `LIVE ENABLED` (red).
4. **Send yourself a test first:** add a row with your own address, a real role and your resume, dry-run it, open the `.eml`, then send it live and check your inbox.

---

## Using the TUI

```
uv run coldmail                  # uses ./config.toml
uv run coldmail -c other.toml    # or: uv run coldmail check -c other.toml
```

Layout — a dark, keyboard-first mission console:

- **Top bar** — coldmail wordmark, sender, contacts file, and the live-send state (`LIVE LOCKED` amber / `LIVE ENABLED` rose) with the current `dry_run` value.
- **Problem bar** (when needed, amber) — first problem and how many more there are; details are in `coldmail check` or in the right pane when there are no rows.
- **Queue panel** — the contact queue with an at-a-glance summary and columns `SEL` (✓ selected / · not selected), `#` (contact number), `STATUS`, `NAME`, `EMAIL`, `ROLE`. Use ↑/↓ or `j`/`k` to move; the highlighted row is previewed on the right. The table tightens cell spacing on narrower terminals so all columns fit at about 120 columns; below that it scrolls horizontally.
- **Action dock** — `Dry run (n)`, `Send live (n)`, `Reload`, `Quit` (mouse-clickable; they never steal keyboard focus from the table).
- **Preview panel** — header with contact position and role, then the selected contact's status, warnings, recipient, role, template, attachments, and the rendered Subject + body exactly as it will be sent. For error rows it shows the reason and the raw row.
- **Status bar** — colored selection, sent, previewed, failed, error and duplicate counts.
- **Command bar** — always-visible keycaps for every shortcut; press `?` for the full keyboard guide.

### Keys

| Key | Action |
| --- | --- |
| `↑` / `↓` or `k` / `j` | Move through contacts (updates the preview). |
| `Home` / `End`, `PgUp` / `PgDn` | Jump to the first/last contact or move a page. |
| `Space` / `Enter` / `x` | Toggle selection of the highlighted row (ignored for `sent`, `duplicate`, `error` rows). |
| `a` | Select all eligible rows (`ready`, `previewed`, `failed`). |
| `n` | Deselect all. |
| `d` | **Dry run** the selected rows: confirm → `.eml` files written to `outbox/`. Nothing is sent. |
| `s` | **Send live** the selected rows: confirm (`y` or click) → throttled live send. |
| `r` | Reload config, contacts, templates and the sent log from disk (keeps your cursor where possible). |
| `?` | Open/close the keyboard shortcut guide. |
| `Ctrl+P` | Open Textual's command palette. |
| `q` | Quit. |

Inside dialogs: `y` confirms, `Esc` / `n` / `q` cancel (in the live-send dialog focus starts on **Cancel**, so a stray Enter cancels). While a batch is running, keys are ignored; use the **Cancel** button to stop after the current step, then **Close** to dismiss the summary. `Enter` activates the focused button; `Esc` / `q` / `?` close the help guide and `Esc` / `q` close info dialogs.

### Row statuses

| Status | Meaning | Selectable? |
| --- | --- | --- |
| `ready` | Valid, rendered, waiting to be sent. | ✅ |
| `previewed` | A dry run wrote its `.eml`; still valid and not sent. | ✅ |
| `failed` | A live attempt failed for this recipient (reason shown in preview and log). Retry by sending again. | ✅ |
| `sent` | Already emailed successfully according to the sent log (skipped to avoid duplicates). | ❌ |
| `duplicate` | Same email address appeared earlier in the contacts file. | ❌ |
| `error` | Cannot be rendered/sent: invalid email, missing default for a blank role, unknown role, missing resume, broken template, unresolved placeholder, missing sender field. Reason is in preview / `check`. | ❌ |

### What happens during a live batch

1. **Confirm dialog** lists sender, SMTP server, pacing, total waiting time and up to 8 recipients. `y` (or clicking *Send live now*) starts; `Esc` cancels with nothing sent.
2. One SMTP connection is opened and reused. Login/connection errors stop the batch before anything is sent (or at the point they occur) with a clear explanation; unattempted rows stay selected.
3. For each selected contact: the message is built (fresh `Message-ID`, `Date`, attachments), sent, and recorded in the sent log. Between sends coldmail waits `delay_seconds` (the wait is interruptible by **Cancel**).
4. A per-recipient error (rejected address, etc.) is logged with `status: "failed"`, the batch continues, and that row becomes `failed` and stays selected so you can retry just it.
5. If the connection drops mid-send, coldmail reconnects once and retries that message before giving up on it.
6. A progress dialog shows each step, a progress bar, **Cancel** and, at the end, a summary (sent / failed / previewed / stopped / cancelled). Nothing is ever sent twice by the tool: after a successful send the row becomes `sent` and is not selectable.

---

## Dry run, outbox and sent log

**Dry run** writes one `.eml` per selected contact into `outbox/` (named `001_priya-sharma.eml`, …). Each file is the complete MIME message — headers, plain-text body and base64-encoded attachments — so you can open it in Thunderbird, Apple Mail, `mutt`, etc. and inspect exactly what would go out. Dry runs never connect to SMTP, never change the sent log, and have no delay.

**Sent log** (`sent_log.jsonl`, one JSON object per line, append-only):

```json
{"timestamp":"2026-12-15T10:02:11+00:00","email":"hr@acme.example","role":"mern","subject":"Application for MERN role at Acme Corp","status":"sent","message_id":"<...@mail.gmail.com>","attachments":["mern.pdf"]}
{"timestamp":"2026-12-15T10:03:05+00:00","email":"bad@acme.example","role":"ai","subject":"...","status":"failed","error":"SMTPRecipientsRefused: ...","message_id":"<...>"}
```

- Only entries with `"status": "sent"` block a future send (case-insensitive email match). `failed` entries are for your records and do **not** block a retry.
- To deliberately re-send to someone who is marked `sent`, delete their `"sent"` line(s) from `sent_log.jsonl` (or remove the file) and press `r`. The email is still in the contacts file.
- If the process is killed right after an email went out but before the log line was written, that one address could be attempted again — check the log if a run was interrupted mid-send.
- The log contains no email bodies, only metadata.

---

## CLI commands

```
coldmail [--config PATH] [tui]          Open the TUI (default)
coldmail [--config PATH] check          Validate and print a report; exit 0 = no problems, 1 = problems/row errors, 2 = config missing/invalid
coldmail [--config PATH] preview --index N
coldmail [--config PATH] preview --email someone@example.com
coldmail [--config PATH] add
```

- `--config/-c` works before or after the command (`coldmail -c x.toml check` or `coldmail check -c x.toml`), default `./config.toml`.
- `check` prints a summary (paths, sender, SMTP, password source, sent log, live lock, pacing), the roles table, problems, things missing before live sending, a contacts table with statuses/attachments/notes, and counts. Missing password and the dry-run lock are reported as warnings, not errors.
- `preview` prints headers (From/To/Subject/Attachments/Template) and the rendered body for one contact; it exits 1 if the contact doesn't exist or cannot be rendered (printing the reason).
- `add` asks for the contact's email, then shows configured roles in an inline arrow-key selector (no separate full-screen prompt). It pre-fills editable name and company fields from the email address (name from the address's local part; company from a non-public email domain; common providers such as Gmail leave company blank), followed by a location selector for Pune, Bangalore, Hyderabad, Noida, Delhi, a custom city, or a blank location, then up to three semicolon-separated skills. Review the summary and confirm to save. Blank skills use role defaults. It rejects invalid emails, duplicate addresses, and more than three skills. It creates a new contacts file when needed, adds missing standard columns while preserving existing rows/custom columns, and writes changes atomically.
- `python -m coldmail ...` works identically to `coldmail ...`.

To add a contact interactively, run:

```bash
uv run coldmail add
```

Or specify the config file with `uv run coldmail add --config /path/to/config.toml`.

---

## Deliverability & safety tips

- **Test on yourself first.** Add a row with your own email, dry-run it, open the `.eml` in a mail client, then send it live and confirm it arrives (check spam too).
- **Keep batches small while you start** (5–20), watch bounce/rejection errors, and stay well under Gmail's daily limits.
- **Write real, specific templates.** Recruiters delete generic blasts. Reference the company and role, keep it under ~200 words, attach only the relevant resume.
- **Pace sends** (the default 20s is reasonable) — don't set `delay_seconds = 0` for big batches.
- **Plain text only.** coldmail sends no HTML, no tracking pixels, no link shorteners — all good for inbox placement.
- **Don't email the same person twice.** The sent log handles this; duplicates within a file are skipped too.
- **Check addresses you scrape.** `coldmail check` catches obvious syntax errors but cannot know if an address exists; hard bounces hurt your sender reputation.
- **Personal data stays local.** `config.toml` (contains your SMTP password if you put it there), `contacts.csv`, `sent_log.jsonl`, `outbox/` and your resumes are all gitignored. Never commit them; never put your real resume or contact list in the example files.
- Gmail may rewrite the `From:` header if `[sender] email` differs from the logged-in account. Keep them the same unless you've added a verified "Send mail as" alias.

---

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `Config file not found` | `cp config.example.toml config.toml`, or pass `--config PATH`. |
| `Config file ... is not valid TOML` | Fix the syntax error reported by the message; `coldmail check` shows the same. |
| `SMTP login failed ... use a 16-character App Password` | Use an App Password (requires 2-Step Verification), check `[smtp] username` is your full Gmail address, and make sure the password is current. A normal Google password will not work. |
| `Live sending is locked: set dry_run = false ...` | Live sending is disabled by the safety lock. Set `dry_run = false` in `config.toml`, ensure the password is available, then press `r`. |
| `SMTP password is missing` | `export COLDMAIL_SMTP_PASSWORD="..."` or set `[smtp] password` in `config.toml`. |
| `Could not connect to host:port` | Check network/VPN/firewall and `host`/`port`/`security`. Gmail: `smtp.gmail.com`, `465`, `ssl`. |
| `role 'X' is unknown` / `unknown role 'X'` | Add a matching `[roles.<key>]` or an alias in `config.toml`. |
| `resume file not found: ...` | Put the file there or fix the path (relative to the config's folder) / the row's `resume` override. The example config expects `resumes/pritam_awatade_software_engineer.pdf`, `resumes/pritam_awatade_java_developer.pdf`, `..._software_tester.pdf`, `..._automation_engineer.pdf`, `..._dotNet_developer.pdf`, `..._network_engineer.pdf` and `..._SRE.pdf`. |
| `template uses {{job_link}} but no value is available` | Add the column to the contacts file, set the value in `[sender]`, or use a fallback: `{{job_link|https://...}}`. |
| `attachments total ... over the 25 MB limit` | The resume (or all files together) is too large. Use a smaller PDF, or attach a link instead. |
| `the first non-empty line must be 'Subject: ...'` | Fix the template: its first non-empty line must start with `Subject:`. |
| A placeholder shows blank + yellow warning | That cell is empty and the template has no fallback → add the value or write `{{company|your company}}`. |
| Row shows `sent` but nothing arrived | Check spam and the Gmail "Sent" folder. `coldmail check` shows how many addresses are recorded as sent; the per-address details are in `sent_log.jsonl` (delete a `"sent"` line to allow re-sending). |
| TUI columns or preview look cramped | Make the terminal window wider (≈120×32 or more is comfortable; the layout needs at least ~100 columns, and the queue scrolls horizontally below ~120). |

---

## Development

```bash
uv sync              # install runtime + dev dependencies into .venv
uv run pytest        # 90+ tests: core library, SMTP fake, CLI, TUI via Textual's headless pilot
uv run coldmail check -c config.example.toml   # (after creating contacts.csv/resumes) sanity check
```

Project layout:

```
coldmail/
  config.py      # load + validate config.toml, role matching, live prerequisites
  contacts.py    # CSV/TSV parsing, header normalisation, row structure errors
  templates.py   # Subject/body parsing, placeholder + fallback rendering, header sanitising
  sentlog.py     # append-only JSONL sent log, dedupe lookup
  mailer.py      # MIME message building, .eml writer, SMTP sender (ssl/starttls/none)
  service.py     # build_queue() validation/rendering + run_batch() (dry run / live, retries, cancel)
  tui.py         # Textual app: queue table, preview pane, confirm/info/progress modals
  app.tcss       # TUI stylesheet
  cli.py         # `coldmail [tui|check|preview]`
templates/       # sample email templates (mern, ai, python, software, tester, automation, sre, dotnet, network)
resumes/         # your resumes live here (gitignored except .gitkeep)
config.example.toml
contacts.example.csv
tests/           # pytest suite (unit + fake-SMTP batch tests + TUI/CLI tests)
docs/            # screenshot, ARCHITECTURE.md (internals contract), CONVERSATION_SUMMARY.md (history)
```

Agent guidance: read `AGENTS.md` and `docs/ARCHITECTURE.md` before changing code; `AGENTS.md` lists hard rules, commands, current state, and common tasks.

Design notes:

- The core (`config`, `contacts`, `templates`, `sentlog`, `mailer`, `service`) has no Textual imports and is fully testable headlessly; the TUI only orchestrates it. `run_batch` is synchronous and reports progress through a callback, with a `threading.Event` for cancellation; the TUI runs it on a worker thread and marshals updates back to the UI thread.
- Live SMTP is covered in tests by patching `smtplib.SMTP`/`SMTP_SSL` with an in-memory fake (success, per-recipient rejection, auth failure, connect failure, disconnect + reconnect, cancel during delay, mid-batch failures).
- TUI tests drive the real app headlessly (`App.run_test` + pilot): keyboard navigation, selection, confirmation defaults, dry-run files, live send, retries, cancel, fatal errors, reload and broken-config states.
