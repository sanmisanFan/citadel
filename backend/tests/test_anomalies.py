import re
import pytest
import json
from pathlib import Path
from threading import Event

from CITation.anomalies import gpt_relevance
from CITation.anomalies.gpt_relevance import (
    score_reference_mentions,
)
from CITation.anomalies.author_sus import find_citation_rings
from CITation.data.citation_graph_builder import author_citation_counts
from CITation.anomalies.issues import IssueIds
from CITation.anomalies.detect_anomalies import (
    build_anchors_from_mention,
    mark_cited_issues,
    find_anomalies,
    generate_anomalous_json,
    generate_scc_anomalies,
)

from CITation.data.process_references import process_markdown_string

data_dir = Path(__file__).parent / "data"


def load_entities():
    with open(data_dir / "entity_keys.json", "r") as f:
        entities = json.load(f)
    return entities["citations"], entities["authors"], entities["venues"]


@pytest.mark.slow
def test_citation_relevance(sample_enriched, gpt_client):
    score_reference_mentions(sample_enriched, gpt_client)

    with open(data_dir / "updated_enriched.json", "w") as f:
        json.dump(sample_enriched, f)


def test_citation_scoring_reports_completion_while_an_earlier_context_is_running(monkeypatch):
    release_first_context = Event()
    calls = []
    updates = []

    def assess(ref_number, text, summary, client):
        calls.append(text)
        if text == "repeated context":
            assert release_first_context.wait(5), "No progress from another context"
        if text == "failed context":
            raise ValueError("Could not score context")
        return {"score": 5, "explanation": "Relevant."}

    def progress(kind, message):
        updates.append((kind, message))
        release_first_context.set()

    monkeypatch.setattr(gpt_relevance, "assess_citation_relevance", assess)
    enriched = {
        "1": {
            "abstract": "A paper about citations.",
            "reference_mentions": [
                {"text": "repeated context", "page": 2},
                "failed context",
                {"text": "repeated context", "page": 4},
            ],
        },
        "2": {"reference_mentions": ["missing abstract context"]},
    }
    assessed = score_reference_mentions(enriched, client=None, progress_fn=progress)

    assert assessed == 3
    assert sorted(calls) == ["failed context", "repeated context"]
    assert updates == [
        ("progress", "Checked 1 of 2 citation contexts."),
        ("progress", "Checked 2 of 2 citation contexts."),
    ]
    relevant = {"relevance_score": 5, "assessment": "Relevant."}
    assert enriched["1"]["reference_mentions"] == [
        {"text": "repeated context", "page": 2, **relevant},
        {
            "text": "failed context",
            "page": 1,
            "relevance_score": None,
            "assessment": "Assessment failed",
        },
        {"text": "repeated context", "page": 4, **relevant},
    ]


def test_sus_authors():
    citations, authors, venues = load_entities()
    rings = find_citation_rings(author_citation_counts(citations), citations)

    print(rings)


def test_anomalies():
    with open(data_dir / "updated_enriched.json", "r") as f:
        enriched = json.load(f)
    citations, authors, venues = load_entities()
    rings = find_citation_rings(author_citation_counts(citations), citations)
    anomalies = find_anomalies(enriched, rings, citations)
    print(anomalies)


def test_build_anchors_from_mention_emits_one_anchor_per_occurrence():
    text = "Prior work [3] improved results. Follow-up studies [3] replicated them."
    mention = {
        "text": text,
        "occurrences": [
            {
                "char_offset": text.index("[3]"),
                "page": 2,
                "marker_bbox": {"x": 10, "y": 20, "width": 5, "height": 6},
                "page_width": 612,
                "page_height": 792,
                "ref_label": "[3]",
            },
            {
                "char_offset": text.rindex("[3]"),
                "page": 4,
                "marker_bbox": {"x": 30, "y": 40, "width": 5, "height": 6},
                "page_width": 612,
                "page_height": 792,
                "ref_label": "[3]",
            },
        ],
    }

    anchors = build_anchors_from_mention(mention)

    assert len(anchors) == 2
    assert anchors[0]["page"] == 2
    assert anchors[0]["sentence"] == "Prior work [3] improved results."
    assert anchors[0]["ref_label"] == "[3]"
    assert anchors[1]["page"] == 4
    assert anchors[1]["sentence"] == "Follow-up studies [3] replicated them."
    assert anchors[1]["ref_label"] == "[3]"


