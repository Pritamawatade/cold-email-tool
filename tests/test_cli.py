from __future__ import annotations

import shutil
from pathlib import Path

from coldmail.cli import infer_contact_details, main, prompt_add_role_and_contact, prompt_location
from coldmail.config import load_config
from coldmail.contacts import load_contacts
from coldmail.service import build_queue
from coldmail.sentlog import append_entry
from tests.conftest import ROOT


def test_check_reports_success_for_valid_project(project: Path, capsys) -> None:
    code = main(["--config", str(project / "config.toml"), "check"])
    out = capsys.readouterr().out
    assert code == 0
    assert "coldmail check" in out
    assert "Roles" in out
    assert "mern" in out and "ai" in out
    assert "Contacts (2)" in out
    assert "Priya Sharma" in out
    assert "ready" in out
    assert "Summary: ready: 2" in out
    assert "All good" in out


def test_check_flags_problems_and_row_errors(project: Path, capsys) -> None:
    (project / "resumes" / "ai.pdf").unlink()
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "hr@acme.test,Priya,Acme,MERN,Remote\n"
        "x@acme.test,X,Acme,Blockchain,Remote\n",
        encoding="utf-8",
    )
    code = main(["--config", str(project / "config.toml"), "check"])
    out = capsys.readouterr().out
    assert code == 1
    assert "Problems (1)" in out
    assert "Role 'ai': resume not found" in out
    assert "unknown role" in out
    assert "Blockchain" in out
    assert "Some rows cannot be sent" in out


def test_check_warns_about_missing_password_and_dry_run_lock(project: Path, monkeypatch, capsys) -> None:
    monkeypatch.delenv("COLDMAIL_SMTP_PASSWORD", raising=False)
    (project / "config.toml").write_text(
        (project / "config.toml").read_text(encoding="utf-8")
        .replace('password = "app-password"\n', "")
        .replace("dry_run = false", "dry_run = true"),
        encoding="utf-8",
    )
    code = main(["--config", str(project / "config.toml"), "check"])
    out = capsys.readouterr().out
    assert code == 0  # warnings/locks are not errors
    assert "LOCKED (dry_run = true)" in out
    assert "Before live sending:" in out
    assert "SMTP password is missing" in out


def test_check_missing_config_returns_2(tmp_path: Path, capsys) -> None:
    code = main(["--config", str(tmp_path / "nope.toml"), "check"])
    out = capsys.readouterr().out
    assert code == 2
    assert "Config file not found" in out
    assert "config.example.toml" in out


def test_check_example_project_passes_with_no_problems(tmp_path: Path, capsys, monkeypatch) -> None:
    monkeypatch.delenv("COLDMAIL_SMTP_PASSWORD", raising=False)
    shutil.copytree(ROOT / "templates", tmp_path / "templates")
    (tmp_path / "resumes").mkdir()
    for name in (
        "pritam_awatade_software_engineer.pdf",
        "pritam_awatade_java_developer.pdf",
        "pritam_awatade_software_tester.pdf",
        "pritam_awatade_automation_engineer.pdf",
        "pritam_awatade_dotNet_developer.pdf",
        "pritam_awatade_network_engineer.pdf",
        "pritam_awatade_SRE.pdf",
    ):
        (tmp_path / "resumes" / name).write_bytes(b"%PDF-1.4")
    shutil.copy(ROOT / "contacts.example.csv", tmp_path / "contacts.csv")
    shutil.copy(ROOT / "config.example.toml", tmp_path / "config.toml")
    code = main(["--config", str(tmp_path / "config.toml"), "check"])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "Problems" not in out
    assert "Summary: ready: 12" in out
    # aliases from the example config resolve the role column to the right template
    assert "python" in out
    assert "tester" in out
    assert "automation" in out
    assert "sre" in out
    assert "dotnet" in out
    assert "network" in out
    assert "java" in out

    config = load_config(tmp_path / "config.toml")
    java_contact = next(
        contact for contact in build_queue(config).contacts if contact.email == "dev@startup.example"
    )
    assert java_contact.role_key == "java"
    assert java_contact.rendered is not None
    assert java_contact.rendered.attachments == (tmp_path / "resumes" / "pritam_awatade_java_developer.pdf",)


