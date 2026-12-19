"""Load and structurally validate the contacts CSV/TSV file."""

from __future__ import annotations

import csv
import io
import os
import re
import stat
import tempfile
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


def append_contact(path: Path, fields: dict[str, str]) -> None:
    email = fields.get("email", "").strip()
    if not is_valid_email(email):
        raise ValueError("email is not a valid address")

    standard_columns = ("email", "name", "company", "role", "location", "skills", "job_link", "source", "resume")
    delimiter = "\t" if path.suffix.lower() in (".tsv", ".tab") else ","
    rows: list[list[str]] = []
    original_mode: int | None = None

    if path.exists():
        try:
            text = path.read_text(encoding="utf-8-sig")
            original_mode = stat.S_IMODE(path.stat().st_mode)
        except UnicodeDecodeError as exc:
            raise ValueError(f"contacts file is not valid UTF-8: {exc}") from None
        except OSError as exc:
            raise ValueError(f"cannot read contacts file: {exc}") from None

        delimiter = _detect_delimiter(path, text[:8192])
        try:
            rows = [
                row
                for row in csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
                if any(cell.strip() for cell in row)
            ]
        except csv.Error as exc:
            raise ValueError(f"cannot parse contacts file: {exc}") from None

    if rows:
        raw_headers = rows[0]
        normalized_headers = [normalize_header(header) for header in raw_headers]
        named_headers = [header for header in normalized_headers if header]
        if len(named_headers) != len(set(named_headers)):
            raise ValueError("contacts file has duplicate normalized column names; fix its header before adding rows")
        missing = [column for column in REQUIRED_COLUMNS if column not in normalized_headers]
        if missing:
            raise ValueError(f"contacts file is missing required column(s): {', '.join(missing)}")
        widest_row = max((len(row) for row in rows), default=len(raw_headers))
        raw_headers.extend([""] * (widest_row - len(raw_headers)))
        normalized_headers.extend([""] * (widest_row - len(normalized_headers)))
        for column in standard_columns:
            if column not in normalized_headers:
                raw_headers.append(column)
                normalized_headers.append(column)
        email_index = normalized_headers.index("email")
        for row in rows[1:]:
            existing_email = row[email_index].strip() if email_index < len(row) else ""
            if existing_email.lower() == email.lower():
                raise ValueError(f"{email} is already in the contacts file")
    else:
        raw_headers = list(standard_columns)
        normalized_headers = list(standard_columns)
        rows.append(raw_headers)

    new_row = [""] * len(raw_headers)
    for column, value in fields.items():
        normalized = normalize_header(column)
        if normalized in normalized_headers:
            new_row[normalized_headers.index(normalized)] = value.strip()
    rows.append(new_row)

    temporary_path: Path | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            "w",
            encoding="utf-8",
            newline="",
            dir=path.parent,
            prefix=f".{path.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            temporary_path = Path(handle.name)
            writer = csv.writer(handle, delimiter=delimiter, lineterminator="\n")
            writer.writerows(rows)
        if original_mode is not None:
            temporary_path.chmod(original_mode)
        os.replace(temporary_path, path)
    except OSError as exc:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
        raise ValueError(f"cannot update contacts file: {exc}") from None
