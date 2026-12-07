import json

from .. import llm


def assess_citation_relevance(ref_number, context_text, summary_text, client):
    """Ask the LLM how relevant one mention of reference ``[ref_number]`` is.

    Returns {"score": int 0-10 or None, "explanation": str}. Score 0 means the
    excerpt is only a reference list entry; 1-10 rates a substantive mention.
    The score is None if the reply couldn't be parsed.
    """
    prompt = f"""
You are an expert academic researcher. Your task is to evaluate the contextual relevance of the citation [{ref_number}] in the provided text excerpt, and to clearly explain your reasoning.

Here is the text excerpt where [{ref_number}] is mentioned:
-----------------------------
{context_text}
-----------------------------

Below is the summary of the cited paper corresponding to [{ref_number}]:
-----------------------------
{summary_text}
-----------------------------

Instructions:
1. First, decide if this mention is substantive (i.e., the text engages with the paper’s content, methods, or results) or if it is merely a bibliographic reference.
2. If the excerpt is only a reference list entry (just publication details with no discussion), then:
   - score: 0
   - explanation: "Reference list entry with no substantive discussion."
3. If the mention is substantive, rate its relevance on a scale from 1 to 10 using these guidelines:
   - 10: The text provides a detailed, direct discussion of the paper’s methods and results.
   - 7-9: The text contains an important contextual reference that significantly influences the discussion.
   - 4-6: The text offers general background information about the paper.
   - 1-3: The mention is peripheral or only minimally discussed.
4. Give the score, then a detailed explanation that explicitly states the evidence and reasoning behind it. Mention key phrases or elements from both the excerpt and the paper summary that informed your judgment.

Return JSON only, no commentary, in exactly this format:
{{"score": <integer 0-10>, "explanation": "<your detailed 2-3 sentence analysis, including key evidence and reasoning>"}}
"""
    reply = llm.chat(
        client,
        messages=[{"role": "user", "content": prompt}],
        response_format={"type": "json_object"},
        max_tokens=200,
        temperature=0.2,
        top_p=0.95,
    )
    return _parse_assessment(reply, ref_number)


def _parse_assessment(reply, ref_number):
    try:
        data = json.loads(reply or "")
        score = data.get("score")
        explanation = str(data.get("explanation") or "").strip()
    except (json.JSONDecodeError, AttributeError):
        print(f"Could not parse relevance reply for [{ref_number}]: {reply!r}")
        return {"score": None, "explanation": "Assessment could not be parsed."}

    # Accept 7 or "7", reject anything outside 0-10.
    try:
        score = int(score)
    except (TypeError, ValueError):
        score = None
    if score is not None and not 0 <= score <= 10:
        score = None
    if score is None:
        print(f"Invalid relevance score for [{ref_number}]: {reply!r}")
    return {"score": score, "explanation": explanation}


def process_citation_mentions(citation_mentions, enriched, client):
    """Assess every mention of every reference that has an abstract.

    ``citation_mentions`` maps a bibliography number to its mentions, and
    ``enriched`` maps the same numbers to papers; either may key by int or str.
    Returns {ref number (str): [{excerpt, page, score, assessment}]}, where
    ``assessment`` is the LLM's explanation.
    """
    papers = {str(ref): paper for ref, paper in enriched.items()}
    assessments = {}

    for ref, text_excerpts in citation_mentions.items():
        ref_number = str(ref)
        # sometimes the OCR freaks out and finds citations that don't exist...
        paper = papers.get(ref_number)
        if not paper:
            continue
        summary_text = paper.get("abstract")
        if not summary_text:
            print(f"Skipping [{ref_number}]: No abstract available.")
            continue

        print(f"Processing {len(text_excerpts)} mentions for [{ref_number}]...")
        ref_assessments = []
        for idx, mention in enumerate(text_excerpts, 1):
            # Handle both old format (string) and new format (dict with text/page)
            if isinstance(mention, dict):
                text = mention.get("text", "")
                page = mention.get("page", 1)
            else:
                text = mention
                page = 1

            print(f"  Assessing mention {idx}/{len(text_excerpts)}...")
            try:
                result = assess_citation_relevance(
                    ref_number, text, summary_text, client
                )
                ref_assessments.append(
                    {
                        "excerpt": text,
                        "page": page,
                        "score": result["score"],
                        "assessment": result["explanation"],
                    }
                )
            except Exception as e:
                print(f"Error processing mention {idx}: {str(e)}")
                ref_assessments.append(
                    {
                        "excerpt": text,
                        "page": page,
                        "score": None,
                        "assessment": "Assessment failed",
                        "error": str(e),
                    }
                )
        assessments[ref_number] = ref_assessments

    return assessments


def assign_scores_to_enriched_papers(enriched_papers, citation_assessments):
    """Assign relevance scores to the reference_mentions of each paper.

    Keyed by (ref number, excerpt) so the same paragraph can carry
    different per-ref pages — e.g. an intro paragraph cites [21] on page 1
    and [3] on page 2; a text-only key would collapse those into one page.
    Preserves the original mention dict (including ``occurrences``) so
    downstream anchor resolution can still see every marker.
    """
    assessment_lookup = {}
    for ref_number, assessments in citation_assessments.items():
        for assessment in assessments:
            assessment_lookup[(str(ref_number), assessment["excerpt"])] = assessment

    for ref, paper in enriched_papers.items():
        ref_number = str(ref)

        if "reference_mentions" in paper and paper["reference_mentions"]:
            updated_mentions = []
            for mention in paper["reference_mentions"]:
                if isinstance(mention, dict):
                    base = dict(mention)
                    mention_text = base.get("text", "")
                    base["page"] = base.get("page", 1)
                else:
                    base = {"text": mention, "page": 1}
                    mention_text = mention

                assessment = assessment_lookup.get((ref_number, mention_text))
                if assessment:
                    base["relevance_score"] = assessment["score"]
                    base["assessment"] = assessment["assessment"]
                else:
                    base["relevance_score"] = None
                    base["assessment"] = "No assessment available"
                updated_mentions.append(base)
            paper["reference_mentions"] = updated_mentions
        else:
            print(f"No reference_mentions found for [{ref_number}].")

    return enriched_papers
