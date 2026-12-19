from __future__ import annotations

from pathlib import Path

import pytest

from coldmail.templates import (
    TemplateError,
    load_template,
    parse_template,
    render_template,
    render_text,
    sanitize_header,
)
from tests.conftest import ROOT


def test_parse_template_subject_and_body() -> None:
    tpl = parse_template(
        "\n\nSubject: Hello {{name}} at {{company|Acme}}\n\nHi {{name}},\n{{sender_name}}\n",
        Path("t.txt"),
    )
    assert tpl.subject == "Hello {{name}} at {{company|Acme}}"
    assert tpl.body.startswith("Hi {{name}},")
    assert tpl.body.endswith("\n")
    assert tpl.keys == {"name", "company", "sender_name"}
    assert tpl.required_keys == {"name", "sender_name"}


def test_parse_template_errors() -> None:
    with pytest.raises(TemplateError, match="template is empty"):
        parse_template("   \n\n", Path("t.txt"))
    with pytest.raises(TemplateError, match="first non-empty line"):
        parse_template("Hi {{name}},\n\nSubject: too late\n", Path("t.txt"))
    with pytest.raises(TemplateError, match="Subject line is empty"):
        parse_template("Subject:   \n\nBody\n", Path("t.txt"))
    # lowercase "subject:" is accepted
    assert parse_template("subject: lowercase works\n\nBody\n", Path("t.txt")).subject == "lowercase works"


def test_load_template_missing_file(tmp_path: Path) -> None:
    with pytest.raises(TemplateError, match="template not found"):
        load_template(tmp_path / "nope.txt")


def test_render_basic_and_case_insensitive() -> None:
    text, unresolved, empty = render_text("Hi {{ Name }}, from {{sender_name}}", {"name": "Priya", "sender_name": "Me"})
    assert text == "Hi Priya, from Me"
    assert unresolved == []
    assert empty == []


def test_render_fallback_when_key_missing_or_empty() -> None:
    text, unresolved, empty = render_text(
        "[{{missing|fallback}}] [{{blank|fallback}}] [{{missing|}}]", {"blank": "  "}
    )
    assert text == "[fallback] [fallback] []"
    assert unresolved == []
    assert empty == []


def test_render_empty_without_fallback_warns_and_missing_without_fallback_errors() -> None:
    text, unresolved, empty = render_text("Hi {{name}} at {{company}} / {{job_link}}", {"name": "Priya", "company": ""})
    assert text == "Hi Priya at  / {{job_link}}"
    assert empty == ["company"]
    assert unresolved == ["job_link"]


def test_render_template_returns_sanitized_subject_and_body() -> None:
    tpl = parse_template(
        "Subject: Apply {{role}} {{name}}\n\nHi {{name}},\n\n{{sender_name}}\n\n\n",
        Path("t.txt"),
    )
    subject, body, unresolved, empty = render_template(
        tpl, {"role": "MERN", "name": "Priya\nBcc: evil@x.test", "sender_name": "Me", "company": ""}
    )
    assert subject == "Apply MERN Priya Bcc: evil@x.test"
    assert "\n" not in subject
    assert body == "Hi Priya\nBcc: evil@x.test,\n\nMe\n"
    assert unresolved == []
    assert empty == []


def test_render_template_dedupes_issues() -> None:
    tpl = parse_template("Subject: {{a}} {{a}}\n\n{{a}} {{b}} {{b}}\n", Path("t.txt"))
    subject, body, unresolved, empty = render_template(tpl, {"a": "", "b": ""})
    assert subject == ""
    assert body == "\n"
    assert unresolved == []
    assert empty == ["a", "b"]


def test_sanitize_header() -> None:
    assert sanitize_header("  Hello\r\nBcc: x@y.test\t world  ") == "Hello Bcc: x@y.test world"
    assert sanitize_header("Hello\x00\x7fworld") == "Hello world"


def test_load_template_handles_bom_and_invalid_utf8(tmp_path: Path) -> None:
    bom = tmp_path / "bom.txt"
    bom.write_bytes(b"\xef\xbb\xbfSubject: BOM works\n\nBody\n")
    assert load_template(bom).subject == "BOM works"

    bad = tmp_path / "bad.txt"
    bad.write_bytes(b"Subject: hi\n\n\xff\xfe")
    with pytest.raises(TemplateError, match="not valid UTF-8"):
        load_template(bad)


def test_sample_templates_render_cleanly_with_example_contacts() -> None:
    from coldmail.config import load_config
    from coldmail.contacts import load_contacts

    contacts = load_contacts(ROOT / "contacts.example.csv")
    assert contacts.problems == []
    config = load_config(ROOT / "config.example.toml")
    sender = config.sender_context()
    for contact in contacts.contacts:
        role = config.role_for(contact.role_raw)
        assert role is not None, contact.role_raw
        tpl = load_template(role.template)
        skills = [skill.strip() for skill in contact.fields.get("skills", "").split(";") if skill.strip()]
        if not skills:
            skills = list(role.default_skills)
        context = {
            **sender,
            **contact.fields,
            "role": contact.role_raw,
            "skills": ", ".join(skills),
        }
        subject, body, unresolved, empty = render_template(tpl, context)
        assert unresolved == [], contact.email
        assert empty == [], contact.email
        assert "{{" not in subject and "{{" not in body
        assert subject.strip()
        if "name" in tpl.keys:
            assert contact.name in subject or contact.name in body
        if "company" in tpl.keys:
            assert contact.company in subject or contact.company in body
