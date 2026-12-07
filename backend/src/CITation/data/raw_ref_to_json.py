from .datatypes import PaperMetadata
from .gpt_abstract import fetch_abstract
from .openalex import OpenAlexClient, work_abstract, work_authors, work_refs, work_venue
from .semantic_scholar import SemanticScholarClient
from . import openalex
from typing import Literal
import uuid

# TODO: Make agnostic to LLM choice
# also, is using an LLM really the best way to do this?
# could we not just do this programatically?
# even if it is the best way to do it, do we need to run the LLM on each entry separately?
# would not just throwing the entire dict at the LLM work fine?

# TODO: Use Pydantic to type and validate the metadata we're getting
MetadataSource = Literal["S2", "OpenAlex"] | None


def _norm_orcid(orcid):
    """'https://orcid.org/0000-0002-1825-0097' and '0000-0002-1825-0097' -> same key."""
    if not orcid:
        return None
    return orcid.strip().rstrip("/").rsplit("/", 1)[-1].upper() or None


def _norm_name(name):
    """Case/whitespace-insensitive key for name matching."""
    return " ".join(name.split()).casefold() if name else None


def _norm_doi(doi):
    if not doi:
        return None
    doi = doi.strip().lower()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        doi = doi.removeprefix(prefix)
    return doi or None


def _venue_type(name):
    """Guess a venue's type from its name."""
    name = (name or "").lower()
    if not name:
        return "Unknown"
    if any(kw in name for kw in ("conference", "symposium", "workshop", "proceedings")):
        return "Conference"
    if any(kw in name for kw in ("journal", "transactions", "review", "letters")):
        return "Journal"
    if "arxiv" in name:
        return "Preprint"
    return "Unknown"


def _source_str(author_names, title, venue, year):
    """Short citation string, e.g. 'A. Smith et al. "Title", Venue, 2020.'"""
    authors = (
        f"{author_names[0]} et al."
        if len(author_names) > 2
        else ", ".join(author_names)
    ) or "Unknown"
    parts = [f'"{title or "Unknown title"}"', venue, year]
    return f"{authors.rstrip('.')}. " + ", ".join(str(x) for x in parts if x) + "."


# warns the user that the references for the paper cannot be extracted
# TODO: ask user for location on disk or skip missing reference.
def missing_reference_callback_debug(x):
    print(f"References for paper {x} cannot be extracted. Missing PDF.")


