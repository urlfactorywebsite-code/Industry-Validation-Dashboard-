import io
import math
import pandas as pd
import pytest
from fastapi import HTTPException
from app.config import settings
from app.services.file_validation import analyze_upload


def _make_csv_bytes(rows: list[list[str]], delimiter: str = ",", bom: bool = False) -> bytes:
    lines = [delimiter.join(row) for row in rows]
    text = "\n".join(lines)
    encoding = "utf-8-sig" if bom else "utf-8"
    return text.encode(encoding)


def _make_xlsx_bytes(rows: list[list[str]]) -> bytes:
    buf = io.BytesIO()
    df = pd.DataFrame(rows)
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, header=False)
    return buf.getvalue()


@pytest.mark.parametrize("row_count", [100, 200, 500, 600, 700, 1000, 2500])
def test_analyze_various_row_counts(row_count):
    rows = [["Email", "Company"]]
    for i in range(row_count):
        domain_idx = i % 60
        rows.append([f"user{i}@company{domain_idx}.example", f"Company {domain_idx}"])

    result = analyze_upload("leads.csv", _make_csv_bytes(rows))
    summary = result["summary"]

    assert summary["total_rows"] == row_count
    assert summary["valid_unique"] == row_count
    assert summary["blank_count"] == 0
    assert summary["invalid_count"] == 0
    assert summary["duplicate_count"] == 0
    assert summary["unique_domains"] == min(row_count, 60)
    assert summary["domains_to_research"] == min(row_count, 60)
    assert summary["estimated_batches"] == math.ceil(summary["domains_to_research"] / settings.batch_size)
    assert len(result["rows"]) == row_count
    assert result["issues"] == []


def test_analyze_messy_sheet_reports_issues_without_rejecting():
    rows = [
        ["Email Address", "Notes"],
        ["alice@acme.example", "valid 1"],
        ["", "blank row 3"],
        ["not-an-email", "invalid row 4"],
        ["ALICE@acme.example", "duplicate row 5"],
        ["bob@gmail.com", "generic row 6"],
        ["carol@beta.example", "valid 2"],
    ]
    result = analyze_upload("messy.xlsx", _make_xlsx_bytes(rows))
    summary = result["summary"]

    assert summary["total_rows"] == 6
    assert summary["valid_unique"] == 3
    assert summary["blank_count"] == 1
    assert summary["invalid_count"] == 1
    assert summary["duplicate_count"] == 1
    assert summary["generic_count"] == 1
    assert summary["unique_domains"] == 3
    assert summary["domains_to_research"] == 2

    issue_types = [(i["row"], i["type"]) for i in result["issues"]]
    assert issue_types == [(3, "blank"), (4, "invalid"), (5, "duplicate")]


def test_analyze_csv_variants_headerless_semicolon_bom_and_formats():
    rows = [
        ["Jane Doe <jane@alpha.example>,", "Alpha"],
        ["mailto:john@beta.example,", "Beta"],
        ["sara@gamma.example", "Gamma"],
    ]
    content = _make_csv_bytes(rows, delimiter=";", bom=True)
    result = analyze_upload("headerless.csv", content)
    summary = result["summary"]

    assert summary["has_header"] is False
    assert summary["columns"] == ["Column 1", "Column 2"]
    assert summary["email_column"] == "Column 1"
    assert [r["email"] for r in result["rows"]] == [
        "jane@alpha.example",
        "john@beta.example",
        "sara@gamma.example",
    ]


def test_analyze_explicit_column_override_by_name_and_index():
    rows = [
        ["Primary", "Secondary Contact", "Name"],
        ["info@one.example", "ops@two.example", "One"],
        ["sales@three.example", "ceo@four.example", "Three"],
    ]
    content = _make_csv_bytes(rows)

    by_name = analyze_upload("cols.csv", content, email_column="secondary contact")
    assert by_name["summary"]["email_column"] == "Secondary Contact"
    assert [r["email"] for r in by_name["rows"]] == ["ops@two.example", "ceo@four.example"]

    by_index = analyze_upload("cols.csv", content, email_column="2")
    assert by_index["summary"]["email_column"] == "Secondary Contact"
    assert [r["email"] for r in by_index["rows"]] == ["ops@two.example", "ceo@four.example"]


def test_analyze_error_cases():
    with pytest.raises(HTTPException) as empty_exc:
        analyze_upload("empty.csv", b"")
    assert empty_exc.value.status_code == 400

    with pytest.raises(HTTPException) as header_only_exc:
        analyze_upload("header.csv", b"Email,Name\n")
    assert header_only_exc.value.status_code == 400

    with pytest.raises(HTTPException) as bad_type_exc:
        analyze_upload("notes.pdf", b"hello@example.com")
    assert bad_type_exc.value.status_code == 400


def test_analyze_txt_email_only_datasets():
    txt_bytes = (
        "alice@acme.example\n"
        "\n"
        "not-an-email\n"
        "mailto:bob@beta.example\n"
        "ALICE@acme.example\n"
        "Jane Doe <jane@gamma.example>;\n"
        "user1@delta.example, user2@epsilon.example\n"
    ).encode("utf-8")

    result = analyze_upload("emails.txt", txt_bytes)
    summary = result["summary"]

    assert summary["has_header"] is False
    assert summary["columns"] == ["Column 1"]
    assert summary["email_column"] == "Column 1"
    assert summary["valid_unique"] == 5
    assert summary["blank_count"] == 1
    assert summary["invalid_count"] == 1
    assert summary["duplicate_count"] == 1
    assert [r["email"] for r in result["rows"]] == [
        "alice@acme.example",
        "bob@beta.example",
        "jane@gamma.example",
        "user1@delta.example",
        "user2@epsilon.example",
    ]

    with pytest.raises(HTTPException) as empty_txt:
        analyze_upload("empty.txt", b"\n   \n")
    assert empty_txt.value.status_code == 400

    with pytest.raises(HTTPException) as no_email_exc:
        analyze_upload("no_email.csv", b"Company,City\nAcme,Boston\n")
    assert no_email_exc.value.status_code == 400
    assert "Company" in str(no_email_exc.value.detail)

    with pytest.raises(HTTPException) as all_bad_exc:
        analyze_upload("all_bad.csv", b"Email\nbad1\nbad2\n")
    assert all_bad_exc.value.status_code == 400
    assert all_bad_exc.value.detail["summary"]["valid_unique"] == 0
    assert len(all_bad_exc.value.detail["issues"]) == 2
