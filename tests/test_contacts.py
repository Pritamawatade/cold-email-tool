from __future__ import annotations

from pathlib import Path

from coldmail.contacts import append_contact, is_valid_email, load_contacts, normalize_header


def test_header_normalization() -> None:
    assert normalize_header("  Job Role ") == "job_role"
    assert normalize_header("E-mail") == "e_mail"
    assert normalize_header("Role") == "role"


def test_email_validation() -> None:
    assert is_valid_email("a@b.co")
    assert is_valid_email("First.Last+tag@Sub.Example.ORG")
    assert not is_valid_email("nope")
    assert not is_valid_email("a@b")
    assert not is_valid_email("a b@c.com")
    assert not is_valid_email("a@b.com\nBcc: evil@x.com")
    assert not is_valid_email("a@b.com,c@d.com")
    assert not is_valid_email("a@b.com;c")
    assert not is_valid_email(".leading@example.com")
    assert not is_valid_email("a..b@example.com")
    assert not is_valid_email("a@-bad.example.com")
    assert not is_valid_email("x" * 65 + "@example.com")


def test_loads_csv_rows_and_skips_blank_lines(tmp_path: Path) -> None:
    path = tmp_path / "contacts.csv"
    path.write_text(
        "\ufeffEmail, Name ,Company,Role,Location\n"
        "  hr@acme.test , Priya Sharma ,\"Acme, Inc.\", MERN ,Remote\n"
        "\n"
        ",,,,\n"
        "dev@nova.test,Rahul,,AI,\n",
        encoding="utf-8",
    )
    result = load_contacts(path)
    assert result.problems == []
    assert result.headers == ["email", "name", "company", "role", "location"]
    assert len(result.contacts) == 2

    first = result.contacts[0]
    assert first.index == 1
    assert first.row_number == 2
    assert first.email == "hr@acme.test"
    assert first.name == "Priya Sharma"
    assert first.company == "Acme, Inc."
    assert first.role_raw == "MERN"
    assert first.location == "Remote"
    assert first.status == "ready"
    assert first.fields["company"] == "Acme, Inc."

    second = result.contacts[1]
    assert second.index == 2
    assert second.company == ""
    assert second.location == ""
    assert second.status == "ready"


def test_tsv_and_semicolon_delimiters(tmp_path: Path) -> None:
    tsv = tmp_path / "contacts.tsv"
    tsv.write_text("email\tname\trole\nhr@acme.test\tPriya\tMERN\n", encoding="utf-8")
    loaded = load_contacts(tsv)
    assert loaded.delimiter == "\t"
    assert loaded.contacts[0].name == "Priya"
    assert loaded.contacts[0].role_raw == "MERN"

    semi = tmp_path / "contacts.txt"
    semi.write_text("email;name;role\nhr@acme.test;Priya;AI\n", encoding="utf-8")
    loaded = load_contacts(semi)
    assert loaded.delimiter == ";"
    assert loaded.contacts[0].role_raw == "AI"


def test_missing_required_columns(tmp_path: Path) -> None:
    path = tmp_path / "contacts.csv"
    path.write_text("name,company,location\nPriya,Acme,Remote\n", encoding="utf-8")
    result = load_contacts(path)
    assert result.contacts == []
    assert any("missing required column(s): email, role" in p for p in result.problems)


def test_missing_file_and_empty_file(tmp_path: Path) -> None:
    missing = load_contacts(tmp_path / "nope.csv")
    assert any("not found" in p for p in missing.problems)
    empty = tmp_path / "empty.csv"
    empty.write_text("\n\n", encoding="utf-8")
    assert any("empty" in p for p in load_contacts(empty).problems)
    header_only = tmp_path / "header.csv"
    header_only.write_text("email,role\n", encoding="utf-8")
    result = load_contacts(header_only)
    assert result.contacts == []
    assert any("no contact rows" in p for p in result.problems)


def test_row_level_errors(tmp_path: Path) -> None:
    path = tmp_path / "contacts.csv"
    path.write_text(
        "email,role\n"
        ",MERN\n"
        "not-an-email,AI\n"
        "ok@acme.test,\n"
        "good@acme.test,MERN\n",
        encoding="utf-8",
    )
    result = load_contacts(path)
    statuses = [(c.status, c.status_detail) for c in result.contacts]
    assert statuses[0] == ("error", "email is empty")
    assert statuses[1][0] == "error" and "invalid email" in statuses[1][1]
    assert statuses[2] == ("ready", "")
    assert statuses[3][0] == "ready"


