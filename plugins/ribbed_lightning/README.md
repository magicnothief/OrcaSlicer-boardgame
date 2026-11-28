# Ribbed Lightning plugin for OrcaSlicer 2.5

A slicing-pipeline plugin that adds vertical ribs and wall ties to sparse infill, for board game inserts
and other parts with pockets. It needs stock OrcaSlicer 2.5.0 or newer, and no extra Python packages.

## What it does

The ribs lie on a square lattice fixed in each object's frame, so the ribs of consecutive layers stack
into vertical plates that tie the top surfaces to the bottom ones:

- where the infill holds a whole lattice cell, the ribs form a grid at the rib spacing (16 mm);
- every chord shorter than one and a half rib spacings is a tie, at the tie spacing (8 mm): across the
  walls between pockets, or between pockets close to each other. Lines running along a wall are left out.

After Orca has prepared the fill surfaces (the `posPrepareInfill` step), the plugin cuts each rib out of
the sparse infill area as a narrow strip of internal solid infill, and Orca prints it like any other solid
infill. The cells between the ribs keep the process's sparse pattern and density. Use Lightning: its
branches hold up the top surfaces, and end where they meet a rib.

## Install

1. In OrcaSlicer, open the Plugins dialog and choose **Install local plugin**, then pick
   `ribbed_lightning.py`. (Or copy this folder into `orca_plugins/` in Orca's data directory.)
2. Activate the plugin.
3. In the process preset, switch to Advanced mode and select **Ribbed Lightning** under
   **Others > Slicing Pipeline Plugin**. Activating the plugin alone does nothing.
4. Set **Sparse infill pattern** to Lightning and the density you want, e.g. 15%.

## Settings

In the plugin's configuration (global, or per process preset):

| Key | Default | Meaning |
|---|---|---|
| `rib_spacing_mm` | 16 | Spacing of the rib grid where the infill is wide. |
| `tie_spacing_mm` | 8 | Spacing of the ties; rounded so the rib spacing is a whole multiple of it. |
| `rib_lines` | 2 | Width of a rib, in sparse infill line widths. |
| `rib_angle_deg` | 0 | Direction of the ribs; 0 runs along the X and Y axes. |

## Differences from the native pattern

The plugin API lets a plugin change the fill surfaces but not the toolpaths, and Orca grows its Lightning
trees before the plugin runs. Compared with the Ribbed Lightning pattern of the fork:

- a rib is a strip of solid infill, two lines wide by default, rather than a single sparse line;
- the Lightning branches are grown as if there were no ribs and cut off where they cross one, rather than
  grown to end on the nearest rib, so they use somewhat more filament.

## Tests

`tests/` runs the plugin against a stand-in for the `orca` module (shapely for the geometry):

```
python -m pip install pytest shapely
cd tests && python -m pytest
```
