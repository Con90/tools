"""End-to-end checks against a synthetic rider whose true angles are known.

Run:  .venv/bin/pip install pytest && .venv/bin/python -m pytest
"""

import json
import shutil
import subprocess
import threading
import urllib.error
import urllib.request
from dataclasses import replace

import numpy as np
import pytest

from bikefit.analysis import analyse
from bikefit.angles import included
from bikefit.clean import fix_swaps, reject_spikes
from bikefit.export import compare, write_all
from bikefit.landmarks import Track, load_csv, save_csv
from bikefit.placement import (CLICK_JOINTS, Corrections, angle_error, check_stills, offsets_mm,
                               pick_samples)
from bikefit.report import build
from bikefit.synth import Rider, make_track, pose_mm, render_video, to_px, truth

NOISY = dict(noise_px=3, dropout=0.02, swaps=0.01, swap_runs=4, spikes=0.005)


def saddle_rec(an):
    return next(r for r in an.recommendations if r.area == "Saddle height")


def click(r, an, error_mm=0.0, seed=0, n=6):
    """Corrections as a person would make them: the true joints, plus some click error."""
    rng, p = np.random.default_rng(seed), pose_mm(r)
    stills = [{"frame": int(an.track.frames[i]),
               **{j: [float(v) for v in to_px(r, p[j][i] + rng.normal(0, error_mm, 2))]
                  for j in CLICK_JOINTS}} for i in pick_samples(an.rows, n)]
    return Corrections("right", r.width, r.height, stills)


def test_included_angle():
    a, b, c = np.array([1.0, 0]), np.array([0.0, 0]), np.array([0.0, 1])
    assert included(a, b, c) == pytest.approx(90)
    assert included(a, b, -a) == pytest.approx(180)


def test_csv_roundtrip(tmp_path):
    tr = make_track(Rider(seconds=2), noise_px=1, dropout=0.1, seed=3)
    tr.points[("left", "toe")][5] = np.nan
    save_csv(tr, tmp_path / "k.csv")
    back = load_csv(tmp_path / "k.csv")
    assert back.fps == tr.fps and back.n == tr.n and back.width == tr.width
    for k in tr.points:
        np.testing.assert_allclose(back.points[k], tr.points[k], atol=0.006)


@pytest.mark.parametrize("cadence", [75, 90, 105])
def test_recovers_knee_angles_clean(cadence):
    r = Rider(cadence=cadence)
    t = truth(r)
    an = analyse(make_track(r))
    assert an.summary["knee_ext"]["median"] == pytest.approx(t["knee_ext"], abs=0.4)
    assert an.summary["knee_top"]["median"] == pytest.approx(t["knee_top"], abs=0.4)
    assert an.strokes.cadence == pytest.approx(cadence, abs=0.5)
    assert all(c.grade == "good" for c in an.checks if c.name != "Joint placement")


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_recovers_knee_angles_noisy(seed):
    r = Rider()
    t = truth(r)
    an = analyse(make_track(r, seed=seed, **NOISY))
    assert an.summary["knee_ext"]["median"] == pytest.approx(t["knee_ext"], abs=1.0)
    assert an.summary["knee_ext"]["sd"] < 1.5
    assert len(an.rows) >= 40


def test_facing_left_matches_facing_right():
    right = analyse(make_track(Rider(facing=1)))
    left = analyse(make_track(Rider(facing=-1)))
    assert left.cleaned.facing == -1 and right.cleaned.facing == 1
    for k in ("knee_ext", "knee_top", "hip_closed", "torso", "elbow"):
        assert left.summary[k]["median"] == pytest.approx(right.summary[k]["median"], abs=0.2)


def test_swap_fixer_repairs_runs():
    r = Rider()
    ref = make_track(r, seed=5)
    tr = make_track(r, seed=5, swaps=0.03, swap_runs=8)
    wrong = lambda t: (np.linalg.norm(t.xy("right", "ankle") - ref.xy("right", "ankle"), axis=1) > 50).sum()
    assert wrong(tr) > 100
    fix_swaps(tr, "right")
    assert wrong(tr) == 0


def test_spike_next_to_gap_is_removed():
    t = np.arange(200) / 60
    xy = np.column_stack([100 * np.sin(2 * np.pi * 1.5 * t), 100 * np.cos(2 * np.pi * 1.5 * t)])
    xy[50] = np.nan
    xy[51] += 120                                   # spike right beside a dropout
    xy[120] += 90
    out = reject_spikes(xy)
    assert np.isnan(out[51]).all() and np.isnan(out[120]).all()
    assert np.isfinite(out).all(axis=1).sum() == 197  # nothing else removed


