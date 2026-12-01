#!/usr/bin/env python3
"""
Build client-format delivery packages for "source video -> edited target video" training pairs (v2).

Layout (one folder per effect group, e.g. P1-snow-sample/):
  <group>/
    manifest.jsonl                 one JSON line per pair (client schema)
    qa.csv                         one row per pair, 26 columns, CRLF
    sha256.txt                     "<sha256>  pairs/<pid>/<pid>_source.mp4" and _target.mp4 per pair
    pairs/<pair_id>/
      instruction.txt              4 lines: instruction_en / EN text / instruction_zh / ZH text
      <pair_id>_source.mp4         byte-identical copy
      <pair_id>_target.mp4         byte-identical copy
plus, at <out>/ (internal, do not send): report.md

Group name: pair_id prefix + group_suffix, e.g. P1-snow-000001 -> P1-snow-sample (override with "group").

Usage:
  python3 package_pairs.py pairs.json --out ./delivery [--config config.json]

Requires ffmpeg/ffprobe on PATH, Python 3.9+, numpy, opencv-python.
See ../SKILL.md for the pairs.json schema.
"""
import argparse, csv, hashlib, io, json, math, os, re, shutil, subprocess, sys
from pathlib import Path

import numpy as np
try:
    import cv2
except ImportError:  # face ratio + SSIM blur need cv2
    cv2 = None

DEFAULT_CONFIG = {
    "min_width": 1280, "min_height": 720,
    "min_bitrate_mbps_1080p": 20.0, "min_bitrate_mbps_720p": 10.0,
    "reject_on_bitrate": True,       # client minimum is 20 Mbps at 1080p
    "reject_on_audio": False,        # audio track -> warn only
    "allowed_codecs": ["h264", "hevc"],
    "allowed_pix_fmts": ["yuv420p"],
    "time_tolerance_s": 1.0,         # small fps/frame/duration gaps -> warn (formal delivery should match exactly)
    "res_tolerance": 0.01,           # source/target size differing by <=1% -> warn
    "max_instruction_words_en": 60, "max_instruction_chars_zh": 60,
    "vague_terms": ["cool effect", "nice background", "cool", "nice", "awesome", "amazing", "some effect", "stuff"],
    "preserved_mad_max": 2.0, "preserved_ssim_min": 0.98,
    "roi_diff_threshold": 18.0, "roi_margin": 0.03,
    "analysis_width": 480, "analysis_frames": 24,
    # full-frame effects: unedited-region MAD/SSIM is skipped and preserved_ok is written as TRUE (client rule)
    "global_subtasks": ["rain_wet", "flood_water", "snow", "smoke_wind", "relight"],
    "global_edit_area": 0.6,
    # client spec P1: rain / water / snow must progress (dry -> wet, none -> settled snow); manifest marks progression: true
    "progression_subtasks": ["rain_wet", "flood_water", "snow"],
    "max_duration_s": 8.0, "min_duration_s": 5.0,
    # client taxonomy: task = P1..P5 category, subtask must be in its list
    "taxonomy": {
        "physics": ["rain_wet", "flood_water", "snow", "smoke_wind", "fire", "contact", "relight"],
        "effect": ["glow", "flame", "eyes", "particles", "wearable", "handheld", "wings"],
        "person": ["game3d", "animal", "robot", "costume", "licensed_human"],
        "outfit": ["upper", "full", "material"],
        "background": ["nature", "city", "fantasy", "partial"],
    },
    "group_suffix": "-sample",       # trial batches; set "" (or e.g. "-batch01") for formal deliveries
    "qa_scope": "trial_sample",
    "pair_roles": "sample_frames_checked",
    "default_camera": "fixed",
    "default_method": "ai_generated",  # real footage + AI-generated target
}