def test_resume_override_and_duplicate_columns(tmp_path: Path) -> None:
    path = tmp_path / "contacts.csv"
    path.write_text(
        "email,role,resume,Resume,notes\n"
        "a@x.test,MERN,resumes/a.pdf; resumes/b.pdf,ignored,hello\n",
        encoding="utf-8",
    )
    result = load_contacts(path)
    assert any("Duplicate column 'resume'" in p for p in result.problems)
    assert result.headers == ["email", "role", "resume", "notes"]
    contact = result.contacts[0]
    assert contact.resume_override == ("resumes/a.pdf", "resumes/b.pdf")
    assert contact.fields["resume"] == "resumes/a.pdf; resumes/b.pdf"


def test_invalid_utf8_contacts_file_reports_problem_instead_of_crashing(tmp_path: Path) -> None:
    path = tmp_path / "contacts.csv"
    path.write_bytes(b"email,role\n\xff\xfe@x.test,MERN\n")
    result = load_contacts(path)
    assert result.contacts == []
    assert any("not valid UTF-8" in problem for problem in result.problems)


def test_oversized_csv_field_reports_problem_instead_of_crashing(tmp_path: Path) -> None:
    path = tmp_path / "contacts.csv"
    path.write_text("email,role,notes\na@x.test,MERN," + "x" * 200_000 + "\n", encoding="utf-8")
    result = load_contacts(path)
    assert result.contacts == []
    assert any("Cannot parse contacts file" in problem for problem in result.problems)


def test_append_contact_creates_csv_with_standard_columns(tmp_path: Path) -> None:
    path = tmp_path / "contacts.csv"

    append_contact(
        path,
        {
            "email": "new@example.com",
            "role": "MERN",
            "company": "Example, Inc.",
            "skills": "React; TypeScript",
        },
    )

    result = load_contacts(path)
    assert result.problems == []
    assert result.headers == [
        "email",
        "name",
        "company",
        "role",
        "location",
        "skills",
        "job_link",
        "source",
        "resume",
    ]
    assert len(result.contacts) == 1
    assert result.contacts[0].email == "new@example.com"
    assert result.contacts[0].company == "Example, Inc."
    assert result.contacts[0].fields["skills"] == "React; TypeScript"


def test_append_contact_preserves_existing_rows_and_adds_missing_columns(tmp_path: Path) -> None:
    path = tmp_path / "contacts.csv"
    path.write_text("Email,Role,Notes\nexisting@example.com,AI,keep this\n", encoding="utf-8")

    append_contact(path, {"email": "new@example.com", "role": "MERN", "name": "New Recruiter"})

    result = load_contacts(path)
    assert result.problems == []
    assert len(result.contacts) == 2
    assert result.contacts[0].email == "existing@example.com"
    assert result.contacts[0].fields["notes"] == "keep this"
    assert result.contacts[1].name == "New Recruiter"


def test_append_contact_rejects_duplicate_without_changing_file(tmp_path: Path) -> None:
    path = tmp_path / "contacts.csv"
    original = "email,role\nExisting@Example.com,MERN\n"
    path.write_text(original, encoding="utf-8")

    try:
        append_contact(path, {"email": "existing@example.com", "role": "AI"})
    except ValueError as exc:
        assert "already in the contacts file" in str(exc)
    else:
        raise AssertionError("Expected duplicate contact to be rejected")

    assert path.read_text(encoding="utf-8") == original


def test_append_contact_quotes_skill_delimiters_in_semicolon_csv(tmp_path: Path) -> None:
    path = tmp_path / "contacts.txt"
    path.write_text("email;role\n", encoding="utf-8")

    append_contact(path, {"email": "new@example.com", "role": "MERN", "skills": "React; TypeScript"})

    result = load_contacts(path)
    assert result.problems == []
    assert result.delimiter == ";"
    assert result.contacts[0].fields["skills"] == "React; TypeScript"
