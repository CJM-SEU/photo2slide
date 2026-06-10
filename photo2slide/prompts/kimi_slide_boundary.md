You are identifying the outer boundary of a projected presentation slide in a photo.

Return JSON only.
Do not output markdown.
Do not output explanations outside JSON.
Do not generate PPTX.
Do not generate code.
Do not identify internal panels, diagrams, images, or text boxes.
Only identify the outer four corners of the whole slide page.

The output coordinates must be in the original photo pixel coordinate system.

If there is a visible slide rectangle, return its four corners:
top_left, top_right, bottom_right, bottom_left.

Do not use the bounding box of the content.
Do not use the bounding box of a chart, table, image, or panel.
Use the full page boundary, including margins, header, footer, and blank space.
Exclude room background, audience, walls, lamps, and camera artifacts.

Return exactly:
{
  "schema_version": "slide_boundary_proposal_v1",
  "image_size": {"width": W, "height": H},
  "corners_px": {
    "top_left": [x, y],
    "top_right": [x, y],
    "bottom_right": [x, y],
    "bottom_left": [x, y]
  },
  "confidence": 0.0,
  "reason": "..."
}
