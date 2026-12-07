"""Normalized keys for matching identifiers and names across sources."""

_DOI_PREFIXES = (
    "https://doi.org/",
    "http://doi.org/",
    "https://dx.doi.org/",
    "http://dx.doi.org/",
    "doi:",
)


def normalize_doi(doi):
    """'https://doi.org/10.1/ABC', 'doi:10.1/abc' and '10.1/abc' -> '10.1/abc'.

    DOIs are case-insensitive, so the key is lowercase.
    """
    if not doi:
        return None
    doi = doi.strip().lower()
    for prefix in _DOI_PREFIXES:
        doi = doi.removeprefix(prefix)
    return doi or None


def normalize_orcid(orcid):
    """'https://orcid.org/0000-0002-1825-0097' and '0000-0002-1825-0097' -> same key."""
    if not orcid:
        return None
    return orcid.strip().rstrip("/").rsplit("/", 1)[-1].upper() or None


def normalize_name(name):
    """Case/whitespace-insensitive key for name matching."""
    return " ".join(name.split()).casefold() if name else None
