"""Load and validate config.toml."""

from __future__ import annotations

import math
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .contacts import is_valid_email

PASSWORD_ENV = "COLDMAIL_SMTP_PASSWORD"
SECURITY_MODES = ("ssl", "starttls", "none")
DEFAULT_PORTS = {"ssl": 465, "starttls": 587, "none": 25}

# Security: maximum allowed attachment size (25 MB, typical SMTP limit)
MAX_ATTACHMENT_SIZE = 25 * 1024 * 1024
DEFAULT_ROLE_SKILLS = {
    "mern": ("React", "Node.js", "Next.js"),
    "ai": ("Python", "RAG", "PyTorch"),
    "python": ("Python", "FastAPI", "REST APIs"),
    "software": ("TypeScript", "React", "Node.js"),
    "java": ("Java", "Spring Boot", "REST APIs"),
    "tester": ("Worksoft Certify", "SAP ECC/Fiori", "CTM"),
    "automation": ("Playwright", "TypeScript", "Selenium"),
    "sre": ("Linux", "Prometheus/Grafana", "Kubernetes"),
    "dotnet": ("C#", "ASP.NET Core", "SQL Server"),
    "network": ("TCP/IP", "DNS", "Linux"),
}
SOFTWARE_ROLE_FALLBACK_ALIASES = frozenset(
    {
        "frontend developer",
        "front-end developer",
        "front end developer",
        "frontend dev",
        "front-end dev",
        "front end dev",
        "backend developer",
        "back-end developer",
        "back end developer",
        "backend dev",
        "back-end dev",
        "back end dev",
        "full stack developer",
        "full-stack developer",
        "software developer",
        "software dev",
        "web developer",
        "web dev",
        "mern stack developer",
        "mern developer",
        "node developer",
        "node.js developer",
        "nodejs developer",
        "react developer",
    }
)


class ConfigError(Exception):
    """The config file is missing or cannot be parsed at all."""


def resolve_path(base_dir: Path, value: str, *, restrict_to_base: bool = False) -> Path:
    """Resolve a path relative to base_dir, optionally rejecting paths outside it."""
    try:
        path = Path(value).expanduser()
        if path.is_absolute():
            resolved = path.resolve()
        else:
            resolved = (base_dir / path).resolve()
    except (OSError, RuntimeError, ValueError) as exc:
        raise ValueError(f"Invalid path {value!r}: {exc}") from None
    if restrict_to_base:
        try:
            resolved.relative_to(base_dir.resolve())
        except ValueError:
            raise ValueError(f"Path {value!r} resolves outside the config directory") from None
    return resolved


@dataclass(frozen=True)
class RoleConfig:
    key: str
    template: Path
    resumes: tuple[Path, ...]
    aliases: tuple[str, ...] = ()
    default_skills: tuple[str, ...] = ()

    def matches(self, value: str) -> bool:
        wanted = value.strip().lower()
        return wanted == self.key or wanted in (alias.lower() for alias in self.aliases)


@dataclass
class Config:
    path: Path
    base_dir: Path
    contacts_file: Path
    sent_log: Path
    outbox_dir: Path
    smtp_host: str = ""
    smtp_port: int = 465
    smtp_security: str = "ssl"
    smtp_username: str = ""
    smtp_password: str | None = field(default=None, repr=False)
    password_source: str = "missing"
    smtp_timeout: float = 30.0
    from_name: str = ""
    from_email: str = ""
    delay_seconds: float = 20.0
    dry_run: bool = True
    roles: dict[str, RoleConfig] = field(default_factory=dict)
    sender_fields: dict[str, str] = field(default_factory=dict)
    problems: list[str] = field(default_factory=list)

    def role_for(self, value: str) -> RoleConfig | None:
        normalized = value.strip().lower()
        for role in self.roles.values():
            if role.matches(normalized):
                return role
        if not normalized or normalized in SOFTWARE_ROLE_FALLBACK_ALIASES:
            return self.roles.get("software")
        return None

    def sender_context(self) -> dict[str, str]:
        """Placeholders sourced from [sender]: sender_name, sender_email, sender_<key>."""
        context: dict[str, str] = {}
        if self.from_name:
            context["sender_name"] = self.from_name
        if self.from_email:
            context["sender_email"] = self.from_email
        for key, value in self.sender_fields.items():
            if value:
                context[f"sender_{key.strip().lower()}"] = value
        return context

    def live_problems(self, *, include_lock: bool = True) -> list[str]:
        problems: list[str] = []
        if include_lock and self.dry_run:
            problems.append(
                "Live sending is locked: set `dry_run = false` under [sending] in config.toml, then reload."
            )
        if not self.smtp_host:
            problems.append("[smtp] host is missing in config.toml")
        if not self.smtp_username:
            problems.append("[smtp] username is missing in config.toml")
        if not self.smtp_password:
            problems.append(
                f"SMTP password is missing: export {PASSWORD_ENV}=... or set [smtp] password in config.toml"
            )
        if not self.from_email:
            problems.append("[sender] email is missing in config.toml")
        elif not is_valid_email(self.from_email):
            problems.append(f"[sender] email is not a valid email address: {self.from_email!r}")
        return problems


