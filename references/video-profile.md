# Video and Animation Profile

Read this profile when building a self-review loop for procedural animation (Remotion, Manim, Three.js, SVG), rendered motion graphics, or generative AI video (`t2v` / `i2v`).

## 1. Spec schema essentials (`keys.json` / `storyboard_spec.json`)

Define time in frames (procedural) or exact `start_s` / `end_s` timestamps (generative), never vague descriptions like "shortly after":

- **Global fields:** `fps`, `duration_frames` (or `duration_s`), `resolution` (`[width, height]`), `review_fps`, `segment_review_fps`.
- **Per-beat / per-shot fields (`item_id`):**
  - Procedural: `what`, `keys` (frame index `f`, target properties, per-key `ease` curve name), `contact` frame for squash/impact, `props` (text/color separated into schema so copy edits never touch motion code).
  - Generative video: `prompt`, `negative_prompt`, `start_frame_ref`, `end_frame_ref`, `camera_motion`, `seed`, `must_preserve` continuity anchors.
- **Determinism rules for procedural renders:** drive every motion from the current frame (`useCurrentFrame()` or explicit `t`), use seeded PRNG instead of unseeded `Math.random()`, and start frame 0 on a clear visual (avoid fade-from-black on frame 0 when the clip needs a readable thumbnail).

## 2. Cheap-gate sequence for video

Run these stages in order; stop and patch before advancing to a costlier stage:

1. **0-token preflight (`ffprobe` / `ffmpeg`):**
   - File exists, readable video stream, exact `width x height`, `fps`, and `duration` within tolerance.
   - Black-frame / freeze-frame check (`blackdetect`, `freezedetect`) to catch broken renders immediately.
2. **Stills + contact sheet (layout & copy gate):**
   - Render or extract 1 still per beat plus a 1 fps contact sheet grid:
     ```bash
     ffmpeg -y -i out/scene.mp4 -vf "select='not(mod(n\,60))',scale=360:-1,tile=5x3" -frames:v 1 out/sheet.png
     ```
   - Inspect the contact sheet first for clipped text, overlaps, missing elements, and dead frames. Fix layout bugs here before paying for video tokens.
3. **Coarse motion pass (low-res, real review fps):**
   - Send the full clip at `review_fps` (typically 10 fps for 30-60 fps motion graphics) and low media resolution to check beat timing, easing, overshoot, and jitter.
4. **Targeted high-fps slice re-check:**
   - When round 1 flags `FIX [b2]`, slice only `b2`'s time window and re-inspect at higher fps (e.g., 20-30 fps):
     ```bash
     ffmpeg -y -ss 0.4 -to 1.5 -i out/scene.mp4 -c:v libx264 -an out/b2.mp4
     ```
5. **Final polish pass:**
   - Once timing passes, run one check at default/full resolution to verify crisp typography, anti-aliasing, and color fidelity.

## 3. Observability math for video

Calculate sampling granularity before wiring the reviewer API:

```text
sample_interval_frames = source_fps / review_fps
max_hidden_slip_frames = sample_interval_frames - 1
```

- At `source_fps = 60` and default `1 fps` review: `sample_interval_frames = 60` (a 1-second blind spot; springs, 2-frame flashes, and ease-out jitter are invisible).
- At `source_fps = 60` and `10 fps` review: `sample_interval_frames = 6` (can still hide a 4-frame slip).
- At `source_fps = 60` and `20 fps` on a 1-second failing slice: `sample_interval_frames = 3` using only ~20 frames total.
- **Cost check (symbolic):** `cost = duration_s * review_fps * tokens_per_frame * input_price_per_token`. Verify `tokens_per_frame` (low vs default media resolution) and pricing against your chosen provider's current documentation; never hardcode unverified prices in code or docs.

## 4. Review rubric checklist (video)

Require timestamps in `MM:SS` (or frame numbers) per `item_id`:

- Timing delta against spec (e.g., `lands ~4f late`, `starts 0.3s early`).
- Easing curve match (falls accelerate, arrivals settle, pops overshoot cleanly; no robotic linear motion when a curve is specified).
- Contact physics (squash/stretch aligned to impact frame, no abrupt pop).
- Visual integrity (clipped text, overlapping cards, flickering particles, black frames, frame-0 thumbnail quality).
- Generative continuity (if `t2v`/`i2v`: subject drift, morphing limbs/text, camera direction mismatch).

## 5. Patch ladder (video)

- **Procedural video:**
  - **L1 (spec numbers):** shift frame indices, contact frames, durations, or easing names in `keys.json`; write back to disk; re-render and slice-check only the failing beats.
  - **L2 (component code):** edit animation code only when the defect is structural (wrong easing formula, missing clip bounds, unseeded random).
  - **L3 (human handoff):** escalate after 3 rounds or 2 identical failures.
- **Generative video (`t2v` / `i2v`):**
  - **L1 (prompt/control patch):** lock `seed` where supported, tighten motion verb / negative prompt or adjust control weight for the failing shot only.
  - **L2 (shot-level regen):** regenerate only the failing shot `item_id` using anchored start/end reference frames; keep all `SHIP`ped shots untouched in the edit assembly.
  - **L3 (strategy swap / handoff):** split a complex shot into two simpler shots, replace generative text with deterministic post-compositing, or escalate to human.
