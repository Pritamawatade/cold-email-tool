from __future__ import annotations

from pathlib import Path

import pytest

from coldmail.config import load_config
from coldmail.sentlog import append_entry
from coldmail.service import build_queue


def by_email(queue) -> dict:
    return {contact.email: contact for contact in queue.contacts}


def test_build_queue_renders_each_contact(project: Path) -> None:
    queue = build_queue(load_config(project / "config.toml"))
    assert queue.problems == []
    contacts = by_email(queue)
    assert list(contacts) == ["hr@acme.test", "careers@nova.test"]

    priya = contacts["hr@acme.test"]
    assert priya.status == "ready"
    assert priya.selected is True
    assert priya.role_key == "mern"
    rendered = priya.rendered
    assert rendered.subject == "Application for MERN Developer at Acme Corp"
    assert "Hi Priya Sharma," in rendered.body
    assert "I am Test Sender and I want to work at Acme Corp in Remote." in rendered.body
    assert rendered.body.endswith("Test Sender\nme@test.test\n")
    assert rendered.attachments == (project / "resumes" / "mern.pdf",)
    assert rendered.template == project / "templates" / "mern.txt"

    rahul = contacts["careers@nova.test"]
    assert rahul.status == "ready"
    assert rahul.rendered.subject == "AI role at Nova Labs"
    assert "(+91 00000 00000)" in rahul.rendered.body
    assert rahul.rendered.attachments == (project / "resumes" / "ai.pdf",)
    assert queue.counts()["ready"] == 2
    assert [c.index for c in queue.selected_items()] == [1, 2]


@pytest.mark.parametrize(
    ("raw_role", "title"),
    [
        ("dotnet", ".NET Developer"),
        (".NET", ".NET Developer"),
        ("software", "Software Developer"),
        ("Software Engineer", "Software Engineer"),
        ("python", "Python Developer"),
        ("react", "React Developer"),
        ("MERN developer", "MERN developer"),
        ("AI", "AI Engineer"),
    ],
)
def test_role_title_in_shared_template(project: Path, raw_role: str, title: str) -> None:
    root = Path(__file__).resolve().parents[1]
    (project / "templates" / "mern.txt").write_text((root / "templates" / "mern.txt").read_text())
    (project / "config.toml").write_text((root / "config.example.toml").read_text())
    for name in ("software_engineer", "dotNet_developer"):
        (project / "resumes" / f"pritam_awatade_{name}.pdf").write_bytes(b"%PDF-1.4")
    (project / "contacts.csv").write_text(
        f"email,name,company,role,location\nhr@acme.test,Aditya,Acme,{raw_role},Pune\n"
    )

    contact = build_queue(load_config(project / "config.toml")).contacts[0]
    assert contact.role_raw == raw_role
    assert contact.rendered is not None
    assert f"as {title} at Acme" in contact.rendered.subject
    assert f"the {title} opening at Acme" in contact.rendered.body


def test_unknown_role_and_case_insensitive_alias(project: Path) -> None:
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "a@x.test,A,Acme,Full Stack,Remote\n"
        "b@x.test,B,Beta,Blockchain,Remote\n"
        "c@x.test,C,Gamma,  ai  ,Remote\n"
        "d@x.test,D,Delta,,Remote\n",
        encoding="utf-8",
    )
    queue = build_queue(load_config(project / "config.toml"))
    contacts = by_email(queue)
    assert contacts["a@x.test"].status == "ready"
    assert contacts["a@x.test"].role_key == "mern"
    assert contacts["c@x.test"].status == "ready"
    assert contacts["c@x.test"].role_key == "ai"
    bad = contacts["b@x.test"]
    assert bad.status == "error"
    assert "unknown role 'Blockchain'" in bad.status_detail
    assert "ai, mern" in bad.status_detail
    assert bad.selected is False
    assert bad.rendered is None
    no_default = contacts["d@x.test"]
    assert no_default.status == "error"
    assert "no role provided and no [roles.software] default" in no_default.status_detail
    assert no_default.selected is False