@pytest.mark.parametrize("effort", ["easy", "hard"])
def test_saddle_recommendation_closes_the_loop(effort):
    """Follow the advice, a capped step at a time, until it says stop."""
    r = Rider(saddle=700)
    for step in range(5):
        tr = make_track(r, seed=step, **NOISY)
        an = analyse(tr, leg_mm=r.leg, effort=effort,
                     corrections=click(r, analyse(tr), error_mm=4, seed=step))
        rec = saddle_rec(an)
        if not rec.change_mm:
            break
        assert rec.action.startswith("Raise") and 0 < rec.change_mm <= 10
        r = replace(r, saddle=r.saddle + rec.change_mm)
    assert step >= 1 and not rec.change_mm
    rng = an.ranges["knee_ext"]
    assert rng.lo <= truth(r)["knee_ext"] <= rng.hi + an.placement.uncertainty


def test_effort_sets_the_knee_range():
    tr = make_track(Rider(seconds=10))
    knee = lambda e: analyse(tr, effort=e).ranges["knee_ext"]
    assert (knee("easy").lo, knee("easy").hi) == (33, 43)
    assert (knee("hard").lo, knee("hard").hi) == (30, 40)


def test_saddle_too_high_says_lower():
    r = Rider(saddle=746)
    tr = make_track(r)
    assert saddle_rec(analyse(tr, leg_mm=r.leg, corrections=click(r, analyse(tr)))).action.startswith("Lower")


def test_in_range_says_no_change():
    an = analyse(make_track(Rider()), leg_mm=Rider().leg)
    assert saddle_rec(an).action == "No change"


def test_small_miss_is_too_close_to_call():
    r = Rider(saddle=714)                               # true knee 1.4 deg outside the range
    an = analyse(make_track(r), leg_mm=r.leg)
    rec = saddle_rec(an)
    assert an.summary["knee_ext"]["median"] > an.ranges["knee_ext"].hi
    assert "too close to call" in rec.action and not rec.change_mm


def test_unchecked_joints_are_never_good_quality():
    an = analyse(make_track(Rider()), leg_mm=Rider().leg)
    assert an.quality == "fair" and saddle_rec(an).confidence == "low"
    assert any(r.area == "Joint placement" for r in an.recommendations)


def test_angle_error_matches_simulation():
    """The +/- comes from a formula; check it against actually moving the joints."""
    r = Rider()
    t = truth(r)["knee_ext"]
    shift = lambda j, fwd: analyse(make_track(r, bias_mm={j: (fwd, 0)})).summary["knee_ext"]["median"] - t
    simulated = np.sqrt(sum(shift(j, 20) ** 2 for j in CLICK_JOINTS))
    assert simulated == pytest.approx(angle_error(20, r.thigh, r.shank), rel=0.15)


@pytest.mark.parametrize("facing", [1, -1])
@pytest.mark.parametrize("bias", [{"knee": (20, 0)}, {"knee": (-20, 0), "hip": (10, 15)}, {"ankle": (-15, 10)}])
def test_clicks_remove_a_consistent_offset(facing, bias):
    r = Rider(facing=facing)
    t = truth(r)["knee_ext"]
    tr = make_track(r, bias_mm=bias, **NOISY)
    raw = analyse(tr, leg_mm=r.leg)
    fixed = analyse(tr, leg_mm=r.leg, corrections=click(r, raw, error_mm=3))
    assert abs(raw.summary["knee_ext"]["median"] - t) > 1.8
    assert fixed.summary["knee_ext"]["median"] == pytest.approx(t, abs=1.5)
    assert fixed.placement.uncertainty < raw.placement.uncertainty / 2
    assert fixed.quality in ("good", "fair") and fixed.placement.checked
    off = offsets_mm(fixed.placement, facing, fixed.scale.mm_per_px)
    for j in CLICK_JOINTS:
        assert off[j] == pytest.approx(bias.get(j, (0, 0)), abs=6)


