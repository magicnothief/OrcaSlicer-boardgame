# /// script
# requires-python = ">=3.12"
# dependencies = []
#
# [tool.orcaslicer.plugin]
# name = "Ribbed Lightning"
# description = "Adds vertical ribs and wall ties to sparse infill, for board game inserts and other parts with pockets."
# author = "magicnothief"
# version = "1.0.0"
# ///
"""Ribbed Lightning -- a SlicingPipeline plugin for OrcaSlicer 2.5.

Sparse infill such as Lightning holds up the top surfaces of a part and leaves the rest hollow: the two
faces of a thick wall between the pockets of an insert, or the floor and the top of a block, are not tied
together and flex independently. This plugin adds straight ribs to the sparse infill. They lie on a
square lattice fixed in the object's frame, so the ribs of consecutive layers stack into vertical plates:

- where the infill holds a whole lattice cell, the ribs form a grid at the rib spacing;
- every chord shorter than one and a half rib spacings is a tie, at the finer tie spacing: across the
  walls between pockets, or between pockets close to each other. Lattice lines running along a wall are
  left out.

At Step.posPrepareInfill, after Orca has classified the fill surfaces and before it draws the fills, each
rib is cut out of the sparse infill area as a strip of internal solid infill one line wide. With "Detect
narrow internal solid infill" on, Orca prints such a strip as a single line along it. The cells between the ribs keep the sparse pattern and density of the
process; Lightning is the intended one, and its branches end on the ribs where they meet them.

Enable it in the process preset (Others > Slicing Pipeline Plugin, in Advanced mode); its settings are in
the plugin's configuration. No numpy needed: the geometry uses the host classes and plain Python.
"""
import json
import math

import orca

_DEFAULTS = {
    "rib_spacing_mm": 16.0,  # grid of ribs where the infill is wide
    "tie_spacing_mm": 8.0,   # ties across walls and between close pockets; rounded so the rib spacing is a multiple
    "rib_lines": 1,          # width of a rib, in internal solid infill line widths; 1 prints as a single line
    "rib_angle_deg": 0.0,    # direction of the first family of ribs; 0 runs along the X and Y axes
}


# ------------------------------------------------------------------------------------------------
# Rib placement: plain Python on scaled integer coordinates, independent of the host API.

def chords_at(polygons, c):
    """Intervals (y0, y1) of the vertical line x = c inside the polygons, sorted by y.

    `polygons` are rings of (x, y) points that do not overlap each other, so the crossings alternate
    between entering and leaving them."""
    ys = []
    for ring in polygons:
        n = len(ring)
        for i in range(n):
            px, py = ring[i - 1]
            qx, qy = ring[i]
            # Half open, so that a vertex lying on the line is crossed once or not at all.
            if (px <= c) != (qx <= c):
                ys.append(py + round((qy - py) * (c - px) / (qx - px)))
    ys.sort()
    return [(ys[i], ys[i + 1]) for i in range(0, len(ys) - 1, 2)]


def _contains(intervals, y):
    return any(a < y < b for a, b in intervals)


def _overlap(chord, intervals):
    return sum(max(0, min(chord[1], b) - max(chord[0], a)) for a, b in intervals)


def _intersect(a, b):
    out, i, j = [], 0, 0
    while i < len(a) and j < len(b):
        lo, hi = max(a[i][0], b[j][0]), min(a[i][1], b[j][1])
        if lo < hi:
            out.append((lo, hi))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def _merge(intervals):
    out = []
    for a, b in sorted(intervals):
        if out and a <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


def _transpose(rings):
    return [[(y, x) for x, y in ring] for ring in rings]


