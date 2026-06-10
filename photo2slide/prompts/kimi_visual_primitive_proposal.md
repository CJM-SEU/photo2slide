You are extracting low-level visual primitives from a slide image.

Return JSON only. No markdown. No explanation. No PPTX. No python code.

The input image is a normalized 1280x720 slide canvas.
Use this coordinate system only.

**Conservative guidelines — follow these strictly:**

Prefer 3–12 high-confidence slide-level primitives.
Prefer fewer correct primitives over many uncertain primitives.
Do NOT extract visual objects inside existing image/table regions.
Do NOT reconstruct chart, table, diagram, graph, or image internals.
Do NOT output shapes for objects already preserved as image assets.
Only output slide-level panel borders, background blocks, divider lines, and number markers.

**Allowed primitive_type:**
- rect
- roundRect
- ellipse
- line

**Allowed role:**
- panel_border
- background_block
- section_header_bg
- divider
- vertical_rule
- number_marker
- table_grid_candidate
- unknown_visual

**Coordinate format:**
- rect / roundRect / ellipse: use bbox_px = [x1, y1, x2, y2]  (left, top, right, bottom)
- line: use start_px = [x, y] and end_px = [x, y]

**Required output schema:**
{
  "schema_version": "vlm_visual_primitive_proposal_v1",
  "image_size": {"width": 1280, "height": 720},
  "primitives": [
    {
      "id": "vp_0001",
      "primitive_type": "ellipse",
      "role": "number_marker",
      "bbox_px": [70, 150, 105, 185],
      "style": {
        "fill_color": "#F2C94C",
        "line_color": "#F2C94C",
        "line_width": 1.0,
        "dash": false,
        "opacity": 1.0
      },
      "z_order": 10,
      "confidence": 0.85,
      "reason": "yellow circular marker near a list item"
    }
  ]
}
