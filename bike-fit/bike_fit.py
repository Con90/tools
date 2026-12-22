#!/usr/bin/env python3
"""bike_fit.py - bike fit analysis from a side-on video of you on a trainer.

  analyze VIDEO_OR_KEYPOINTS   measure joint angles over many pedal strokes and
                               write an HTML report with recommendations
  correct FOLDER               mark your real joints on a few stills from a run, to
                               measure and remove the pose model's error
  compare BEFORE AFTER         compare two runs (metrics.json files or output folders)
  demo                         run the whole pipeline on a synthetic rider

Examples:
  ./run.sh analyze ride.mp4 --leg-mm 880
  ./run.sh correct output/ride_2026-10-19_1200
  ./run.sh analyze output/ride_2026-10-19_1200/keypoints.csv --leg-mm 880   # re-analyse, no pose step
  ./run.sh compare output/before output/after
"""

from __future__ import annotations

import argparse
import datetime as dt
import shlex
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent


def _floats(text: str, n: int) -> tuple[float, ...]:
    vals = tuple(float(v) for v in text.split(","))
    if len(vals) != n:
        raise argparse.ArgumentTypeError(f"expected {n} comma-separated numbers")
    return vals


def _analyse_and_write(track, out: Path, params: dict, corrections, make_overlay: bool):
    """Run the analysis and write every output file. Returns (analysis, report path)."""
    from bikefit.analysis import analyse
    from bikefit.draw import overlay_video
    from bikefit.export import write_all
    from bikefit.report import build

    an = analyse(track, corrections=corrections, **params)
    write_all(an, out)
    overlay = out / "overlay.mp4"
    if make_overlay and track.source and Path(track.source).exists():
        print("Writing tracking-check overlay video ...")
        overlay_video(an, overlay)
    return an, build(an, out, overlay if overlay.exists() else None)


def _print_result(an) -> None:
    k, rng, p = an.summary["knee_ext"], an.ranges["knee_ext"], an.placement
    print()
    print(f"Data quality: {an.quality.upper()}   ({len(an.rows)} strokes, "
          f"{an.settings['cadence_rpm']:.0f} rpm, {an.settings['side']} side)")
    for c in an.checks:
        if c.grade != "good":
            print(f"  ! {c.name}: {c.value} - {c.advice}")
    if k["median"] is not None:
        print(f"Knee flexion at full extension: {k['median']:.1f} +/- {p.uncertainty or 0:.0f} deg, "
              f"target {rng.lo:g}-{rng.hi:g} ({an.settings['effort']} riding)")
    print()
    for r in an.recommendations:
        if r.confidence != "info" or r.area == "Data quality":
            print(f"- {r.area}: {r.action} [{r.confidence}]")
    for n in an.notes:
        print(f"  note: {n}")
    print()


def cmd_analyze(args) -> int:
    from bikefit.landmarks import load_csv, save_csv
    from bikefit.placement import Corrections

    src = Path(args.input)
    if not src.exists():
        print(f"Not found: {src}", file=sys.stderr)
        return 2
    stamp = dt.datetime.now().strftime("%Y-%m-%d_%H%M")
    out = Path(args.out) if args.out else HERE / "output" / f"{src.stem}_{stamp}"
    out.mkdir(parents=True, exist_ok=True)

    corrections = None
    if src.suffix.lower() == ".csv":
        track = load_csv(src)
        if args.video:
            track.source = str(Path(args.video).resolve())
        print(f"Loaded {track.n} frames of keypoints from {src}")
        clicks = src.parent / "corrections.json"
        if clicks.exists():
            corrections = Corrections.load(clicks)
            print(f"Using the joints you marked by hand in {clicks}")
    else:
        from bikefit.pose import extract_keypoints
        roi = (tuple(int(v) for v in _floats(args.roi, 4)) if args.roi
               else None if args.no_auto_crop else "auto")
        print(f"Running pose model ({args.model}) on {src} ...")
        track = extract_keypoints(src.resolve(), variant=args.model, start=args.start,
                                  end=args.end, roi=roi)
        print(f"  {track.n} frames, saved keypoints.csv")
        if (out / "corrections.json").exists():      # clicks belong to the run they were made on
            (out / "corrections.json").replace(out / "corrections.previous.json")
            print("  set aside the joints marked on the earlier run (corrections.previous.json)")
    if (out / "keypoints.csv").resolve() != src.resolve():
        save_csv(track, out / "keypoints.csv")
        if corrections:
            corrections.save(out / "corrections.json")

    params = {"side": args.side, "cutoff": args.cutoff, "leg_mm": args.leg_mm,
              "mm_per_px": args.mm_per_px, "ref": _floats(args.ref, 5) if args.ref else None,
              "style": args.style, "effort": args.effort}
    an, report = _analyse_and_write(track, out, params, corrections, not args.no_overlay)
    _print_result(an)
    print(f"Report:  {report}")
    print(f"Folder:  {out}")
    if an.rows and not an.placement.checked:
        print()
        print("Next: 1. Watch overlay.mp4. If the skeleton isn't on your joints, re-film.")
        print("      2. Mark your real joints on a few stills, to correct the knee angle:")
        print(f"         ./run.sh correct {shlex.quote(str(out))}")
    return 0


