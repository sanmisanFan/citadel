"""Last-resort abstract lookup via the LLM."""

import logging

from .. import llm

logger = logging.getLogger(__name__)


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
            logger.debug("GPT fallback could not find abstract for: %s", title)
            return None

        logger.debug("GPT fallback found abstract for: %s", title)
        return result

    except Exception as e:
        logger.debug("GPT fallback failed for %s: %s", title, e)
        return None