def test_missing_role_and_generic_developer_titles_use_software_resume(project: Path) -> None:
    (project / "resumes" / "software_engineer.pdf").write_bytes(b"%PDF-1.4 software resume")
    (project / "config.toml").write_text(
        (project / "config.toml").read_text(encoding="utf-8")
        + '\n[roles.software]\ntemplate = "templates/mern.txt"\n'
        'resumes = ["resumes/software_engineer.pdf"]\n',
        encoding="utf-8",
    )
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "blank@x.test,A,Acme,,Remote\n"
        "frontend@x.test,B,Beta,Frontend Developer,Remote\n"
        "mern@x.test,C,Gamma,MERN Stack Developer,Remote\n"
        "node@x.test,D,Delta,Node Developer,Remote\n"
        "react@x.test,E,Epsilon,React Developer,Remote\n",
        encoding="utf-8",
    )

    queue = build_queue(load_config(project / "config.toml"))

    assert queue.problems == []
    for contact in queue.contacts:
        assert contact.status == "ready"
        assert contact.role_key == "software"
        assert contact.rendered is not None
        assert contact.rendered.attachments == (project / "resumes" / "software_engineer.pdf",)
    assert "Application for Software Developer at Acme" in queue.contacts[0].rendered.subject


def test_skills_override_and_role_defaults_are_rendered(project: Path) -> None:
    (project / "templates" / "mern.txt").write_text(
        "Subject: {{role}} at {{company}}\n\n"
        "Hi {{name}},\n"
        "Location: {{location}}\n"
        "Skills: {{skills}}\n"
        "Sender: {{sender_name}}\n",
        encoding="utf-8",
    )
    (project / "config.toml").write_text(
        (project / "config.toml").read_text(encoding="utf-8").replace(
            'template = "templates/ai.txt"', 'template = "templates/mern.txt"'
        ),
        encoding="utf-8",
    )
    (project / "contacts.csv").write_text(
        "email,name,company,role,location,skills\n"
        "custom@x.test,A,Acme,MERN,Remote,React; TypeScript\n"
        "default@x.test,B,Beta,AI,Bengaluru,\n"
        "too-many@x.test,C,Gamma,MERN,Remote,React; Node.js; Next.js; TypeScript\n",
        encoding="utf-8",
    )

    queue = build_queue(load_config(project / "config.toml"))
    contacts = by_email(queue)

    assert queue.problems == []
    assert "Skills: React, TypeScript" in contacts["custom@x.test"].rendered.body
    assert "Skills: Python, RAG, PyTorch" in contacts["default@x.test"].rendered.body
    assert "Sender: Test Sender" in contacts["default@x.test"].rendered.body
    assert contacts["too-many@x.test"].status == "error"
    assert "at most three" in contacts["too-many@x.test"].status_detail


def test_skills_defaults_work_without_a_skills_column(project: Path) -> None:
    (project / "templates" / "mern.txt").write_text(
        "Subject: {{role}}\n\nSkills: {{skills}}\n",
        encoding="utf-8",
    )
    (project / "config.toml").write_text(
        (project / "config.toml").read_text(encoding="utf-8").replace(
            'template = "templates/ai.txt"', 'template = "templates/mern.txt"'
        ),
        encoding="utf-8",
    )
    (project / "contacts.csv").write_text(
        "email,role\nhr@acme.test,MERN\n",
        encoding="utf-8",
    )

    queue = build_queue(load_config(project / "config.toml"))

    assert queue.problems == []
    assert queue.contacts[0].rendered is not None
    assert "Skills: React, Node.js, Next.js" in queue.contacts[0].rendered.body


def test_pune_interview_line_only_renders_for_pune_location(project: Path) -> None:
    (project / "templates" / "mern.txt").write_text(
        "Subject: {{role}}\n\n{{pune_interview|}}\n",
        encoding="utf-8",
    )
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "pune@x.test,A,Acme,MERN,Pune\n"
        "other@x.test,B,Beta,MERN,Mumbai\n",
        encoding="utf-8",
    )

    queue = build_queue(load_config(project / "config.toml"))
    contacts = by_email(queue)

    assert queue.problems == []
    assert contacts["pune@x.test"].rendered is not None
    assert "I also live in Pune. so I am available for face to face interviews as well." in (
        contacts["pune@x.test"].rendered.body
    )
    assert contacts["other@x.test"].rendered is not None
    assert "I also live in Pune." not in contacts["other@x.test"].rendered.body


def test_duplicate_rows_are_skipped_case_insensitively(project: Path) -> None:
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "hr@acme.test,First,Acme,MERN,Remote\n"
        "HR@ACME.TEST,Second,Acme,AI,Remote\n",
        encoding="utf-8",
    )
    queue = build_queue(load_config(project / "config.toml"))
    first, second = queue.contacts
    assert first.status == "ready"
    assert second.status == "duplicate"
    assert second.selected is False
    assert second.rendered is None