def test_preview_by_index_and_email(project: Path, capsys) -> None:
    config = str(project / "config.toml")
    assert main(["--config", config, "preview", "--index", "1"]) == 0
    out = capsys.readouterr().out
    assert "#1  Priya Sharma <hr@acme.test>" in out
    assert "From:    Test Sender <me@test.test>" in out
    assert "To:      Priya Sharma <hr@acme.test>" in out
    assert "Subject: Application for MERN Developer at Acme Corp" in out
    assert "mern.pdf (resumes/mern.pdf)" in out
    assert "I am Test Sender and I want to work at Acme Corp in Remote." in out

    assert main(["--config", config, "preview", "--email", "CAREERS@NOVA.TEST"]) == 0
    out = capsys.readouterr().out
    assert "Rahul Verma <careers@nova.test>" in out
    assert "Subject: AI role at Nova Labs" in out
    assert "ai.pdf (resumes/ai.pdf)" in out


def test_preview_unknown_contact_or_index(project: Path, capsys) -> None:
    config = str(project / "config.toml")
    assert main(["--config", config, "preview", "--email", "nobody@x.test"]) == 1
    assert "No contact found" in capsys.readouterr().out
    assert main(["--config", config, "preview", "--index", "99"]) == 1
    assert "No contact found for index 99" in capsys.readouterr().out


def test_preview_error_row_explains_problem(project: Path, capsys) -> None:
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "x@acme.test,X,Acme,Blockchain,Remote\n",
        encoding="utf-8",
    )
    code = main(["--config", str(project / "config.toml"), "preview", "--index", "1"])
    out = capsys.readouterr().out
    assert code == 1
    assert "unknown role 'Blockchain'" in out
    assert "cannot be rendered" in out


def test_check_shows_sent_and_duplicate_states(project: Path, capsys) -> None:
    append_entry(project / "sent_log.jsonl", {"email": "hr@acme.test", "role": "mern", "subject": "x", "status": "sent"})
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "hr@acme.test,Priya,Acme,MERN,Remote\n"
        "HR@ACME.TEST,Priya Two,Acme,AI,Remote\n"
        "new@acme.test,New,Acme,AI,Remote\n",
        encoding="utf-8",
    )
    code = main(["--config", str(project / "config.toml"), "check"])
    out = capsys.readouterr().out
    assert code == 0
    assert "1 address(es) already sent" in out
    assert "duplicate" in out
    assert "sent" in out
    assert "Summary: ready: 1  ·  sent: 1  ·  duplicate: 1" in out


def test_run_tui_missing_config(tmp_path: Path, capsys) -> None:
    code = main(["--config", str(tmp_path / "missing.toml")])
    out = capsys.readouterr().out
    assert code == 2
    assert "Config file not found" in out
    assert "cp config.example.toml config.toml" in out


def test_config_option_works_before_or_after_the_command(project: Path, tmp_path: Path, capsys, monkeypatch) -> None:
    # A config file that is not in the current directory only loads when --config points at it
    monkeypatch.chdir(tmp_path)
    config = str(project / "config.toml")
    for argv in (
        ["--config", config, "check"],
        ["check", "--config", config],
        ["check", "-c", config],
        ["-c", config, "preview", "--index", "1"],
        ["preview", "--index", "1", "-c", config],
    ):
        capsys.readouterr()
        assert main(argv) == 0, argv
        out = capsys.readouterr().out
        assert ("coldmail check" in out) or ("Priya Sharma" in out), argv


def test_preview_requires_index_or_email(project: Path, capsys) -> None:
    import pytest

    with pytest.raises(SystemExit) as excinfo:
        main(["--config", str(project / "config.toml"), "preview"])
    assert excinfo.value.code == 2


def test_infer_contact_details_from_email() -> None:
    assert infer_contact_details("sam.lee+jobs@acme.co.uk") == ("Sam Lee", "Acme")
    assert infer_contact_details("jane_doe@gmail.com") == ("Jane Doe", "")


def test_add_role_and_contact_prompts_pass_choices_and_editable_defaults(
    project: Path, monkeypatch
) -> None:
    import questionary

    roles = load_config(project / "config.toml").roles
    captured_choices: list[str] = []
    captured_defaults: list[tuple[str, str]] = []

    class FakeQuestion:
        def __init__(self, answer: str) -> None:
            self.answer = answer

        def ask(self) -> str:
            return self.answer

    def fake_select(message, *, choices, instruction):
        assert message == "Role"
        assert instruction == "(Use arrow keys)"
        captured_choices.extend(choice.value for choice in choices)
        return FakeQuestion("mern")

    def fake_text(message, *, default):
        captured_defaults.append((message, default))
        return FakeQuestion({"Name": "Edited Name", "Company": "Edited Company"}[message])

    monkeypatch.setattr(questionary, "select", fake_select)
    monkeypatch.setattr(questionary, "text", fake_text)

    result = prompt_add_role_and_contact(roles, "Suggested Name", "Suggested Co")

    assert result == ("mern", "Edited Name", "Edited Company")
    assert captured_choices == ["ai", "mern"]
    assert captured_defaults == [("Name", "Suggested Name"), ("Company", "Suggested Co")]


