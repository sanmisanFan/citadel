import logging

import networkx as nx

logger = logging.getLogger(__name__)


def find_citation_rings(edge_counts, citations):
    """Find citation rings among authors that involve the manuscript or its references.

    Builds the weighted author -> author citation graph from ``edge_counts``
    (see data.citation_graph_builder.author_citation_counts) and flags strongly
    connected components (SCCs) of 2-8 authors with at least one edge cited
    more than once, keeping only SCCs that include a hop-0 or hop-1 author.

    Returns {author id: ring id (1, 2, ...)} for authors in a flagged ring.
    """
    G = nx.DiGraph()
    for (citing_author, cited_author), count in edge_counts.items():
        G.add_edge(citing_author, cited_author, weight=count)

    # Suspicious: SCCs of size 2-8 with any edge > weight_threshold.
    # Size-1 SCCs are a single author with a self-loop — i.e. heavy self-citation,
    # not a "ring" (a ring requires at least two authors mutually citing each other),
    # so they are excluded here to avoid flagging celebrity authors like Kahneman
    # who self-cite across their own papers.
    weight_threshold = 1
    suspicious_sccs = [
        scc
        for scc in nx.strongly_connected_components(G)
        if 2 <= len(scc) <= 8
        and any(
            data["weight"] > weight_threshold
            for _, _, data in G.subgraph(scc).edges(data=True)
        )
    ]

    # Keep only SCCs with at least one hop-0 or hop-1 author.
    hop01_authors = {
        author_id
        for c in citations.values()
        if c.get("hop") in (0, 1)
        for author_id in c["author"]
    }

    # Ring ids number the suspicious SCCs, so an id refers to the same SCC
    # whether or not the ones before it were kept.
    rings = {}
    for ring_id, scc in enumerate(suspicious_sccs, 1):
        if not scc & hop01_authors:
            continue
        logger.debug(
            "Suspicious SCC %s (hop-0/hop-1 author involved): %s", ring_id, scc
        )
        for author_id in scc:
            rings[author_id] = ring_id
    return rings
