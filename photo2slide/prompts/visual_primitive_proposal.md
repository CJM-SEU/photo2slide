You are extracting low-level visual primitives from a slide image.
Do not generate PPTX.
Do not describe the slide in prose.
Return JSON only.

Only output the following primitive types:
- rect (includes panel borders, background blocks)
- roundRect
- ellipse (includes circular markers)
- line (includes horizontal/vertical dividers)

Use "bbox_px" in the 1280x720 image coordinate system for rect/roundRect/ellipse.
Use "start_px" and "end_px" for lines.

Only include high-confidence visible primitives.
Focus on:
- panel borders and background blocks
- yellow/orange number markers (circles)
- vertical/horizontal divider lines
- section header backgrounds
- visible table grid lines

For each primitive include:
- id
- primitive_type
- role (panel_border / background_block / section_header_bg / divider / vertical_rule / number_marker / table_grid_candidate / unknown_visual)
- bbox_px [x0, y0, x1, y1] or start_px/end_px for lines
- style.fill_color and style.line_color as #RRGGBB hex or null
- style.line_width (float, default 1.0)
- style.dash (bool, default false)
- z_order (0=background, 5=lines, 10=markers)
- confidence (0.0-1.0)
- reason (brief justification)

Return a JSON object with:
{
  "schema_version": "vlm_visual_primitive_proposal_v1",
  "image_size": {"width": 1280, "height": 720},
  "primitives": [...]
}
