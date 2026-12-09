# Civil-engineering project profile

## Contents

- [Backend and delivery](#backend-and-delivery)
- [Visual language](#visual-language)
- [Multichannel temperature comparisons](#multichannel-temperature-comparisons)
- [Tight composite layout and text hierarchy](#tight-composite-layout-and-text-hierarchy)
- [Coordinate decisions: comparability first, economical whitespace second](#coordinate-decisions-comparability-first-economical-whitespace-second)
- [Data, figure text, and validation](#data-figure-text-and-validation)
- [Reusable helper](#reusable-helper)


Use this saved user profile for paper figures in OpenSees-PEF, SCI5-CFSTsteelReBuild, SCI5-1_Wsection, and OpenSees-Slab, or when the user requests their civil-engineering SCI style. It governs presentation only; retain the general figure contract, data integrity, and verified target-journal requirements. Do not apply it to unrelated projects. Current task instructions take precedence over these defaults.

## Backend and delivery

- Use Python/Matplotlib by default within this scope; honor an explicit backend choice without asking again.
- Default to a 600-dpi PNG manuscript figure and a smaller PNG preview. Produce PDF, SVG, or TIFF when requested or required by the verified journal contract. Follow the scoped PNG QA route; vector-only checks are N/A for PNG-only delivery.
- Keep reproducible plotting code, source data or immutable source references, and QA/provenance records. Save requested alternative designs as separate versions. Preserve existing versions.
- **Editable PPT composite assembly (default)**: Assemble multi-panel manuscript figures in editable PowerPoint (`.pptx`) rather than baking the whole plate into a single non-editable raster image. Export clean, standalone 600-dpi PNG panels from Python (with compact measured bounds and no clipped labels) and arrange them in `.pptx` (manually or via `python-pptx`), keeping panel letters `(a)`/`(b)`, shared legends, callouts, and annotations as native editable PowerPoint elements while retaining the standalone panel PNGs. Preassemble a single static multi-panel PNG in Matplotlib only when the current task explicitly requests it.
- Follow the requested panel arrangement; a 4-row by 3-column plate is a task choice, not a universal template.

## Visual language

- Use Times New Roman for English text and numbers, italic variables, upright units, a white background, four visible spines, and inward ticks on all four sides. Label ticks only at the bottom and left.
- For a single response Test/FE pair, use solid black Test (#000000) and long-dashed dark red FE (#8B1E2D), consistently across panels. Multichannel temperature overlays use the paired sensor colors below; keep the black/red default for ordinary mechanical-response comparisons.
- Default to ordinary gray (#808080) dashed major grids on both axes, drawn behind the curves. A useful starting point is 0.4-pt lines, alpha 1, dash pattern (3, 3). Do not revert to very pale gray or no grid unless the current request calls for that.
- **Concise manuscript legend terminology**: Keep legend entries brief and in standard academic/engineering terms (for example `Test`, `FE`, `FVM`, `Proposed`, `Shell FE`, `Beam FE`). Never expose internal model/version codes, solver build tags, run IDs, mesh/parameter tokens, or file names (such as `V5`, `int06`, `E1 v1.3`, `R64`, `e1_g1_m3`, or `run_02`) or verbose prose inside paper figure legends; place detailed model definitions and provenance in the caption, main text, or supporting QA records.
- For ordinary paired-response plates, use one shared, centered Test/FE legend above the plate (placed as an editable PowerPoint element when assembling in `.pptx`, or centered above the grid in a static Matplotlib plate). Multichannel thermal plots may separate the method key from sensor labels as below. Center each panel letter and specimen name below its x-axis title, with a small readable gap and clear separation from the next row.
- Omit decorative titles, mesh metadata, internal QA badges, and workflow commentary from the manuscript image. Keep accompanying caption content to what the user requests; internal scientific checks and provenance remain separate and truthful.
- Use compact, balanced margins and adequate plot areas. About 85 mm for a standalone panel and 175-180 mm for a double-column composite are starting points, not fixed limits. Resolve dense plates with layout and sensible tick density before shrinking text. Check the actual intended publication size; do not assume an oversized canvas remains legible after reduction.
- Use the user-confirmed large-text hierarchy below for composite-ready SCI figures, checking at least10pt effective visible text at the stated final size. Keep hierarchy, margins and line weights consistent; an explicit current user/journal size contract takes precedence.

## Multichannel temperature comparisons

Color identifies the sensor/channel; line style identifies the method. Use a distinct, readable qualitative color for each channel, with a solid Test curve and a long-dashed simulation curve in that same color. Name the simulation method accurately (for example FVM for finite-volume temperature predictions). Do not apply the global black-Test/red-FE restyler to these multichannel thermal curves.

- Prefer an overlay per specimen or thermocouple group when the channels remain readable. Split crowded groups or use small multiples when necessary. Preserve channel-to-color identities across revisions; disclose any grouping of corresponding, rather than identical, channels across specimens.
- Separate the sensor/color key from the Test/simulation line-style key. Avoid an unnecessarily tall legend with two entries for every channel. For a few well-separated curve pairs, start with colored direct end labels and a compact two-method key; use compact per-group sensor legends when end labels crowd. Labels must remain clear of curves and must not move, crop or mask data. Clarify whether depth labels identify reference channels or modeled sampling positions.
- A few small Test markers may distinguish nearly coincident solid/dashed pairs. A marker schedule is presentation only: preserve every original vertex in both complete curves. Use line weight and draw order to keep both methods identifiable without inventing offsets.
- Use only the probe/scenario selected by the user or project. A fixed-depth-only request excludes nominal-depth overlays from the new display, not from preserved history. Never refit sensor positions, replace a selected scenario, or alter temperature values while styling. Identify assumed depths honestly in the caption or supporting mapping; a good fit does not establish measured sensor coordinates.
- When the display choice is unresolved, compare a small number of materially different layouts at the actual export size (for example parallel panels, stacked wider panels, or direct labels). Choose by readable paired curves, legend efficiency, complete data coverage and absence of curve/text occlusion. Record the selected version and reason instead of indefinitely refining cosmetic variants.
- Retain the civil-engineering typography, closed axes, inward ticks, ordinary gray grids, compact spacing and PNG/coordinate QA. Reuse the appropriate existing helpers, but assign channel colors explicitly rather than calling `style_test_fe_lines()` on these overlays.

This thermal-channel exception does not change the black-solid Test / dark-red-dashed FE convention for the usual single structural-response comparison.

## Tight composite layout and text hierarchy

### Mixed schematic and curve composites

For a plate combining experiment, model, deformation and response curves, first
review a whole-figure preview. Match the intended visual subject, not merely
equal image-canvas widths: annotation strips, section insets and colour bars can
make equal-width images contain very different-sized specimens. Reflow those
annotations while preserving data and image aspect. This display balancing does
not authorize changing scientific axis scales or deformation factors.

Read [composite assembly lessons](composite-assembly.md) when arranging mixed
panels or exporting standalone panels from an accepted composite. It covers
subject bounds, role-specific text exceptions, same-source panel export and
actual-DPI clipping checks. A user-approved smaller auxiliary-text exception
overrides the usual font floor only for the specified role; record its effective
size and keep the remaining hierarchy readable.

### Typography when panels will be reduced into a composite

Judge text at the intended final subpanel width. If it is not yet supplied, state a working assumption (for example85mm for the current Slab panels) rather than promising legibility under arbitrary reduction. Compute `effective_font_pt = source_font_pt * final_panel_width_mm / fitted_canvas_width_mm`; DPI does not increase physical text size.

The user explicitly confirmed the current large-text result on2026-10-30. Adopt it as the reusable composite-ready SCI starting preset below. With the accepted97.5x78mm plot frame and127.31386mm fitted single-panel canvas, placement at85mm width retains a minimum10.68pt. Enlarge all text classes together and verify at least10pt effective visible text at the intended final width. Recalculate when the canvas or placement width changes; the source point sizes are a starting preset for this scale, not mandatory values for unrelated layouts. Call presentation helpers with explicit fontsize overrides; their older API defaults do not supersede this confirmed preference.

| Text role | Confirmed source size |
|---|---:|
| Numeric ticks | 16 pt |
| Endpoint/depth numbers and their heading | 16 pt |
| Axis titles | 18 pt |
| Legend | 17 pt |
| Panel letter/specimen name | 19 pt |

Record source sizes, fitted width, reduction factor and minimum effective size, then inspect the final-size view. Match the scaling extents: an independently saved panel uses final placement width divided by its saved canvas width; a preassembled composite uses final whole-figure width divided by its saved whole-canvas width. Do not apply an85mm panel width to the full180mm composite canvas.

Repack the larger text with renderer measurements while preserving data and the intended frame ratio. Keep close end labels readable with annotation spacing/leader lines if necessary, not by moving curves. Do not shrink labels back to an unreadable size to make the layout fit. The former small-source-font preset is superseded for composite-ready SCI work; keep the final-size readability target when adapting the current large-text preset.


Use renderer-measured physical gaps as the primary control; use percentages only to report overall whitespace. An axes-relative caption position such as y=-0.30 does not specify the visible gap from the x-axis title and becomes too loose when panels grow.

Preferred physical layout values (typography follows the confirmed large-text preset above):

| Control | Starting value | Measurement |
|---|---|---|
| Outer padding | 0.6 mm on each side | Union of all rendered axes, tick labels, axis titles, specimen names and shared legend |
| X-axis title to panel name | 0.8 mm | Bottom of rendered x-label to top of specimen-name text |
| Adjacent row/column content clearance | At least 1.2 mm | Neighbouring full content bounds; maintain uniform repeated plot-frame gutters |
| Shared legend to panel region | 1.5 mm | Legend bottom to the highest rendered panel content |
| Panel letter and specimen name | 19 pt at the confirmed source scale | Recheck final-size effective font; keep prominence over tick labels |

- Use the confirmed16pt ticks/depths,18pt axis titles,17pt legend and19pt panel names at the documented source scale. Adapt sizes to preserve the final-size10pt minimum; do not revert to the older8/9/10.5/12pt source preset to make a dense figure fit.
- Increase specimen-name text first when it is too small, then repack and remeasure. Do not preserve an old axes-fraction offset or enlarge the inter-row gap arbitrarily.
- Preserve equal plot widths/heights and uniform repeated frame gutters. Because neighbouring tick labels occupy different widths/heights, content gaps are minimum clearances; they need not all be identical. Use the largest necessary neighbouring overhang to set the common frame gutter.
- Fit the final canvas to the union of rendered content plus the small padding. About 0.3% outer whitespace per side was accepted on the current plate; this is a consequence of the physical padding, not a mandatory percentage on every figure.
- Tighten the canvas and move whole axes blocks without shrinking plot areas or fonts. Include the bottom-row specimen names and outer tick labels when fitting the canvas; never crop them or erase white pixels after rasterization.
- `bbox_inches="tight"` alone only addresses outer whitespace; it does not repair xlabel/name gaps or inter-row gaps. If used, account for the resulting physical output dimensions in QA rather than reporting the original figure size.
- After changing fonts, labels or figure size, draw again, measure actual text bounds, pack the layout, then run alignment and PNG audits. Do not hide a font collision by weakening the alignment tolerance.
- When a task explicitly requests a Matplotlib-preassembled equal-panel rectangular PNG grid (rather than the default editable `.pptx` composite), use `pack_composite_layout()` from `scripts/civil_engineering_layout.py`. It preserves the physical size of the existing plot rectangles, positions names from actual x-label bounds, aligns common gutters, centers the legend and fits the canvas. It returns measured gaps and output dimensions for the QA record. Intentional unequal-span grids, colorbars, insets or extra figure-level notes require their own layout contract; do not force them into this helper.

### Plot-frame proportions and annotation space

Measure the physical width and height of the final axes rectangle separately from the whole canvas. A saved canvas size such as 85×72 mm does not specify the plot-frame ratio. **Default curve plot-frame ratio is height:width = 0.85:1** (`height / width = 0.85`, i.e., `width / height ≈ 1.18`, measured on the axes box itself—for example 85.0 × 72.25 mm or 97.5 × 82.88 mm). Keep it configurable when an explicit current-task or target-journal ratio overrides it; preserve the chosen frame width and readable fonts, then record the actual renderer-measured plot-frame width, height, and height:width ratio.

Do not let an outside column heading create a broad empty sidebar. For direct depth labels, put the short heading above the upper-right frame, right-aligned so its text grows left within the plot's horizontal footprint; leave outside space only for the depth numbers and clearance. Check the heading and labels against actual curves.

Fit the canvas to all rendered content plus about0.6-1.0mm outer padding after adjusting the frame and annotations. Preserve the physical plot area, fonts, x-label/panel-name gap and complete data. A standalone axes with endpoint labels needs suitable content-aware packing; merely changing `figsize`, cropping raster whitespace or masking the image does not establish a compact, correctly proportioned result. Record canvas size, plot-frame size, right annotation strip and outer padding separately.

## Coordinate decisions: comparability first, economical whitespace second

Decide x and y groups independently. Do not use one grouping decision to bind both axes automatically.

- For specimens from the same paper or a meaningful comparison family, prefer a shared load-response axis (force, moment, stress, etc.), using the same limits and ticks. A lower-capacity specimen then legitimately occupies less vertical space: that is visible evidence of a capacity difference, not automatically a layout defect. Different sections or loading histories alone do not justify independently magnifying each response axis. Honor explicit user choices about which responses share a scale.
- Group displacement/rotation axes by actual loading history and range. Comparable cyclic protocols share limits and ticks. Markedly biased, one-sided, or longer protocols may use a separate x group while retaining the shared response-axis scale.
- For a specimen with no meaningful same-protocol comparator, use its own compact x range. Do not borrow an unnecessarily wide range merely because another specimen has the same author.
- Preserve comparable units and axis definitions. A moment curve remains moment, even when the user informally calls it horizontal load; never relabel M as F or manufacture a conversion.
- Use the complete Test and FE extents together to choose each group's axis limits. Add a modest visual margin; never clip or discard curve segments to make the plot fill the frame.
- Choose readable, regular major tick intervals separately from axis limits. Labelled ticks do NOT have to bracket every extreme. Curves may extend slightly beyond the last labelled tick while remaining completely inside the frame. Do not add an awkward boundary number just to enclose the data.
- Prefer simple numeric labels and useful reference levels over unnecessary scientific notation. For example, a response slightly above 3000 can retain a 3000 last label; do not force a 3500 or 4000 label. An extreme near -0.129 rad may have -0.12 as the leftmost labelled tick with an axis limit a little farther left; -0.16 need not appear.
- Remove redundant endpoint labels such as 0.055 when regular interior ticks already support estimation. Keep tick density sufficient to judge the attained loading range without crowding.
- Do not optimize whitespace independently in every panel at the cost of the requested comparison. When common scales leave substantial empty area, first reconsider the physical comparison groups; do not silently abandon the shared response scale.

### Examples from the accepted twelve-specimen plate

These illustrate grouping decisions, not reusable numeric limits:

- Elkady C1/C2/C3/C7 share the displacement/rotation group; C5/C8 share a separate biased-loading group. Same response units and comparable capacity scales support reading the differences. Retain the user's selected grouping and adjust limits to the current complete data.
- Suzuki W-6-34-C1-C uses its own compact, markedly negative-biased x range. It need not show -0.16 when -0.12 adequately supports estimating its attained rotation. The three S-C specimens use their comparable x group.
- Cravero C3 and A3 retain different x ranges for their different loading histories but share the moment-axis range and ticks. Do not repeat the earlier independent vertical magnification of A3 simply to make its loop taller.

## Data, figure text, and validation

- Preserve all selected raw curve vertices and source definitions. Do not smooth, recenter, interpolate, decimate, alter signs, or trim unfavorable segments for appearance. Record any explicitly requested scientific transform accurately.
- Keep source identities, relevant uncertainties, and numerical QA in the supporting records. A request to omit QA warnings from the manuscript figure/caption does not authorize changing scientific gates or making unsupported validation claims. Avoid adding workflow caveats to a caption the user has requested to keep clean.
- Verify axis-limit containment of all Test/FE vertices, identical limits/ticks within each intended x/y group, exact data coordinates, and renderer geometry. Do NOT validate containment against the minimum/maximum labelled ticks: that would reintroduce the rejected boundary-label rule.
- Run the multi-panel alignment gate and PNG renderer audit, then visually check every panel, final-size labels, legend clearance, line/grid distinction, and the comparison conveyed by shared scales. A geometry pass does not replace that review.

## Reusable helper

Use the relevant functions in `scripts/civil_engineering_style.py`: `apply_civil_engineering_style`, `style_closed_axes`, `style_test_fe_lines`, `add_panel_id`, `add_shared_legend`, `save_png`, and `audit_png_output`. `add_panel_id()` retains an older API default of10.5pt; pass an explicit font size from the confirmed preset (19pt at its source scale) or the recomputed final-size contract. Its y argument is only an initial seed before physical layout packing. `style_closed_axes(ax)` applies the ordinary gray major grid; `style_closed_axes(ax, grid=False)` honors an explicit grid-free request. The helper controls presentation only; axis grouping still requires the physical and task-context decisions above.

Call `audit_png_output()` after saving the PNG while its Matplotlib figure is available. Preserve the report and any panel-alignment report. The renderer checks text bounds, font floor, PNG size/DPI and layout; it does not detect every curve-text intersection. Keep PDF/vector/TIFF-only checks N/A unless those formats are part of the deliverable.
