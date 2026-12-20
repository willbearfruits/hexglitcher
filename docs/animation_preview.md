# Animation preview and export

## Inline preview

The main window places an animation panel below the existing canvas. It uses
the same immutable `FrameSequenceConfig` and `FrameSequence` API as exporters.
**Render Preview** sends the document snapshot and settings to a background
`AnimationSequenceWorker`. It renders the complete sequence once and stores
lossless RGBA frames in a temporary disk cache. `DiskPreviewSequenceCache`
keeps a byte-bounded 64 MiB LRU in RAM. A separate cache reader worker returns
detached `QImage` values; it never invokes `FrameSequence`.

The panel provides Static, Random, and Evolution modes, Base Seed, FPS, frame
count, the Evolution Editor, exact frame selection, timeline scrubbing, Render
Preview/Cancel, Play/Pause, and Stop. A Python-integer frame field permits
counts beyond Qt's 32-bit spin-box range. The slider maps the configured frame
range to at most one million positions; the exact frame field remains available
for any index.

Play and Pause only read cached frames. Play loops the ready sequence at the
configured FPS; Pause keeps the current frame and cache; resume continues from
that frame. Stop returns to frame 1. Scrubbing reads a cached frame immediately
when available. A missing frame is reported as not ready or failed; it never
starts rendering implicitly. Before the full sequence is ready, Play is
disabled. Render progress reports completed and total frames, and Cancel keeps
valid completed frames so a later render can resume from them.

The status line reports Not rendered, Rendering, Ready, Playing cached preview,
Paused, Outdated, Cancelled, or Failed. Document edits, source changes, mode,
Base Seed, FPS, frame count, animation rules, and output dimensions change the
sequence key. That marks an existing cache Outdated and disables playback until
it is rendered again. Play, Pause, Stop, and scrubbing do not invalidate it.
Old generation IDs are ignored, and generation cannot overlap: a replacement
starts after the canceled worker exits.

* **Static** keeps effect parameters and random state fixed. For a still image,
  every frame is pixel-identical.
* **Random** independently samples each operation's supported settings from a
  deterministic RNG derived from Base Seed, operation UID, and frame index.
  Existing per-effect seeds retain their frame-index increment behavior.
  Seeking and request order do not affect a frame.
* **Evolution** evaluates saved per-instance, per-parameter rules at
  `index / FPS`. Each numeric rule has its own bounds, speed, behavior, curve,
  phase, and enabled state. Ping-pong is the default behavior. Random Smooth is
  stateless and seeded by Base Seed, operation UID, parameter, and rule UID.
  Integer parameters use nearest-integer rounding; quantized and decoder
  effects can still change in visible steps. With no enabled rules, Evolution
  leaves effect parameters unchanged.

The Evolution Editor lists parameters explicitly marked animatable in their
`ParamSpec` metadata. Current support includes Noise Overlay amount, Channel
Shift channel offsets, Row / Column Shift numeric controls, Pixel Sort low/high
thresholds, Wrong-Width Decode byte offset, Planar Misread shift, and JPEG
Quantize factor. Discrete and seed parameters remain static. Pixel Sort threshold
values are swapped at evaluation time if their independent trajectories cross.
Effect instance UIDs and rules are saved in `.glitch`; older projects without
these fields open with no Evolution rules. See [`evolution_engine.md`](evolution_engine.md)
for compatibility details.

Open **Evolution Editor**, expand an effect instance, select a parameter, and
click **Add selected parameter**. Each row then edits that rule alone. Recommended
starting ranges come from effect metadata, while the displayed parameter bounds
remain authoritative. Speed and phase accept scientific notation and any finite
float representable by Python. Speed zero holds the rule at its configured
phase. Saving the project persists rules, operation UIDs, and rule UIDs; export
reads those same saved document rules.

## Export formats

Choose **Export Animation…** in the main toolbar. Export settings are
independent from preview controls. GIF supports Static, Random, Evolution,
parameter sweep, dithering, and loop behavior. In Evolution mode a GIF
parameter sweep overrides that parameter while the other saved rules continue
to run. PNG sequence writes numbered frames plus optional `animation.json`
metadata. MP4 streams raw frames to FFmpeg and verifies the completed file with
FFprobe. When exporting a video document to MP4, Export Animation uses the
source video's FPS and frame count as its initial settings and includes the
source audio stream when available.

GIF, PNG, and MP4 exports run in background workers with progress and
cancellation. PNG sequences and MP4 files are written to staging paths and
published only after success; cancellation and errors remove incomplete
outputs. Frame generation is sequential and does not retain the whole animation
in RAM. GIF uses a temporary disk spool for palette encoding.

MP4 requires `ffmpeg` and `ffprobe` on `PATH`, or the paths can be configured
with `HEXGLITCHER_FFMPEG` and `HEXGLITCHER_FFPROBE`. If the selected encoder is
unusable at runtime, the exporter probes installed encoders and tries a
software fallback. Video dimensions are even-padded as required by the codec.

## Tests and manual checks

Run the suite from the project root:

```bash
python -m pytest -v
```

The animation tests cover deterministic indexed frames, all three modes,
cache-only playback, render cancellation/resume, preview/export pixel matching,
GIF decoding, PNG sequences above 1000 frames, bounded per-frame memory,
cancellation cleanup, and MP4 metadata when FFmpeg is available.

Manual smoke test:

1. Open an image with several effects, toggle **Animation Preview**, select a
   mode, and click **Render Preview**. Confirm progress, then Play/Pause/Stop
   and scrub. Playback should continue to read the rendered cache.
2. Change preview seed/FPS/frame count or an effect parameter. Confirm the
   status changes to Outdated and Play is disabled until rendered again. Try an
   index beyond the slider's range in the exact frame field.
3. In Evolution mode, add two parameters from the same effect and set different
   speeds/phases. Save and reopen the `.glitch` project, then confirm the rules
   remain attached to the same effect instance. Re-render and compare a frame
   against the corresponding PNG export.
4. Use **Export Animation…** to make a GIF with each mode, a PNG sequence,
   and an MP4. Confirm the progress dialog updates and cancellation removes
   partial output.
5. Open an input video with audio and choose MP4 from **Export Animation…**.
   Confirm the initial frame count/FPS match the source and the finished output
   includes the source audio.

## Limitations

An effect already executing cannot be interrupted mid-call; cancellation takes
effect between frames, and stale preview results are discarded. Preview is
scaled to an 800 px maximum dimension. The disk cache lasts only for the current
application session and may use substantial temporary storage for long,
high-resolution sequences. Animation export sizes are bounded by
the source dimensions and selected size presets, but very large frame counts
can still require substantial disk space and processing time. GIF timing has
the format's centisecond precision. Hardware video encoders depend on a working
driver and device; software fallback is attempted when available.