def load_config(path: Path | str) -> Config:
    path = Path(path)
    if not path.is_file():
        raise ConfigError(
            f"Config file not found: {path}\n"
            "Copy the example first:  cp config.example.toml config.toml  — then edit it."
        )
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8-sig"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"Config file {path} is not valid TOML: {exc}") from None
    except UnicodeDecodeError as exc:
        raise ConfigError(f"Config file {path} is not valid UTF-8: {exc}") from None
    except OSError as exc:
        raise ConfigError(f"Cannot read config file {path}: {exc}") from None

    base_dir = path.resolve().parent
    problems: list[str] = []

    def table(key: str) -> dict[str, Any]:
        value = data.get(key, {})
        if isinstance(value, dict):
            return value
        problems.append(f"[{key}] must be a section/table")
        return {}

    def text(section: dict[str, Any], section_name: str, key: str, default: str = "") -> str:
        value = section.get(key, default)
        if isinstance(value, str):
            return value.strip()
        problems.append(f"[{section_name}] {key} must be a string")
        return default

    def path_setting(section: dict[str, Any], key: str, default: str) -> Path:
        value = text(section, "paths", key, default)
        try:
            return resolve_path(base_dir, value)
        except ValueError as exc:
            problems.append(f"[paths] {key}: {exc}")
            return resolve_path(base_dir, default)

    paths = table("paths")
    contacts_file = path_setting(paths, "contacts", "contacts.csv")
    sent_log = path_setting(paths, "sent_log", "sent_log.jsonl")
    outbox_dir = path_setting(paths, "outbox", "outbox")

    smtp = table("smtp")
    smtp_host = text(smtp, "smtp", "host")
    if smtp_host and any(ch.isspace() or not ch.isprintable() for ch in smtp_host):
        problems.append(f"[smtp] host contains whitespace or control characters: {smtp_host!r}")
        smtp_host = ""
    security = text(smtp, "smtp", "security", "ssl").lower()
    if security not in SECURITY_MODES:
        problems.append(f"[smtp] security must be one of {', '.join(SECURITY_MODES)} (got {security!r})")
        security = "ssl"
    raw_port = smtp.get("port", DEFAULT_PORTS[security])
    if isinstance(raw_port, bool) or not isinstance(raw_port, int) or not 1 <= raw_port <= 65535:
        problems.append(f"[smtp] port must be an integer between 1 and 65535 (got {raw_port!r})")
        raw_port = DEFAULT_PORTS[security]
    smtp_username = text(smtp, "smtp", "username")

    sender = table("sender")
    normalized_sender: dict[str, Any] = {}
    for raw_key, value in sender.items():
        key = raw_key.strip().lower()
        if key in normalized_sender:
            problems.append(f"[sender] key {raw_key!r} duplicates another key (keys are case-insensitive)")
            continue
        normalized_sender[key] = value
    from_name = text(normalized_sender, "sender", "name")
    from_email = text(normalized_sender, "sender", "email")
    if from_email and not is_valid_email(from_email):
        problems.append(f"[sender] email is not a valid email address: {from_email!r}")
    if not smtp_username:
        smtp_username = from_email
    if smtp_username and any(ch.isspace() or not ch.isprintable() for ch in smtp_username):
        problems.append(f"[smtp] username contains whitespace or control characters: {smtp_username!r}")
    sender_fields = {
        key: value.strip()
        for key, value in normalized_sender.items()
        if key not in ("name", "email") and isinstance(value, str)
    }

    config_password = text(smtp, "smtp", "password")
    env_password = os.environ.get(PASSWORD_ENV, "").strip()
    if env_password:
        smtp_password, password_source = env_password, f"env {PASSWORD_ENV}"
    elif config_password:
        smtp_password, password_source = config_password, "config.toml"
    else:
        smtp_password, password_source = None, "missing"

    sending = table("sending")
    raw_delay = sending.get("delay_seconds", 20)
    if (
        isinstance(raw_delay, bool)
        or not isinstance(raw_delay, (int, float))
        or not math.isfinite(raw_delay)
        or raw_delay < 0
    ):
        problems.append(f"[sending] delay_seconds must be a number >= 0 (got {raw_delay!r})")
        raw_delay = 20
    raw_timeout = sending.get("smtp_timeout", 30)
    if (
        isinstance(raw_timeout, bool)
        or not isinstance(raw_timeout, (int, float))
        or not math.isfinite(raw_timeout)
        or raw_timeout <= 0
    ):
        problems.append(f"[sending] smtp_timeout must be a number > 0 (got {raw_timeout!r})")
        raw_timeout = 30
    raw_dry = sending.get("dry_run", True)
    if not isinstance(raw_dry, bool):
        problems.append(f"[sending] dry_run must be true or false (got {raw_dry!r})")
        raw_dry = True

    roles: dict[str, RoleConfig] = {}
    raw_roles = table("roles")
    for raw_key, raw_role in raw_roles.items():
        key = raw_key.strip().lower()
        if not isinstance(raw_role, dict):
            problems.append(f"[roles.{raw_key}] must be a section/table")
            continue
        if key in roles:
            problems.append(f"[roles.{raw_key}] duplicates another role (role names are case-insensitive)")
            continue

        template_value = raw_role.get("template", "")
        if not isinstance(template_value, str) or not template_value.strip():
            problems.append(f'[roles.{raw_key}] `template` is required (e.g. "templates/{key}.txt")')
            template_path = base_dir / f"templates/{key}.txt"
        else:
            try:
                template_path = resolve_path(base_dir, template_value.strip())
            except ValueError as exc:
                problems.append(f"[roles.{raw_key}] invalid `template` path: {exc}")
                template_path = base_dir / f"templates/{key}.txt"

        raw_resumes = raw_role.get("resumes", [])
        resumes: list[Path] = []
        if not isinstance(raw_resumes, list) or not all(isinstance(r, str) for r in raw_resumes):
            problems.append(f"[roles.{raw_key}] `resumes` must be a list of file paths")
        else:
            for raw_resume in raw_resumes:
                value = raw_resume.strip()
                if not value:
                    continue
                try:
                    resumes.append(resolve_path(base_dir, value))
                except ValueError as exc:
                    problems.append(f"[roles.{raw_key}] invalid resume path: {exc}")
            if not resumes:
                problems.append(f"[roles.{raw_key}] needs at least one resume path in `resumes`")

        raw_aliases = raw_role.get("aliases", [])
        aliases: list[str] = []
        if not isinstance(raw_aliases, list) or not all(isinstance(a, str) for a in raw_aliases):
            problems.append(f"[roles.{raw_key}] `aliases` must be a list of strings")
        else:
            aliases = [a.strip() for a in raw_aliases if a.strip()]

        raw_default_skills = raw_role.get("default_skills")
        if raw_default_skills is None:
            default_skills = DEFAULT_ROLE_SKILLS.get(key, ())
        elif not isinstance(raw_default_skills, list) or not all(
            isinstance(skill, str) for skill in raw_default_skills
        ):
            problems.append(f"[roles.{raw_key}] `default_skills` must be a list of strings")
            default_skills = DEFAULT_ROLE_SKILLS.get(key, ())
        else:
            default_skills = tuple(skill.strip() for skill in raw_default_skills if skill.strip())
            if len(default_skills) > 3:
                problems.append(f"[roles.{raw_key}] `default_skills` accepts at most three values")
                default_skills = DEFAULT_ROLE_SKILLS.get(key, ())

        roles[key] = RoleConfig(
            key=key,
            template=template_path,
            resumes=tuple(resumes),
            aliases=tuple(aliases),
            default_skills=default_skills,
        )

    if not roles:
        problems.append("No [roles.*] defined: add at least one role with a template and resume(s).")

    lookup: dict[str, str] = {}
    for role in roles.values():
        for name in {role.key, *role.aliases}:
            normalized = name.lower()
            other = lookup.get(normalized)
            if other is not None and other != role.key:
                problems.append(f"Role name/alias '{name}' is used by both '{other}' and '{role.key}'")
            else:
                lookup[normalized] = role.key

    if not contacts_file.is_file():
        problems.append(f"Contacts file not found: {contacts_file}")
    for role in roles.values():
        if not role.template.is_file():
            problems.append(f"Role '{role.key}': template not found: {role.template}")
        for resume in role.resumes:
            if not resume.is_file():
                problems.append(f"Role '{role.key}': resume not found: {resume}")
    if not from_email:
        problems.append("[sender] email is missing in config.toml")
    if not from_name:
        problems.append("[sender] name is missing in config.toml")

    return Config(
        path=path,
        base_dir=base_dir,
        contacts_file=contacts_file,
        sent_log=sent_log,
        outbox_dir=outbox_dir,
        smtp_host=smtp_host,
        smtp_port=raw_port,
        smtp_security=security,
        smtp_username=smtp_username,
        smtp_password=smtp_password,
        password_source=password_source,
        smtp_timeout=float(raw_timeout),
        from_name=from_name,
        from_email=from_email,
        delay_seconds=float(raw_delay),
        dry_run=raw_dry,
        roles=roles,
        sender_fields=sender_fields,
        problems=problems,
    )