def test_location_prompt_supports_presets_custom_and_blank(monkeypatch) -> None:
    import questionary

    captured_choices: list[list[tuple[str, str]]] = []
    selected_locations = iter(["Bangalore", "__custom_location__", ""])
    custom_cities: list[str] = []

    class FakeQuestion:
        def __init__(self, answer) -> None:
            self.answer = answer

        def ask(self):
            return self.answer

    def fake_select(message, *, choices, instruction):
        assert message == "Location"
        assert instruction == "(Use arrow keys)"
        captured_choices.append([(choice.title, choice.value) for choice in choices])
        return FakeQuestion(next(selected_locations))

    def fake_text(message):
        assert message == "City"
        custom_cities.append(message)
        return FakeQuestion(" Nashik ")

    monkeypatch.setattr(questionary, "select", fake_select)
    monkeypatch.setattr(questionary, "text", fake_text)

    assert prompt_location() == "Bangalore"
    assert prompt_location() == "Nashik"
    assert prompt_location() == ""
    expected_choices = [
        ("Pune", "Pune"),
        ("Mumbai", "Mumbai"),
        ("Bangalore", "Bangalore"),
        ("Hyderabad", "Hyderabad"),
        ("Noida", "Noida"),
        ("Delhi", "Delhi"),
        ("Custom city...", "__custom_location__"),
        ("Leave blank (optional)", ""),
    ]
    assert captured_choices == [expected_choices] * 3
    assert custom_cities == ["City"]


def test_location_prompt_cancel_returns_none(monkeypatch) -> None:
    import questionary

    class FakeQuestion:
        def ask(self):
            return None

    monkeypatch.setattr(questionary, "select", lambda *_args, **_kwargs: FakeQuestion())

    assert prompt_location() is None


def test_add_interactively_validates_and_saves_contact(project: Path, capsys, monkeypatch) -> None:
    import questionary

    answers = iter(
        [
            "not-an-email",
            "new@example.com",
            "React; TypeScript; Next.js; extra",
            "React; TypeScript",
        ]
    )
    suggestions: list[tuple[str, str]] = []

    class FakeQuestion:
        def __init__(self, answer) -> None:
            self.answer = answer

        def ask(self):
            return self.answer

    monkeypatch.setattr(questionary, "text", lambda _message: FakeQuestion(next(answers)))
    monkeypatch.setattr(
        questionary,
        "select",
        lambda _message, *, choices, instruction: FakeQuestion("Pune"),
    )
    monkeypatch.setattr(questionary, "confirm", lambda _message, default: FakeQuestion(True))

    def select_role_and_edit_contact(roles, name, company):
        suggestions.append((name, company))
        assert "mern" in roles
        return "mern", "Sam Lee", "Example, Inc."

    monkeypatch.setattr("coldmail.cli.prompt_add_role_and_contact", select_role_and_edit_contact)
    code = main(["add", "--config", str(project / "config.toml")])
    output = capsys.readouterr().out

    assert code == 0
    assert "Enter a valid email address." in output
    assert "no more than three skills" in output
    assert "Job link" not in output
    assert "Source" not in output
    assert "Resume override" not in output
    assert suggestions == [("New", "Example")]
    contacts = load_contacts(project / "contacts.csv")
    assert contacts.problems == []
    assert len(contacts.contacts) == 3
    added = contacts.contacts[-1]
    assert added.email == "new@example.com"
    assert added.role_raw == "mern"
    assert added.name == "Sam Lee"
    assert added.company == "Example, Inc."
    assert added.location == "Pune"
    assert added.fields["skills"] == "React; TypeScript"
    assert added.fields["job_link"] == ""
    assert added.fields["source"] == ""
    assert added.fields["resume"] == ""


def test_check_and_preview_handle_markup_like_contact_data(project: Path, capsys) -> None:
    (project / "templates" / "mern.txt").write_text(
        "Subject: Hi {{name}}\n\nBody {{name}} at {{company}}\n",
        encoding="utf-8",
    )
    (project / "contacts.csv").write_text(
        "email,name,company,role,location\n"
        "hr@acme.test,[/],[bold],MERN,Remote\n"
        "bad@acme.test,Ok,Acme,Blockchain[/],Remote\n",
        encoding="utf-8",
    )
    code = main(["--config", str(project / "config.toml"), "check"])
    out = capsys.readouterr().out
    assert code == 1
    assert "[/]" in out
    assert "Contacts (2)" in out

    assert main(["--config", str(project / "config.toml"), "preview", "--index", "1"]) == 0
    out = capsys.readouterr().out
    assert "Subject: Hi [/]" in out
