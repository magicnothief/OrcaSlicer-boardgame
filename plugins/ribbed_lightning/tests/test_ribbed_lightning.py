"""Tests of the Ribbed Lightning plugin against the stand-in `orca` module of conftest.py.

The rib placement tests are the ones of the native implementation (tests/libslic3r/test_fill_lightning_ribs.cpp).
"""
import json

MM = 1_000_000  # scaled units per mm


def mm(v):
    return round(v * MM)


def rectangle(x0, y0, x1, y1):
    return [(mm(x0), mm(y0)), (mm(x1), mm(y0)), (mm(x1), mm(y1)), (mm(x0), mm(y1))]


def ribs_of(plugin, rings, rib=16., tie=8.):
    """Ribs of an area of plain rings, with its opening computed by the stand-in geometry."""
    from conftest import ExPolygon, Polygon
    wide = []
    for ring in rings:
        for core in ExPolygon(Polygon(ring)).offset(-(mm(rib) // 2 - 10)):
            for piece in core.offset(mm(rib) // 2 - 10):
                wide.append(plugin._rings(piece))
    return plugin.place_ribs(rings, wide, mm(rib), mm(tie), mm(0.9))


def vertical(seg):
    return seg[0][0] == seg[1][0]


def lattice_lines(ribs):
    xs = {a[0] for a, b in ribs if vertical((a, b))}
    ys = {a[1] for a, b in ribs if not vertical((a, b))}
    return xs, ys


def test_ribs_form_a_grid_at_the_rib_spacing_where_the_infill_is_wide(plugin):
    ribs = ribs_of(plugin, [rectangle(-30.5, -30.5, 30.5, 30.5)])
    assert len(ribs) == 6
    assert lattice_lines(ribs) == ({mm(-16), 0, mm(16)}, {mm(-16), 0, mm(16)})
    assert all(abs((b[0] - a[0]) + (b[1] - a[1]) - mm(61)) < 10 for a, b in ribs)


def test_ribs_tie_together_walls_closer_than_one_and_a_half_rib_spacings(plugin):
    ribs = ribs_of(plugin, [rectangle(-10.5, -10.5, 10.5, 10.5)])
    assert lattice_lines(ribs) == ({mm(-8), 0, mm(8)}, {mm(-8), 0, mm(8)})


def test_ribs_keep_clear_of_the_walls_running_alongside_them(plugin):
    ribs = ribs_of(plugin, [rectangle(-33, -33, 33, 33)])
    assert lattice_lines(ribs) == ({mm(-16), 0, mm(16)}, {mm(-16), 0, mm(16)})


def test_ribs_run_on_through_a_narrow_neck_between_wide_parts(plugin):
    from conftest import ExPolygon, Polygon
    left, right, neck = (ExPolygon(Polygon(r)) for r in
                         (rectangle(-40, -12, -8, 12), rectangle(8, -12, 40, 12), rectangle(-9, -3, 9, 3)))
    (union,) = left.union_ex(neck)[0].union_ex(right)
    ribs = ribs_of(plugin, plugin._rings(union))
    assert ((mm(-40), 0), (mm(40), 0)) in ribs


def test_ribs_cross_a_narrow_wall_at_the_tie_spacing_and_leave_out_the_lines_along_it(plugin):
    for tie in (8., 7.):  # 7 mm is rounded to 8 mm, half of the rib spacing
        ribs = ribs_of(plugin, [rectangle(-3.2, -40.5, 3.2, 40.5)], tie=tie)
        assert not any(vertical(r) for r in ribs)
        ys = sorted(a[1] for a, _ in ribs)
        assert ys == [mm(y) for y in range(-40, 41, 8)]
        assert all(abs(b[0] - a[0] - mm(6.4)) < 10 for a, b in ribs)


def test_ribs_are_not_placed_along_the_edge_of_the_infill(plugin):
    ribs = ribs_of(plugin, [rectangle(0, 0, 40, 6)])
    assert all(vertical(r) for r in ribs)
    assert {a[0] for a, _ in ribs} == {mm(8), mm(16), mm(24), mm(32)}


# --- The capability, on a layer of a block with a pocket ------------------------------------------

def make_layer(plugin, density="15%"):
    from conftest import ExPolygon, Layer, LayerRegion, Polygon, Surface, SurfaceType
    # A 60 mm block with a 30 mm pocket: sparse infill around the pocket, a top surface over part of it.
    sparse = ExPolygon(Polygon(rectangle(-30, -30, 30, 30)), [Polygon(rectangle(-15, -15, 15, 15)[::-1])])
    top = Surface(SurfaceType.stTop, ExPolygon(Polygon(rectangle(-15, -15, 15, 15))))
    top.bridge_angle, top.thickness = 1.25, 0.2
    region = LayerRegion([Surface(SurfaceType.stInternal, sparse), top],
                         {"sparse_infill_density": density, "sparse_infill_line_width": "0.45",
                          "internal_solid_infill_line_width": "0.42"})
    return Layer([region]), region, sparse.area()


def run(plugin, layers, step="posPrepareInfill", config=None, narrow="1"):
    from conftest import Context, PrintObject, Step
    capability = plugin.RibbedLightning()
    capability.config = json.dumps(config or {})
    print_config = {"nozzle_diameter": "0.4", "detect_narrow_internal_solid_infill": narrow}
    return capability.execute(Context(getattr(Step, step), PrintObject(layers), print_config))


def test_ribs_are_cut_out_of_the_sparse_infill_as_solid_strips(plugin):
    from conftest import SurfaceType
    layer, region, area = make_layer(plugin)
    result = run(plugin, [layer])
    assert result.status == "success"

    cells = region.fill_surfaces.filter_by_type(SurfaceType.stInternal)
    ribs = region.fill_surfaces.filter_by_type(SurfaceType.stInternalSolid)
    assert cells and ribs
    # Nothing is lost or added: the cells and the ribs together cover the sparse area.
    covered = sum(s.expolygon.area() for s in cells + ribs)
    assert abs(covered - area) < 1e-4 * area
    # The ribs are one internal solid infill line wide, 0.42 mm, so that Orca prints them as a single line:
    # shrinking them by a little more than half of that leaves nothing.
    for s in ribs:
        assert s.expolygon.offset(-mm(0.22)) == []
        assert s.expolygon.offset(-mm(0.20)) != []


def test_the_other_surfaces_are_kept_as_they_were(plugin):
    from conftest import SurfaceType
    layer, region, _ = make_layer(plugin)
    run(plugin, [layer])
    top = region.fill_surfaces.filter_by_type(SurfaceType.stTop)
    assert len(top) == 1
    assert top[0].bridge_angle == 1.25
    assert top[0].thickness == 0.2
    assert abs(top[0].expolygon.area() - mm(30) ** 2) < 10


def test_the_ribs_width_follows_the_setting(plugin):
    from conftest import SurfaceType
    areas = []
    for lines in (1, 3):
        layer, region, _ = make_layer(plugin)
        run(plugin, [layer], config={"rib_lines": lines})
        areas.append(sum(s.expolygon.area() for s in region.fill_surfaces.filter_by_type(SurfaceType.stInternalSolid)))
    assert 2.5 < areas[1] / areas[0] < 3.1


def test_the_plugin_asks_for_narrow_solid_infill_detection(plugin):
    from conftest import SurfaceType
    layer, region, _ = make_layer(plugin)
    result = run(plugin, [layer], narrow="0")
    assert result.status == "failure"
    assert "Detect narrow internal solid infill" in result.message
    assert not region.fill_surfaces.filter_by_type(SurfaceType.stInternalSolid)


def test_nothing_changes_at_other_steps_or_without_sparse_infill(plugin):
    from conftest import SurfaceType
    layer, region, _ = make_layer(plugin)
    run(plugin, [layer], step="posInfill")
    assert not region.fill_surfaces.filter_by_type(SurfaceType.stInternalSolid)

    layer, region, _ = make_layer(plugin, density="0%")
    run(plugin, [layer])
    assert not region.fill_surfaces.filter_by_type(SurfaceType.stInternalSolid)


def test_the_lattice_turns_with_the_rib_angle(plugin):
    from conftest import SurfaceType
    layer, region, _ = make_layer(plugin)
    run(plugin, [layer], config={"rib_angle_deg": 45})
    ribs = region.fill_surfaces.filter_by_type(SurfaceType.stInternalSolid)
    assert ribs
    # A rib strip at 45 degrees has its edges on the diagonals.
    edge = ribs[0].expolygon.contour.points
    dx, dy = edge[1].x - edge[0].x, edge[1].y - edge[0].y
    assert abs(abs(dx) - abs(dy)) < max(abs(dx), abs(dy)) * 0.05
