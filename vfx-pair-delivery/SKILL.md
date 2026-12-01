---
name: vfx-pair-delivery
description: Review "source video → VFX target video" training pairs and build their delivery package (instruction.txt, qa.csv, manifest.jsonl, sha256.txt) with automatic spec checks. Use for video-effect / video-editing dataset delivery, 视频特效交付, 试标审核, or when someone asks to generate the non-video delivery files for a pair.
---

# VFX pair delivery (视频特效训练数据交付) — v2, client format

Turns finished pairs (a real-shot **source** video + an AI-generated **target** video) into the
client's delivery layout, and produces the review numbers needed to accept or send back a pair.

Built for the Baidu 众测「实拍视频采集 + 特效制作」project. The layout and field rules below were
confirmed by the client on 2026-12-01 (sample folder + manifest spec). Thresholds live in a config.

## Delivery layout (client-confirmed)

One folder per effect group. The group folder holds the batch files; each pair has its own folder
under `pairs/`.

```
P1-floor-sample/                     <- level 1: one effect type (group)
  manifest.jsonl                     one JSON line per pair in this group
  qa.csv                             one row per pair, 26 columns, CRLF line endings
  sha256.txt                         two lines per pair: "<sha256>  pairs/<pid>/<pid>_source.mp4" and _target.mp4
  pairs/                             <- level 2
    P1-floor-000008/                 <- level 3: one pair
      instruction.txt                4 lines: instruction_en / EN text / instruction_zh / ZH text
      P1-floor-000008_source.mp4
      P1-floor-000008_target.mp4
```

- Group name = first two parts of the pair_id + `group_suffix` (default `-sample` for trial
  batches; set `""` or `-batch01` for formal deliveries). Override per pair with `"group"`.
- `<out>/report.md` is an internal Chinese review report — **never send it**.
- manifest.jsonl, instruction.txt and sha256.txt use LF; qa.csv uses CRLF (Python csv default),
  matching the client sample.

## Client field rules

**task / subtask** — task is one of the five categories, subtask must be in its list:

| task | P | subtask |
|---|---|---|
| physics | P1 | rain_wet, flood_water, snow, smoke_wind, fire, contact, relight |
| effect | P2 | glow, flame, eyes, particles, wearable, handheld, wings |
| person | P3 | game3d, animal, robot, costume, licensed_human |
| outfit | P4 | upper, full, material |
| background | P5 | nature, city, fantasy, partial |

Examples: snow → physics/snow, wind → physics/smoke_wind, hair on fire → effect/flame,
halo → effect/glow.

**manifest.jsonl** — compact JSON (`separators=(",",":")`), keys in this order:
`pair_id, task, subtask, instruction_en, instruction_zh, source, target, ref, mask, width, height,
fps, frames, duration_s, orientation, framing, face_h_ratio, performer_id, scene_id, camera, method,
tools, roi, license_id, performer_release, qa, sha256`

- `source` / `target`: `pairs/<pid>/<pid>_source.mp4` (path relative to the group folder).
- `fps`: integer when whole (`25`, not `25.0`); `duration_s`: float.
- `camera`: `fixed`. `method`: `ai_generated` (real footage + AI-generated target).
- `tools`: array, **the actual generation model and version**, e.g. `[{"name":"Wan","version":"3.0"}]`.
  A platform name like "lib tv" is not enough — ask which model was used.
- `roi`: free-text string joined with `+`, e.g. `head+hair`, `person+sky`.
- `performer_id` / `scene_id` / `license_id`: our own IDs (`ACT-001`, `SC-001`, `LIC-2026-001`);
  do not write the footage source. `performer_release`: `false` unless a real release exists.
- `qa`: `{aligned, edit_ok, identity_ok, preserved_ok, temporal_ok, reviewer, notes}` — booleans,
  reviewer ID like `QA-01`, notes in short English.
- `progression: true` (after `roi`) for rain_wet / flood_water / snow — the effect must build up
  over the clip (dry → wet, no snow → settled snow).
- `sha256`: `{source, target}`.

**qa.csv** — exactly these 26 columns (client sample):
`pair_id, task, subtask, source, target, width, height, fps, frames, duration_s, orientation,
instruction_en_words, qa_scope, format, pair_roles, fps_and_timing, bitrate, content, aligned,
edit_ok, identity_ok, preserved_ok, temporal_ok, verdict, reviewer, notes`
Booleans are `TRUE`/`FALSE`; check columns are `pass`/`warn`/`fail`; verdict `pass`/`reject`.

**Instruction** — English ≤ 60 words = *what changes (visual detail + how it moves with the person
or over time)* + *what to keep*. No vague words ("cool effect", "nice background"). Chinese is
optional but we always include it.

**Quality bar** — clip length 5–8 s; face height ≥ 25 % of frame for chest/half-body framing;
hands visible ≥ 60 % of the clip for physics/effect pairs; no duplicated or dropped frames in the
target (AI tools that render at another fps and get padded fail this). Source and target must have identical resolution, fps and frame count in a formal
delivery; bitrate ≥ 20 Mbps at 1080p (below = fail). Full-frame effects (rain_wet, flood_water,
snow, smoke_wind, relight, or auto-detected edit area ≥ 60 %) write `preserved_ok = TRUE`.

