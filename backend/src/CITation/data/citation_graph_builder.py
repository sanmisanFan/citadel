from collections import defaultdict

from .utils import get_citation_keys


def author_citation_counts(citations):
    """How often each author cites each other author.

    Returns {(citing author, cited author): count}, counting one per
    (citing paper, cited paper, author pair), in first-seen order. Both the
    frontend's author graph and citation ring detection are built from this.
    """
    citation_to_authors = {key: c["author"] for key, c in citations.items()}
    counts = defaultdict(int)
    for citation in citations.values():
        for cited_key in get_citation_keys(citation):
            for citing_author in citation["author"]:
                for cited_author in citation_to_authors.get(cited_key, []):
                    counts[(citing_author, cited_author)] += 1
    return dict(counts)


def build_author_graph(edge_counts, citations):
    """The author graph the frontend draws, from author_citation_counts().

    Returns {"nodes": [{id, group}], "links": [{source, target, value}]},
    links sorted by count (highest first). A node's group is the hop of the
    first citation the author is on (0 = manuscript, 1, 2).
    """
    links = [
        {"source": src, "target": tgt, "value": count}
        for (src, tgt), count in edge_counts.items()
    ]
    links.sort(key=lambda x: x["value"], reverse=True)

    author_hop = {}
    for citation in citations.values():
        for author_id in citation["author"]:
            author_hop.setdefault(author_id, citation.get("hop", 2))

    authors = {link["source"] for link in links} | {link["target"] for link in links}
    nodes = [{"id": a, "group": author_hop.get(a, 0)} for a in authors]
    return {"nodes": nodes, "links": links}