def test_offset_that_turns_with_the_leg_is_still_removed():
    """A real model's error may follow the limb rather than the image."""
    r = Rider()
    tr = make_track(r, noise_px=2)
    p = tr.points
    thigh = p[("right", "knee")][:, :2] - p[("right", "hip")][:, :2]
    u = thigh / np.linalg.norm(thigh, axis=1, keepdims=True)
    p[("right", "knee")][:, :2] += 20 * r.px_per_mm * np.column_stack([u[:, 1], -u[:, 0]])
    raw = analyse(tr)
    fixed = analyse(tr, corrections=click(r, raw))
    t = truth(r)["knee_ext"]
    assert abs(raw.summary["knee_ext"]["median"] - t) > 3
    assert fixed.summary["knee_ext"]["median"] == pytest.approx(t, abs=1)


def test_uncertainty_covers_the_truth():
    """With click errors as large as assumed, the +/- should hold ~95% of the time."""
    r = Rider(seconds=10)
    t = truth(r)["knee_ext"]
    tr = make_track(r, noise_px=3, bias_mm={"knee": (20, 0)})
    raw = analyse(tr)
    rng, hits = np.random.default_rng(1), 0
    for seed in range(60):
        c = click(r, raw, error_mm=4, seed=seed)
        for j in CLICK_JOINTS:                          # a habit of missing the same way each time
            habit = rng.normal(0, 7 / 2, 2) * r.px_per_mm      # 7 mm at 2 SD
            for s in c.stills:
                s[j] = [s[j][0] + habit[0], s[j][1] + habit[1]]
        an = analyse(tr, leg_mm=r.leg, corrections=c)
        hits += abs(an.summary["knee_ext"]["median"] - t) <= an.placement.uncertainty
    assert hits >= 54


def test_one_bad_still_is_flagged_and_outvoted():
    r = Rider()
    tr = make_track(r)
    c = click(r, analyse(tr), error_mm=1)
    c.stills[2]["knee"][0] += 60
    an = analyse(tr, leg_mm=r.leg, corrections=c)
    assert an.summary["knee_ext"]["median"] == pytest.approx(truth(r)["knee_ext"], abs=1)
    assert any(f"frame {c.stills[2]['frame']}" in n for n in an.notes)


def test_wrong_joint_clicked_is_poor():
    r = Rider()
    tr = make_track(r)
    c = click(r, analyse(tr))
    for s in c.stills:
        s["hip"][1] -= 100                              # clicked the waist, every time
    assert analyse(tr, leg_mm=r.leg, corrections=c).quality == "poor"


def test_unusable_clicks_are_ignored_with_a_note():
    r = Rider(seconds=10)
    tr = make_track(r)
    base = click(r, analyse(tr))
    for bad in (replace(base, side="left"), replace(base, width=640), replace(base, stills=base.stills[:2])):
        an = analyse(tr, corrections=bad)
        assert not an.placement.checked and any("Ignored" in n for n in an.notes)


@pytest.mark.parametrize("stills", [
    None, [{"frame": 1}], [{"frame": 1, "hip": [1], "knee": [1, 1], "ankle": [1, 1]}],
    [{"frame": 1, "hip": [-5, 1], "knee": [1, 1], "ankle": [1, 1]}],
    [{"frame": 1, "hip": [float("nan"), 1], "knee": [1, 1], "ankle": [1, 1]}],
    [{"frame": 1, "hip": [1, 1], "knee": [1, 1], "ankle": [1, 1]}] * 2])
def test_malformed_clicks_are_rejected(stills):
    with pytest.raises(ValueError):
        check_stills(stills, 100, 100)


def test_scale_from_leg_length():
    r = Rider()
    an = analyse(make_track(r), leg_mm=r.leg)
    assert an.scale.mm_per_px == pytest.approx(1 / r.px_per_mm, rel=0.01)


def test_no_scale_gives_direction_only():
    an = analyse(make_track(Rider(saddle=690)))
    rec = saddle_rec(an)
    assert rec.change_mm is None and "--leg-mm" in rec.detail


def test_nothing_detected_is_graceful():
    an = analyse(Track.empty(300, 60, 1920, 1080))
    assert an.quality == "poor" and not an.rows
    assert any("found a person" in n for n in an.notes)


