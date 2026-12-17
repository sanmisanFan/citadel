"""Semantic Scholar Graph API client.

https://api.semanticscholar.org/api-docs
All requests go through the cache, which also spaces them out per host.
"""

import json
import logging
import os

import requests

from .. import cache
from .normalize import normalize_doi

logger = logging.getLogger(__name__)

URL = "https://api.semanticscholar.org/graph/v1"
MIN_INTERVAL = 1.0  # seconds between requests, whatever the caller asks for

# Fields for hop-2 references.
REF_FIELDS = (
    "title,authors.name,authors.authorId,authors.externalIds,"
    "venue,year,citationCount,fieldsOfStudy,externalIds,paperId"
)
# Fields for hop-1 papers: also their references, PDF link, and TLDR.
PAPER_FIELDS = REF_FIELDS + ",openAccessPdf,references,tldr"

BATCH_LIMIT = 500  # max ids per /paper/batch request


def _add_pdf_url(paper):
    pdf = paper.get("openAccessPdf") or {}
    paper["pdf_url"] = pdf.get("url") or None
    return paper


class SemanticScholarClient:
    def __init__(self, request_delay=0.5, max_retries=3):
        self.api_key = os.getenv("S2_API_KEY", "")
        if not self.api_key:
            raise ValueError("No Semantic Scholar API key was provided.")
        self.request_delay = request_delay
        self.max_retries = max_retries
        # Set once S2 answers 429 after retries, so the run can report gaps.
        self.rate_limited = False

    def _request(self, namespace, method, path, timeout=15, headers=None, **kwargs):
        response = cache.request(
            namespace,
            method,
            f"{URL}{path}",
            headers={"x-api-key": self.api_key, **(headers or {})},
            timeout=timeout,
            min_interval=max(self.request_delay, MIN_INTERVAL),
            retry_attempts=self.max_retries,
            **kwargs,
        )
        if response.status_code == 429 and not self.rate_limited:
            self.rate_limited = True
            logger.warning("Semantic Scholar rate limited this analysis (HTTP 429).")
        return response

    def search_title(self, title):
        """Return the paperId of the best title match, or None.

        The match endpoint only returns a few fields, so callers fetch the
        full record with get_paper.
        """
        logger.debug("Searching Semantic Scholar for title: %s", title)
        # https://api.semanticscholar.org/api-docs/#tag/Paper-Data/operation/get_graph_paper_title_search
        try:
            response = self._request(
                "s2",
                "GET",
                "/paper/search/match",
                params={
                    "query": title,
                    "fields": "paperId,title,venue,year,authors",
                    "limit": 1,
                },
                max_age=cache.API_TTL,
                cache_statuses=(200, 404),  # 404 = no title match
            )
            logger.debug(
                "Semantic Scholar search response status: %s", response.status_code
            )
            response.raise_for_status()
            data = response.json()
            if data.get("data"):
                first_paper = data["data"][0]
                logger.debug("Found paper via title search: %s", first_paper)
                return first_paper["paperId"]
            logger.debug("No results found for title search.")
            return None
        except Exception as e:
            logger.debug("S2 title search error: %s", e)
            return None

    def get_paper(self, paper_id):
        """Full record (PAPER_FIELDS plus pdf_url) for one paper, or None."""
        logger.debug("Fetching Semantic Scholar details for paper ID: %s", paper_id)
        try:
            response = self._request(
                "s2",
                "GET",
                f"/paper/{paper_id}",
                params={"fields": PAPER_FIELDS},
                max_age=cache.API_TTL,
                cache_statuses=(200, 404),
            )
            logger.debug(
                "Semantic Scholar API response status: %s", response.status_code
            )
            response.raise_for_status()
            data = response.json()
            logger.debug("Received Semantic Scholar data: %s", data)
            return _add_pdf_url(data)
        except requests.exceptions.RequestException as e:
            logger.debug("API request failed for paper ID %s: %s", paper_id, e)
            return None

    def get_papers(self, ids, fields, timeout=30):
        """POST /paper/batch with a per-paper cache.

        Each id is cached on its own (with `fields`), so a paper fetched for
        one manuscript is reused by any later batch that includes it. Only
        uncached ids go over the network, in chunks of BATCH_LIMIT.
        Returns a list aligned with `ids`, with None for unavailable papers.
        A rate limit stops further fetches but keeps the papers already found.
        Raises requests exceptions if a request fails otherwise.
        """
        found = {}
        missing = []
        for pid in ids:
            hit = cache.get("s2_paper", cache.make_key(pid, fields), cache.API_TTL)
            if hit is cache.MISSING:
                missing.append(pid)
            else:
                found[pid] = hit
        if ids:
            logger.debug(
                "S2 batch: %s/%s papers cached", len(ids) - len(missing), len(ids)
            )

        for i in range(0, len(missing), BATCH_LIMIT):
            chunk = missing[i : i + BATCH_LIMIT]
            response = self._request(
                None,  # cached per paper below, not per request
                "POST",
                "/paper/batch",
                timeout=timeout,
                params={"fields": fields},
                data=json.dumps({"ids": chunk}),
                headers={"Content-Type": "application/json"},
            )
            logger.debug(
                "Semantic Scholar API response status: %s", response.status_code
            )
            if response.status_code == 429:
                break
            response.raise_for_status()
            for pid, paper in zip(chunk, response.json()):
                found[pid] = paper
                cache.put("s2_paper", cache.make_key(pid, fields), paper)

        return [found.get(pid) for pid in ids]

    def get_references(self, refs):
        """Records (REF_FIELDS) for a paper's `references` list, or None on failure."""
        # S2 can list a reference with a title but no paperId.
        ids = [r["paperId"] for r in refs if r["paperId"] is not None]
        logger.debug(
            "Fetching Semantic Scholar details for multiple paper ids: %s",
            ",".join(ids),
        )
        try:
            return self.get_papers(ids, REF_FIELDS, timeout=15)
        except (requests.exceptions.RequestException, ValueError) as e:
            logger.debug("API request failed for paper ID %s: %s", ",".join(ids), e)
            return None

    def lookup_by_identifiers(self, parsed_data):
        """Look up parsed references by DOI (preferred) or arXiv id.

        Returns {ref_id: paper record (PAPER_FIELDS plus pdf_url)} for the
        papers S2 found.
        """
        id_to_ref = {}  # S2 identifier -> ref_id
        for paper in parsed_data:
            doi = normalize_doi(paper.get("doi"))
            if doi:
                id_to_ref[f"DOI:{doi}"] = paper.get("ref_id")
            elif paper.get("arxiv_id"):
                id_to_ref[f"ARXIV:{paper['arxiv_id']}"] = paper.get("ref_id")

        if not id_to_ref:
            logger.debug("No DOIs or arXiv IDs found for batch lookup")
            return {}

        ids = list(id_to_ref)
        logger.debug("Batch looking up %s papers by DOI/arXiv", len(ids))
        results = {}
        # Chunk here too, so one failed request only loses its own chunk.
        for i in range(0, len(ids), BATCH_LIMIT):
            chunk = ids[i : i + BATCH_LIMIT]
            try:
                papers = self.get_papers(chunk, PAPER_FIELDS)
            except (requests.exceptions.RequestException, ValueError) as e:
                logger.debug("Batch lookup failed: %s", e)
                continue
            for s2_id, paper in zip(chunk, papers):
                if paper is not None:  # S2 returns null for not found
                    ref_id = id_to_ref[s2_id]
                    results[ref_id] = _add_pdf_url(paper)
                    logger.debug("Found paper for ref %s via batch lookup", ref_id)

        logger.debug("Batch lookup found %s/%s papers", len(results), len(ids))
        return results
