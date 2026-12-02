# -*- coding: utf-8 -*-
"""
raster_smooth.py
Built-in Gaussian smoothing for single-band rasters (GDAL + numpy only).
Used by the UXO_PelliScan plugin when the GRASS smoothing tool
(r.neighbors) is not available in QGIS.

NoData cells are ignored (normalised convolution), so edges are not
pulled down towards zero.
"""

import numpy as np


def gaussian_kernel(sigma, radius):
    x = np.arange(-radius, radius + 1, dtype="float64")
    k = np.exp(-(x ** 2) / (2.0 * sigma * sigma))
    return k / k.sum()


def _convolve_axis(arr, kernel, axis):
    r = (len(kernel) - 1) // 2
    pad = [(0, 0), (0, 0)]
    pad[axis] = (r, r)
    padded = np.pad(arr, pad, mode="constant", constant_values=0.0)
    out = np.zeros_like(arr, dtype="float64")
    n = arr.shape[axis]
    for i, kv in enumerate(kernel):
        sl = [slice(None), slice(None)]
        sl[axis] = slice(i, i + n)
        out += kv * padded[tuple(sl)]
    return out


def gaussian_smooth_array(data, valid, sigma=1.0, radius=2):
    """Smooth a 2-D array; `valid` is a boolean mask of usable cells.
    Returns (smoothed, valid_out)."""
    k = gaussian_kernel(sigma, radius)
    a0 = np.where(valid, data, 0.0).astype("float64")
    w0 = valid.astype("float64")
    num = _convolve_axis(_convolve_axis(a0, k, 0), k, 1)
    den = _convolve_axis(_convolve_axis(w0, k, 0), k, 1)
    ok = valid & (den > 1e-12)
    out = np.zeros_like(a0)
    out[ok] = num[ok] / den[ok]
    return out, ok


def gaussian_smooth_file(src_path, dst_path, sigma=1.0, radius=2):
    """Smooth band 1 of `src_path` and write a GeoTIFF to `dst_path`."""
    from osgeo import gdal

    src = gdal.Open(src_path)
    if src is None:
        raise IOError("Cannot open raster: {}".format(src_path))
    band = src.GetRasterBand(1)
    data = band.ReadAsArray().astype("float64")
    nodata = band.GetNoDataValue()

    valid = np.isfinite(data)
    if nodata is not None:
        valid &= data != nodata

    out, ok = gaussian_smooth_array(data, valid, sigma, radius)

    out_nodata = nodata if nodata is not None else -9999.0
    out[~ok] = out_nodata

    drv = gdal.GetDriverByName("GTiff")
    dst = drv.Create(dst_path, src.RasterXSize, src.RasterYSize, 1,
                     gdal.GDT_Float32, ["COMPRESS=DEFLATE", "TILED=YES"])
    if dst is None:
        raise IOError("Cannot create raster: {}".format(dst_path))
    dst.SetGeoTransform(src.GetGeoTransform())
    dst.SetProjection(src.GetProjection())
    ob = dst.GetRasterBand(1)
    ob.SetNoDataValue(out_nodata)
    ob.WriteArray(out.astype("float32"))
    ob.FlushCache()
    dst = None
    src = None
    return dst_path
