# Evolution engine

## Architecture and controls

`hexglitcher.engine.evolution` is headless and Qt-free. A frozen
`EvolutionConfig` holds a Base Seed, timestamp, and immutable per-parameter
`AnimationRule` entries. Each rule identifies an operation instance UID and a
parameter, then carries its own minimum, maximum, speed, behavior, curve, phase,
and enabled state. `evaluate_document` deep-copies the document and changes
only the copy; `render` sends that snapshot through the existing `RenderEngine`.
Legacy `EvolutionTarget` inputs remain available to preserve the earlier API,
but the UI and project files use rules.

Rule time uses exact rational arithmetic from finite decimal inputs before
reducing loop phase or selecting random-smooth lattice points. This avoids
overflow from very large finite speeds. Ping-pong uses a two-unit triangular
cycle, Loop a one-unit cycle, and Random Smooth samples stateless quintic value
noise. Random Smooth uses a stable BLAKE2 hash over Base Seed, operation UID,
parameter, rule UID, and lattice coordinate. Any frame can be evaluated without
generating its predecessors. Curves shape the normalized progress; float
parameters interpolate linearly and integer parameters round to the nearest
integer.

Per-parameter excursion scales keep `depth=0.25` usable across parameters with
very different numeric ranges (for example, `row_shift.rate` has a much wider
schema range than its useful animated range). Targets can be sampled
independently. The existing effect seed is preserved. For `pixel.noise`, its
seed participates in a fixed normalized noise field while the evolved amount
scales that field. In `pixel.row_shift` random mode, evolution supplies a
deterministic 2D value-noise field over row position and time, keyed by both
the evolution base seed and the effect seed; the ordinary random-mode render
still uses the original RNG path.

## Supported effects and compatibility research

Classifications: **A** naturally useful to evolve; **B** useful with a small
adapter or coherence aid; **C** needs substantial redesign for coherent
animation; **D** categorical, externally dependent, or otherwise poor fit.
“Rand.” indicates internal random use in the existing effect.

| Effect | Parameters and kinds | Rand. | Research fit | Rationale / Evolution status |
| --- | --- | --- | --- | --- |
| `pixel.noise` | amount int, mono bool, seed int | Yes | B | Supported: amount scales a seed-stable spatial field; mono and seed are not animated. |
| `pixel.channel_shift` | axis choice, three int shifts | No | A | Supported: smooth offsets, rounded to pixel steps. |
| `pixel.row_shift` | axis/mode choice, max_shift int, rate float, seed int | Yes | B | Supported: random mode uses smooth row/time noise in Evolution; sine mode remains deterministic; shifts are pixel-quantized. |
| `pixel.sort` | direction/by choices, low/high floats, reverse bool | No | A | Supported: thresholds vary smoothly; the selected pixel spans change discretely at threshold crossings. |
| `decoder.wrong_width` | width_delta/offset ints, channels choice | No | B | Supported: only byte `offset` evolves; width stays fixed to avoid abrupt stride/decode changes. |
| `decoder.planar` | shift int | No | A | Supported: deterministic rolling byte offset; integer quantization remains. |
| `pixel.channel_swap` | order choice | No | D | Six categorical permutations; transitions are hard cuts. |
| `byte.shift` | offset int | No | B | Linear motion is conceivable, but edits to encoded bytes can change decodability abruptly; deferred. |
| `byte.noise` | amount/mask ints, mode choice, seed int | Yes | C | New random byte positions and decoder validity are not temporally stable; would need persistent corruption masks and decode-aware design. |
| `byte.sort` | chunk int, order choice | No | D | Chunk boundary and sorting changes are discrete and often structurally destructive. |
| `byte.transpose` | chunks int, seed int | Yes | C | Permutations jump between unrelated block layouts; needs a transition model. |
| `byte.repeat` | run/times ints, seed int | Yes | C | Random source segment changes discontinuously; requires a persistent segment identity. |
| `byte.find_replace` | find/replace text, max int | No | D | Textual replacement is categorical and discontinuous. |
| `byte.inject` | file path, mode choice, offsets/length ints, position float, stride int | No | D | Depends on external file content; insertion changes lengths and decode structure. |
| `png.filter_rewrite` | mode choice, filter/shift/seed ints | Yes | C | Random scanline filters and PNG decode behavior can change discontinuously. |
| `jpeg.quant_scale` | factor float | No | B | Supported: factor evolves continuously; quantization and decoded pixels still change in steps. |
| `jpeg.recompress` | quality/iterations ints | No | C | Repeated lossy encoding is expensive and quality changes are discontinuous. |
| `audio.echo` | delay/taps ints, decay float | No | B | Numeric controls, but operates on encoded byte regions; decode outcome makes animation unreliable. |
| `audio.tremolo` | rate/depth floats | No | B | Continuous signal transform, but applying to image-file bytes has format and decode risks. |
| `audio.flanger` | base/sweep ints, rate/mix floats | No | B | Continuous controls but byte-domain and potentially costly; decode may fail between frames. |
| `audio.bitcrush` | step int | No | D | Quantization is stepped and may destroy format bytes. |
| `audio.overdrive` | gain/bias floats | No | B | Numeric controls but nonlinear clipping of encoded bytes can cause decode discontinuity. |

