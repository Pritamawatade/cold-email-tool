from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from coldmail.config import ConfigError, load_config
from tests.conftest import ROOT


def test_example_config_is_valid_and_free_of_problems(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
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

    config = load_config(tmp_path / "config.toml")
    assert config.problems == []
    assert set(config.roles) == {
        "mern",
        "ai",
        "python",
        "software",
        "java",
        "tester",
        "automation",
        "sre",
        "dotnet",
        "network",
    }
    expected_resume = {
        "mern": "pritam_awatade_software_engineer.pdf",
        "ai": "pritam_awatade_software_engineer.pdf",
        "python": "pritam_awatade_software_engineer.pdf",
        "software": "pritam_awatade_software_engineer.pdf",
        "java": "pritam_awatade_java_developer.pdf",
        "tester": "pritam_awatade_software_tester.pdf",
        "automation": "pritam_awatade_automation_engineer.pdf",
        "sre": "pritam_awatade_SRE.pdf",
        "dotnet": "pritam_awatade_dotNet_developer.pdf",
        "network": "pritam_awatade_network_engineer.pdf",
    }
    for role_key, resume_name in expected_resume.items():
        assert [path.name for path in config.roles[role_key].resumes] == [resume_name]
        assert config.roles[role_key].template == tmp_path / "templates" / "mern.txt"
    assert config.roles["mern"].default_skills == ("React", "Node.js", "Next.js")
    assert config.roles["tester"].default_skills == ("Worksoft Certify", "SAP ECC/Fiori", "CTM")
    assert config.role_for("mern").key == "mern"
    assert config.role_for("MERN").key == "mern"
    assert config.role_for("Python Engineer").key == "python"
    assert config.role_for("  python developer ").key == "python"
    assert config.role_for("SAP Tester").key == "tester"
    assert config.role_for("Worksoft Certify").key == "tester"
    assert config.role_for("Playwright").key == "automation"
    assert config.role_for("Selenium").key == "automation"
    assert config.role_for("Site Reliability Engineer").key == "sre"
    assert config.role_for(".NET Developer").key == "dotnet"
    assert config.role_for("Network Engineer").key == "network"
    assert config.role_for("Java Developer").key == "java"
    assert config.role_for("Java Engineer").key == "java"
    assert config.roles["java"].default_skills == ("Java", "Spring Boot", "REST APIs")
    assert config.role_for("").key == "software"
    for title in (
        "Frontend Developer",
        "Frontend Dev",
        "Backend Developer",
        "Backend Dev",
        "Full Stack Developer",
        "Software Developer",
        "Web Developer",
        "MERN Stack Developer",
        "Node Developer",
        "React Developer",
    ):
        role = config.role_for(title)
        assert role is not None, title
        assert role.resumes == (tmp_path / "resumes" / "pritam_awatade_software_engineer.pdf",), title
    assert config.role_for("cobol") is None
    assert config.dry_run is True
    assert config.smtp_password is None
    assert config.password_source == "missing"
    assert config.sender_context()["sender_phone"] == "+91 90000 00000"
    assert "sender_github" in config.sender_context()

    live = config.live_problems()
    assert any("dry_run = false" in p for p in live)
    assert any("SMTP password is missing" in p for p in live)
    assert config.live_problems(include_lock=False) == [p for p in live if "dry_run" not in p]

    monkeypatch.setenv("COLDMAIL_SMTP_PASSWORD", "abcd efgh ijkl mnop")
    config = load_config(tmp_path / "config.toml")
    assert config.smtp_password == "abcd efgh ijkl mnop"
    assert config.password_source == "env COLDMAIL_SMTP_PASSWORD"
    assert config.live_problems(include_lock=False) == []


def test_missing_config_raises(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="config.example.toml"):
        load_config(tmp_path / "config.toml")


def test_invalid_toml_raises(tmp_path: Path) -> None:
    (tmp_path / "config.toml").write_text("[smtp\nhost = ", encoding="utf-8")
    with pytest.raises(ConfigError, match="not valid TOML"):
        load_config(tmp_path / "config.toml")


def test_defaults_apply_when_sections_are_omitted(project: Path) -> None:
    (project / "config.toml").write_text(
        '[sender]\nname = "Me"\nemail = "me@test.test"\n\n'
        '[roles.mern]\ntemplate = "templates/mern.txt"\nresumes = ["resumes/mern.pdf"]\n',
        encoding="utf-8",
    )
    config = load_config(project / "config.toml")
    assert config.smtp_port == 465
    assert config.smtp_security == "ssl"
    assert config.smtp_username == "me@test.test"  # falls back to sender email
    assert config.delay_seconds == 20.0
    assert config.dry_run is True
    assert config.contacts_file == project / "contacts.csv"
    assert config.sent_log == project / "sent_log.jsonl"
    assert config.outbox_dir == project / "outbox"
    assert config.problems == []


def test_starttls_default_port(project: Path) -> None:
    (project / "config.toml").write_text(
        '[smtp]\nhost = "smtp.test"\nsecurity = "starttls"\n\n'
        '[sender]\nname = "Me"\nemail = "me@test.test"\n\n'
        '[roles.mern]\ntemplate = "templates/mern.txt"\nresumes = ["resumes/mern.pdf"]\n',
        encoding="utf-8",
    )
    config = load_config(project / "config.toml")
    assert config.smtp_port == 587
    assert config.smtp_security == "starttls"


def test_bad_values_become_problems(project: Path) -> None:
    (project / "config.toml").write_text(
        "[smtp]\nhost = 123\nsecurity = \"carrier-pigeon\"\nport = -5\npassword = 7\n\n"
        "[sender]\nname = \"Me\"\nemail = \"me@test.test\"\n\n"
        "[sending]\ndelay_seconds = -1\nsmtp_timeout = 0\ndry_run = \"yes\"\n\n"
        "[roles.mern]\ntemplate = 5\nresumes = \"not-a-list\"\naliases = [1, 2]\ndefault_skills = \"not-a-list\"\n\n"
        "[roles.ai]\ntemplate = \"templates/ai.txt\"\nresumes = []\n",
        encoding="utf-8",
    )
    config = load_config(project / "config.toml")
    blob = "\n".join(config.problems)
    assert "[smtp] host must be a string" in blob
    assert "[smtp] security must be one of" in blob
    assert "[smtp] port must be an integer" in blob
    assert "[smtp] password must be a string" in blob
    assert "[sending] delay_seconds must be a number" in blob
    assert "[sending] smtp_timeout must be a number > 0" in blob
    assert "[sending] dry_run must be true or false" in blob
    assert "[roles.mern] `template` is required" in blob
    assert "[roles.mern] `resumes` must be a list" in blob
    assert "[roles.mern] `aliases` must be a list of strings" in blob
    assert "[roles.mern] `default_skills` must be a list of strings" in blob
    assert "[roles.ai] needs at least one resume path" in blob
    # Invalid values fall back to safe defaults
    assert config.smtp_security == "ssl"
    assert config.smtp_port == 465
    assert config.delay_seconds == 20.0
    assert config.smtp_timeout == 30.0
    assert config.dry_run is True


def test_smtp_timeout_can_be_configured(project: Path) -> None:
    (project / "config.toml").write_text(
        (project / "config.toml").read_text(encoding="utf-8").replace(
            "delay_seconds = 0", "delay_seconds = 0\nsmtp_timeout = 12.5"
        ),
        encoding="utf-8",
    )
    config = load_config(project / "config.toml")
    assert config.problems == []
    assert config.smtp_timeout == 12.5


def test_alias_collision_between_roles_is_reported(project: Path) -> None:
    (project / "config.toml").write_text(
        '[sender]\nname = "Me"\nemail = "me@test.test"\n\n'
        '[roles.mern]\ntemplate = "templates/mern.txt"\nresumes = ["resumes/mern.pdf"]\naliases = ["dev"]\n\n'
        '[roles.ai]\ntemplate = "templates/ai.txt"\nresumes = ["resumes/ai.pdf"]\naliases = ["Dev"]\n',
        encoding="utf-8",
    )
    config = load_config(project / "config.toml")
    assert any("used by both 'mern' and 'ai'" in p for p in config.problems)


def test_default_skills_are_limited_to_three(project: Path) -> None:
    config_path = project / "config.toml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8").replace(
            'resumes = ["resumes/mern.pdf"]',
            'resumes = ["resumes/mern.pdf"]\ndefault_skills = ["React", "Node.js", "Next.js", "TypeScript"]',
        ),
        encoding="utf-8",
    )

    config = load_config(config_path)

    assert any("default_skills` accepts at most three" in problem for problem in config.problems)
    assert config.roles["mern"].default_skills == ("React", "Node.js", "Next.js")


