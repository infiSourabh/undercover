"""Each context tool against the real files."""

import json

import pytest

from context import library


def _load(text: str) -> dict:
    return json.loads(text)


def test_lookup_term_matches_any_case_and_names_its_file():
    found = _load(library.lookup_term("unattended"))
    assert found["term"] == "Unattended"
    assert "sight" in found["definition"]
    assert found["file"] == "glossary.yaml"
    assert found["source"]["owner"] == "Legal"
    assert found["source"]["reviewed"] == "2026-09-01"


def test_an_unknown_term_lists_the_glossary():
    found = _load(library.lookup_term("not-a-term"))
    assert "Unattended" in found["terms"]
    assert "definition" not in found


def test_describe_fields_plans_rules_and_reference():
    fields = _load(library.describe_fields("claim"))
    assert fields["file"] == "data_dictionary.yaml"
    assert any(item["field"] == "claim_id" for item in fields["fields"])
    plan = _load(library.get_plan("premium"))
    assert plan["plan"]["deductible"] == 50
    assert "emergency_medical" in plan["deductible_applies_to"]
    assert plan["source"]["system"] == "Policy administration"
    rules = _load(library.get_claim_rules())
    assert any(rule["rule"] == "repeat_claims" for rule in rules["rules"])
    facts = _load(library.search_reference_data("tropical storm marisol"))
    assert facts["facts"]
    assert facts["facts"][0]["topic"] == "events"
    assert facts["file"] == "reference_data.yaml"


def test_document_search_and_section_name_the_file():
    found = _load(library.search_documents("Trip Delay"))
    assert found["sections"]
    assert all(section["file"].endswith(".md") for section in found["sections"])
    assert all("owner" in section["source"] for section in found["sections"])
    section = _load(library.read_section("claims_manual", 14))
    assert section["number"] == 14
    assert section["file"] == "claims_manual.md"
    assert section["source"]["system"] == "Claims operations"
    assert "---" not in section["text"]


def test_a_missing_section_is_an_error():
    with pytest.raises(ValueError, match="not found"):
        library.read_section("policy_wording", 99)


def test_seed_views_drop_the_front_matter():
    body, version = library.document_body("claims_manual")
    assert version == "2026.2"
    assert not body.startswith("---")
    assert "3. Trip Delay" not in body
    wording, wording_version = library.document_body("policy_wording")
    assert wording_version == "2026.1"
    assert "3. Trip Delay" in wording
    assert library.plans_for_seed()["plans"][1]["deductible"] == 50
