"""Last-resort abstract lookup via the LLM."""

from .. import llm


def fetch_abstract(gpt_client, title: str, doi: str = None) -> str | None:
    """Ask the LLM for a paper's abstract from its training data.

    Less reliable than S2/OpenAlex (CreateAI has no hosted web search tool).
    Returns None if there is no client or the model doesn't know the paper.
    """
    if not gpt_client:
        return None

    identifier = f"DOI: {doi}" if doi else f"Title: {title}"

    prompt = f"""Find the abstract for this academic paper:
{identifier}

If you can find the paper's abstract, return ONLY the abstract text verbatim.
If you cannot find the abstract, return exactly: NOT_FOUND

Do not include any other text, explanations, or formatting."""

    try:
        result = llm.chat(
            gpt_client,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=500,
            temperature=0.1,
        )
        result = (result or "").strip()

        if result == "NOT_FOUND" or len(result) < 50:
            print(f"DEBUG: GPT fallback could not find abstract for: {title}")
            return None

        print(f"DEBUG: GPT fallback found abstract for: {title}")
        return result

    except Exception as e:
        print(f"DEBUG: GPT fallback failed for {title}: {e}")
        return None
