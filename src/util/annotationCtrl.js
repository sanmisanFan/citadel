import { createRoot } from "react-dom/client";
import { HighlightBbox } from "../components/issueComps/highlightBox";
import { pdfBboxToLayerRect } from "./anomalyAnchor";

const BBOX_HEIGHT_OFFSET = 0.003;

/**
 * Collect the [N] citation markers to box, from the anomalies' anchors.
 *
 * An anchor with a ``marker_bbox`` points at one [N] marker (GROBID coords).
 * Anchors of different issues that point at the same marker are merged, so
 * each marker carries exactly the issues that point at it. A marker in a
 * paragraph that no issue is about is not boxed, even if its citation has
 * issues elsewhere.
 *
 * Only issues about a citation in ``citation`` are used; their ``paper`` field
 * names it. Other anomalies (e.g. statistical ones) have no paper and are
 * skipped.
 *
 * Returns ``[{ citeObj, page, bbox, page_width, page_height, ref_label,
 * issues: [issue id], has_issue }]``.
 */
const collectMarkers = (citation, anomalous) => {
  const citationById = new Map(citation.map((c) => [c.id, c]));
  const markers = new Map();

  anomalous.forEach((issue) => {
    (issue.anchors || []).forEach((anchor) => {
      const bbox = anchor.marker_bbox;
      if (!bbox || bbox.x == null) return;

      (issue.paper || []).forEach((paperId) => {
        const citeObj = citationById.get(paperId);
        if (!citeObj) return;

        const key = [paperId, anchor.page, bbox.x, bbox.y, bbox.width, bbox.height].join("|");
        let marker = markers.get(key);
        if (!marker) {
          marker = {
            citeObj,
            page: anchor.page,
            bbox,
            page_width: anchor.page_width,
            page_height: anchor.page_height,
            ref_label: anchor.ref_label,
            issues: [],
            has_issue: true,
          };
          markers.set(key, marker);
        }
        if (!marker.issues.includes(issue.id)) marker.issues.push(issue.id);
      });
    });
  });

  return [...markers.values()];
};

/**
 * Draw a colored box around every [N] citation marker that an issue points
 * at (see ``collectMarkers``).
 */
export const citationHighlight = (
  viewerRef,
  citation,
  anomalous,
  anomalousColorScheme,
  activeHighlight,
  setActiveHighlight
) => {
  if (!viewerRef.current) return;

  const viewer = viewerRef.current;
  const markers = collectMarkers(citation, anomalous);

  const pageElements = viewer.querySelectorAll(".react-pdf__Page");
  pageElements.forEach((pageElement) => {
    const textContentLayer = pageElement.querySelector(".react-pdf__Page__textContent");
    if (!textContentLayer) return;

    // Clear existing React highlights (re-rendered every effect tick).
    textContentLayer
      .querySelectorAll(".citation-highlighter-container")
      .forEach((container) => container.remove());

    const pageNumber = Number(pageElement.dataset.pageNumber);

    markers
      .filter((marker) => marker.page === pageNumber)
      .forEach((marker, markerIndex) => {
        const { citeObj, ...cite } = marker;
        const rect = pdfBboxToLayerRect(
          cite.bbox,
          pageElement,
          cite.page_width,
          cite.page_height
        );
        if (!rect) return;

        // Pad height slightly so the box sits comfortably around the
        // marker glyphs without clipping descenders.
        const paddedHeight = rect.height * (1 + BBOX_HEIGHT_OFFSET);

        const issue = anomalous.find((a) => a.id === cite.issues[0]) || null;

        const container = document.createElement("div");
        container.className = "citation-highlighter-container";
        container.style.position = "absolute";
        container.style.left = `${rect.x}px`;
        container.style.top = `${rect.y}px`;
        container.style.width = `${rect.width}px`;
        container.style.height = `${paddedHeight}px`;

        const root = createRoot(container);
        root.render(
          <HighlightBbox
            boxid={`${citeObj.id}_${pageNumber}_${markerIndex}`}
            issue={issue}
            cite={cite}
            citeObj={citeObj}
            anomalousColorScheme={anomalousColorScheme}
            activeHighlight={activeHighlight}
            onClick={(highlightId) =>
              highlightId !== undefined && setActiveHighlight(highlightId)
            }
          />
        );
        textContentLayer.appendChild(container);
      });
  });
};
