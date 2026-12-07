from collections import defaultdict


def build_author_graph(citations):
    # 2. Build a dictionary mapping citation_id -> list of authors
    citation_to_authors = {}
    for citation_id, c in citations.items():
        citation_authors = c["author"]  # e.g. ["author-1", "author-2", ...]
        citation_to_authors[citation_id] = citation_authors

    # 3. Initialize a counter for (citing_author -> cited_author) edges
    author_citation_counter = defaultdict(int)

    # 4. Traverse each citation's citation_graph
    for c in citations.values():
        citing_authors = c["author"]
        # 'citation_graph' is a list of cited citation IDs
        # don't need the citation_graph object, can just look at references and get keys from there
        citation_graph = [
            x.get("citation_key", "") for x in c.get("enriched_references", [])
        ]
        for cited_citation_id in citation_graph:
            # Find the authors of the cited paper
            cited_authors = citation_to_authors.get(cited_citation_id, [])
            # Increment the counter for each pair (citing_author, cited_author)
            for a_citing in citing_authors:
                for a_cited in cited_authors:
                    author_citation_counter[(a_citing, a_cited)] += 1

    # 5. Convert the counter dictionary to the desired list-of-dicts format
    links = []
    for (author_src, author_tgt), count in author_citation_counter.items():
        links.append({"source": author_src, "target": author_tgt, "value": count})

    # Sort links by descending 'value' if you wish (optional)
    links.sort(key=lambda x: x["value"], reverse=True)

    # 6. Build nodes from all unique authors in edges
    unique_authors = set()
    for link in links:
        unique_authors.add(link["source"])
        unique_authors.add(link["target"])

    # Determine group based on citation hop (1 = hop 1 authors, 2 = hop 2+)
    nodes = []
    for author_id in unique_authors:
        # Find citations this author belongs to
        group = 0  # default
        for citation_id, authors in citation_to_authors.items():
            if author_id in authors:
                citation = citations.get(citation_id, {})
                group = citation.get("hop", 2)
                break
        nodes.append({"id": author_id, "group": group})

    return {"nodes": nodes, "links": links}
