# UXO_PelliScan

QGIS plugin for the **data processing (DP) of UXO Clearance & Removal surveys**.
It turns pipetracker (e.g. TSS) XYZ files into checked point layers,
interpolated and smoothed grids, georeferenced map exports and chart layouts.

Author: Marcelo Pellicano Falleiros

---

## Features

The plugin opens one window (toolbar button **UXO Automation PRO**, or
**Plugins > UXO Automation**) with four tabs.

### Import XYZ
- Import one or more `.xyz` / `.txt` / `.csv` files. Separator, header line
  and X / Y / Z columns are detected automatically; you choose the CRS.
- Each file becomes an **editable** point layer (X, Y, Z, Source).
- Pop-up with the **maximum Z (coil strength)** and its X / Y, ready to copy.
- **Merge** several XYZ layers into one.
- **Save .xyz** with your choice of separator, decimals and an optional
  header line.

### Interpolate & Smooth
- Interpolation with the QGIS Processing tools **IDW** or **TIN**
  (open the QGIS tool dialog or run directly with the plugin settings).
- Smoothing with **GRASS r.neighbors** (when GRASS is available in QGIS) or
  a built-in **Gaussian filter**.
- Save results as GeoTIFF.

### Export & Charting
- Export the map view to **GeoTIFF (+ .tfw / .prj)**, **PDF** or **PNG**,
  choosing extent, scale and resolution (dpi).
- Export a georeferenced **colour bar**.
- Open the **Layout Manager** or create a ready chart layout (title, map with
  grid, north arrow, scale bar, legend).

### Folder Sync
- Mirror a project folder on your PC as layer groups in the QGIS Layers panel
  (groups only - no files are loaded or changed).

### Styling
- Intensity data: **inverted Magma** colour ramp.
- **Altitude** data (file or layer name contains `alt` or `altitude`, e.g.
  `TSS_Altitude.xyz`) is classified automatically:

  | Class      | Altitude above seabed | Colour |
  |------------|-----------------------|--------|
  | Good       | 0.1 - 1.0 m           | green  |
  | Reasonable | 1.0 - 1.5 m           | yellow |
  | Bad        | 1.5 - 3.0 m           | red    |
  | Out of range | < 0.1 m or > 3.0 m  | grey   |

---

## Input data

Plain text, one point per line: **X, Y, Z** (projected coordinates, e.g.
UTM), separated by tab, space, comma or semicolon. A header line is optional.

```
368189.84	7527900.93	29999.99
368190.44	7527900.98	27412.50
```

---

## Requirements

- QGIS 3.34 or later (QGIS 3.x).
- No extra Python packages: the plugin uses only QGIS, GDAL and numpy, which
  come with QGIS.
- Optional: the GRASS provider in QGIS Processing for r.neighbors smoothing
  (the built-in Gaussian filter works without it).

---

## Installation

- **From QGIS:** *Plugins > Manage and Install Plugins > All*, search for
  **UXO_PelliScan**, click *Install*.
- **From a ZIP file:** *Plugins > Manage and Install Plugins >
  Install from ZIP*, choose `UXO_PelliScan.zip`.

---

## Issues and suggestions

Please report bugs or ideas in the **Issues** tab of this repository.

---

## License

Copyright (C) 2026 Marcelo Pellicano Falleiros

This program is free software; you can redistribute it and/or modify it under
the terms of the GNU General Public License as published by the Free Software
Foundation; either version 2 of the License, or (at your option) any later
version. See the [LICENSE](LICENSE) file.
