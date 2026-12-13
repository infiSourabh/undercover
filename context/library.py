"""The context files, read once when the process starts."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

ROOT = Path(__file__).resolve().parent
HEADING = re.compile(r"^## (\d+)\. (.+)$")

GLOSSARY = "glossary.yaml"
DICTIONARY = "data_dictionary.yaml"
PLANS = "plans.yaml"
RULES = "claim_rules.yaml"
REFERENCE = "reference_data.yaml"
WORDING = "policy_wording.md"
MANUAL = "claims_manual.md"
DOCUMENTS = {"policy_wording": WORDING, "claims_manual": MANUAL}


def _read(name: str) -> Any:
    return yaml.safe_load((ROOT / name).read_text(encoding="utf-8"))


def _front_matter(name: str) -> tuple[dict[str, Any], str]:
    text = (ROOT / name).read_text(encoding="utf-8")
    _open, matter, body = text.split("---", 2)
    loaded = yaml.safe_load(matter)
    return loaded, body.strip()


def _sections(name: str, body: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    number: int | None = None
    title = ""
    lines: list[str] = []
    for line in body.splitlines():
        match = HEADING.match(line)
        if match:
            if number is not None:
                found.append(_section(name, number, title, lines))
            number = int(match.group(1))
            title = match.group(2)
            lines = [line]
        elif number is not None:
            lines.append(line)
    if number is not None:
        found.append(_section(name, number, title, lines))
    return found


def _section(name: str, number: int, title: str, lines: list[str]) -> dict[str, Any]:
    return {
        "document": name,
        "number": number,
        "heading": f"{number}. {title}",
        "title": title,
        "text": "\n".join(lines).strip(),
    }


def _source(loaded: dict[str, Any]) -> dict[str, str]:
    source = loaded["source"]
    return {
        "system": source["system"],
        "owner": source["owner"],
        "reviewed": str(source["reviewed"]),
    }


def _answer(file: str, source: dict[str, str], payload: dict[str, Any]) -> str:
    return json.dumps({"file": file, "source": source, **payload})


_glossary = _read(GLOSSARY)
_dictionary = _read(DICTIONARY)
_plans = _read(PLANS)
_rules = _read(RULES)
_reference = _read(REFERENCE)
_wording_meta, _wording_body = _front_matter(WORDING)
_manual_meta, _manual_body = _front_matter(MANUAL)
_glossary_source = _source(_glossary)
_dictionary_source = _source(_dictionary)
_plans_source = _source(_plans)
_rules_source = _source(_rules)
_reference_source = _source(_reference)
_document_sources = {
    "policy_wording": _source(_wording_meta),
    "claims_manual": _source(_manual_meta),
}
_document_versions = {
    "policy_wording": str(_wording_meta["version"]),
    "claims_manual": str(_manual_meta["version"]),
}
_document_bodies = {"policy_wording": _wording_body, "claims_manual": _manual_body}
_document_sections = {
    "policy_wording": _sections("policy_wording", _wording_body),
    "claims_manual": _sections("claims_manual", _manual_body),
}


def document_body(name: str) -> tuple[str, str]:
    """The stored body and version for seeding. The front matter is not included."""
    return _document_bodies[name], _document_versions[name]


def plans_for_seed() -> dict[str, Any]:
    """Plans, the deductible list and the add-ons, for the payout tables."""
    return _plans


def lookup_term(term: str) -> str:
    """A glossary term, or the terms the glossary defines."""
    folded = term.casefold()
    for item in _glossary["terms"]:
        if item["term"].casefold() == folded:
            return _answer(
                GLOSSARY,
                _glossary_source,
                {
                    "term": item["term"],
                    "definition": item["definition"],
                    "sections": item["sections"],
                },
            )
    names = [item["term"] for item in _glossary["terms"]]
    return _answer(GLOSSARY, _glossary_source, {"terms": names})


def describe_fields(record: str) -> str:
    """The data dictionary's fields for a claim, a policy or a previous claim."""
    for item in _dictionary["records"]:
        if item["record"] == record:
            return _answer(
                DICTIONARY,
                _dictionary_source,
                {
                    "record": record,
                    "description": item["description"],
                    "fields": item["fields"],
                },
            )
    raise ValueError(f"Record {record} is not in the data dictionary.")


def get_plan(plan: str) -> str:
    """One plan's limits, waiting periods, deductible and add-ons."""
    found = next((item for item in _plans["plans"] if item["plan"] == plan), None)
    if found is None:
        raise ValueError(f"Plan {plan} is not one of economy, premium or first.")
    return _answer(
        PLANS,
        _plans_source,
        {
            "plan": found,
            "deductible_applies_to": _plans["deductible_applies_to"],
            "add_ons": _plans["add_ons"],
        },
    )


def get_claim_rules() -> str:
    """The claim rules."""
    return _answer(RULES, _rules_source, {"rules": _rules["rules"]})


def search_reference_data(query: str) -> str:
    """Facts that contain every word of the query, each with its topic."""
    words = query.casefold().split()
    found = []
    for topic in _reference["topics"]:
        for fact in topic["facts"]:
            folded = fact.casefold()
            if all(word in folded for word in words):
                found.append({"topic": topic["topic"], "fact": fact})
    return _answer(REFERENCE, _reference_source, {"facts": found})


def search_documents(query: str) -> str:
    """Sections whose heading or text contains the query."""
    folded = query.casefold()
    found = []
    for name, sections in _document_sections.items():
        file = DOCUMENTS[name]
        for section in sections:
            if (
                folded in section["heading"].casefold()
                or folded in section["text"].casefold()
            ):
                found.append(
                    {**section, "file": file, "source": _document_sources[name]}
                )
    return json.dumps({"sections": found})


def read_section(document: str, number: int) -> str:
    """One numbered section of the policy wording or the claims manual."""
    sections = _document_sections.get(document)
    if sections is None:
        raise ValueError(f"Document {document} is not policy_wording or claims_manual.")
    found = next((item for item in sections if item["number"] == number), None)
    if found is None:
        raise ValueError(f"Section {number} not found in {document}.")
    return _answer(DOCUMENTS[document], _document_sources[document], found)