def test_missing_files_are_reported(project: Path) -> None:
    (project / "resumes" / "mern.pdf").unlink()
    (project / "contacts.csv").unlink()
    (project / "templates" / "ai.txt").unlink()
    config = load_config(project / "config.toml")
    blob = "\n".join(config.problems)
    assert "Contacts file not found" in blob
    assert "Role 'mern': resume not found" in blob
    assert "Role 'ai': template not found" in blob


def test_env_password_overrides_config(project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("COLDMAIL_SMTP_PASSWORD", "from-env")
    config = load_config(project / "config.toml")
    assert config.smtp_password == "from-env"
    assert config.password_source == "env COLDMAIL_SMTP_PASSWORD"


def test_invalid_utf8_config_raises_config_error(tmp_path: Path) -> None:
    path = tmp_path / "config.toml"
    path.write_bytes(b'[sender]\nname = "\xff"\n')
    with pytest.raises(ConfigError, match="not valid UTF-8"):
        load_config(path)


def test_sender_keys_and_placeholders_are_case_insensitive(project: Path) -> None:
    (project / "config.toml").write_text(
        '[sender]\nName = "Me"\nEmail = "me@test.test"\nPhone = "+91 12345"\n\n'
        '[roles.mern]\ntemplate = "templates/mern.txt"\nresumes = ["resumes/mern.pdf"]\n',
        encoding="utf-8",
    )
    config = load_config(project / "config.toml")
    assert config.problems == []
    assert config.from_name == "Me"
    assert config.from_email == "me@test.test"
    assert config.sender_context()["sender_phone"] == "+91 12345"


def test_invalid_sender_email_and_smtp_host_become_problems(project: Path) -> None:
    (project / "config.toml").write_text(
        '[smtp]\nhost = "smtp.test\\nBcc: x@y.test"\n\n'
        '[sender]\nname = "Me"\nemail = "me@test.test\\nBcc: evil@x.test"\n\n'
        '[roles.mern]\ntemplate = "templates/mern.txt"\nresumes = ["resumes/mern.pdf"]\n',
        encoding="utf-8",
    )
    config = load_config(project / "config.toml")
    blob = "\n".join(config.problems)
    assert "[smtp] host contains whitespace or control characters" in blob
    assert "[sender] email is not a valid email address" in blob
    assert any("not a valid email" in problem for problem in config.live_problems(include_lock=False))


def test_unresolvable_paths_become_problems_not_crashes(project: Path) -> None:
    config_path = project / "config.toml"
    config_path.write_text(
        config_path.read_text(encoding="utf-8")
        .replace('contacts = "contacts.csv"', 'contacts = "~no_such_coldmail_user_12345/contacts.csv"')
        .replace('resumes = ["resumes/ai.pdf"]', 'resumes = ["~no_such_coldmail_user_12345/ai.pdf"]'),
        encoding="utf-8",
    )
    config = load_config(config_path)
    blob = "\n".join(config.problems)
    assert "[paths] contacts: Invalid path" in blob
    assert "invalid resume path" in blob