def test_score_reference_mentions_preserves_occurrences_and_per_ref_page(
    monkeypatch,
):
    """Same paragraph carries different per-ref pages (e.g. the intro
    paragraph that cites [21] on page 1 and [3] on page 2). Each ref's mention
    keeps its own page and ``occurrences`` and gets its own score.
    """
    intro_text = (
        "Critical problems slip through: statistical inconsistencies [21], "
        "citation manipulation [10,37], and retracted sources [3]."
    )
    enriched_papers = {
        "21": {
            "citation_key": "citation-21",
            "abstract": "About 21.",
            "reference_mentions": [
                {
                    "text": intro_text,
                    "page": 1,
                    "occurrences": [
                        {
                            "char_offset": intro_text.index("[21]"),
                            "page": 1,
                            "marker_bbox": {"x": 10, "y": 20, "width": 5, "height": 6},
                            "page_width": 612,
                            "page_height": 792,
                            "ref_label": "[21]",
                        }
                    ],
                }
            ],
        },
        "3": {
            "citation_key": "citation-3",
            "abstract": "About 3.",
            "reference_mentions": [
                {
                    "text": intro_text,
                    "page": 2,
                    "occurrences": [
                        {
                            "char_offset": intro_text.index("[3]"),
                            "page": 2,
                            "marker_bbox": {"x": 30, "y": 40, "width": 5, "height": 6},
                            "page_width": 612,
                            "page_height": 792,
                            "ref_label": "[3]",
                        }
                    ],
                }
            ],
        },
    }
    replies = {
        "21": '{"score": 1, "explanation": "Low relevance."}',
        "3": '{"score": 2, "explanation": "Weak support."}',
    }

    def fake_chat(client, messages, **kw):
        ref = re.search(r"citation \[(\d+)\]", messages[0]["content"]).group(1)
        return replies[ref]

    monkeypatch.setattr(gpt_relevance.llm, "chat", fake_chat)
    original = enriched_papers["21"]["reference_mentions"][0]

    assert score_reference_mentions(enriched_papers, client=None) == 2

    m21 = enriched_papers["21"]["reference_mentions"][0]
    m3 = enriched_papers["3"]["reference_mentions"][0]

    assert m21["page"] == 1
    assert m3["page"] == 2
    assert m21["occurrences"][0]["page"] == 1
    assert m3["occurrences"][0]["page"] == 2
    assert (m21["relevance_score"], m21["assessment"]) == (1, "Low relevance.")
    assert (m3["relevance_score"], m3["assessment"]) == (2, "Weak support.")
    assert "relevance_score" not in original  # scored copies, not the originals


def test_generate_anomalous_json_uses_first_anchor_page():
    text = "Prior work [8] improved results. Follow-up studies [8] replicated them."
    enriched = {
        "paper-1": {
            "citation_key": "citation-8",
            "reference_mentions": [
                {
                    "text": text,
                    "relevance_score": 2,
                    "assessment": "Weak support.",
                    "occurrences": [
                        {
                            "char_offset": text.index("[8]"),
                            "page": 6,
                            "marker_bbox": {"x": 11, "y": 22, "width": 5, "height": 6},
                            "page_width": 612,
                            "page_height": 792,
                            "ref_label": "[8]",
                        },
                        {
                            "char_offset": text.rindex("[8]"),
                            "page": 9,
                            "marker_bbox": {"x": 33, "y": 44, "width": 5, "height": 6},
                            "page_width": 612,
                            "page_height": 792,
                            "ref_label": "[8]",
                        },
                    ],
                }
            ],
        }
    }

    anomalous = generate_anomalous_json(enriched, IssueIds())
    issue = anomalous["identifiedIssue"][0]

    assert issue["page"] == 6
    assert issue["page"] == issue["anchors"][0]["page"]
    assert [anchor["page"] for anchor in issue["anchors"]] == [6, 9]
    assert issue["explanation"] == "Weak support."


def test_generate_scc_anomalies_collects_all_anchor_pages_and_keeps_primary_page():
    text_one = "The manuscript discusses prior work [5]."
    text_two = "Replication evidence for [5] appears later."
    citations = {
        "citation-0": {
            "author": ["author-1"],
            "hop": 0,
            "title": "Current Manuscript",
            "cite_number": 0,
            "venue": None,
        },
        "citation-5": {
            "author": ["author-1"],
            "hop": 1,
            "title": "Prior Work",
            "cite_number": 5,
            "venue": None,
        },
    }
    enriched = {
        "paper-5": {
            "citation_key": "citation-5",
            "reference_mentions": [
                {
                    "text": text_one,
                    "occurrences": [
                        {
                            "char_offset": text_one.index("[5]"),
                            "page": 3,
                            "marker_bbox": {"x": 10, "y": 10, "width": 5, "height": 6},
                            "page_width": 612,
                            "page_height": 792,
                            "ref_label": "[5]",
                        }
                    ],
                },
                {
                    "text": text_two,
                    "occurrences": [
                        {
                            "char_offset": text_two.index("[5]"),
                            "page": 7,
                            "marker_bbox": {"x": 20, "y": 20, "width": 5, "height": 6},
                            "page_width": 612,
                            "page_height": 792,
                            "ref_label": "[5]",
                        }
                    ],
                },
            ],
        }
    }
    hop1_sccs_data = {
        "nodes": [{"id": "author-1", "group": 1}],
        "links": [],
    }

    anomalies = generate_scc_anomalies(
        citations,
        enriched,
        flagged_citation_keys=set(),
        issue_ids=IssueIds(),
        author_to_group={n["id"]: n["group"] for n in hop1_sccs_data["nodes"]},
        manuscript_authors={
            a for c in citations.values() if c.get("hop") == 0 for a in c["author"]
        },
    )

    assert len(anomalies) == 1
    issue = anomalies[0]
    assert issue["category"]["name"] == "selfCitation"
    assert issue["page"] == 3
    assert issue["page"] == issue["anchors"][0]["page"]
    assert [anchor["page"] for anchor in issue["anchors"]] == [3, 7]


