"""Building blocks for the anomaly ("issue") objects sent to the frontend."""


def make_issue(
    issue_id,
    category,
    category_display,
    explanation,
    *,
    options=None,
    paper=(),
    anchors=(),
    page=None,
    name="citation",
    display_name="Citation Anomaly",
):
    """One issue in the shape the frontend expects.

    ``paper`` lists the citation keys the issue is about (empty for issues that
    aren't about a reference, e.g. statistical ones). ``anchors`` are where in
    the manuscript it is (see detect_anomalies.build_anchors_from_mention).
    ``page`` is the page shown on the issue card; it defaults to the first
    anchor's page.
    """
    anchors = list(anchors)
    if page is None and anchors:
        page = anchors[0]["page"]
    return {
        "id": issue_id,
        "name": name,
        "displayName": display_name,
        "category": {
            "name": category,
            "displayName": category_display,
            "options": options or {},
        },
        "paper": list(paper),
        "page": page,
        "explanation": explanation,
        "anchors": anchors,
    }


def short_title(title, limit=80):
    """Title for an explanation, cut to ``limit`` characters."""
    title = title or "Unknown title"
    return title[:limit] + ("..." if len(title) > limit else "")