# ---------------------------------------------------------------- helpers
def run(cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def probe(path):
    j = json.loads(run(["ffprobe", "-v", "error", "-count_frames", "-show_streams", "-show_format", "-of", "json", str(path)]))
    v = next(s for s in j["streams"] if s["codec_type"] == "video")
    audio = [s for s in j["streams"] if s["codec_type"] == "audio"]
    num, den = (int(x) for x in v["avg_frame_rate"].split("/"))
    rnum, rden = (int(x) for x in v["r_frame_rate"].split("/"))
    fps = num / den if den else 0.0
    rfps = rnum / rden if rden else 0.0
    dur = float(v.get("duration") or j["format"]["duration"])
    frames = int(v.get("nb_read_frames") or v.get("nb_frames") or round(dur * fps))
    br = v.get("bit_rate") or j["format"].get("bit_rate")
    w, h = int(v["width"]), int(v["height"])
    return {
        "codec": v["codec_name"], "pix_fmt": v.get("pix_fmt"), "width": w, "height": h,
        "fps": round(fps, 3), "r_fps": round(rfps, 3), "cfr": abs(fps - rfps) < 0.01,
        "frames": frames, "duration_s": round(dur, 3),
        "bitrate_mbps": round(int(br) / 1e6, 2) if br else None,
        "audio_tracks": len(audio), "container": j["format"]["format_name"],
        "orientation": "landscape" if w >= h else "portrait",
    }


def read_frames(path, times, width):
    """Decode frames at given timestamps, scaled to `width` (keeps aspect), RGB uint8."""
    out = []
    for t in times:
        raw = subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{t:.4f}", "-i", str(path), "-frames:v", "1",
             "-vf", f"scale={width}:-2:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            check=True, capture_output=True).stdout
        out.append(raw)
    return out


def frames_to_arrays(raws, w, h):
    return [np.frombuffer(r, np.uint8).reshape(h, w, 3).astype(np.float32) for r in raws if len(r) == w * h * 3]


def ssim_gray(a, b, mask):
    """Mean SSIM of grayscale a,b over pixels where mask is True."""
    a = a.mean(axis=2); b = b.mean(axis=2)
    if cv2 is None:
        return None
    C1, C2 = (0.01 * 255) ** 2, (0.03 * 255) ** 2
    blur = lambda x: cv2.GaussianBlur(x, (11, 11), 1.5)
    mu_a, mu_b = blur(a), blur(b)
    s_a = blur(a * a) - mu_a ** 2; s_b = blur(b * b) - mu_b ** 2; s_ab = blur(a * b) - mu_a * mu_b
    m = ((2 * mu_a * mu_b + C1) * (2 * s_ab + C2)) / ((mu_a ** 2 + mu_b ** 2 + C1) * (s_a + s_b + C2))
    return float(m[mask].mean()) if mask.any() else None


def analyse(src, tgt, sp, tp, cfg):
    """Estimate edited ROI and unedited-region consistency, matching frames by timestamp."""
    W = cfg["analysis_width"]
    H = int(round(W * sp["height"] / sp["width"] / 2) * 2)
    dur = min(sp["duration_s"], tp["duration_s"])
    n = cfg["analysis_frames"]
    times = [dur * (i + 0.5) / n for i in range(n)]
    # target is scaled to the source geometry so a resolution mismatch does not break the comparison
    a_raw = read_frames(src, times, W)
    b_raw = []
    for t in times:
        b_raw.append(subprocess.run(
            ["ffmpeg", "-v", "error", "-ss", f"{t:.4f}", "-i", str(tgt), "-frames:v", "1",
             "-vf", f"scale={W}:{H}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            check=True, capture_output=True).stdout)
    A = frames_to_arrays(a_raw, W, H); B = frames_to_arrays(b_raw, W, H)
    k = min(len(A), len(B))
    if k == 0:
        return {"roi_bbox": None, "mad_outside": None, "ssim_outside": None, "edited_area": None}
    diffs = [np.abs(A[i] - B[i]).mean(axis=2) for i in range(k)]
    mean_diff = np.mean(diffs, axis=0)
    hot = mean_diff > cfg["roi_diff_threshold"]
    if cv2 is not None:
        hot = cv2.morphologyEx(hot.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8)).astype(bool)
    if hot.any():
        ys, xs = np.where(hot)
        mx, my = cfg["roi_margin"] * W, cfg["roi_margin"] * H
        x0, x1 = max(0, xs.min() - mx), min(W, xs.max() + 1 + mx)
        y0, y1 = max(0, ys.min() - my), min(H, ys.max() + 1 + my)
        bbox = [round(float(x0) / W, 3), round(float(y0) / H, 3), round(float(x1) / W, 3), round(float(y1) / H, 3)]
        outside = np.ones((H, W), bool); outside[int(y0):int(math.ceil(y1)), int(x0):int(math.ceil(x1))] = False
    else:
        bbox = None; outside = np.ones((H, W), bool)
    mads = [float(d[outside].mean()) for d in diffs if outside.any()]
    ssims = [ssim_gray(A[i], B[i], outside) for i in range(k)]
    ssims = [s for s in ssims if s is not None]
    return {
        "roi_bbox": bbox,
        "edited_area": round(float(hot.mean()), 3),
        "mad_outside": round(float(np.mean(mads)), 2) if mads else None,
        "ssim_outside": round(float(np.mean(ssims)), 4) if ssims else None,
    }


def face_ratio(src, sp):
    if cv2 is None:
        return None
    raw = read_frames(src, [sp["duration_s"] / 2], 640)[0]
    h = int(len(raw) / (640 * 3))
    img = np.frombuffer(raw, np.uint8).reshape(h, 640, 3)
    gray = cv2.cvtColor(img, cv2.COLOR_RGB2GRAY)
    path = os.path.join(getattr(getattr(cv2, "data", None), "haarcascades", ""), "haarcascade_frontalface_default.xml")
    if not os.path.exists(path):
        return None        # no face model available -> fill face_h_ratio by hand in pairs.json
    casc = cv2.CascadeClassifier(path)
    if casc.empty():
        return None
    faces = casc.detectMultiScale(gray, 1.1, 5, minSize=(12, 12))
    if len(faces) == 0:
        return None
    return round(max(f[3] for f in faces) / h, 2)


def count_en_words(s):
    return len(re.findall(r"[A-Za-z0-9'’\-]+", s or ""))


def count_zh_chars(s):
    return len(re.findall(r"[一-鿿]", s or ""))


def tf(x):
    return "TRUE" if x else "FALSE"


def num(v):
    return int(v) if isinstance(v, float) and v.is_integer() else v


class Notes:
    """Collects each problem in Chinese (internal report) and English (client qa notes)."""
    def __init__(self):
        self.issues, self.warns = [], []

    def fail(self, zh, en):
        self.issues.append((zh, en))

    def warn(self, zh, en):
        self.warns.append((zh, en))

    def en(self):
        out = [e[0].upper() + e[1:] for _, e in self.issues + self.warns if e]
        return " ".join(e if e.endswith(".") else e + "." for e in out)


# ---------------------------------------------------------------- core
def check_pair(p, sp, tp, ana, cfg):
    n = Notes()
    # taxonomy
    tax = cfg["taxonomy"]
    if p["task"] not in tax:
        n.fail(f"task「{p['task']}」不在客户五大类内", f"Task '{p['task']}' is not in the client taxonomy")
    elif p["subtask"] not in tax[p["task"]]:
        n.fail(f"subtask「{p['subtask']}」不在 {p['task']} 的子类内", f"Subtask '{p['subtask']}' is not under '{p['task']}'")
    # format
    fmt = "pass"
    for tag, q in (("source", sp), ("target", tp)):
        if "mp4" not in q["container"]:
            fmt = "fail"; n.fail(f"{tag} 不是 mp4", f"{tag} is not mp4")
        if q["codec"] not in cfg["allowed_codecs"]:
            fmt = "fail"; n.fail(f"{tag} 编码 {q['codec']} 不在允许范围", f"{tag} codec {q['codec']} not allowed")
        if q["pix_fmt"] not in cfg["allowed_pix_fmts"]:
            fmt = "warn" if fmt == "pass" else fmt; n.warn(f"{tag} 像素格式 {q['pix_fmt']}", f"{tag} pixel format {q['pix_fmt']}")
        if q["width"] < cfg["min_width"] or q["height"] < cfg["min_height"]:
            fmt = "fail"; n.fail(f"{tag} 分辨率 {q['width']}×{q['height']} 低于 {cfg['min_width']}×{cfg['min_height']}",
                                 f"{tag} resolution {q['width']}x{q['height']} below {cfg['min_width']}x{cfg['min_height']}")
        if q["audio_tracks"]:
            if cfg["reject_on_audio"]:
                fmt = "fail"; n.fail(f"{tag} 含音轨", f"{tag} has an audio track")
            else:
                fmt = "warn" if fmt == "pass" else fmt; n.warn(f"{tag} 含音轨（建议去除）", f"{tag} has an audio track")
        if not q["cfr"]:
            fmt = "warn" if fmt == "pass" else fmt; n.warn(f"{tag} 非恒定帧率", f"{tag} is variable frame rate")
    if (sp["width"], sp["height"]) != (tp["width"], tp["height"]):
        rel = max(abs(sp["width"] - tp["width"]) / sp["width"], abs(sp["height"] - tp["height"]) / sp["height"])
        zh = f"源/目标分辨率不一致（{sp['width']}×{sp['height']} vs {tp['width']}×{tp['height']}）"
        en = f"Source {sp['width']}x{sp['height']} vs target {tp['width']}x{tp['height']}"
        if rel <= cfg["res_tolerance"]:
            fmt = "warn" if fmt == "pass" else fmt; n.warn(zh + "，建议导出时对齐", en)
        else:
            fmt = "fail"; n.fail(zh, en)
    # fps & timing
    dt = abs(sp["duration_s"] - tp["duration_s"])
    exact = sp["fps"] == tp["fps"] and sp["frames"] == tp["frames"]
    if exact and dt < 1 / max(sp["fps"], 1):
        ft = "pass"
    else:
        zh = f"帧率/帧数/时长不一致（{sp['fps']}fps/{sp['frames']}帧/{sp['duration_s']}s vs {tp['fps']}fps/{tp['frames']}帧/{tp['duration_s']}s）"
        en = f"Source {num(sp['fps'])}fps/{sp['frames']} frames/{sp['duration_s']} s vs target {num(tp['fps'])}fps/{tp['frames']} frames/{tp['duration_s']} s"
        if dt <= cfg["time_tolerance_s"]:
            ft = "warn"; n.warn(zh, en)
        else:
            ft = "fail"; n.fail(zh + f"，时长差 {dt:.2f}s 超出容差", en + f", gap {dt:.2f} s beyond tolerance")
    if not (cfg["min_duration_s"] - 0.05 <= tp["duration_s"] <= cfg["max_duration_s"] + 0.05):
        n.warn(f"时长 {tp['duration_s']}s 不在客户要求的 {cfg['min_duration_s']:g}–{cfg['max_duration_s']:g} 秒内",
               f"Duration {tp['duration_s']} s outside {cfg['min_duration_s']:g}-{cfg['max_duration_s']:g} s")
    aligned = exact and (sp["width"], sp["height"]) == (tp["width"], tp["height"]) and dt < 1 / max(sp["fps"], 1)
    # bitrate
    br = "pass"
    for tag, q in (("source", sp), ("target", tp)):
        need = cfg["min_bitrate_mbps_1080p"] if q["height"] >= 1080 else cfg["min_bitrate_mbps_720p"]
        if q["bitrate_mbps"] is not None and q["bitrate_mbps"] < need:
            zh, en = f"{tag} 码率 {q['bitrate_mbps']}Mbps 低于 {need}Mbps", f"{tag} bitrate {q['bitrate_mbps']} Mbps below {need:g} Mbps"
            if cfg["reject_on_bitrate"]:
                br = "fail"; n.fail(zh, en)
            else:
                br = "warn" if br == "pass" else br; n.warn(zh, en)
    # instruction
    en_txt, zh_txt = p["instruction_en"], p.get("instruction_zh", "")
    ew, zc = count_en_words(en_txt), count_zh_chars(zh_txt)
    if ew == 0:
        n.fail("缺少英文指令", "Missing English instruction")
    if ew > cfg["max_instruction_words_en"]:
        n.fail(f"英文指令 {ew} 词 > {cfg['max_instruction_words_en']}", f"English instruction has {ew} words (max {cfg['max_instruction_words_en']})")
    if zc > cfg["max_instruction_chars_zh"]:
        n.fail(f"中文指令 {zc} 字 > {cfg['max_instruction_chars_zh']}", f"Chinese instruction has {zc} characters (max {cfg['max_instruction_chars_zh']})")
    if not re.search(r"\b(keep|preserve)\b", en_txt, re.I):
        n.warn("英文指令缺少「保什么」部分（Keep … unchanged）", "Instruction does not state what to keep")
    vague = [t for t in cfg["vague_terms"] if re.search(r"\b" + re.escape(t) + r"\b", en_txt, re.I)]
    if vague:
        n.warn(f"英文指令含含糊词：{', '.join(vague)}", f"Vague wording: {', '.join(vague)}")
    # unedited region
    is_global = p.get("subtask") in cfg["global_subtasks"] or (ana["edited_area"] or 0) >= cfg["global_edit_area"]
    if is_global:
        pres = True
        n.warn("全画面特效，非特效区一致性不适用，preserved_ok 按客户规则填 TRUE（以人工目检为准）", "Full-frame effect")
    elif ana["mad_outside"] is not None:
        pres = ana["mad_outside"] <= cfg["preserved_mad_max"] and (ana["ssim_outside"] is None or ana["ssim_outside"] >= cfg["preserved_ssim_min"])
        if not pres:
            n.warn(f"非特效区差异 MAD {ana['mad_outside']}/255、SSIM {ana['ssim_outside']}（要求 ≤{cfg['preserved_mad_max']}、≥{cfg['preserved_ssim_min']}）",
                   f"Unedited-region MAD {ana['mad_outside']}/255, SSIM {ana['ssim_outside']}")
    else:
        pres = None
    if p.get("preserved_ok") is not None:      # reviewer decision, e.g. fire glow lighting the background is acceptable
        if pres is False and p["preserved_ok"]:
            n.warns = [w for w in n.warns if not w[0].startswith("非特效区差异")]
            n.warn("非特效区差异经人工确认可接受（如火光照亮背景）", "")
        pres = p["preserved_ok"]
    human = p.get("self_check", {})
    edit_ok, identity_ok, temporal_ok = human.get("edit_ok"), human.get("identity_ok"), human.get("temporal_ok")
    for zh, en, v in (("特效合格 edit_ok", "edit_ok", edit_ok), ("人物一致 identity_ok", "identity_ok", identity_ok), ("时序连贯 temporal_ok", "temporal_ok", temporal_ok)):
        if v is False:
            n.fail(f"人工自检未通过：{zh}", f"{en} failed")
        if v is None:
            n.warn(f"人工自检未填写：{zh}", f"{en} not checked")
    # tools must name the actual model and version
    tools = p.get("tools") or []
    if not tools or any(not t.get("name") or not t.get("version") or "<" in str(t.get("name")) for t in tools):
        n.warn("tools 缺少具体模型名或版本号", "Tool model/version incomplete")
    for r in p.get("review_notes", []) or []:
        if isinstance(r, dict):
            n.warn(r.get("zh", ""), r.get("en", ""))
        else:
            n.warn(r, "")
    content = "pass" if pres in (True, None) and edit_ok and identity_ok and temporal_ok else "warn"
    if False in (edit_ok, identity_ok, temporal_ok):
        content = "fail"
    verdict = "reject" if (n.issues or "fail" in (fmt, ft, br, content)) else "pass"
    return {"format": fmt, "fps_and_timing": ft, "bitrate": br, "content": content, "aligned": aligned,
            "edit_ok": edit_ok, "identity_ok": identity_ok, "preserved_ok": pres, "temporal_ok": temporal_ok,
            "verdict": verdict, "notes": n, "instruction_words": ew}


QA_COLS = ["pair_id", "task", "subtask", "source", "target", "width", "height", "fps", "frames", "duration_s",
           "orientation", "instruction_en_words", "qa_scope", "format", "pair_roles", "fps_and_timing", "bitrate",
           "content", "aligned", "edit_ok", "identity_ok", "preserved_ok", "temporal_ok", "verdict", "reviewer", "notes"]


def group_of(p, cfg):
    if p.get("group"):
        return p["group"]
    return "-".join(p["pair_id"].split("-")[:2]) + cfg["group_suffix"]


def build(p, out_root, cfg):
    pid = p["pair_id"]
    group = group_of(p, cfg)
    pdir = Path(out_root) / group / "pairs" / pid
    pdir.mkdir(parents=True, exist_ok=True)
    src_name, tgt_name = f"{pid}_source.mp4", f"{pid}_target.mp4"
    rel_src, rel_tgt = f"pairs/{pid}/{src_name}", f"pairs/{pid}/{tgt_name}"
    shutil.copyfile(p["source_path"], pdir / src_name)
    shutil.copyfile(p["target_path"], pdir / tgt_name)
    sp, tp = probe(pdir / src_name), probe(pdir / tgt_name)
    ana = analyse(pdir / src_name, pdir / tgt_name, sp, tp, cfg)
    chk = check_pair(p, sp, tp, ana, cfg)
    notes_en = (p.get("notes_en") or chk["notes"].en()).strip()

    with open(pdir / "instruction.txt", "w", encoding="utf-8", newline="\n") as f:
        f.write(f"instruction_en\n{p['instruction_en'].strip()}\ninstruction_zh\n{p.get('instruction_zh', '').strip()}\n")

    sh = {"source": sha256(pdir / src_name), "target": sha256(pdir / tgt_name)}
    reviewer = p.get("reviewer", "QA-01")
    manifest = {
        "pair_id": pid, "task": p["task"], "subtask": p["subtask"],
        "instruction_en": p["instruction_en"].strip(), "instruction_zh": p.get("instruction_zh", "").strip(),
        "source": rel_src, "target": rel_tgt, "ref": p.get("ref"), "mask": p.get("mask"),
        "width": tp["width"], "height": tp["height"], "fps": num(float(tp["fps"])), "frames": tp["frames"],
        "duration_s": float(tp["duration_s"]), "orientation": tp["orientation"],
        "framing": p.get("framing"), "face_h_ratio": p.get("face_h_ratio", face_ratio(pdir / src_name, sp)),
        "performer_id": p.get("performer_id"), "scene_id": p.get("scene_id"),
        "camera": p.get("camera", cfg["default_camera"]), "method": p.get("method", cfg["default_method"]),
        "tools": p.get("tools", []), "roi": p.get("roi"),
        **({"progression": True} if p.get("progression", p["subtask"] in cfg["progression_subtasks"]) else {}),
        "license_id": p.get("license_id"), "performer_release": p.get("performer_release"),
        "qa": {"aligned": chk["aligned"], "edit_ok": chk["edit_ok"], "identity_ok": chk["identity_ok"],
               "preserved_ok": chk["preserved_ok"], "temporal_ok": chk["temporal_ok"],
               "reviewer": reviewer, "notes": notes_en},
        "sha256": sh,
    }
    row = {"pair_id": pid, "task": p["task"], "subtask": p["subtask"], "source": rel_src, "target": rel_tgt,
           "width": tp["width"], "height": tp["height"], "fps": num(float(tp["fps"])), "frames": tp["frames"],
           "duration_s": num(float(tp["duration_s"])), "orientation": tp["orientation"],
           "instruction_en_words": chk["instruction_words"], "qa_scope": cfg["qa_scope"],
           "format": chk["format"], "pair_roles": cfg["pair_roles"], "fps_and_timing": chk["fps_and_timing"],
           "bitrate": chk["bitrate"], "content": chk["content"], "aligned": tf(chk["aligned"]),
           "edit_ok": tf(chk["edit_ok"]), "identity_ok": tf(chk["identity_ok"]),
           "preserved_ok": tf(chk["preserved_ok"] is not False), "temporal_ok": tf(chk["temporal_ok"]),
           "verdict": chk["verdict"], "reviewer": reviewer, "notes": notes_en}
    return group, row, manifest, sh, (rel_src, rel_tgt), chk, sp, tp, ana


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("pairs"); ap.add_argument("--out", required=True); ap.add_argument("--config")
    a = ap.parse_args()
    cfg = dict(DEFAULT_CONFIG)
    if a.config:
        cfg.update(json.loads(Path(a.config).read_text(encoding="utf-8")))
    pairs = json.loads(Path(a.pairs).read_text(encoding="utf-8"))
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    groups, report = {}, ["# 交付包检查报告（内部，勿发客户）\n"]
    for p in pairs:
        group, row, man, sh, rels, chk, sp, tp, ana = build(p, out, cfg)
        g = groups.setdefault(group, {"rows": [], "mans": [], "sha": []})
        g["rows"].append(row); g["mans"].append(man)
        g["sha"] += [f"{sh['source']}  {rels[0]}\n", f"{sh['target']}  {rels[1]}\n"]
        report.append(f"## {group} / {p['pair_id']} — {chk['verdict']}\n")
        report.append(f"- 源：{sp['width']}×{sp['height']} {sp['fps']}fps {sp['frames']}帧 {sp['duration_s']}s {sp['codec']} {sp['bitrate_mbps']}Mbps 音轨{sp['audio_tracks']}")
        report.append(f"- 目标：{tp['width']}×{tp['height']} {tp['fps']}fps {tp['frames']}帧 {tp['duration_s']}s {tp['codec']} {tp['bitrate_mbps']}Mbps 音轨{tp['audio_tracks']}")
        report.append(f"- 检查：format={chk['format']} fps_and_timing={chk['fps_and_timing']} bitrate={chk['bitrate']} content={chk['content']} aligned={chk['aligned']} preserved={chk['preserved_ok']}（MAD {ana['mad_outside']}，SSIM {ana['ssim_outside']}，ROI {ana['roi_bbox']}）")
        for zh, _ in chk["notes"].issues:
            report.append(f"- ❌ {zh}")
        for zh, _ in chk["notes"].warns:
            report.append(f"- ⚠️ {zh}")
        report.append(f"- qa notes（英文，写入交付文件）：{row['notes']}")
        report.append("")
    for group, g in groups.items():
        gd = out / group
        with open(gd / "manifest.jsonl", "w", encoding="utf-8", newline="\n") as f:
            f.writelines(json.dumps(m, ensure_ascii=False, separators=(",", ":")) + "\n" for m in g["mans"])
        with open(gd / "qa.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=QA_COLS); w.writeheader(); w.writerows(g["rows"])
        with open(gd / "sha256.txt", "w", encoding="utf-8", newline="\n") as f:
            f.writelines(g["sha"])
    (out / "report.md").write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report))


if __name__ == "__main__":
    main()
