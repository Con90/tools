"""Keypoint Track -> complete fit analysis."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from . import angles as ang
from .clean import Cleaned, clean
from .cycles import GRID, Strokes, segment, stroke_curves
from .fitting import (Check, Range, Recommendation, Scale, correct_extension, make_scale,
                      per_stroke, quality, recommend, reference_ranges, summarise)
from .landmarks import Track
from .placement import (Corrections, Placement, apply_offsets, knee_flexion, measure_offsets,
                        set_uncertainty)


@dataclass
class Analysis:
    track: Track
    cleaned: Cleaned
    angles: dict[str, np.ndarray]
    strokes: Strokes
    rows: list[dict]
    summary: dict[str, dict]
    curves: dict[str, dict[str, np.ndarray]]    # angle -> {"mean", "sd"} over GRID
    ranges: dict[str, Range]
    scale: Scale
    quality: str
    checks: list[Check]
    recommendations: list[Recommendation]
    settings: dict
    placement: Placement
    ext_xy: dict[str, np.ndarray]               # joints used at full extension

    @property
    def notes(self) -> list[str]:
        return self.cleaned.notes + self.strokes.notes + self.placement.notes


def analyse(track: Track, side: str = "auto", cutoff: float = 8.0,
            leg_mm: float | None = None, mm_per_px: float | None = None,
            ref: tuple | None = None, style: str = "road", effort: str = "easy",
            corrections: Corrections | None = None) -> Analysis:
    c = clean(track, side=side, cutoff=cutoff)
    a = ang.compute(c.xy, c.facing)
    strokes = segment(c.xy["ankle"], c.facing, track.fps,
                      required=[c.xy["hip"], c.xy["knee"]])
    rows = per_stroke(a, c.xy, strokes)
    placement = (measure_offsets(corrections, track, c.side, c.xy) if corrections
                 else Placement(False))
    ext_xy = c.xy
    if placement.checked and rows:
        model_ext = float(np.median([r["knee_ext"] for r in rows]))
        ext_xy = apply_offsets(c.xy, placement)
        correct_extension(rows, ext_xy, knee_flexion(ext_xy["hip"], ext_xy["knee"], ext_xy["ankle"]))
        placement.shift = float(np.median([r["knee_ext"] for r in rows])) - model_ext
    summary = summarise(rows)

    curves = {}
    for name, series in a.items():
        per = stroke_curves(series, strokes)
        with np.errstate(all="ignore"):
            import warnings
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", RuntimeWarning)
                curves[name] = {"mean": np.nanmean(per, axis=0) if len(per) else np.full(len(GRID), np.nan),
                                "sd": np.nanstd(per, axis=0) if len(per) else np.full(len(GRID), np.nan)}

    ranges = reference_ranges(style, effort)
    scale = make_scale(leg_mm, mm_per_px, ref,
                       summary["thigh_px"]["median"], summary["shank_px"]["median"])
    set_uncertainty(placement, summary["thigh_px"]["median"], summary["shank_px"]["median"],
                    scale.mm_per_px, summary["knee_ext"]["sd"], len(rows))
    overall, checks = quality(track.fps, len(rows), strokes.rejected, summary, rows,
                              c.coverage, c.swaps, track.n, c.detected, placement, c.facing, scale)
    recs = recommend(summary, ranges, scale, overall, placement)
    settings = {"side": c.side, "facing": "right" if c.facing > 0 else "left",
                "cutoff_hz": cutoff, "style": style, "effort": effort, "leg_mm": leg_mm,
                "mm_per_px": mm_per_px, "ref": list(ref) if ref else None,
                "fps": track.fps, "frames": track.n, "source": track.source,
                "cadence_rpm": strokes.cadence}
    return Analysis(track, c, a, strokes, rows, summary, curves, ranges, scale,
                    overall, checks, recs, settings, placement, ext_xy)