## Workflow

1. **Collect the pairs** from the tracking table (e.g. a Feishu base): Pair_ID, task/subtask, the
   two video files, delivery instruction EN + ZH, framing, roi, the generation model + version, and
   the human self-check (edit_ok / identity_ok / temporal_ok).
2. **Decide which file is which by content, not by file name** — the one without the effect is the
   source.
3. **Write the delivery instruction** (not the long generation prompt) so it describes what the
   target actually shows. Rewrite it if the target differs from the production prompt.
4. **Write `pairs.json`** (see `examples/pairs.example.json`) and run
   `python3 scripts/package_pairs.py pairs.json --out ./交付包/<date>_<batch> [--config config.json]`.
   Needs ffmpeg/ffprobe, numpy, opencv-python.
5. **Read `report.md`.** ❌ makes the verdict `reject`; ⚠️ is a warning. English notes for the
   client are generated from the same findings; override with `notes_en` if needed.
6. **Write results back to the tracking table** and upload the files if the table has attachment
   fields.
7. **Verify**: `sha256sum -c sha256.txt` inside each group folder after copying to the final
   location. Zip the date folder without `report.md`, `pairs.json` or `.DS_Store`.

## pairs.json schema

```json
[{
  "pair_id": "P2-fire-000003",
  "task": "effect", "subtask": "flame",
  "source_path": "/path/to/source.mp4", "target_path": "/path/to/target.mp4",
  "instruction_en": "Set her hair on fire: ... Keep her face, ... unchanged.",
  "instruction_zh": "让她头顶的头发燃起逼真的火焰……不变。",
  "framing": "medium",                       // close_up | medium | full_body
  "face_h_ratio": 0.15,                      // face height / frame height; auto-detected if omitted and OpenCV has a face model
  "roi": "head+hair",
  "camera": "fixed", "method": "ai_generated",
  "tools": [{"name": "Seedance", "version": "2.5"}],
  "performer_id": "ACT-003", "scene_id": "SC-003", "license_id": "LIC-2026-003", "performer_release": false,
  "reviewer": "QA-01",
  "self_check": {"edit_ok": true, "identity_ok": true, "temporal_ok": true},
  "preserved_ok": true,                      // optional reviewer override, e.g. fire glow lighting the background is acceptable
  "review_notes": [{"zh": "内部备注", "en": "Client-facing note"}],   // optional, never changes the verdict
  "notes_en": "optional: replaces the auto-generated English notes",
  "group": "optional: override the group folder name"
}]
```

## How to judge the human checks

- **edit_ok is judged against the delivery instruction, not the generation prompt.** If the target
  shows a convincing effect that differs in timing or detail from the production prompt, mark
  edit_ok = true and rewrite the instruction to match. Reject only when the effect is missing,
  unconvincing, or breaks the person/scene.
- identity_ok / temporal_ok: check 6–10 frames (every 0.5 s). Missing = warning, False = reject.

## Automatic checks (defaults in `DEFAULT_CONFIG`)

| Check | Rule | Result |
|---|---|---|
| task / subtask | in the client taxonomy | fail |
| Container / codec | mp4, h264 or hevc; yuv420p | fail / warn (pixel format) |
| Resolution | ≥ 1280×720 | fail |
| Source vs target size | identical; ≤1% difference | warn; larger = fail |
| fps, frames, duration | identical = pass; duration gap ≤ 1 s = warn | fail beyond tolerance |
| Bitrate | ≥ 20 Mbps at 1080p, ≥ 10 Mbps at 720p | **fail** (`reject_on_bitrate`) |
| Audio track, VFR | should be absent / CFR | warn |
| Instruction | EN 1–60 words, ZH ≤ 60 chars; has a "Keep …" part; no vague terms | fail / warn |
| Unedited region | outside the auto-detected edit ROI: MAD ≤ 2/255, SSIM ≥ 0.98 | warn; full-frame effects skipped and written TRUE |
| tools | name and version filled | warn |
| Human self-check | edit_ok / identity_ok / temporal_ok | False = fail, missing = warn |

## Getting bitrate to 20 Mbps

Stock sites re-encode (Pexels 1080p ≈ 4–5 Mbps, 4K ≈ 11–18 Mbps) and AI tools export ≈ 12 Mbps.
Start from a 4K original and export both videos at 1080p, 25 Mbps CBR, no audio, same fps:

```
ffmpeg -ss 0 -t 8 -i in.mp4 -vf "scale=1920:1080:flags=lanczos" -r 25 -c:v libx264 -preset slow \
  -b:v 25M -minrate 25M -maxrate 25M -bufsize 25M -x264-params nal-hrd=cbr -pix_fmt yuv420p -an out.mp4
```

Re-encoding a low-bitrate file only raises the number, not the detail — fix the source instead.

## Review-comment template (审核意见)

```
需返工 / 通过（附提示）：①<最重要的问题，附数值>；②…；③…。<特效效果评价>，人物一致。
```
