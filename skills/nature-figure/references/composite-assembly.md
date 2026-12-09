# Mixed-panel composite assembly

## Contents

- [Plan from the complete plate](#plan-from-the-complete-plate)
- [Editable PowerPoint (.pptx) assembly default](#editable-powerpoint-pptx-assembly-default)
- [Match subjects, then annotations](#match-subjects-then-annotations)
- [Typography and measured packing](#typography-and-measured-packing)
- [Standalone exports from one accepted composition](#standalone-exports-from-one-accepted-composition)
- [Worked boundary case](#worked-boundary-case)


Use for plates combining experiment schematics, numerical models, FE renders
and response curves, or when standalone figures must match an accepted plate.
These are practical layout lessons, not journal submission requirements.

## Plan from the complete plate

Start with the requested panel order and a working final placement width. Make
a complete preview before repeatedly tuning one panel. Check the hierarchy of
subjects, annotation strips, legends, captions and repeated gutters together.
Moving an annotation group into existing white space is often better than
shrinking the entire image containing it. Swap or reflow insets and headings
when their original standalone layout crowds the composite.

## Editable PowerPoint (`.pptx`) assembly default

In the civil-engineering workflow, assemble multi-panel manuscript composites
in an **editable PowerPoint (`.pptx`)** file by default rather than baking the
entire plate into a static raster image.

- Export each panel as a clean, standalone 600-dpi PNG with compact measured
  bounds and no clipped labels. Keep curve plot frames at the default
  **0.85:1 (height:width)** axes-box ratio unless the current task overrides it.
- Keep panel letters `(a)`/`(b)`, specimen headings, shared legends, callouts,
  arrows and highlight boxes as native editable PPT text/shape objects rather
  than baking them into individual panel rasters, unless a standalone panel
  explicitly requires its own internal legend.
- Keep all manuscript legend entries in concise standard terminology (no
  internal version codes, build tags or run IDs).
- When automating assembly, build the `.pptx` with `python-pptx` at explicit
  physical slide/panel dimensions and retain all standalone panel PNGs alongside
  the deck. Check effective font sizes against each panel's actual placed width
  on the slide (targeting at least 10 pt effective text at manuscript size).
- Only preassemble a single static Matplotlib composite PNG when the current
  request explicitly asks for one.

## Match subjects, then annotations

For comparable illustrations, measure the visible specimen/member body using
known projected corners, mesh bounds or a documented content mask. Match the
intended visual widths and align visual centres, rather than matching full
image canvases. A section inset or colour bar must not silently shrink the
specimen relative to neighbouring panels. Record final subject widths/centres
and inspect the result; select tolerances for the actual design rather than
turning one case's numbers into universal thresholds.

Uniformly scaling an illustration and reflowing its text is a display choice.
Do not stretch either dimension independently, modify a displacement warp, or
independently normalize response curves to fill panels. Scientific comparison
groups retain their chosen axis scales. Two physical views of the same deformed
object retain equal geometric scale even when their content heights differ.

## Typography and measured packing

Recalculate effective fonts using final fitted canvas dimensions and actual
publication placement. Defaults are a starting hierarchy, not a reason to
ignore a later user instruction. If a user approves smaller auxiliary depth
labels, keep that exception local to the depth labels and heading; retain the
primary axis, legend and caption sizes. Record both classes. Try a single-line
heading and rearranged method key before reducing unrelated text.

Choose the annotation order deliberately. For example, a method legend above a
depth heading above the plot frame can work for thermal overlays; it is not a
universal order for every figure. Measure clearance between their actual glyph
bounds, not between text anchor points. Fit the canvas after adjusting groups;
outer cropping alone cannot fix large internal row gaps.

## Standalone exports from one accepted composition

Prefer one artist/data definition for the plate and its independent panels.
Separate source programs can otherwise retain outdated legends, insets or
boundary colours. Group axes and figure-level annotations explicitly. Hide
other groups for export; do not erase their raster pixels with white masks.
Preserve the original observations, curve vertices, scientific quantities and
view geometry. Keep accepted overview bytes unchanged while creating new
standalone outputs in a fresh directory.

Before each 600/300-dpi export, draw at that output DPI and measure the retained
axes, X/Y axis titles, tick labels, legends, axis/figure text and panel captions.
Include their full bounds plus physical padding. Do not assume an axes-only
or lower-DPI bounding box includes all rotated units at the saved resolution.
An explicit renderer check can be followed by checking all four saved borders
and viewing every panel; neither alone proves the other is correct.

If a border has non-background pixels where padding was intended, investigate
what touches it. A handful of pixels may be a clipped unit rather than noise.
Fix the artist bounds and regenerate; adding padding to an already clipped
raster cannot recover lost glyphs. Intentional full-bleed assets need a stated
exception rather than a false clean-border claim.

## Worked boundary case

In the HD12 six-panel export, a standalone displacement panel initially had
nine non-white pixels on its top border: the rotated `(mm)` unit was clipped.
The correction explicitly included axis-title extents and redrew at each export
DPI. All six panels then had intact labels and background borders; the accepted
overview and original curve vertices remained unchanged. Subject-width matching
and centre alignment also corrected unequal apparent slab sizes caused by
different annotation footprints. These mechanisms generalize; the HD12 camera,
specific millimetre gaps and auxiliary font size do not.
