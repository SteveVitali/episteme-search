"""The personal-data scanner (es.ingest.personal_data; M0.4 AC 16; REQ-B2-16). Every planted value is synthetic."""

from __future__ import annotations

import pytest

from es.ingest.personal_data import Finding, PersonalDataKind, scan_metadata, scan_text

EMAIL, PHONE, POSTAL = PersonalDataKind.EMAIL, PersonalDataKind.TELEPHONE, PersonalDataKind.POSTAL_ADDRESS


@pytest.mark.parametrize(
    ("text", "kinds"),
    [
        ("Contact jane.roe@gazette.example for tips", {EMAIL}),
        ("tips+desk@news.tribune.test", {EMAIL}),
        ("Call 555-010-0199 today", {PHONE}),
        ("(555) 010-0199", {PHONE}),
        ("+1 555.010.0199", {PHONE}),
        ("1-555-010-0199", {PHONE}),
        ("She lives at 1234 Elm Street.", {POSTAL}),
        ("Office: 42 North Example Ave", {POSTAL}),
        ("Write to P.O. Box 1234", {POSTAL}),
        ("Springfield, IL 62701", {POSTAL}),
        ("Anytown, CA 90210-1234", {POSTAL}),
        ("jane@gazette.example, 555-010-0199, 9 Main St", {EMAIL, PHONE, POSTAL}),
        ("By Jane Roe and John Doe", set()),
        ("Updated 2026-01-01 at 10:30", set()),
        ("The vote was 210-205 with 3 abstentions", set()),
        ("Room 555 on floor 10, ext. 0199", set()),
        ("Section 4 of the Act", set()),
    ],
)
def test_scan_text(text: str, kinds: set[PersonalDataKind]) -> None:
    assert scan_text(text) == kinds


def test_scan_metadata_names_field_and_kind_and_never_the_value() -> None:
    findings = scan_metadata(
        {
            "title": "Council votes on budget",
            "authors": ["Jane Roe", "desk@gazette.example"],
            "description": "Call 555-010-0199 or visit 10 Main Street",
            "section": None,
        }
    )
    assert findings == [
        Finding("authors", EMAIL),
        Finding("description", POSTAL),
        Finding("description", PHONE),
    ]
    assert "555" not in repr(findings)
    assert "@" not in repr(findings)
