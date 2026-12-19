"""Email template loading and placeholder rendering."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


class TemplateError(Exception):
    """A template file is missing or malformed."""


PLACEHOLDER_RE = re.compile(r"\{\{\s*([A-Za-z0-9_]+)\s*(?:\|\s*([^{}]*?)\s*)?\}\}")
_SUBJECT_RE = re.compile(r"^\s*subject\s*:\s*(.*)$", re.IGNORECASE)


def sanitize_header(value: str) -> str:
    """Collapse whitespace (including newlines) so a value cannot inject extra headers."""
    cleaned = "".join(ch if ch.isprintable() else " " for ch in value)
    return re.sub(r"\s+", " ", cleaned).strip()


@dataclass(frozen=True)
class Template:
    path: Path
    subject: str
    body: str
    keys: frozenset[str]
    required_keys: frozenset[str]


@dataclass(frozen=True)
class RenderedEmail:
    to_email: str
    to_name: str
    role_key: str
    subject: str
    body: str
    attachments: tuple[Path, ...]
    template: Path | None = None
    warnings: tuple[str, ...] = ()


def parse_template(text: str, path: Path) -> Template:
    lines = text.lstrip("\ufeff").splitlines()
    subject: str | None = None
    body_start = 0
    for i, line in enumerate(lines):
        if not line.strip():
            continue
        match = _SUBJECT_RE.match(line)
        if not match:
            raise TemplateError(f"{path}: the first non-empty line must be 'Subject: ...'")
        subject = match.group(1).strip()
        body_start = i + 1
        break
    if subject is None:
        raise TemplateError(f"{path}: template is empty")
    if not subject:
        raise TemplateError(f"{path}: the Subject line is empty")

    body = "\n".join(lines[body_start:]).strip("\n") + "\n"
    matches = list(PLACEHOLDER_RE.finditer(subject + "\n" + body))
    keys = frozenset(match.group(1).lower() for match in matches)
    # group(2) is None only when no "|fallback" was written (findall would return "" instead)
    required = frozenset(match.group(1).lower() for match in matches if match.group(2) is None)
    return Template(path=path, subject=subject, body=body, keys=keys, required_keys=required)


def load_template(path: Path) -> Template:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        raise TemplateError(f"template not found: {path}") from None
    except UnicodeDecodeError as exc:
        raise TemplateError(f"template {path} is not valid UTF-8: {exc}") from None
    except OSError as exc:
        raise TemplateError(f"cannot read template {path}: {exc}") from None
    return parse_template(text, path)


def render_text(text: str, context: Mapping[str, str]) -> tuple[str, list[str], list[str]]:
    """Render {{key}} / {{key|fallback}} placeholders.

    Returns (rendered, unresolved_keys, empty_keys). A missing key with a fallback
    renders the fallback. A present-but-empty value renders the fallback if given,
    otherwise nothing and the key is reported in empty_keys.
    """
    unresolved: list[str] = []
    empty_used: list[str] = []

    def replace(match: re.Match[str]) -> str:
        key = match.group(1).lower()
        fallback = match.group(2)  # None when no "|fallback" was written
        if key in context:
            value = context[key].strip()
            if value:
                return value
            if fallback is not None:
                return fallback
            if key not in empty_used:
                empty_used.append(key)
            return ""
        if fallback is not None:
            return fallback
        if key not in unresolved:
            unresolved.append(key)
        return match.group(0)

    return PLACEHOLDER_RE.sub(replace, text), unresolved, empty_used


def render_template(template: Template, context: Mapping[str, str]) -> tuple[str, str, list[str], list[str]]:
    """Render subject and body. Returns (subject, body, unresolved, empty)."""
    subject, unresolved_s, empty_s = render_text(template.subject, context)
    body, unresolved_b, empty_b = render_text(template.body, context)
    unresolved = list(dict.fromkeys([*unresolved_s, *unresolved_b]))
    empty = list(dict.fromkeys([*empty_s, *empty_b]))
    return sanitize_header(subject), body.rstrip() + "\n", unresolved, empty
