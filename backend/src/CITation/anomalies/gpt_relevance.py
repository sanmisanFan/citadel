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


def score_reference_mentions(enriched, client):
    """Score how relevant each in-text mention of each reference is, in place.

    For every paper in ``enriched`` (a bibliography number -> paper dict), each
    of its ``reference_mentions`` gets ``relevance_score`` (0-10, or None) and
    ``assessment`` (the LLM's explanation). Papers without an abstract can't be
    judged; their mentions get a None score. Mentions are replaced by copies,
    so the dicts in the pipeline's separate reference_mentions map stay as
    extracted, and keep their other fields (``occurrences``, ``page``, ...).

    Returns the number of mentions sent to the LLM.
    """
    assessed = 0
    for ref, paper in enriched.items():
        ref_number = str(ref)
        mentions = paper.get("reference_mentions") or []
        if not mentions:
            print(f"No reference_mentions found for [{ref_number}].")
            continue

        summary_text = paper.get("abstract")
        if summary_text:
            print(f"Processing {len(mentions)} mentions for [{ref_number}]...")
        else:
            print(f"Skipping [{ref_number}]: No abstract available.")

        scored = []
        for idx, mention in enumerate(mentions, 1):
            # Older parsers gave bare strings instead of {text, page, ...}.
            mention = (
                dict(mention)
                if isinstance(mention, dict)
                else {"text": mention, "page": 1}
            )
            mention.setdefault("page", 1)

            if not summary_text:
                mention["relevance_score"] = None
                mention["assessment"] = "No assessment available"
            else:
                print(f"  Assessing mention {idx}/{len(mentions)}...")
                assessed += 1
                try:
                    result = assess_citation_relevance(
                        ref_number, mention.get("text", ""), summary_text, client
                    )
                    mention["relevance_score"] = result["score"]
                    mention["assessment"] = result["explanation"]
                except Exception as e:
                    print(f"Error processing mention {idx}: {e}")
                    mention["relevance_score"] = None
                    mention["assessment"] = "Assessment failed"
            scored.append(mention)
        paper["reference_mentions"] = scored

    return assessed
