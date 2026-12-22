# bike-fit

Bike fit analysis from a side-on video of you riding on a trainer. It tracks
your joints with a pose model, averages your knee, hip, ankle and upper-body
angles over every pedal stroke in the clip, and writes a report with a saddle
height recommendation in millimetres. You can then mark your real joints on a
few stills, so it can measure the model's error and remove it.

It measures; you decide. Only saddle height gets a numeric recommendation,
because knee extension is the one measure here with a published dynamic range
and a direct geometric link to an adjustment. Even then it only suggests a
change when your knee is outside the range by more than the measurement's
uncertainty. Everything else is reported against rule-of-thumb ranges as
context.

## Quick start

```bash
./run.sh demo                                # synthetic rider, no video needed
./run.sh analyze my_clip.mp4 --leg-mm 880    # your video
./run.sh correct output/my_clip_...          # mark your real joints on 6 stills
```

The first run creates `.venv`, installs dependencies, and downloads the pose
model (~30 MB) into `models/`. Needs Python 3.10+.

**Before filming, read [CAPTURE.md](CAPTURE.md).** Camera placement and
lighting matter more than anything in the code.

## What you get

Each run writes a folder under `output/`:

| File | What it is |
|---|---|
| `report.html` | The report: recommendations, measurements vs reference ranges, angle-through-the-stroke charts, annotated stills at full extension and peak bend, data-quality checks |
| `overlay.mp4` | Your video with raw (blue) and cleaned (amber) joints drawn on. **Watch this first.** If the skeleton isn't on your joints, the numbers are wrong |
| `summary.md` | The numbers as compact text, to paste into a chat with an AI assistant for a second opinion |
| `metrics.json` | Everything, machine-readable |
| `strokes.csv` | One row per pedal stroke |
| `curves.csv` | Mean and SD of each angle across 0–360° of crank angle |
| `corrections.json` | The joints you marked, if you ran `correct` |
| `keypoints.csv` | Raw per-frame joint positions. Re-analyse from this without re-running the pose model |

## Commands

```bash
./run.sh analyze VIDEO --leg-mm MM [options]
./run.sh analyze output/.../keypoints.csv --leg-mm MM     # re-analyse, skips the pose step
./run.sh correct output/...                               # mark your real joints, update the report
./run.sh compare output/before output/after               # after you change something
./run.sh demo
```

Useful options for `analyze`:

| Option | |
|---|---|
| `--leg-mm` | Greater trochanter to lateral malleolus, standing (see CAPTURE.md). Without it you get directions but not millimetres |
| `--effort` | `easy` (default, knee range 33–43°) or `hard` (30–40°): how hard you were riding in the clip |
| `--start`, `--end` | Seconds to analyse (skip getting settled) |
| `--side` | `left` / `right` side facing the camera (default auto) |
| `--style` | `endurance` / `road` / `aggressive` / `tt`. Only changes the torso reference range |
| `--model` | `lite` / `full` / `heavy` (default heavy, the most accurate) |
| `--roi x,y,w,h`, `--no-auto-crop` | The tool crops to the rider automatically; override if it gets it wrong |
| `--cutoff` | Low-pass filter in Hz (default 8) |
| `--mm-per-px`, `--ref x1,y1,x2,y2,mm` | Other ways to set the scale |

### Marking your joints

`correct` opens a page in your browser with six stills from the bottom of the
pedal stroke. Click your hip, knee and ankle on each, then save. The tool
compares your clicks with the model's points, takes the typical difference for
each joint, and applies it to every stroke. The page runs on your computer
only; nothing is uploaded. Your clicks are kept, so you can reopen the page
to adjust them, and re-analysing that folder's `keypoints.csv` reuses them.

It corrects the full-extension numbers only (knee angle, leg lengths and so
the scale and saddle advice). The offset is measured at the bottom of the
stroke and may differ elsewhere, so peak bend, hip, ankle, the charts and
`overlay.mp4` still show the model's own points.

## How it works

```
video ─► pose model ─► keypoints.csv ─► clean ─► angles ─► pedal strokes ─► metrics ─► report
         (MediaPipe)                     │                  │
                                         │                  └ each stroke resampled to 0–360°
                                         └ pick near side, fix left/right leg swaps,
                                           drop spikes, fill short gaps, low-pass filter
```

- **Pose:** MediaPipe Pose Landmarker (heavy). A quick first pass with the lite
  model finds the rider, then the main pass runs on a square crop around them.
  The model squashes each frame to a small input, so cropping noticeably
  improves joint placement.
- **Leg swaps:** the model sometimes labels your far leg as your near leg. The
  tool picks the labelling that makes the knee/ankle path smoothest, solved
  exactly over the whole clip by dynamic programming, so one bad frame can't
  derail it.
- **Spikes:** each point is predicted from its neighbours (a cubic, falling
  back to simpler predictors next to gaps); outliers are dropped.
- **Filter:** zero-lag 4th-order Butterworth at 8 Hz. The textbook 6 Hz
  flattened knee peaks by ~0.5° at 100 rpm in testing.