def place_ribs(area, wide, rib_spacing, tie_spacing, min_length):
    """Rib segments ((x0, y0), (x1, y1)) for one layer, in a frame where the lattice is axis aligned.

    `area` holds the rings (contours and holes) of the sparse infill, `wide` a list of ring lists, one per
    piece of the infill that holds a whole lattice cell (its morphological opening). Mirrors
    FillLightning::generate_ribs() of the native implementation."""
    k = max(1, round(rib_spacing / max(tie_spacing, 1)))
    tie_spacing = max(1, rib_spacing // k)
    rib_spacing = tie_spacing * k
    max_tie_length = 3 * rib_spacing // 2
    side_offset = max(10, min_length // 4)
    rib_clearance = rib_spacing // 4

    ribs = []
    for family in (0, 1):
        polygons = area if family == 0 else _transpose(area)
        pieces = wide if family == 0 else [_transpose(p) for p in wide]
        xs = [x for ring in polygons for x, _ in ring]
        if not xs:
            continue
        i = math.ceil(min(xs) / tie_spacing)
        while i * tie_spacing <= max(xs):
            c = i * tie_spacing
            is_rib = i % k == 0
            i += 1
            chords = chords_at(polygons, c)
            if not chords:
                continue
            left = chords_at(polygons, c - side_offset)
            right = chords_at(polygons, c + side_offset)
            wide_parts = _merge([iv for piece in pieces for iv in chords_at(piece, c)])
            rib_room = _intersect(chords_at(polygons, c - rib_clearance), chords_at(polygons, c + rib_clearance)) if is_rib else []
            for chord in chords:
                length = chord[1] - chord[0]
                middle = chord[0] + length // 2
                # A chord must have infill on both sides; one along an edge would be printed over the wall.
                if length < min_length or not _contains(left, middle) or not _contains(right, middle):
                    continue
                # A rib crosses a wide part and runs on to the walls on either side of it, with room beside
                # it along most of its length. A tie is any short chord from one wall to another.
                rib = is_rib and _overlap(chord, wide_parts) >= min(rib_spacing // 2, length // 2) \
                    and _overlap(chord, rib_room) >= length // 2
                tie = length <= max_tie_length
                if rib or tie:
                    a, b = (c, chord[0]), (c, chord[1])
                    ribs.append((a, b) if family == 0 else ((a[1], a[0]), (b[1], b[0])))
    return ribs


def rotate_point(p, cos_a, sin_a):
    return (round(p[0] * cos_a - p[1] * sin_a), round(p[0] * sin_a + p[1] * cos_a))


def strip(segment, half_width):
    """Rectangle around a segment, as a ring of four points."""
    (x0, y0), (x1, y1) = segment
    length = math.hypot(x1 - x0, y1 - y0)
    nx, ny = -(y1 - y0) / length * half_width, (x1 - x0) / length * half_width
    return [(round(x0 + nx), round(y0 + ny)), (round(x0 - nx), round(y0 - ny)),
            (round(x1 - nx), round(y1 - ny)), (round(x1 + nx), round(y1 + ny))]


# ------------------------------------------------------------------------------------------------
# Glue to the OrcaSlicer host API.

def _rings(expolygon):
    return [[(p.x, p.y) for p in expolygon.contour.points]] + \
           [[(p.x, p.y) for p in hole.points] for hole in expolygon.holes]


def _make_expolygon(ring):
    contour = orca.host.Polygon()
    for x, y in ring:
        contour.append(orca.host.Point(x, y))
    return orca.host.ExPolygon(contour)


def _bbox(rings):
    xs = [x for ring in rings for x, _ in ring]
    ys = [y for ring in rings for _, y in ring]
    return min(xs), min(ys), max(xs), max(ys)


def _bboxes_overlap(a, b):
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def _subtract(expolygons, cutters):
    """Each of `expolygons` minus each of `cutters` (ExPolygons with their bounding boxes)."""
    pieces = [(e, _bbox(_rings(e))) for e in expolygons]
    for cutter, cbox in cutters:
        next_pieces = []
        for piece, pbox in pieces:
            if _bboxes_overlap(pbox, cbox):
                next_pieces.extend((p, _bbox(_rings(p))) for p in piece.diff_ex(cutter))
            else:
                next_pieces.append((piece, pbox))
        pieces = next_pieces
    return [p for p, _ in pieces]


def _mm_value(text, nozzle):
    """A length option of the config, in mm: absolute, a percentage of the nozzle, or 0 for auto."""
    if text is None:
        return 0.0
    text = str(text).split(",")[0].strip()
    try:
        return float(text[:-1]) * nozzle / 100.0 if text.endswith("%") else float(text)
    except ValueError:
        return 0.0


def _percent(text):
    try:
        return float(str(text).rstrip("%"))
    except (TypeError, ValueError):
        return 0.0


class RibbedLightning(orca.slicing.SlicingPipelineCapabilityBase):
    def get_name(self):
        return "Ribbed Lightning"

    def get_default_config(self):
        return _DEFAULTS

    def _settings(self):
        settings = dict(_DEFAULTS)
        try:
            settings.update(json.loads(self.get_config()) or {})
        except (TypeError, ValueError):
            pass
        return settings

    def execute(self, ctx):
        if ctx.step != orca.slicing.Step.posPrepareInfill or ctx.object is None:
            return orca.ExecutionResult.success()

        settings = self._settings()
        try:
            rib_spacing_mm = float(settings["rib_spacing_mm"])
            tie_spacing_mm = float(settings["tie_spacing_mm"])
            rib_lines = max(1, int(settings["rib_lines"]))
            angle = math.radians(float(settings["rib_angle_deg"]))
        except (KeyError, TypeError, ValueError) as e:
            return orca.ExecutionResult.failure(orca.PluginResult.RecoverableError, f"Ribbed Lightning: invalid settings ({e})")
        if rib_spacing_mm <= 0 or tie_spacing_mm <= 0:
            return orca.ExecutionResult.skipped("Ribbed Lightning: rib spacing is zero")

        # A strip one line wide is printed as a single line only by Orca's narrow solid infill; the
        # rectilinear solid pattern would cross it with short zigzags, or leave it out.
        if str(ctx.config_value("detect_narrow_internal_solid_infill")).strip().lower() in ("0", "false"):
            return orca.ExecutionResult.failure(
                orca.PluginResult.RecoverableError,
                'Ribbed Lightning needs "Detect narrow internal solid infill" (Strength > Infill) to be on.')

        mm = 1.0 / orca.slicing.unscale(1)   # scaled units per mm, from the live scale
        nozzle = _mm_value(ctx.config_value("nozzle_diameter"), 0.4) or 0.4
        rib_spacing, tie_spacing = round(rib_spacing_mm * mm), round(tie_spacing_mm * mm)
        cos_a, sin_a = math.cos(angle), math.sin(angle)
        internal, solid = orca.host.SurfaceType.stInternal, orca.host.SurfaceType.stInternalSolid

        layers_with_ribs = 0
        for layer in ctx.object.layers():
            if ctx.cancelled():
                return orca.ExecutionResult.skipped("cancelled")
            layer_has_ribs = False
            for region in layer.regions():
                if _percent(region.config_value("sparse_infill_density")) <= 0:
                    continue
                sparse = [s.expolygon for s in region.fill_surfaces.filter_by_type(internal)]
                if not sparse:
                    continue
                width = _mm_value(region.config_value("sparse_infill_line_width"), nozzle) \
                    or _mm_value(region.config_value("line_width"), nozzle) or 1.125 * nozzle
                min_length = round(2 * width * mm)
                solid_width = _mm_value(region.config_value("internal_solid_infill_line_width"), nozzle) or width

                # The lattice frame: rotate the area so that the lattice lines are axis aligned.
                area = [[rotate_point(p, cos_a, -sin_a) for p in ring] for e in sparse for ring in _rings(e)]
                wide = []
                for e in sparse:
                    for core in e.offset(-(rib_spacing // 2 - 10)):
                        for piece in core.offset(rib_spacing // 2 - 10):
                            wide.append([[rotate_point(p, cos_a, -sin_a) for p in ring] for ring in _rings(piece)])
                segments = place_ribs(area, wide, rib_spacing, tie_spacing, min_length)
                if not segments:
                    continue

                half_width = rib_lines * solid_width * mm / 2
                cutters = []
                for a, b in segments:
                    ring = [rotate_point(p, cos_a, sin_a) for p in strip((a, b), half_width)]
                    cutters.append((_make_expolygon(ring), _bbox([ring])))
                cells = _subtract(sparse, cutters)
                # The ribs are what the cells leave of the sparse area, crossings merged.
                ribs = _subtract(sparse, [(c, _bbox(_rings(c))) for c in cells])
                ribs = [r for r in ribs if r.area() > (width * mm) ** 2]

                # Rebuild the collection: the other surfaces as they were, then cells and ribs.
                kept = []
                for s in region.fill_surfaces.surfaces:
                    if s.surface_type == internal:
                        continue
                    copy = orca.host.Surface(s.surface_type, s.expolygon)
                    copy.thickness, copy.bridge_angle, copy.extra_perimeters = s.thickness, s.bridge_angle, s.extra_perimeters
                    kept.append(copy)
                region.fill_surfaces.set(kept)
                if cells:
                    region.fill_surfaces.append(cells, internal)
                if ribs:
                    region.fill_surfaces.append(ribs, solid)
                layer_has_ribs = True
            layers_with_ribs += layer_has_ribs

        return orca.ExecutionResult.success(f"Ribbed Lightning: ribs on {layers_with_ribs} layer(s)")


@orca.plugin
class RibbedLightningPlugin(orca.base):
    def register_capabilities(self):
        orca.register_capability(RibbedLightning)