def cmd_correct(args) -> int:
    import json
    import webbrowser

    from bikefit.analysis import analyse
    from bikefit.correct import make_server, prepare_stills, serve_until_finished
    from bikefit.landmarks import load_csv
    from bikefit.placement import CLICK_JOINTS, MIN_STILLS, Corrections, offsets_mm

    out = Path(args.folder)
    if not (out / "keypoints.csv").exists() or not (out / "metrics.json").exists():
        print(f"{out} isn't a finished run: it needs keypoints.csv and metrics.json.\n"
              "Run ./run.sh analyze on your video first.", file=sys.stderr)
        return 2
    track = load_csv(out / "keypoints.csv")
    if args.video:
        track.source = str(Path(args.video).resolve())
    if not track.source or not Path(track.source).exists():
        print(f"The video isn't where it was ({track.source or 'unknown'}). "
              "Point to it with --video.", file=sys.stderr)
        return 2

    s = json.loads((out / "metrics.json").read_text())["settings"]
    params = {"side": s["side"], "cutoff": s["cutoff_hz"], "leg_mm": s.get("leg_mm"),
              "mm_per_px": s.get("mm_per_px"), "ref": s.get("ref"), "style": s["style"],
              "effort": s.get("effort", "easy")}
    clicks = out / "corrections.json"
    existing = Corrections.load(clicks) if clicks.exists() else None
    print("Preparing stills ...")
    stills = prepare_stills(analyse(track, **params), Path(track.source), args.stills, existing)
    if len(stills) < MIN_STILLS:
        print(f"Only {len(stills)} usable stills at full extension; need at least {MIN_STILLS}. "
              "Re-film with more pedal strokes.", file=sys.stderr)
        return 1

    def on_save(corrections: Corrections) -> dict:
        an, report = _analyse_and_write(track, out, params, corrections, make_overlay=False)
        corrections.save(clicks)
        _print_result(an)
        print(f"Report:  {report}")
        rec = next(r for r in an.recommendations if r.area == "Saddle height")
        p = an.placement
        lines = [rec.detail]
        off = offsets_mm(p, an.cleaned.facing, an.scale.mm_per_px)
        if off:
            lines.append("The model was off by " + ", ".join(
                f"{(off[j][0] ** 2 + off[j][1] ** 2) ** 0.5:.0f} mm at the {j}" for j in CLICK_JOINTS)
                + f". That moved the knee angle by {p.shift:+.1f} deg.")
        bad = [c.advice for c in an.checks if c.name == "Joint placement" and c.advice]
        return {"action": f"Saddle height: {rec.action}", "lines": lines, "warnings": p.notes + bad}

    server, url = make_server(stills, track.width, track.height, params["side"], on_save)
    print(f"Mark your joints in the browser: {url}")
    print("(Only this computer can open it. Press Ctrl+C here to stop.)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        serve_until_finished(server)
    except KeyboardInterrupt:
        print()
    if clicks.exists() and not args.no_browser and server.finished:
        webbrowser.open((out / "report.html").resolve().as_uri())
    return 0


def cmd_compare(args) -> int:
    from bikefit.export import compare

    def find(p: str) -> Path:
        path = Path(p)
        return path / "metrics.json" if path.is_dir() else path

    print(compare(find(args.before), find(args.after)))
    return 0


def cmd_demo(args) -> int:
    from bikefit.landmarks import save_csv
    from bikefit.synth import Rider, make_track, render_video, truth

    out = Path(args.out) if args.out else HERE / "output" / "demo"
    out.mkdir(parents=True, exist_ok=True)
    rider = Rider(saddle=700, seconds=20)
    video = out / "synthetic_rider.mp4"
    print("Rendering a synthetic rider (saddle ~20 mm low, and the tracker puts\n"
          "the knee 20 mm too far back, which hides it) ...")
    render_video(rider, str(video))
    track = make_track(rider, noise_px=2.5, dropout=0.02, swaps=0.005, swap_runs=1, spikes=0.005,
                       bias_mm={"knee": (-20, 0)})
    track.source = str(video)
    save_csv(track, out / "keypoints.csv")
    t = truth(rider)
    print(f"True knee flexion at full extension: {t['knee_ext']:.1f} deg. Leg length {rider.leg:g} mm.")
    ns = argparse.Namespace(input=str(out / "keypoints.csv"), out=str(out), video=None, side="auto",
                            cutoff=8.0, leg_mm=rider.leg, mm_per_px=None, ref=None, style="road", effort="easy",
                            no_overlay=args.no_overlay, model=None, roi=None, no_auto_crop=False,
                            start=None, end=None)
    (out / "corrections.json").unlink(missing_ok=True)
    code = cmd_analyze(ns)
    print("\nTry it on this rider: click the green dots, and watch the advice change.")
    return code


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    a = sub.add_parser("analyze", aliases=["analyse"], help="analyse a video or keypoints.csv")
    a.add_argument("input", help="video file (.mp4/.mov/...) or a keypoints.csv from an earlier run")
    a.add_argument("--leg-mm", type=float, help="your leg length in mm: bony bump on the side of the "
                   "hip (greater trochanter) to the ankle bone (lateral malleolus), standing. "
                   "Needed for millimetre recommendations")
    a.add_argument("--side", choices=["auto", "left", "right"], default="auto",
                   help="body side facing the camera (default: auto)")
    a.add_argument("--style", choices=["endurance", "road", "aggressive", "tt"], default="road",
                   help="riding position goal; only changes the torso reference range")
    a.add_argument("--effort", choices=["easy", "hard"], default="easy",
                   help="how hard you were riding in the clip; sets the knee range "
                   "(easy 33-43 deg, hard 30-40 deg)")
    a.add_argument("--model", choices=["lite", "full", "heavy"], default="heavy",
                   help="pose model size; heavy is most accurate (default)")
    a.add_argument("--start", type=float, help="start time in seconds (skip the warm-up)")
    a.add_argument("--end", type=float, help="end time in seconds")
    a.add_argument("--roi", help="x,y,w,h crop in pixels (default: found automatically)")
    a.add_argument("--no-auto-crop", action="store_true",
                   help="run the pose model on the full frame instead of a crop around the rider")
    a.add_argument("--cutoff", type=float, default=8.0, help="low-pass filter cutoff, Hz (default 8)")
    a.add_argument("--mm-per-px", type=float, help="known image scale, instead of --leg-mm")
    a.add_argument("--ref", help="x1,y1,x2,y2,mm: two image points a known distance apart in the "
                   "bike's plane, instead of --leg-mm")
    a.add_argument("--video", help="with a keypoints.csv input: the video to draw stills/overlay on")
    a.add_argument("--out", help="output folder (default: output/<name>_<date>)")
    a.add_argument("--no-overlay", action="store_true", help="skip the tracking-check overlay video")
    a.set_defaults(func=cmd_analyze)

    r = sub.add_parser("correct", help="mark your real joints on a few stills from a run")
    r.add_argument("folder", help="output folder of an earlier analyze run")
    r.add_argument("--stills", type=int, default=6, help="how many stills to mark (default 6)")
    r.add_argument("--video", help="the video, if it has moved since the run")
    r.add_argument("--no-browser", action="store_true", help="just print the address")
    r.set_defaults(func=cmd_correct)

    c = sub.add_parser("compare", help="compare two runs")
    c.add_argument("before")
    c.add_argument("after")
    c.set_defaults(func=cmd_compare)

    d = sub.add_parser("demo", help="run on a synthetic rider")
    d.add_argument("--out")
    d.add_argument("--no-overlay", action="store_true")
    d.set_defaults(func=cmd_demo)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.path.insert(0, str(HERE))
    sys.exit(main())
