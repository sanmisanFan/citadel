import json

import pytest

from CITation.data.normalize import normalize_doi
from CITation.anomalies import gpt_relevance


@pytest.mark.parametrize(
    "raw",
    [
        "10.1234/ABC.def",
        "https://doi.org/10.1234/abc.DEF",
        "http://dx.doi.org/10.1234/abc.def",
        "doi:10.1234/abc.def",
        "  10.1234/abc.def ",
    ],
)
def test_normalize_doi_variants_match(raw):
    assert normalize_doi(raw) == "10.1234/abc.def"


@pytest.mark.parametrize("raw", [None, "", "https://doi.org/"])
def test_normalize_doi_empty(raw):
    assert normalize_doi(raw) is None


@pytest.mark.parametrize(
    "reply, score, explanation",
    [
        ('{"score": 2, "explanation": " Weak support. "}', 2, "Weak support."),
        ('{"score": "7", "explanation": "Fine."}', 7, "Fine."),
        ('{"score": 11, "explanation": "Out of range."}', None, "Out of range."),
        ('{"explanation": "No score."}', None, "No score."),
        ("Score: 3\nExplanation: not JSON", None, "Assessment could not be parsed."),
        (None, None, "Assessment could not be parsed."),
    ],
)
def test_parse_assessment(reply, score, explanation):
    assert gpt_relevance._parse_assessment(reply, 1) == {
        "score": score,
        "explanation": explanation,
    }


def test_score_reference_mentions_handles_missing_abstract_and_bad_replies(
    monkeypatch,
):
    # Mentions are scored concurrently, so reply by excerpt, not by call order.
    def chat(client, messages, **kw):
        if "\nx\n" in messages[0]["content"]:
            return '{"score": 2, "explanation": "a"}'
        return "not json"

    monkeypatch.setattr(gpt_relevance.llm, "chat", chat)

    enriched = {
        1: {"abstract": "A", "reference_mentions": [{"text": "x", "page": 3}, "y"]},
        "2": {"reference_mentions": [{"text": "z"}]},  # no abstract: not sent
        3: {"abstract": "C"},  # no mentions
    }

    assert gpt_relevance.score_reference_mentions(enriched, client=None) == 2

    assert enriched[1]["reference_mentions"] == [
        {"text": "x", "page": 3, "relevance_score": 2, "assessment": "a"},
        {
            "text": "y",
            "page": 1,
            "relevance_score": None,
            "assessment": "Assessment could not be parsed.",
        },
    ]
    assert enriched["2"]["reference_mentions"] == [
        {
            "text": "z",
            "page": 1,
            "relevance_score": None,
            "assessment": "No assessment available",
        }
    ]
    json.dumps(enriched)  # stays serializable for the debug dump
