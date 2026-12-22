"""How well are the joints placed, and what does that do to the knee angle?

Averaging over strokes removes jitter but not a consistent offset: a pose
model that always puts the knee 2 cm too far forward reads ~5 deg off however
long the clip is, and no consistency check can see it. This module

  * turns an assumed placement error into an uncertainty on the knee angle, and
  * uses joints clicked by hand on a few stills (see correct.py) to measure the
    model's offset, remove it, and shrink that uncertainty.

The stills are all taken at full knee extension, so the correction is only
applied to the full-extension measurements. An offset measured there need not
hold at the top of the stroke.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy.stats import t as student_t

from .angles import included
from .landmarks import Track

CLICK_JOINTS = ("hip", "knee", "ankle")
MIN_STILLS = 3

# Assumed (not measured) placement error per joint, mm.
MODEL_ERROR_MM = 20.0       # pose model, unchecked
CLICK_ERROR_MM = 7.0        # a person clicking bony landmarks through clothing
TYPICAL_LEG_MM = 870.0      # only used to size the error when there is no scale
IMPLAUSIBLE_MM = 60.0       # an offset this large means a wrong joint or frame


@dataclass
class Corrections:
    side: str
    width: int
    height: int
    stills: list[dict]      # [{"frame": int, "hip": [x, y], "knee": [...], "ankle": [...]}]

    def save(self, path: Path) -> None:
        path.write_text(json.dumps({"version": 1, "side": self.side, "width": self.width,
                                    "height": self.height, "stills": self.stills}, indent=2))

    @classmethod
    def load(cls, path: Path) -> "Corrections":
        d = json.loads(Path(path).read_text())
        return cls(d["side"], d["width"], d["height"], check_stills(d["stills"], d["width"], d["height"]))


def check_stills(stills, width: int, height: int) -> list[dict]:
    """Validate clicked stills; raises ValueError on anything malformed."""
    if not isinstance(stills, list):
        raise ValueError("stills must be a list")
    out = []
    for s in stills:
        try:
            row = {"frame": int(s["frame"])}
            for j in CLICK_JOINTS:
                x, y = (float(v) for v in s[j])
                if not (0 <= x <= width and 0 <= y <= height):
                    raise ValueError(f"{j} is outside the frame")
                row[j] = [x, y]
        except (KeyError, TypeError) as e:
            raise ValueError(f"each still needs a frame, hip, knee and ankle ({e!r})") from e
        out.append(row)
    if len({r["frame"] for r in out}) != len(out):
        raise ValueError("the same still appears twice")
    return out


@dataclass
class Placement:
    """Result of the hand check, or the default assumption without one."""
    checked: bool
    n: int = 0
    offsets_px: dict[str, np.ndarray] = field(default_factory=dict)   # true - model, image px
    residuals: list[float] = field(default_factory=list)              # deg, per still
    frames: list[int] = field(default_factory=list)
    uncertainty: float | None = None                                  # +/- deg on knee_ext
    shift: float | None = None                                        # corrected - model, deg
    notes: list[str] = field(default_factory=list)


def knee_flexion(hip, knee, ankle) -> np.ndarray:
    return 180.0 - included(np.asarray(hip, float), np.asarray(knee, float), np.asarray(ankle, float))


def measure_offsets(corr: Corrections, track: Track, side: str,
                    xy: dict[str, np.ndarray]) -> Placement:
    """Median offset between clicked and tracked joints over the stills."""
    if (corr.width, corr.height) != (track.width, track.height):
        return Placement(False, notes=["Ignored the hand-placed joints: they were made on a "
                                       "video of a different size."])
    if corr.side != side:
        return Placement(False, notes=[f"Ignored the hand-placed joints: they are for the "
                                       f"{corr.side} side, but the {side} side was analysed."])
    index = {int(f): i for i, f in enumerate(track.frames)}
    used = [(s, index[s["frame"]]) for s in corr.stills if s["frame"] in index]
    used = [(s, i) for s, i in used if all(np.all(np.isfinite(xy[j][i])) for j in CLICK_JOINTS)]
    if len(used) < MIN_STILLS:
        return Placement(False, notes=[f"Ignored the hand-placed joints: only {len(used)} usable "
                                       f"still(s), need at least {MIN_STILLS}."])
    clicked = {j: np.array([s[j] for s, _ in used]) for j in CLICK_JOINTS}
    tracked = {j: np.array([xy[j][i] for _, i in used]) for j in CLICK_JOINTS}
    offsets = {j: np.median(clicked[j] - tracked[j], axis=0) for j in CLICK_JOINTS}
    resid = (knee_flexion(*(clicked[j] for j in CLICK_JOINTS))
             - knee_flexion(*(tracked[j] + offsets[j] for j in CLICK_JOINTS)))
    frames = [int(s["frame"]) for s, _ in used]
    p = Placement(True, len(used), offsets, [float(r) for r in resid], frames)
    limit = max(5.0, 4 * 1.4826 * float(np.median(np.abs(resid - np.median(resid)))))
    for f, r in zip(frames, resid - np.median(resid)):
        if abs(r) > limit:
            p.notes.append(f"Your clicks on frame {f} disagree with the other stills by "
                           f"{abs(r):.0f} deg. Check them with ./run.sh correct.")
    return p


def apply_offsets(xy: dict[str, np.ndarray], p: Placement) -> dict[str, np.ndarray]:
    return {j: (v + p.offsets_px[j] if j in p.offsets_px else v) for j, v in xy.items()}


def angle_error(error_mm: float, thigh_mm: float, shank_mm: float) -> float:
    """Knee-angle error (deg) from an independent error_mm at hip, knee and ankle.

    For a nearly straight leg, moving the hip sideways by e turns the thigh by
    e/thigh, moving the ankle turns the shank by e/shank, and moving the knee
    turns both.
    """
    a, b = error_mm / thigh_mm, error_mm / shank_mm
    return float(np.degrees(np.sqrt(a ** 2 + b ** 2 + (a + b) ** 2)))


def set_uncertainty(p: Placement, thigh_px: float | None, shank_px: float | None,
                    mm_per_px: float | None, stroke_sd: float | None, n_strokes: int) -> None:
    """Fill in p.uncertainty: placement error, click scatter and stroke spread combined."""
    if not thigh_px or not shank_px:
        return
    k = mm_per_px or TYPICAL_LEG_MM / (thigh_px + shank_px)
    parts = [angle_error(CLICK_ERROR_MM if p.checked else MODEL_ERROR_MM, thigh_px * k, shank_px * k)]
    if p.checked:
        se = np.std(p.residuals, ddof=1) / np.sqrt(p.n)
        parts.append(float(student_t.ppf(0.975, p.n - 1) * se))
    if stroke_sd and n_strokes > 1:
        parts.append(2 * stroke_sd / np.sqrt(n_strokes))
    p.uncertainty = float(np.sqrt(np.sum(np.square(parts))))


def offsets_mm(p: Placement, facing: int, mm_per_px: float | None) -> dict[str, tuple[float, float]]:
    """How far the model was from the clicks: joint -> (mm forward, mm up)."""
    if not p.checked or not mm_per_px:
        return {}
    return {j: (float(-facing * o[0] * mm_per_px), float(o[1] * mm_per_px))
            for j, o in p.offsets_px.items()}


def pick_samples(rows: list[dict], n: int = 6) -> list[int]:
    """Track sample indices at full extension, spread evenly over the clip."""
    if not rows:
        return []
    idx = np.unique(np.linspace(0, len(rows) - 1, min(n, len(rows))).round().astype(int))
    return [int(rows[i]["ext_index"]) for i in idx]
