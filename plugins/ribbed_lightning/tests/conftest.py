"""A stand-in for the `orca` module of OrcaSlicer 2.5, covering only what the plugin uses.

It mirrors the binding signatures of src/slic3r/plugin/host/PluginHostGeometry.cpp and PluginHostSlicing.cpp
(v2.5.3), with shapely standing in for Clipper: scaled integer coordinates, offsets with a miter join, and
ExPolygon operations returning lists of ExPolygon. Run the tests with `python -m pytest` from this folder.
"""
import enum
import importlib.util
import pathlib
import sys
import types

import pytest
import shapely
from shapely.geometry import Polygon as ShapelyPolygon


class Point:
    def __init__(self, x, y):
        self.x, self.y = int(x), int(y)


class Polygon:
    def __init__(self, points=()):
        self.points = [Point(x, y) for x, y in points]

    def append(self, point):
        self.points.append(point)


class ExPolygon:
    def __init__(self, contour, holes=None):
        self.contour = contour
        self.holes = list(holes or [])

    def _shape(self):
        return ShapelyPolygon([(p.x, p.y) for p in self.contour.points],
                              [[(p.x, p.y) for p in h.points] for h in self.holes])

    @staticmethod
    def _from(geometry):
        out = []
        for g in getattr(geometry, "geoms", [geometry]):
            if g.geom_type != "Polygon" or g.is_empty:
                continue
            g = shapely.set_precision(g, 1.0)
            for part in getattr(g, "geoms", [g]):
                if part.geom_type == "Polygon" and not part.is_empty:
                    out.append(ExPolygon(Polygon(part.exterior.coords[:-1]),
                                         [Polygon(r.coords[:-1]) for r in part.interiors]))
        return out

    def area(self):
        return self._shape().area

    def offset(self, delta):
        return ExPolygon._from(self._shape().buffer(delta, join_style="mitre", mitre_limit=3))

    def diff_ex(self, other):
        return ExPolygon._from(self._shape().difference(other._shape()))

    def intersection_ex(self, other):
        return ExPolygon._from(self._shape().intersection(other._shape()))

    def union_ex(self, other):
        return ExPolygon._from(self._shape().union(other._shape()))


class SurfaceType(enum.Enum):
    stTop = 0
    stBottom = 1
    stInternal = 4
    stInternalSolid = 5
    stInternalBridge = 6


class Surface:
    def __init__(self, surface_type, expolygon=None):
        self.surface_type = surface_type
        self.expolygon = expolygon
        self.thickness = -1
        self.bridge_angle = -1
        self.extra_perimeters = 0


class SurfaceCollection:
    def __init__(self, surfaces=()):
        self.surfaces = list(surfaces)

    def filter_by_type(self, surface_type):
        return [s for s in self.surfaces if s.surface_type == surface_type]

    def set(self, surfaces, surface_type=None):
        self.surfaces = []
        self.append(surfaces, surface_type) if surface_type is not None else self.surfaces.extend(surfaces)

    def append(self, expolygons, surface_type):
        self.surfaces.extend(Surface(surface_type, e) for e in expolygons)


class LayerRegion:
    def __init__(self, surfaces, config):
        self.fill_surfaces = SurfaceCollection(surfaces)
        self._config = config

    def config_value(self, key):
        return self._config.get(key)


class Layer:
    def __init__(self, regions):
        self._regions = regions

    def regions(self):
        return self._regions


class PrintObject:
    def __init__(self, layers):
        self._layers = layers

    def layers(self):
        return self._layers


class Step(enum.Enum):
    posSlice = 0
    posPrepareInfill = 3
    posInfill = 4


class Context:
    def __init__(self, step, obj, config):
        self.step, self.object, self._config = step, obj, config

    def config_value(self, key):
        return self._config.get(key)

    def cancelled(self):
        return False


class ExecutionResult:
    def __init__(self, status, message=""):
        self.status, self.message = status, message

    @staticmethod
    def success(message="", data=""):
        return ExecutionResult("success", message)

    @staticmethod
    def skipped(message=""):
        return ExecutionResult("skipped", message)

    @staticmethod
    def failure(status, message, data=""):
        return ExecutionResult("failure", message)


class CapabilityBase:
    config = "{}"

    def get_config(self):
        return self.config


def _fake_orca():
    orca = types.ModuleType("orca")
    orca.host = types.SimpleNamespace(Point=Point, Polygon=Polygon, ExPolygon=ExPolygon, Surface=Surface,
                                      SurfaceType=SurfaceType)
    orca.slicing = types.SimpleNamespace(Step=Step, SlicingPipelineCapabilityBase=CapabilityBase,
                                         unscale=lambda v: v * 1e-6)
    orca.ExecutionResult = ExecutionResult
    orca.PluginResult = types.SimpleNamespace(RecoverableError="recoverable")
    orca.plugin = lambda cls: cls
    orca.base = object
    orca.register_capability = lambda cls: None
    return orca


@pytest.fixture(scope="session")
def plugin():
    sys.modules["orca"] = _fake_orca()
    path = pathlib.Path(__file__).resolve().parents[1] / "ribbed_lightning.py"
    spec = importlib.util.spec_from_file_location("ribbed_lightning", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