def test_sent_log_marks_contacts_as_already_sent(project: Path) -> None:
    append_entry(project / "sent_log.jsonl", {"email": "HR@acme.test", "role": "mern", "subject": "x", "status": "sent"})
    append_entry(project / "sent_log.jsonl", {"email": "careers@nova.test", "role": "ai", "subject": "x", "status": "failed", "error": "x"})
    queue = build_queue(load_config(project / "config.toml"))
    contacts = by_email(queue)
    sent = contacts["hr@acme.test"]
    assert sent.status == "sent"
    assert sent.selected is False
    assert sent.rendered is not None  # still previewable
    assert "sent_log.jsonl" in sent.status_detail
    # a previous failure does not block a retry
    assert contacts["careers@nova.test"].status == "ready"
    assert [c.email for c in queue.selected_items()] == ["careers@nova.test"]


def test_missing_resume_reports_error_and_problem(project: Path) -> None:
    (project / "resumes" / "ai.pdf").unlink()
    queue = build_queue(load_config(project / "config.toml"))
    assert any("Role 'ai': resume not found" in p for p in queue.problems)
    rahul = by_email(queue)["careers@nova.test"]
    assert rahul.status == "error"
    assert rahul.status_detail == "resume file not found: resumes/ai.pdf"
    assert rahul.selected is False


def test_resume_override_per_row(project: Path) -> None:
    (project / "resumes" / "custom.pdf").write_bytes(b"%PDF custom")
    (project / "contacts.csv").write_text(
        "email,name,company,role,location,resume\n"
        "a@x.test,A,Acme,MERN,Remote,resumes/custom.pdf\n"
        "b@x.test,B,Acme,MERN,Remote,resumes/missing.pdf\n",
        encoding="utf-8",
    )
    queue = build_queue(load_config(project / "config.toml"))
    contacts = by_email(queue)
    assert contacts["a@x.test"].rendered.attachments == (project / "resumes" / "custom.pdf",)
    assert contacts["b@x.test"].status == "error"
    assert "resumes/missing.pdf" in contacts["b@x.test"].status_detail


def test_template_required_placeholder_missing_everywhere(project: Path) -> None:
    (project / "templates" / "mern.txt").write_text(
        "Subject: Apply {{role}}\n\nHi {{name}}, see {{job_link}} and {{sender_phone}}.\n",
        encoding="utf-8",
    )
    queue = build_queue(load_config(project / "config.toml"))
    assert any("uses {{job_link}}" in p and "no 'job_link' column" in p for p in queue.problems)
    priya = by_email(queue)["hr@acme.test"]
    assert priya.status == "error"
    assert "{{job_link}}" in priya.status_detail
    # sender_phone is provided by [sender], so it is not reported
    assert all("sender_phone" not in p for p in queue.problems)


def test_template_fallback_allows_missing_column_without_problem(project: Path) -> None:
    (project / "templates" / "mern.txt").write_text(
        "Subject: Apply {{role}} {{job_link|}}\n\nHi {{name}}, {{job_link|see my portfolio}}.\n",
        encoding="utf-8",
    )
    queue = build_queue(load_config(project / "config.toml"))
    assert queue.problems == []
    priya = by_email(queue)["hr@acme.test"]
    assert priya.status == "ready"
    assert priya.rendered.subject == "Apply MERN Developer"
    assert "see my portfolio" in priya.rendered.body
    assert priya.warnings == ()


def test_empty_cell_with_fallback_is_silent(project: Path) -> None:
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "hr@acme.test,Priya,,MERN,Remote\n",
        encoding="utf-8",
    )
    queue = build_queue(load_config(project / "config.toml"))
    priya = queue.contacts[0]
    assert priya.status == "ready"
    assert priya.rendered.subject == "Application for MERN Developer at your company"
    assert "I want to work at your company in Remote" in priya.rendered.body
    assert priya.warnings == ()


def test_empty_cell_without_fallback_renders_blank_with_warning(project: Path) -> None:
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "hr@acme.test,Priya,,AI,Remote\n",
        encoding="utf-8",
    )
    queue = build_queue(load_config(project / "config.toml"))
    priya = queue.contacts[0]
    assert priya.status == "ready"
    assert priya.rendered.subject == "AI role at"
    assert priya.warnings == ("'company' is empty in the contacts file and the template has no fallback",)
    assert priya.rendered.warnings == priya.warnings


def test_empty_cell_without_fallback_in_required_spot(project: Path) -> None:
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "hr@acme.test,,Acme,MERN,Remote\n",
        encoding="utf-8",
    )
    queue = build_queue(load_config(project / "config.toml"))
    priya = queue.contacts[0]
    assert priya.status == "ready"
    assert priya.warnings == ("'name' is empty in the contacts file and the template has no fallback",)
    assert priya.rendered.body.startswith("Hi ,")