def test_outputs_and_compare(tmp_path):
    r = Rider(seconds=15)
    before = analyse(make_track(replace(r, saddle=714)), leg_mm=r.leg)
    after = analyse(make_track(r), leg_mm=r.leg)
    write_all(before, tmp_path / "a")
    write_all(after, tmp_path / "b")
    html = build(after, tmp_path / "b", None).read_text()
    assert "Bike fit report" in html and "data:image/jpeg;base64," in html
    assert (tmp_path / "b" / "summary.md").read_text().count("|") > 20
    table = compare(tmp_path / "a" / "metrics.json", tmp_path / "b" / "metrics.json")
    assert "Knee flexion at full extension" in table and "Only one of these" not in table
    fixed = analyse(after.track, leg_mm=r.leg, corrections=click(r, after))
    write_all(fixed, tmp_path / "c")
    assert "Only one of these" in compare(tmp_path / "a" / "metrics.json", tmp_path / "c" / "metrics.json")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_stills_are_the_exact_frames(tmp_path):
    """Including from B-frame video, and when the analysis started part-way in."""
    import cv2
    from bikefit.draw import read_frames
    n, raw, video = 90, tmp_path / "raw.avi", tmp_path / "h264.mp4"
    w = cv2.VideoWriter(str(raw), cv2.VideoWriter_fourcc(*"MJPG"), 60, (320, 64))
    for i in range(n):                                   # frame number as 8 black/white blocks
        img = np.zeros((64, 320, 3), np.uint8)
        for b in range(8):
            img[:, b * 40:(b + 1) * 40] = 255 * (i >> b & 1)
        w.write(img)
    w.release()
    if subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(raw), "-c:v", "libx264",
                       "-bf", "3", "-g", "250", str(video)]).returncode:
        pytest.skip("ffmpeg has no libx264")
    for first in (0, 37):
        got = read_frames(video, [first, 50, 88], first)
        ids = {f: sum(1 << b for b in range(8) if g[32, b * 40 + 20, 0] > 127) for f, g in got.items()}
        assert ids == {f: f for f in (first, 50, 88)}


def test_correct_command_end_to_end(tmp_path):
    """Run -> stills -> save clicks over HTTP -> updated report on disk."""
    import bike_fit
    from bikefit import correct

    r = Rider(saddle=700, seconds=5, width=960, height=540, px_per_mm=0.32)
    video, out = tmp_path / "ride with spaces.mp4", tmp_path / "run"
    render_video(r, str(video))
    tr = make_track(r, bias_mm={"knee": (-20, 0)})
    tr.source = str(video)
    out.mkdir()
    save_csv(tr, out / "keypoints.csv")
    assert bike_fit.main(["analyze", str(out / "keypoints.csv"), "--out", str(out),
                          "--leg-mm", str(r.leg), "--no-overlay"]) == 0
    before = json.loads((out / "metrics.json").read_text())

    urls, real = [], correct.make_server
    ready = threading.Event()

    def spy(*a):
        server, url = real(*a)
        urls.append(url)
        ready.set()
        return server, url
    correct.make_server = spy
    try:
        th = threading.Thread(target=bike_fit.main, args=(["correct", str(out), "--no-browser"],))
        th.start()
        assert ready.wait(30)
    finally:
        correct.make_server = real
    url = urls[0]
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def call(path, body=None, headers={}):
        data = None if body is None else json.dumps(body).encode()
        try:
            with opener.open(urllib.request.Request(url + path, data, headers), timeout=30) as resp:
                return resp.status, resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    assert b"Mark your joints" in call("")[1]
    assert call("still/0.jpg")[1][:2] == b"\xff\xd8"
    assert call("still/99.jpg")[0] == 404 and call("../keypoints.csv")[0] == 404
    assert call("", headers={"Host": "evil.example"})[0] == 404
    good = click(r, analyse(tr)).stills
    assert call("save", good[:2])[0] == 400                 # too few
    assert call("save", [{"frame": 1}])[0] == 400
    assert not (out / "corrections.json").exists()
    status, body = call("save", good)
    assert status == 200 and "Raise saddle" in json.loads(body)["action"]
    call("finish", {})
    th.join(30)
    assert not th.is_alive()

    after = json.loads((out / "metrics.json").read_text())
    t = truth(r)["knee_ext"]
    assert abs(before["metrics"]["knee_ext"]["median"] - t) > 3
    assert after["metrics"]["knee_ext"]["median"] == pytest.approx(t, abs=1)
    assert after["placement"]["checked"] and "checked by hand on" in (out / "report.html").read_text()
    # Re-analysing the folder keeps the clicks.
    assert bike_fit.main(["analyze", str(out / "keypoints.csv"), "--out", str(tmp_path / "again"),
                          "--leg-mm", str(r.leg), "--no-overlay"]) == 0
    assert json.loads((tmp_path / "again" / "metrics.json").read_text())["placement"]["checked"]
