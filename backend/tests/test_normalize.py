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


def test_process_citation_mentions_matches_int_and_str_keys(monkeypatch):
    replies = iter(
        ['{"score": 2, "explanation": "a"}', '{"score": 9, "explanation": "b"}']
    )
    monkeypatch.setattr(gpt_relevance.llm, "chat", lambda client, **kw: next(replies))

    mentions = {1: [{"text": "x", "page": 3}], "2": ["y"], 5: ["no such paper"]}
    enriched = {"1": {"abstract": "A"}, 2: {"abstract": "B"}}

    out = gpt_relevance.process_citation_mentions(mentions, enriched, client=None)

    assert out == {
        "1": [{"excerpt": "x", "page": 3, "score": 2, "assessment": "a"}],
        "2": [{"excerpt": "y", "page": 1, "score": 9, "assessment": "b"}],
    }
    json.dumps(out)  # stays serializable for the debug dump
