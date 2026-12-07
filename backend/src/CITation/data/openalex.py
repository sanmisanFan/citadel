"""OpenAlex /works client, plus helpers for reading fields off OpenAlex works.

https://docs.openalex.org/api-entities/works
All requests go through the cache, which also spaces them out per host.
"""

import os

from .. import cache

URL = "https://api.openalex.org/works"
CHUNK_SIZE = 100  # max OR'd ids per ids.openalex filter
DOI_BATCH_SIZE = 50  # max OR'd DOIs per doi filter


def _strip_doi_url(doi):
    return doi.replace("https://doi.org/", "").replace("http://doi.org/", "")


def work_venue(work):
    """Venue name from a work (host_venue was removed from the API)."""
    source = (work.get("primary_location") or {}).get("source") or {}
    return source.get("display_name")


def work_abstract(work):
    """Rebuild an abstract from the work's abstract_inverted_index."""
    index = work.get("abstract_inverted_index")
    if not index:
        return None
    words = sorted(
        (pos, word) for word, positions in index.items() for pos in positions
    )
    return " ".join(word for _, word in words) or None


def work_authors(work):
    """[{name, orcid}] in author order."""
    return [
        {
            "name": authorship.get("author", {}).get("display_name"),
            "orcid": authorship.get("author", {}).get("orcid"),
        }
        for authorship in work.get("authorships", [])
    ]


def work_refs(work) -> list[str] | None:
    """Referenced and related work ids, or None if there are none."""
    refs = work.get("referenced_works", []) + work.get("related_works", [])
    return refs or None


class OpenAlexClient:
    def __init__(self, request_delay=0.5):
        self.request_delay = request_delay
        # Optional. Without a key, OpenAlex requests draw on a small free daily
        # budget shared by everyone on this IP address.
        api_key = os.getenv("OPENALEX_API_KEY", "").strip()
        self.auth = {"api_key": api_key} if api_key else None
        # Set once OpenAlex answers 429; later calls from this client are skipped.
        self.unavailable = False

    def _get(self, params, timeout=15):
        """GET /works through the cache and return the JSON body.

        Sends OPENALEX_API_KEY when set (kept out of the cache key). Once
        OpenAlex answers 429 (rate limit or exhausted daily budget), it is
        skipped for the rest of this run, so failing calls aren't retried
        dozens of times; the next run tries again. Returns None in that case.
        Other HTTP errors raise.
        """
        if self.unavailable:
            return None
        response = cache.request(
            "openalex",
            "GET",
            URL,
            params=params,
            secret_params=self.auth,
            timeout=timeout,
            max_age=cache.API_TTL,
            min_interval=self.request_delay,
        )
        if response.status_code == 429:
            self.unavailable = True
            hint = "" if self.auth else " Set OPENALEX_API_KEY to use your own budget."
            print(
                "WARNING: OpenAlex refused the request (429), skipping OpenAlex for "
                f"the rest of this run.{hint} Response: {response.text[:200]}"
            )
            return None
        response.raise_for_status()
        return response.json()

    def search_title(self, title):
        """Best title match, or None."""
        print(f"DEBUG: Fetching OpenAlex details for title: {title}")
        try:
            data = self._get({"filter": f"title.search:{title}", "per-page": 1})
            if data is None:
                return None
            if data.get("results"):
                print("DEBUG: Received OpenAlex data:", data["results"][0])
                return data["results"][0]
            print("DEBUG: No results found on OpenAlex for title:", title)
            return None
        except Exception as e:
            print(f"DEBUG: OpenAlex API request failed for title {title}: {e}")
            return None

    def lookup_by_dois(self, parsed_data):
        """Look up parsed references by DOI. Returns {ref_id: work}."""
        doi_to_ref = {
            _strip_doi_url(p["doi"]): p["ref_id"]
            for p in parsed_data
            if p.get("doi") and p.get("ref_id")
        }
        if not doi_to_ref:
            print("DEBUG: No DOIs found for OpenAlex batch lookup")
            return {}

        results = {}
        dois = list(doi_to_ref)
        print(f"DEBUG: OpenAlex batch lookup for {len(dois)} DOIs...")

        for i in range(0, len(dois), DOI_BATCH_SIZE):
            batch = dois[i : i + DOI_BATCH_SIZE]
            params = {"filter": "doi:" + "|".join(batch), "per-page": DOI_BATCH_SIZE}
            try:
                data = self._get(params, timeout=30)
                if data is None:
                    break
                for work in data.get("results", []):
                    # OpenAlex returns the DOI as a full URL.
                    ref_id = doi_to_ref.get(_strip_doi_url(work.get("doi") or ""))
                    if ref_id:
                        results[ref_id] = work
                        print(
                            f"DEBUG: Found OpenAlex data for ref {ref_id} via batch DOI lookup"
                        )
            except Exception as e:
                print(f"DEBUG: OpenAlex batch DOI lookup failed: {e}")

        print(f"DEBUG: OpenAlex batch lookup found {len(results)}/{len(dois)} papers")
        return results

    def get_works(self, work_ids):
        """Fetch up to CHUNK_SIZE works by OpenAlex id, or None on failure."""
        # One request: ?filter=ids.openalex:{id1}|{id2}|... per-page must cover
        # them all; the default page size is 25, which silently dropped the rest.
        short_ids = [x.split("/")[-1] for x in work_ids]
        params = {
            "filter": "ids.openalex:" + "|".join(short_ids),
            "per-page": len(short_ids),
        }
        try:
            data = self._get(params)
            if data is None:
                return None
            print(
                f"DEBUG: Received {len(data['results'])} OpenAlex works for {len(short_ids)} ids"
            )
            return data["results"]
        except Exception as e:
            print(
                f"DEBUG: Error fetching OpenAlex work details for {len(short_ids)} ids: {e}"
            )
            return None
