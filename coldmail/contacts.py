"""Load and structurally validate the contacts CSV/TSV file."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .templates import RenderedEmail

REQUIRED_COLUMNS = ("email", "role")
EMAIL_RE = re.compile(
    r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    r"(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$"
)


def normalize_header(name: str) -> str:
    return re.sub(r"[\s\-]+", "_", name.strip().lower()).strip("_")


def is_valid_email(value: str) -> bool:
    if not isinstance(value, str) or not value or len(value) > 254:
        return False
    if not EMAIL_RE.match(value):
        return False
    local = value.partition("@")[0]
    if len(local) > 64 or local.startswith(".") or local.endswith(".") or ".." in local:
        return False
    return True


@dataclass
class Contact:
    index: int
    row_number: int
    email: str
    name: str
    role_raw: str
    company: str
    location: str
    fields: dict[str, str] = field(default_factory=dict)
    resume_override: tuple[str, ...] = ()
    # Filled in by service.build_queue and updated at runtime:
    role_key: str = ""
    status: str = "ready"  # ready | previewed | failed | sent | duplicate | error
    status_detail: str = ""
    warnings: tuple[str, ...] = ()
    rendered: RenderedEmail | None = None
    selected: bool = True

    @property
    def selectable(self) -> bool:
        return self.status in ("ready", "previewed", "failed")

    @property
    def display_name(self) -> str:
        return self.name or self.email


@dataclass
class ContactFile:
    path: Path
    headers: list[str]
    contacts: list[Contact]
    problems: list[str]
    delimiter: str = ","


def _detect_delimiter(path: Path, sample: str) -> str:
    if path.suffix.lower() in (".tsv", ".tab"):
        return "\t"
    try:
        return csv.Sniffer().sniff(sample, delimiters=",;\t").delimiter
    except csv.Error:
        return ","


def load_contacts(path: Path) -> ContactFile:
    if not path.is_file():
        return ContactFile(path, [], [], [f"Contacts file not found: {path}"])
    try:
        text = path.read_text(encoding="utf-8-sig")
    except UnicodeDecodeError as exc:
        return ContactFile(path, [], [], [f"Contacts file is not valid UTF-8 {path}: {exc}"])
    except OSError as exc:
        return ContactFile(path, [], [], [f"Cannot read contacts file {path}: {exc}"])

    delimiter = _detect_delimiter(path, text[:8192])
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    rows: list[tuple[int, list[str]]] = []
    try:
        for row in reader:
            if not any(cell.strip() for cell in row):
                continue
            rows.append((reader.line_num, row))
    except csv.Error as exc:
        return ContactFile(path, [], [], [f"Cannot parse contacts file {path}: {exc}"], delimiter)
    if not rows:
        return ContactFile(path, [], [], [f"Contacts file is empty: {path}"], delimiter)

    problems: list[str] = []
    _, raw_headers = rows[0]
    column_names: list[str | None] = []
    headers: list[str] = []
    for raw in raw_headers:
        name = normalize_header(raw)
        if not name:
            column_names.append(None)
            continue
        if name in headers:
            problems.append(f"Duplicate column '{name}' in the contacts file — the later column is ignored")
            column_names.append(None)
            continue
        headers.append(name)
        column_names.append(name)

    missing = [column for column in REQUIRED_COLUMNS if column not in headers]
    if missing:
        problems.append(
            f"Contacts file is missing required column(s): {', '.join(missing)} "
            f"(found: {', '.join(headers) or 'none'}). Required columns: {', '.join(REQUIRED_COLUMNS)}."
        )
        return ContactFile(path, headers, [], problems, delimiter)

    contacts: list[Contact] = []
    for position, (row_number, row) in enumerate(rows[1:], start=1):
        values = [cell.strip() for cell in row]
        if len(values) < len(raw_headers):
            values += [""] * (len(raw_headers) - len(values))
        fields: dict[str, str] = {}
        for j, column in enumerate(column_names):
            if column is not None and j < len(values):
                fields[column] = values[j]

        email = fields.get("email", "")
        role_raw = fields.get("role", "")
        resume_raw = fields.get("resume", "")
        resume_override = tuple(part.strip() for part in resume_raw.split(";") if part.strip())

        contact = Contact(
            index=position,
            row_number=row_number,
            email=email,
            name=fields.get("name", ""),
            role_raw=role_raw,
            company=fields.get("company", ""),
            location=fields.get("location", ""),
            fields=fields,
            resume_override=resume_override,
            selected=False,
        )
        if not email:
            contact.status = "error"
            contact.status_detail = "email is empty"
        elif not is_valid_email(email):
            contact.status = "error"
            contact.status_detail = f"invalid email address: {email!r}"
        else:
            contact.status = "ready"
        contacts.append(contact)

    if not contacts:
        problems.append("Contacts file has a header but no contact rows.")
    return ContactFile(path=path, headers=headers, contacts=contacts, problems=problems, delimiter=delimiter)