def test_mark_cited_issues_sets_citation_and_author_flags():
    citations = {
        "citation-0": {"hop": 0, "author": ["me"]},
        "citation-1": {"hop": 1, "author": ["a", "b"]},
        "citation-2": {"hop": 1, "author": ["b", "c"]},
        "citation-3": {"hop": 2, "author": ["d"]},
    }
    authors = [{"id": x} for x in ("me", "a", "b", "c", "d")]
    anomalous = {
        "identifiedIssue": [
            {"id": "issue-1", "paper": ["citation-1"]},
            {"id": "issue-2", "paper": ["citation-1", "citation-3"]},
            {"id": "issue-3", "paper": []},  # e.g. a statistical issue
        ]
    }

    mark_cited_issues(citations, authors, anomalous)

    assert {k: (c["id"], c["has_issue"]) for k, c in citations.items()} == {
        "citation-0": ("citation-0", False),
        "citation-1": ("citation-1", True),
        "citation-2": ("citation-2", False),
        "citation-3": ("citation-3", True),
    }
    # Only authors of flagged hop-1 references count.
    assert [a["id"] for a in authors if a["has_issue"]] == ["a", "b"]


def test_find_anomalies_issue_ids_are_unique_across_checks():
    """Three low-relevance issues on citation-1, then a ring on citation-2.
    The ring issue used to be numbered from the highest flagged *citation*
    number (citation-1 -> issue-2), colliding with an existing issue."""
    weak = {"text": "x", "page": 1, "relevance_score": 2, "assessment": "Weak."}
    enriched = {
        "1": {"citation_key": "citation-1", "reference_mentions": [weak] * 3},
        "2": {
            "citation_key": "citation-2",
            "reference_mentions": [weak | {"relevance_score": 8}],
        },
        "3": {"citation_key": "citation-3", "reference_mentions": []},  # unreferenced
    }
    citations = {
        "citation-0": {"hop": 0, "author": ["me"]},
        "citation-1": {"hop": 1, "author": ["a"]},
        "citation-2": {"hop": 1, "author": ["ring"]},
        "citation-3": {"hop": 1, "author": ["b"]},
    }
    rings = {"ring": 1}
    issue_ids = IssueIds()

    issues = find_anomalies(enriched, rings, citations, issue_ids)["identifiedIssue"]
    issues += generate_statistical_anomalies_stub(issue_ids)

    assert [(i["id"], i["category"]["name"]) for i in issues] == [
        ("issue-1", "lowRelevancy"),
        ("issue-2", "lowRelevancy"),
        ("issue-3", "lowRelevancy"),
        ("issue-4", "citationRing"),
        ("issue-5", "unreferenced"),
        ("issue-6", "stat"),
    ]


def generate_statistical_anomalies_stub(issue_ids):
    # Stands in for a later check sharing the same id sequence.
    return [{"id": issue_ids.next(), "category": {"name": "stat"}}]


def test_ring_flags_match_for_new_and_existing_issues():
    """A reference with one ring author on the manuscript and one off it is
    both a self-citation and a ring, whether or not it already has a
    low-relevance issue."""
    weak = {"text": "x", "page": 1, "relevance_score": 2, "assessment": "Weak."}
    enriched = {
        "1": {"citation_key": "citation-1", "reference_mentions": [weak]},
        "2": {
            "citation_key": "citation-2",
            "reference_mentions": [weak | {"relevance_score": 8}],
        },
    }
    both = ["me", "other"]
    citations = {
        "citation-0": {"hop": 0, "author": ["me"]},
        "citation-1": {"hop": 1, "author": both},
        "citation-2": {"hop": 1, "author": both},
    }
    rings = {"me": 1, "other": 1}

    issues = find_anomalies(enriched, rings, citations)["identifiedIssue"]

    assert [
        (i["paper"], i["category"]["name"], i["category"]["options"]) for i in issues
    ] == [
        (["citation-1"], "lowRelevancy", {"citationRing": True, "selfCitation": True}),
        (["citation-2"], "selfCitation", {"citationRing": True, "selfCitation": True}),
    ]
