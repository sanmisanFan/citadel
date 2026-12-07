import networkx as nx

from ..data.utils import get_citation_keys


def build_suspicious_authors_graph(authors, citations):
    """Find citation rings among authors that involve the manuscript or its references.

    Builds a weighted author -> author citation graph and flags strongly
    connected components (SCCs) of 2-8 authors with at least one edge cited
    more than once, keeping only SCCs that include a hop-0 or hop-1 author.

    Returns {"nodes": [{id, group}], "links": [{source, target, value}]} over
    the whole author graph. A node's group is its SCC's id (1, 2, ...), or 0
    if it isn't in a flagged SCC.
    """
    # Weighted edges: citing author -> cited author, one per citation.
    G = nx.DiGraph()
    citation_to_authors = {
        c_key: citation["author"] for c_key, citation in citations.items()
    }
    for citation in citations.values():
        for cited_citation_id in get_citation_keys(citation):
            for citing_author_id in citation["author"]:
                for cited_author_id in citation_to_authors.get(cited_citation_id, []):
                    if G.has_edge(citing_author_id, cited_author_id):
                        G[citing_author_id][cited_author_id]["weight"] += 1
                    else:
                        G.add_edge(citing_author_id, cited_author_id, weight=1)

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
    hop01_citation_ids = {
        c_id for c_id, c in citations.items() if c.get("hop") in (0, 1)
    }
    hop01_authors = {
        author["id"]
        for author in authors
        if hop01_citation_ids.intersection(author.get("citation", []))
    }

    # Group ids number the suspicious SCCs, so a group id refers to the same
    # SCC whether or not the ones before it were kept.
    node_group = {node: 0 for node in G.nodes()}
    for group_id, scc in enumerate(suspicious_sccs, 1):
        if not scc & hop01_authors:
            continue
        print(f"Suspicious SCC {group_id} (hop-0/hop-1 author involved): {scc}")
        for node in scc:
            node_group[node] = group_id

    return {
        "nodes": [{"id": n, "group": g} for n, g in node_group.items()],
        "links": [
            {"source": u, "target": v, "value": d["weight"]}
            for u, v, d in G.edges(data=True)
        ],
    }