Animation support comes from `ParamSpec.animatable`, its numeric
minimum/maximum, interpolation and optional constraint metadata, plus an
optional recommended initial animation span. The span only chooses a
comfortable starting range in the editor; users remain free to set any range
inside the parameter's valid bounds.
Current exposed parameters are `pixel.noise.amount`,
`pixel.channel_shift.shift_{r,g,b}`, `pixel.row_shift.max_shift/rate`,
`pixel.sort.low/high`, `decoder.wrong_width.offset`, `decoder.planar.shift`,
and `jpeg.quant_scale.factor`. Seed, Boolean, and choice parameters are not
exposed: discrete changes can cause abrupt transitions. New effects can expose
numeric parameters by adding metadata, without writing another animation
algorithm. UI compatibility ratings remain informational: Excellent (`noise`),
Good (`channel_shift`, `row_shift`), Limited (`pixel.sort`, decoder effects,
and JPEG quantization); unassessed effects show Unknown.

Pixel Sort declares an `ordered_pair` constraint on Low/High. Each trajectory
is evaluated independently; if their values cross at a particular frame, the
two evaluated values are swapped before rendering. The editor explains this
constraint. No still-image behavior changes when animation is disabled.

## Visual validation

Run the standalone validator from the project root:

```powershell
$env:PYTHONPATH = "src"
python tests/evolution_validation.py
```

It builds the same deterministic synthetic source and sends identical base
effect settings plus explicit per-parameter rules through `FrameSequence` for all three modes. It writes frame
PNGs and contact sheets for all six supported effects, reports unique frame
counts and consecutive-frame MAE, rechecks output in reverse request order,
and checks equal effective time at Evolution speeds 0.25, 0.5, 1, and 2. Use
`--frames`, `--speed`, and `--output` to change the run. Output defaults to
`tests/output/evolution_validation/` and is ignored by git.

Inspection of the old pipeline found that Random only changed operation seeds.
That left deterministic effects such as channel shift, pixel sort, and decoder
adapters completely static. Random now derives an operation-local RNG from the
project seed, operation UID, and frame index, sampling each registered
parameter type; seeded effects keep the existing `seed + index` behavior.
Thus Random remains order-independent while varying deterministic operations
as well. The `pixel.sort` low/high values are ordered after sampling.

Fresh validation run: 256×256 synthetic input, 9 frames over 4 seconds,
Base Seed 812. Static produced one unique frame for every effect with MAE 0.
Random produced 9 unique frames per effect; adjacent-frame mean/max MAE was
49.25/66.13 (noise), 70.87/82.17 (channel shift), 65.14/70.74 (row shift),
9.87/25.25 (pixel sort), 68.72/74.13 (wrong width), 69.63/77.43 (planar),
and 16.10/46.43 (JPEG quantize). Evolution produced 9 unique noise frames
(5.94/9.17), 3 channel-shift frames (75.26/75.26), 7 row-shift frames
(42.67/53.45), 3 pixel-sort frames (4.02/4.35), 3 wrong-width frames
(67.74/67.74), 3 planar frames (70.33/70.33), and 3 JPEG quantize frames
(23.99/37.37). All modes were identical when requested in reverse order.
Speeds 0.25, 0.5, 1, and 2 reached the same Evolution output at equal effective
times for all seven effects. The metrics describe this synthetic source and
the recommended initial ranges only.

Visual review of the regenerated contact sheets confirms identical Static
rows and independent Random variation. Noise evolves smoothly; Pixel Sort
changes smoothly in threshold values but only a few selected spans change on
this source. Channel Shift uses integer-pixel offsets. Row Shift varies
visibly. The decoder adapters produce reproducible but abrupt decoded changes;
JPEG quantization also changes in blocks as quantization values round.

## Tests and performance observations

`tests/test_evolution.py` and `tests/test_animation_preview.py` cover
deterministic samples, all three modes on the supported effects, request order,
Base Seed, equal-time speed equivalence at 0.25/0.5/1/2, noise-field
correlation, adapters, and unchanged still rendering. The preview cache uses a
temporary disk-backed sequence and a 64 MiB in-memory LRU; export callers
continue to consume frames one at a time.

## Preview and export integration

`FrameSequence` combines mode evaluation with indexed frame generation. Use
`frame(index)` for arbitrary access or `iter_frames()` for sequential output.
The inline Render Preview worker and GIF, PNG-sequence, and MP4 exporters use
this same API. Playback uses only frames already written to the disk-backed
preview cache. Exporters stream frames in order and expose cancellation and
progress. GIF retains its Seed Sweep and Parameter Sweep options. PNG and MP4
use staging outputs so cancellation does not publish a partial result.
Source-video MP4 export copies its audio stream when present.

See [`animation_preview.md`](animation_preview.md) for user controls,
export requirements, and manual verification steps.

Operation UIDs and Evolution rules are now serialized in `.glitch` files;
projects written before these fields existed still load with no rules.
Integer parameters quantize motion; pixel sorting changes spans at threshold
crossings; `wrong_width` can produce unusual decode layouts. The smooth
Random-mode row field remains specific to Evolution and does not change ordinary
Random rendering.