- **Strokes:** crank angle is estimated from the loop the ankle traces (no
  pedal tracking, so ±~15°). Headline numbers come from each stroke's own
  extreme, which doesn't depend on that estimate.
- **Saddle height:** from the tracked thigh and shank lengths, the change in
  hip-to-ankle distance needed to move knee flexion at full extension 2°
  inside the range. Capped at 10 mm per change.

## The knee range

| `--effort` | Range | Source |
|---|---|---|
| `easy` | 33–43° | For low-intensity riding, attributed to Swart & Holliday (2019), *Curr Sports Med Rep* 18(12):490–496 |
| `hard` | 30–40° | The range usually quoted for high-intensity riding, and by Ferrer-Roca et al. (2012) |

Both come from papers and summaries that cite those sources; the original
texts haven't been checked. The ranges are quoted at bottom dead centre, while
the tool reports the straightest point of the stroke, which comes slightly
earlier and so reads slightly straighter.

## Angle conventions

Fitters disagree on these, and a reference range means nothing without its
convention:

| Angle | Definition |
|---|---|
| Knee flexion | 180 − included hip–knee–ankle angle (0 = straight leg) |
| Hip | included shoulder–hip–knee angle (smaller = more closed) |
| Ankle | included knee–ankle–toe angle (larger = toe pointed down) |
| Torso | hip→shoulder line above horizontal |
| Shoulder | included hip–shoulder–elbow angle |
| Elbow | included shoulder–elbow–wrist angle (180 = locked) |

Note that dynamic (video) knee angles read more flexed than static
goniometer methods such as Holmes (25–35°). Don't mix the two.

## How accurate is it?

**What's verified** (tests, synthetic rider with exactly known angles):

- Knee flexion at full extension recovered within 0.4° on clean data and
  within 1° with 3 px tracking noise, dropouts, spikes and leg swaps, from
  75–105 rpm.
- With a joint deliberately misplaced by 15–20 mm, marking the joints by hand
  (with 3 mm click error) brings the knee angle back within 1.5° of the truth.
- Closed loop: set the saddle 25 mm low, follow the recommendations step by
  step, and the knee ends up in range or within the uncertainty of its edge.
- The pose model's coordinates map correctly to the frame, with and without
  cropping (checked on a real photo).

**What isn't verified yet:** accuracy on real footage of a real rider.

**What the ± means.** A consistent error in where the model puts a joint
doesn't average away, however long the clip: 20 mm at the knee moves the angle
by about 5°, and none of the data-quality checks can see it. So the ± is
mostly an allowance for that, built on two *assumed* figures, not measured
ones:

| | Assumed error per joint | Typical ± on the knee angle |
|---|---|---|
| Joints not checked | 20 mm | about 6° |
| Joints marked by hand | 7 mm, plus how much your clicks vary | about 2–3° |

It doesn't cover a camera that isn't square to the bike, or marking the wrong
bony point every time. Unchecked runs are never graded "good". Run `correct`
before moving your saddle.

**What a side view can't see:** saddle fore/aft (needs the pedal spindle
tracked), cleat position, knee tracking and hip rock (need a front view),
saddle pressure, or anything about comfort. Pain, numbness or an injury
history beats any number here; see a professional fitter for those.

## Troubleshooting

- **`libEGL.so.1: cannot open shared object file`**: MediaPipe needs the
  system graphics libraries. On Debian/Ubuntu: `sudo apt install libegl1 libgles2`.
- **"found a person in only N% of frames"**: the rider is too small, backlit,
  or partly out of frame. See CAPTURE.md.
- **The skeleton in `overlay.mp4` is on the wrong leg for a stretch**: rare
  after correction, but if it happens, better light or a contrasting sock on
  the near leg helps the model tell your legs apart.

## Development

```bash
.venv/bin/pip install pytest
.venv/bin/python -m pytest
```

Code layout (`bikefit/`):

| Module | |
|---|---|
| `pose.py` | Video → keypoints (the only module that touches the model) |
| `landmarks.py` | Keypoint track data model and CSV I/O |
| `clean.py` | Side selection, leg-swap fixing, spike rejection, gap filling, filtering |
| `angles.py` | Angle definitions |
| `cycles.py` | Pedal-stroke segmentation and crank-angle resampling |
| `fitting.py` | Metrics, reference ranges, data-quality grading, recommendations |
| `placement.py` | Joint-placement error: uncertainty, and offsets from hand-marked joints |
| `correct.py`, `correct.html` | The local page for marking joints |
| `analysis.py` | Ties the above together |
| `report.py`, `draw.py`, `export.py` | HTML report, overlays, JSON/CSV/markdown outputs |
| `synth.py` | Synthetic rider for tests and the demo |

Possible next steps: a coloured-sticker tracker as an alternative to the pose
model (more precise joint centres), pedal-spindle tracking for crank angle and
saddle fore/aft, and a front-view mode for knee tracking.
