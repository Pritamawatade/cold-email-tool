"""Command line entry point: TUI by default, plus `check` and `preview`."""

from __future__ import annotations

import argparse
from collections.abc import Callable
from pathlib import Path

from rich.console import Console
from rich.table import Table
from rich.text import Text

from .config import ConfigError, load_config, resolve_path
from .contacts import append_contact, is_valid_email
from .mailer import display_path
from .sentlog import sent_emails
from .service import build_queue

STATUS_STYLES = {
    "ready": "bold green",
    "previewed": "bold cyan",
    "sending": "bold cyan",
    "sent": "dim",
    "failed": "bold red",
    "duplicate": "yellow",
    "error": "bold red",
}


def build_parser() -> argparse.ArgumentParser:
    config_help = "path to config.toml (default: ./config.toml)"
    # The subcommand copy uses SUPPRESS so `coldmail --config X check` keeps X
    # while `coldmail check --config X` also works.
    top_level = argparse.ArgumentParser(add_help=False)
    top_level.add_argument("-c", "--config", default="config.toml", help=config_help)
    under_command = argparse.ArgumentParser(add_help=False)
    under_command.add_argument("-c", "--config", dest="config", default=argparse.SUPPRESS, help=config_help)

    parser = argparse.ArgumentParser(
        prog="coldmail",
        description="Send tailored job-application emails from a CSV/TSV file, with resumes attached.",
        parents=[top_level],
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    sub.add_parser("tui", parents=[under_command], help="open the terminal UI (default when no command is given)")
    sub.add_parser("check", parents=[under_command], help="validate config, contacts, templates and resumes; print a report")
    preview = sub.add_parser(
        "preview", parents=[under_command], help="print one rendered email exactly as it would be sent"
    )
    group = preview.add_mutually_exclusive_group(required=True)
    group.add_argument("--index", type=int, help="contact number shown by `coldmail check`")
    group.add_argument("--email", help="recipient email address")
    sub.add_parser("add", parents=[under_command], help="interactively add a contact to the contacts CSV/TSV")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config_path = Path(args.config)
    if args.command in (None, "tui"):
        return run_tui(config_path)
    if args.command == "check":
        return cmd_check(config_path)
    if args.command == "preview":
        return cmd_preview(config_path, index=args.index, email=args.email)
    if args.command == "add":
        return cmd_add(config_path)
    return 0


def cmd_add(
    config_path: Path,
    *,
    console: Console | None = None,
    input_fn: Callable[[str], str] | None = None,
) -> int:
    console = console or Console()
    input_fn = input_fn or input
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        console.print(Text(str(exc), style="bold red"))
        return 2

    def ask(label: str) -> str:
        return input_fn(f"{label}: ").strip()

    try:
        while True:
            email = ask("Email")
            if is_valid_email(email):
                break
            console.print(Text("Enter a valid email address.", style="yellow"))

        known_roles = ", ".join(sorted(config.roles))
        while True:
            role_raw = ask(f"Role (configured roles: {known_roles}; blank uses software default)")
            role = config.role_for(role_raw)
            if role is not None:
                break
            console.print(Text("That role is not configured. Enter a role key or alias.", style="yellow"))

        name = ask("Recruiter name (optional)")
        company = ask("Company (optional)")
        location = ask("Location (optional)")

        while True:
            skills_raw = ask("Skills, up to 3 separated by ';' (optional)")
            skills = [skill.strip() for skill in skills_raw.split(";") if skill.strip()]
            if len(skills) > 3:
                console.print(Text("Enter no more than three skills, separated by semicolons.", style="yellow"))
                continue
            if not skills and not role.default_skills:
                console.print(Text("This role has no default skills; enter at least one skill.", style="yellow"))
                continue
            break

        job_link = ask("Job link (optional)")
        source = ask("Source, e.g. LinkedIn or X (optional)")
        while True:
            resume = ask("Resume override path(s), separated by ';' (optional)")
            if not resume:
                break
            try:
                resume_paths = [
                    resolve_path(config.base_dir, item.strip(), restrict_to_base=True)
                    for item in resume.split(";")
                    if item.strip()
                ]
            except ValueError as exc:
                console.print(Text(str(exc), style="yellow"))
                continue
            missing = [path for path in resume_paths if not path.is_file()]
            if missing:
                console.print(Text("Resume file not found: " + ", ".join(map(str, missing)), style="yellow"))
                continue
            break

        fields = {
            "email": email,
            "role": role_raw,
            "name": name,
            "company": company,
            "location": location,
            "skills": "; ".join(skills),
            "job_link": job_link,
            "source": source,
            "resume": resume,
        }
        console.print(Text("\nContact to add:", style="bold"))
        for label, value in (
            ("Email", email),
            ("Role", role_raw or "Software Developer (default)"),
            ("Name", name),
            ("Company", company),
            ("Location", location),
            ("Skills", "; ".join(skills) or f"role defaults: {', '.join(role.default_skills)}"),
            ("Job link", job_link),
            ("Source", source),
            ("Resume override", resume),
        ):
            console.print(Text(f"  {label}: {value or '—'}"))
        if ask("Save contact? [Y/n]").lower() not in ("", "y", "yes"):
            console.print("Cancelled; contacts file unchanged.")
            return 0
    except (EOFError, KeyboardInterrupt):
        console.print(Text("\nCancelled; contacts file unchanged.", style="yellow"))
        return 130

    try:
        append_contact(config.contacts_file, fields)
    except ValueError as exc:
        console.print(Text(f"Could not add contact: {exc}", style="bold red"))
        return 1
    console.print(Text(f"Added {email} to {display_path(config.contacts_file, config.base_dir)}.", style="green"))
    return 0


def run_tui(config_path: Path) -> int:
    console = Console()
    if not config_path.is_file():
        console.print(Text(f"Config file not found: {config_path}", style="bold red"))
        console.print("Copy the example first:  cp config.example.toml config.toml  — then edit it.")
        return 2
    from .tui import ColdMailApp  # imported lazily so `check` / `preview` start fast

    ColdMailApp(config_path).run()
    return 0


def cmd_check(config_path: Path, console: Console | None = None) -> int:
    console = console or Console()
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        console.print(Text(str(exc), style="bold red"))
        return 2
    queue = build_queue(config)
    console.print(Text(f"coldmail check — {config_path}", style="bold"))
    console.print()

    already_sent = len(sent_emails(config.sent_log))
    summary = Table.grid(padding=(0, 2))
    summary.add_column(style="bold")
    summary.add_column()
    summary.add_row("Config", Text(str(config.path)))
    summary.add_row(
        "Contacts",
        Text(f"{display_path(config.contacts_file, config.base_dir)}  ({len(queue.contacts)} row(s))"),
    )
    summary.add_row("Sender", Text(f"{config.from_name} <{config.from_email}>"))
    summary.add_row(
        "SMTP",
        Text(f"{config.smtp_host}:{config.smtp_port} ({config.smtp_security}) as {config.smtp_username}"),
    )
    summary.add_row(
        "Password",
        Text(f"from {config.password_source}") if config.smtp_password else Text("missing", style="red"),
    )
    summary.add_row(
        "Sent log",
        Text(f"{display_path(config.sent_log, config.base_dir)}  ({already_sent} address(es) already sent)"),
    )
    summary.add_row("Outbox", Text(display_path(config.outbox_dir, config.base_dir) + "/"))
    summary.add_row(
        "Live sending",
        Text("LOCKED (dry_run = true)", style="yellow") if config.dry_run else Text("ENABLED (dry_run = false)", style="red"),
    )
    summary.add_row("Pacing", Text(f"{config.delay_seconds:g}s between live emails"))
    console.print(summary)
    console.print()

    if config.roles:
        roles = Table(title="Roles", title_justify="left", header_style="bold")
        roles.add_column("Role")
        roles.add_column("Aliases")
        roles.add_column("Template")
        roles.add_column("Resumes")
        for role in config.roles.values():
            roles.add_row(
                Text(role.key),
                Text(", ".join(role.aliases) or "—"),
                Text(display_path(role.template, config.base_dir)),
                Text(", ".join(display_path(resume, config.base_dir) for resume in role.resumes)),
            )
        console.print(roles)
        console.print()

    if queue.problems:
        console.print(Text(f"Problems ({len(queue.problems)})", style="bold yellow"))
        for problem in queue.problems:
            console.print(Text(f"  ⚠ {problem}", style="yellow"))
        console.print()

    live_prereqs = config.live_problems(include_lock=False)
    if live_prereqs:
        console.print(Text("Before live sending:", style="bold yellow"))
        for problem in live_prereqs:
            console.print(Text(f"  • {problem}", style="yellow"))
        console.print()

    if queue.contacts:
        table = Table(title=f"Contacts ({len(queue.contacts)})", title_justify="left", header_style="bold")
        table.add_column("#", justify="right")
        table.add_column("Status")
        table.add_column("Name")
        table.add_column("Email")
        table.add_column("Role")
        table.add_column("Attachments")
        table.add_column("Notes")
        for contact in queue.contacts:
            attachments = ", ".join(path.name for path in contact.rendered.attachments) if contact.rendered else "—"
            notes: list[str] = []
            if contact.status_detail:
                notes.append(contact.status_detail)
            notes.extend(f"⚠ {warning}" for warning in contact.warnings)
            table.add_row(
                Text(str(contact.index)),
                Text(contact.status, style=STATUS_STYLES.get(contact.status, "")),
                Text(contact.display_name),
                Text(contact.email),
                Text(contact.role_key or contact.role_raw or "—"),
                Text(attachments),
                Text("\n".join(notes) or "—"),
            )
        console.print(table)
        console.print()

    counts = queue.counts()
    counts_line = "  ·  ".join(f"{name}: {count}" for name, count in counts.items() if count)
    console.print(Text(f"Summary: {counts_line or 'no contacts'}", style="bold"))
    has_errors = bool(queue.problems) or counts.get("error", 0) > 0 or counts.get("failed", 0) > 0
    if has_errors:
        console.print(Text("Some rows cannot be sent until the problems above are fixed.", style="red"))
        return 1
    console.print(Text("All good. Run `coldmail` to open the TUI.", style="green"))
    return 0


def cmd_preview(
    config_path: Path,
    *,
    index: int | None,
    email: str | None,
    console: Console | None = None,
) -> int:
    console = console or Console()
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        console.print(Text(str(exc), style="bold red"))
        return 2
    queue = build_queue(config)

    contact = None
    if index is not None:
        for candidate in queue.contacts:
            if candidate.index == index:
                contact = candidate
                break
    else:
        wanted = (email or "").strip().lower()
        for candidate in queue.contacts:
            if candidate.email.lower() == wanted:
                contact = candidate
                break
    if contact is None:
        target = f"index {index}" if index is not None else f"email {email}"
        console.print(Text(f"No contact found for {target}.", style="bold red"))
        return 1

    header = Text()
    header.append(f"#{contact.index}  {contact.display_name} <{contact.email}>\n", style="bold")
    header.append("Status: ")
    header.append(contact.status, style=STATUS_STYLES.get(contact.status, ""))
    if contact.status_detail:
        header.append(f" — {contact.status_detail}")
    header.append("\n")
    for warning in contact.warnings:
        header.append(f"⚠ {warning}\n", style="yellow")

    rendered = contact.rendered
    if rendered is None:
        console.print(header)
        console.print(Text("\nThis row cannot be rendered until the problem above is fixed.", style="red"))
        return 1

    header.append("\n")
    header.append("From:    ", style="bold")
    header.append(f"{config.from_name} <{config.from_email}>\n")
    header.append("To:      ", style="bold")
    header.append(f"{rendered.to_name} <{rendered.to_email}>\n" if rendered.to_name else f"{rendered.to_email}\n")
    header.append("Subject: ", style="bold")
    header.append(rendered.subject + "\n")
    header.append("Attach:  ", style="bold")
    header.append(", ".join(f"{path.name} ({display_path(path, config.base_dir)})" for path in rendered.attachments) + "\n")
    if rendered.template is not None:
        header.append("Template:", style="bold")
        header.append(f" {display_path(rendered.template, config.base_dir)}\n")
    console.print(header)
    console.print(Text("─" * 60, style="dim"))
    console.print(Text(rendered.body.rstrip("\n")))
    return 0