class PaperProcessor:
    def __init__(
        self,
        max_retries=3,
        request_delay=0.5,
        missing_ref_callback=missing_reference_callback_debug,
        gpt_client=None,
    ):
        self.max_retries = max_retries
        self.request_delay = request_delay
        self.missing_ref_callback = missing_ref_callback
        self.gpt_client = gpt_client
        self.s2 = SemanticScholarClient(request_delay)
        self.openalex = OpenAlexClient(request_delay)

        self.orcid_to_author = {}
        self.name_to_author = {}
        self.raw_name_to_author = {}
        self.s2_to_author = {}
        self.author_map = {}

    def _resolve_author(self, name=None, raw_name=None, s2_id=None, orcid=None):
        """Return the entity key for an author, merging into an existing entry when
        ORCID, S2 id, or (normalized) name matches. Used for both hops, so an
        author seen as a hop-1 and hop-2 author gets a single key."""
        orcid = _norm_orcid(orcid)
        name = " ".join(name.split()) if name else None
        raw_name = " ".join(raw_name.split()) if raw_name else None
        name_n, raw_n = _norm_name(name), _norm_name(raw_name)

        key = (orcid and self.orcid_to_author.get(orcid)) or (
            s2_id and self.s2_to_author.get(s2_id)
        )
        if not key:
            # Name matches are weaker evidence: skip an entry whose IDs disagree.
            for index, n in (
                (self.name_to_author, name_n),
                (self.name_to_author, raw_n),
                (self.raw_name_to_author, raw_n),
            ):
                k = index.get(n) if n else None
                if k:
                    existing = self.author_map[k]
                    if (orcid and existing["orcid"] and existing["orcid"] != orcid) or (
                        s2_id and existing["s2_id"] and existing["s2_id"] != s2_id
                    ):
                        continue
                    key = k
                    break

        if key:
            author = self.author_map[key]
        else:
            key = str(uuid.uuid4())
            author = {"name": None, "s2_id": None, "orcid": None, "raw_name": None}
            self.author_map[key] = author

        # Fill gaps only; an API name replaces a placeholder copied from raw_name.
        if name and (not author["name"] or author["name"] == author["raw_name"]):
            author["name"] = name
        author["raw_name"] = author["raw_name"] or raw_name
        author["s2_id"] = author["s2_id"] or s2_id
        author["orcid"] = author["orcid"] or orcid
        author["name"] = author["name"] or author["raw_name"]

        if author["orcid"]:
            self.orcid_to_author.setdefault(author["orcid"], key)
        if author["s2_id"]:
            self.s2_to_author.setdefault(author["s2_id"], key)
        for n in (name_n, _norm_name(author["name"])):
            if n:
                self.name_to_author.setdefault(n, key)
        if raw_n:
            self.raw_name_to_author.setdefault(raw_n, key)
        return key

    def _merge_authors(self, parsed_authors, s2_authors, openalex_authors):
        """Resolve a paper's author list to entity keys.

        Names and ids come from S2 when it has authors, else OpenAlex. PDF names
        (raw_name) are paired by position: the bibliography lists the same authors
        in the same order, possibly truncated. OpenAlex ORCIDs fill gaps in S2
        authors only when both lists are the same length; otherwise positions may
        not line up and an ORCID could be attached to the wrong person, which would
        then merge two different people.
        """
        api_authors = s2_authors or openalex_authors
        orcid_fill = (
            openalex_authors
            if s2_authors and len(openalex_authors) == len(s2_authors)
            else []
        )
        keys = []
        for i in range(max(len(parsed_authors), len(api_authors))):
            raw_name = parsed_authors[i] if i < len(parsed_authors) else None
            api = (api_authors[i] if i < len(api_authors) else None) or {}
            orcid = (api.get("externalIds") or {}).get("ORCID") or api.get("orcid")
            if not orcid and i < len(orcid_fill):
                orcid = orcid_fill[i].get("orcid")
            if not (api.get("name") or raw_name):
                continue
            keys.append(
                self._resolve_author(
                    name=api.get("name"),
                    raw_name=raw_name,
                    s2_id=api.get("authorId"),
                    orcid=orcid,
                )
            )
        return keys

    # process papers leads here, start of the processing
    def enrich_paper_data(self, parsed_data):
        print("DEBUG: Starting enrichment of GPT parsed data")
        enriched = []

        # First, batch lookup papers by DOI/arXiv ID on Semantic Scholar
        batch_results = self.s2.lookup_by_identifiers(parsed_data)
        print(f"DEBUG: S2 batch lookup returned {len(batch_results)} results")

        # Also batch lookup on OpenAlex by DOI for papers that may need it
        openalex_batch_results = self.openalex.lookup_by_dois(parsed_data)
        print(
            f"DEBUG: OpenAlex batch lookup returned {len(openalex_batch_results)} results"
        )

        for i, paper in enumerate(parsed_data, 1):
            title = paper.get("title")
            if not title:
                print(f"DEBUG: Paper {i} has no title. Skipping enrichment.")
                continue

            # Check if we already have S2 data from batch lookup
            ref_id = paper.get("ref_id")
            s2_data = batch_results.get(ref_id)

            # Fall back to title search if batch lookup didn't find it
            if s2_data:
                print(f"DEBUG: Paper {i} found via batch DOI/arXiv lookup")
            else:
                print(
                    f"DEBUG: Searching Semantic Scholar for paper {i} with title: {title}"
                )
                # this gets the paper id from semantic scholar, but we need to hit their API again for the rest of the metadata.
                paper_id = self.s2.search_title(title)

                if paper_id:
                    print(f"DEBUG: Found paper ID {paper_id} for paper {i}")
                    s2_data = self.retry_api_call(self.s2.get_paper, paper_id)
                else:
                    print(
                        f"DEBUG: No paper found in Semantic Scholar for paper {i} with title: {title}"
                    )

            # Use OpenAlex when S2 found nothing, has no references, or lacks ORCIDs.
            needs_openalex = (
                not s2_data
                or not s2_data.get("references")
                or any(
                    not (a.get("externalIds") or {}).get("ORCID")
                    for a in s2_data.get("authors") or []
                )
            )
            openalex_data = None
            if needs_openalex:
                openalex_data = openalex_batch_results.get(
                    ref_id
                ) or self.openalex.search_title(title)
            if not (s2_data or openalex_data):
                print(f"DEBUG: No data found for paper {i} on S2 or OpenAlex.")
            enriched.append(self._merge_data(paper, s2_data, openalex_data))
        return enriched

    def _merge_data(self, parsed=None, s2=None, openalex=None, hop=1):
        """Build one paper record from the PDF parse and/or S2 and OpenAlex records.

        Used for hop-1 papers (parsed + whatever S2/OpenAlex found, possibly
        nothing) and hop-2 references (a single S2 or OpenAlex record). Precedence
        is S2, then OpenAlex, then the parse, except venue, which prefers the
        parse's standardized name. Hop-1 records also get references and an
        abstract; hop-2 records skip both (no per-reference LLM calls).
        Returns {} for a hop-2 reference that neither source had.
        """
        parsed, s2, oa = parsed or {}, s2 or {}, openalex or {}
        if hop > 1 and not (s2 or oa):
            return {}

        s2_ext = s2.get("externalIds") or {}
        oa_venue = work_venue(oa) if oa else None
        title = (
            s2.get("title")
            or oa.get("title")
            or oa.get("display_name")
            or parsed.get("title")
        )
        doi = _norm_doi(s2_ext.get("DOI") or oa.get("doi") or parsed.get("doi"))

        external_ids = dict(s2_ext)
        if oa.get("id"):
            external_ids["OpenAlex"] = oa["id"]
        if doi:
            external_ids.setdefault("DOI", doi)

        merged = {
            "title": title,
            "author": self._merge_authors(
                parsed.get("authors") or [],
                s2.get("authors") or [],
                work_authors(oa) if oa else [],
            ),
            "year": s2.get("year") or oa.get("publication_year") or parsed.get("year"),
            "venue": parsed.get("venue") or s2.get("venue") or oa_venue,
            "raw_venue": parsed.get("raw_venue")
            or s2.get("venue")
            or oa_venue
            or parsed.get("venue"),
            "citation_count": s2.get("citationCount") or oa.get("cited_by_count") or 0,
            "fields_of_study": s2.get("fieldsOfStudy")
            or [
                c["display_name"]
                for c in oa.get("concepts") or []
                if c.get("display_name")
            ],
            "external_ids": external_ids,
            "semantic_scholar_id": s2.get("paperId"),
            "pdf_url": s2.get("pdf_url")
            or (oa.get("best_oa_location") or {}).get("pdf_url"),
            "arxiv_id": parsed.get("arxiv_id") or s2_ext.get("ArXiv"),
            "doi": doi,
        }
        if "ref_id" in parsed:
            merged["ref_id"] = parsed["ref_id"]

        if hop == 1:
            if s2.get("references"):
                merged["references"], merged["ref_source"] = s2["references"], "s2"
            elif oa and work_refs(oa):
                merged["references"], merged["ref_source"] = (
                    work_refs(oa),
                    "openalex",
                )
            else:
                merged["references"], merged["ref_source"] = None, None

            abstract = (
                parsed.get("abstract")
                or (s2.get("tldr") or {}).get("text")
                or work_abstract(oa)
                or fetch_abstract(self.gpt_client, title, doi)
            )
            merged["abstract"] = abstract
            if not (s2 or oa):
                merged["could_not_find"] = True

        return merged

    def assign_entity_keys(self, enriched, manuscript: PaperMetadata):
        """Key every paper, author, and venue and build the lists the frontend uses.

        Hop-1 papers and their hop-2 references get citation keys (a hop-2
        reference that matches a known paper reuses its key). The manuscript
        itself is added as citation-0 (hop 0); its authors are resolved through
        the same indices as everyone else, so a manuscript author who also
        appears in a reference gets a single key.

        Returns (papers_by_ref_id, entities) where entities is
        {"citations": {key: citation}, "authors": [author], "venues": [venue]}.
        """
        citations = {}
        venue_names = {}  # venue name -> venue key
        citation_index = {}  # (id_type, value) -> citation key

        def venue_key(venue):
            if not venue:
                return None
            venue = str(venue)
            return venue_names.setdefault(venue, f"venue-{len(venue_names) + 1}")

        def paper_ids(paper):
            # Ordered by match priority.
            ext = paper.get("external_ids") or {}
            ids = [
                ("doi", _norm_doi(paper.get("doi") or ext.get("DOI"))),
                ("openalex", ext.get("OpenAlex")),
                ("s2", paper.get("semantic_scholar_id")),
                ("title", _norm_name(paper.get("title"))),
            ]
            return [i for i in ids if i[1]]

        def new_citation_key():
            return f"citation-{len(citations) + 1}"

        # Pass 1: hop-1 papers. Every bibliography entry gets its own key.
        papers = {}
        for i, paper in enumerate(enriched, 1):
            key = new_citation_key()
            citations[key] = paper
            for pid in paper_ids(paper):
                citation_index.setdefault(pid, key)

            paper["source"] = _source_str(
                [self.author_map[a]["name"] or "?" for a in paper.get("author", [])],
                paper.get("title"),
                paper.get("raw_venue") or paper.get("venue"),
                paper.get("year"),
            )
            paper["citation_key"] = key
            paper["cite_number"] = paper.get("ref_id") or i
            paper["venue"] = venue_key(paper.get("venue"))
            paper["hop"] = 1
            papers[paper.get("ref_id") or key] = paper

        # Pass 2: hop-2 references. Reuse a citation key when the reference is
        # already known (as a hop-1 paper or an earlier hop-2 reference).
        for paper in enriched:
            # _merge_data returns {} for a hop-2 reference neither S2 nor OpenAlex had.
            refs = [r for r in paper.get("enriched_references") or [] if r]
            paper["enriched_references"] = refs
            for ref in refs:
                ref["venue"] = venue_key(ref.get("venue"))
                ids = paper_ids(ref)
                key = next(
                    (citation_index[pid] for pid in ids if pid in citation_index), None
                )
                if key is None:
                    key = new_citation_key()
                    ref["hop"] = 2
                    citations[key] = ref
                for pid in ids:
                    citation_index.setdefault(pid, key)
                ref["citation_key"] = key

        # The manuscript under review.
        manuscript_authors = [
            self._resolve_author(name=name, raw_name=name)
            for name in manuscript["authors"]
            if name and name.strip()
        ]
        citations["citation-0"] = {
            "citation_key": "citation-0",
            "cite_number": 0,
            "author": manuscript_authors,
            "venue": None,
            "year": manuscript["year"],
            "title": manuscript["title"],
            "source": _source_str(
                manuscript["authors"], manuscript["title"], None, manuscript["year"]
            ),
            "hop": 0,
        }

        author_citations = {}
        for key, citation in citations.items():
            for author_id in citation["author"]:
                author_citations.setdefault(author_id, []).append(key)

        authors = [
            {
                "id": author_id,
                "raw_name": author["raw_name"] or author["name"],
                "standardized_name": author["name"],
                "orcid": author["orcid"],
                "citation": author_citations.get(author_id, []),
            }
            for author_id, author in self.author_map.items()
        ]
        venues = [
            {"id": key, "standardized_name": name, "type": _venue_type(name)}
            for name, key in venue_names.items()
        ]

        return papers, {"citations": citations, "authors": authors, "venues": venues}

    def retry_api_call(self, func, *args):
        attempts = 0
        while attempts < self.max_retries:
            result = func(*args)
            if result:
                return result
            attempts += 1
            print(f"DEBUG: Retry attempt {attempts} for API call with args: {args}")
            # No sleep here: cache.request already spaces out real network calls
            # per host (request_delay), and cached answers need no wait.
        return None

    # start here
    def process_papers(self, parsed, ref_mentions, manuscript: PaperMetadata):
        print("DEBUG: Enriching data...")
        enriched = self.enrich_paper_data(parsed)

        # process second hops here
        for paper in enriched:
            ref_id = paper.get("ref_id")
            if ref_id and ref_id in ref_mentions:
                paper["reference_mentions"] = ref_mentions[ref_id]
            # this should really just be stored in enriched separately, keyed by citation_key
            # then enriched_references should be a list of keys pointing to the references
            enriched_refs = self.process_second_hops(paper)
            paper["enriched_references"] = enriched_refs

        print("DEBUG: Assigning entity keys...")
        return self.assign_entity_keys(enriched, manuscript)

    def process_second_hops(self, paper):
        refs = paper.get("references", None)
        ref_source = paper.get("ref_source", None)
        pdf_url = paper.get("pdf_url", None)
        title = paper.get("title", None)

        enriched_refs = []
        if not refs:
            # TODO: pathological case where we couldn't find any info on the paper
            if paper.get("could_not_find"):
                self.missing_ref_callback(paper)
            elif pdf_url is None:
                self.missing_ref_callback(paper)
            else:
                # TODO: download the PDF URL and extract references automatically
                self.missing_ref_callback(paper)
            return []

        refs = [x for x in refs if x is not None]
        if ref_source == "openalex":
            chunks = [
                refs[i : i + openalex.CHUNK_SIZE]
                for i in range(0, len(refs), openalex.CHUNK_SIZE)
            ]
            for chunk in chunks:
                details = self.retry_api_call(self.openalex.get_works, chunk)
                if details:
                    for d in details:
                        merged = self._merge_data(openalex=d, hop=2)
                        enriched_refs.append(merged)
                else:
                    print(
                        f"DEBUG: OpenAlex failed for {len(chunk)} references of {title!r}, skipping them."
                    )

        if ref_source == "s2":
            # TODO: retry_api_call needs to be patched for when it 404s
            details = self.retry_api_call(self.s2.get_references, refs)
            if details:
                for d in details:
                    merged = self._merge_data(s2=d, hop=2)
                    enriched_refs.append(merged)
            else:
                print(f"DEBUG: Semantic Scholar failed for {refs}, skipping reference.")
        return enriched_refs
