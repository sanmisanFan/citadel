from CITation.data.process_references import process_markdown_string, parse_references
from CITation.data.raw_ref_to_json import PaperProcessor

from CITation.data.citation_graph_builder import (
    author_citation_counts,
    build_author_graph,
)

from pathlib import Path
import pytest
import json

data_dir = Path(__file__).parent / "data"


# test that we correctly detect when there are no references in a paper
def test_process_references_no_references(sample_no_ref):
    with pytest.raises(ValueError):
        process_markdown_string(sample_no_ref)


def test_process_references(test_md):
    reference_mentions, raw_references = process_markdown_string(test_md)
    print(reference_mentions, raw_references)
    assert len(raw_references) == 25


def test_process_references_sample(sample):
    reference_mentions, raw_references = process_markdown_string(sample)
    print(reference_mentions, raw_references)
    assert len(raw_references) == 58


# TODO: tests need to be done in order correctly
@pytest.mark.slow
def test_parsing_samples(sample, gpt_client):
    reference_mentions, raw_references = process_markdown_string(sample)
    parsed = parse_references(gpt_client, raw_references)
    with open(data_dir / "sample_parsed_refs.json", "w") as f:
        json.dump(parsed, f)


def test_sample_paper_processor(sample, gpt_client, test_paper_metadata):
    reference_mentions, raw_references = process_markdown_string(sample)
    pp = PaperProcessor()
    with open(data_dir / "sample_parsed_refs.json", "r") as f:
        parsed = json.load(f)
    enriched, entities = pp.process_papers(
        parsed, reference_mentions, test_paper_metadata
    )

    with open(data_dir / "sample_enriched.json", "w") as f:
        json.dump(enriched, f)

    with open(data_dir / "sample_entity_keys.json", "w") as f:
        json.dump(entities, f)


@pytest.mark.slow
def test_paper_processor(test_md, gpt_client, test_paper_metadata):
    reference_mentions, raw_references = process_markdown_string(test_md)

    parsed = parse_references(gpt_client, raw_references)
    pp = PaperProcessor()
    enriched, entities = pp.process_papers(
        parsed, reference_mentions, test_paper_metadata
    )

    print(enriched)
    with open(data_dir / "enriched.json", "w") as f:
        json.dump(enriched, f)

    with open(data_dir / "entity_keys.json", "w") as f:
        json.dump(entities, f)


def test_author_graph():
    with open(data_dir / "entity_keys.json", "r") as f:
        citations = json.load(f)["citations"]

    ag = build_author_graph(author_citation_counts(citations), citations)
    print(ag)


def test_hop2_reference_reuses_known_paper_and_its_venue(monkeypatch):
    monkeypatch.setenv("S2_API_KEY", "test")
    pp = PaperProcessor()
    a = pp._resolve_author(name="Ann Lee")
    enriched = [
        {
            "title": "P1",
            "author": [a],
            "venue": "Journal One",
            "ref_id": 1,
            "doi": "10.1/p1",
            "enriched_references": [
                # Same paper as P1 (DOI differs only in case), venue spelled differently.
                {
                    "title": "P1",
                    "doi": "https://doi.org/10.1/P1",
                    "author": [a],
                    "venue": "J. One",
                },
                {"title": "New", "author": [a], "venue": "Journal Two"},
            ],
        }
    ]

    _, entities = pp.assign_entity_keys(
        enriched, {"title": "M", "authors": ["Ann Lee"], "year": "2026"}
    )

    refs = enriched[0]["enriched_references"]
    assert [r["citation_key"] for r in refs] == ["citation-1", "citation-2"]
    assert [r["venue"] for r in refs] == ["venue-1", "venue-2"]
    assert [v["standardized_name"] for v in entities["venues"]] == [
        "Journal One",
        "Journal Two",
    ]
    assert entities["authors"] == [
        {"id": a, "raw_name": "Ann Lee", "standardized_name": "Ann Lee", "orcid": None}
    ]