def test_broken_template_reports_problem_and_row_errors(project: Path) -> None:
    (project / "templates" / "ai.txt").write_text("Hi {{name}}, forgot the subject line.\n", encoding="utf-8")
    queue = build_queue(load_config(project / "config.toml"))
    assert any("Role 'ai':" in p and "first non-empty line" in p for p in queue.problems)
    rahul = by_email(queue)["careers@nova.test"]
    assert rahul.status == "error"
    assert "first non-empty line" in rahul.status_detail
    # mern is unaffected
    assert by_email(queue)["hr@acme.test"].status == "ready"


def test_structural_contact_errors_pass_through(project: Path) -> None:
    (project / "contacts.csv").write_text(
        "email,role\nnot-an-email,MERN\n",
        encoding="utf-8",
    )
    queue = build_queue(load_config(project / "config.toml"))
    contact = queue.contacts[0]
    assert contact.status == "error"
    assert "invalid email" in contact.status_detail
    assert queue.selected_items() == []


def test_missing_contacts_file(project: Path) -> None:
    (project / "contacts.csv").unlink()
    queue = build_queue(load_config(project / "config.toml"))
    assert queue.contacts == []
    assert sum("Contacts file not found" in p for p in queue.problems) == 1


def test_template_with_missing_optional_column_via_explicit_override(project: Path) -> None:
    # resume column absent everywhere is fine (falls back to the role's resume list)
    queue = build_queue(load_config(project / "config.toml"))
    assert all(c.status == "ready" for c in queue.contacts)


def test_resume_override_cannot_escape_the_project_directory(project: Path) -> None:
    outside = project.parent / f"{project.name}-outside.pdf"
    outside.write_bytes(b"%PDF outside")
    (project / "contacts.csv").write_text(
        "email,name,company,role,location,resume\n"
        f"a@x.test,A,Acme,MERN,Remote,{outside}\n"
        "b@x.test,B,Acme,MERN,Remote,../escape.pdf\n"
        "c@x.test,C,Acme,MERN,Remote,resumes/mern.pdf\n",
        encoding="utf-8",
    )
    queue = build_queue(load_config(project / "config.toml"))
    contacts = by_email(queue)
    for email in ("a@x.test", "b@x.test"):
        assert contacts[email].status == "error"
        assert "outside the config directory" in contacts[email].status_detail
        assert contacts[email].selected is False
    assert contacts["c@x.test"].status == "ready"
    assert contacts["c@x.test"].rendered.attachments == (project / "resumes" / "mern.pdf",)


def test_oversized_attachments_become_row_errors(project: Path, monkeypatch) -> None:
    monkeypatch.setattr("coldmail.service.MAX_ATTACHMENT_SIZE", 5)
    queue = build_queue(load_config(project / "config.toml"))
    assert [(c.status, c.rendered) for c in queue.contacts] == [("error", None), ("error", None)]
    assert all("over the" in c.status_detail and "limit" in c.status_detail for c in queue.contacts)
    assert all(c.selected is False for c in queue.contacts)
    assert queue.selected_items() == []


def test_unusual_resume_path_and_invalid_template_utf8_are_row_errors(project: Path) -> None:
    (project / "templates" / "ai.txt").write_bytes(b"Subject: hi\n\n\xff")
    (project / "contacts.csv").write_text(
        "email,name,company,role,location,resume\n"
        "a@x.test,A,Acme,MERN,Remote,~no_such_coldmail_user_12345/r.pdf\n"
        "b@x.test,B,Beta,AI,Remote,\n",
        encoding="utf-8",
    )
    queue = build_queue(load_config(project / "config.toml"))
    contacts = by_email(queue)
    assert contacts["a@x.test"].status == "error"
    assert "Invalid path" in contacts["a@x.test"].status_detail
    assert contacts["b@x.test"].status == "error"
    assert "not valid UTF-8" in contacts["b@x.test"].status_detail
    assert any("not valid UTF-8" in problem for problem in queue.problems)


def test_contact_row_cannot_override_sender_placeholders(project: Path) -> None:
    (project / "templates" / "mern.txt").write_text(
        "Subject: Hi {{name}}\n\nFrom {{sender_name}} / {{sender_email}}\n",
        encoding="utf-8",
    )
    (project / "contacts.csv").write_text(
        "email,name,company,role,location,sender_name,sender_email\n"
        "hr@acme.test,Priya,Acme,MERN,Remote,Spoofed,fake@evil.test\n",
        encoding="utf-8",
    )
    queue = build_queue(load_config(project / "config.toml"))
    rendered = queue.contacts[0].rendered
    assert rendered is not None
    assert "From Test Sender / me@test.test" in rendered.body
    assert "Spoofed" not in rendered.body
    assert "fake@evil.test" not in rendered.body
