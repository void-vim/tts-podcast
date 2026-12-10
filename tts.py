#!/usr/bin/env python3
"""Chatterbox TTS + per-scene audio/visual manifest generator.

Accepts both the old string-based script format and the new scene-based format.
The renderer consumes output/<project>/manifest.json.
"""
import argparse
import json
import os
import re
from pathlib import Path

import torch
import torchaudio
import perth
from chatterbox.tts import ChatterboxTTS


class _NoWatermarker:
    def apply_watermark(self, wav, sample_rate=None, **kwargs):
        return wav


if getattr(perth, "PerthImplicitWatermarker", None) is None:
    perth.PerthImplicitWatermarker = _NoWatermarker

DEFAULT_EXAGGERATION = 0.25
DEFAULT_TEMPERATURE = 0.65
DEFAULT_GAP = 0.35
OUTPUT_DIR = Path(__file__).resolve().parent / "output"


def log(level, message):
    print(f"[{level}] {message}")


def sanitize_filename(text):
    text = text.strip().replace(" ", "-")
    return re.sub(r"[^A-Za-z0-9_-]", "", text) or "documentary"


def parse_args():
    p = argparse.ArgumentParser(description="Generate documentary narration with Chatterbox")
    p.add_argument("--ref", default=None, help="Reference WAV for voice cloning")
    p.add_argument("--device", default="cpu")
    p.add_argument("--exaggeration", type=float, default=DEFAULT_EXAGGERATION)
    p.add_argument("--temperature", type=float, default=DEFAULT_TEMPERATURE)
    p.add_argument("--input-file", default="input/script.json")
    p.add_argument("--gap", type=float, default=DEFAULT_GAP,
                   help="Silence between narration segments, in seconds")
    return p.parse_args()


def normalize_script_item(item, default_exaggeration):
    """Return (text, exaggeration, scene); supports legacy string entries."""
    if isinstance(item, str):
        match = re.match(r"^\[expr:([0-9]*\.?[0-9]+)\]\s*(.*)$", item.strip())
        if match:
            return match.group(2).strip(), max(0.0, min(1.0, float(match.group(1)))), {
                "type": "broll", "asset": ""
            }
        return item.strip(), default_exaggeration, {"type": "broll", "asset": ""}
    if not isinstance(item, dict):
        raise ValueError("Each script item must be a string or an object")
    text = str(item.get("text", "")).strip()
    exaggeration = float(item.get("exaggeration", default_exaggeration))
    exaggeration = max(0.0, min(1.0, exaggeration))
    scene = item.get("scene") or {"type": "broll", "asset": ""}
    if not isinstance(scene, dict):
        raise ValueError("'scene' must be an object")
    scene_type = scene.get("type", "broll").lower()
    if scene_type not in ("broll", "croll"):
        raise ValueError(f"Unsupported scene type: {scene_type}")
    scene["type"] = scene_type
    return text, exaggeration, scene


def main():
    args = parse_args()
    if args.ref and not os.path.isfile(args.ref):
        raise SystemExit(f"[ERROR] Reference audio not found: {args.ref}")

    input_path = Path(args.input_file).resolve()
    if not input_path.is_file():
        raise SystemExit(f"[ERROR] Input file not found: {input_path}")
    try:
        data = json.loads(input_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise SystemExit(f"[ERROR] Invalid JSON: {exc}")
    if not isinstance(data, dict):
        raise SystemExit("[ERROR] Input JSON must be an object")

    raw_script = data.get("script")
    if not isinstance(raw_script, list) or not raw_script:
        raise SystemExit("[ERROR] Input JSON needs a non-empty 'script' array")

    hook = data.get("hook", "documentary")
    project = sanitize_filename(hook)
    project_dir = OUTPUT_DIR / project
    segment_dir = project_dir / "segments"
    segment_dir.mkdir(parents=True, exist_ok=True)

    log("INFO", f"Loading Chatterbox on device={args.device}")
    model = ChatterboxTTS.from_pretrained(device=args.device)
    sample_rate = model.sr

    manifest = {
        "hook": hook,
        "format": data.get("format", "vertical"),
        "width": 1080,
        "height": 1920,
        "fps": 30,
        "sample_rate": sample_rate,
        "gap": max(0.0, args.gap),
        "input_file": str(input_path),
        "scenes": []
    }
    audio_parts = []
    total_audio_duration = 0.0

    for index, item in enumerate(raw_script, start=1):
        text, exaggeration, scene = normalize_script_item(item, args.exaggeration)
        if not text:
            continue

        log("INFO", f"Generating segment {index}: {text[:72]}")
        wav = model.generate(
            text,
            audio_prompt_path=args.ref,
            exaggeration=exaggeration,
            temperature=args.temperature,
        )
        if wav.ndim == 1:
            wav = wav.unsqueeze(0)
        if wav.ndim != 2:
            raise RuntimeError(f"Unexpected waveform shape for segment {index}: {tuple(wav.shape)}")

        duration = wav.shape[1] / sample_rate
        wav_path = segment_dir / f"{index:03d}.wav"
        torchaudio.save(str(wav_path), wav.detach().cpu(), sample_rate)

        # Resolve stock paths relative to the JSON file, not the process working directory.
        asset = scene.get("asset", "")
        if asset and not os.path.isabs(asset):
            scene["asset"] = str((input_path.parent / asset).resolve())

        manifest["scenes"].append({
            "index": len(manifest["scenes"]) + 1,
            "text": text,
            "audio": str(wav_path.resolve()),
            "audio_duration": duration,
            "exaggeration": exaggeration,
            "scene": scene
        })
        audio_parts.append(wav.detach().cpu())
        total_audio_duration += duration

        if index < len(raw_script) and args.gap > 0:
            silence = torch.zeros((wav.shape[0], int(sample_rate * args.gap)))
            audio_parts.append(silence)
            total_audio_duration += args.gap

    if not manifest["scenes"]:
        raise SystemExit("[ERROR] No valid narration segments found")

    combined_audio = torch.cat(audio_parts, dim=1)
    narration_path = project_dir / "narration.wav"
    torchaudio.save(str(narration_path), combined_audio, sample_rate)
    manifest["narration"] = str(narration_path.resolve())
    manifest["estimated_duration"] = total_audio_duration

    manifest_path = project_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    log("INFO", f"Narration: {narration_path}")
    log("INFO", f"Manifest: {manifest_path}")
    log("INFO", f"Segments: {len(manifest['scenes'])}; duration: {total_audio_duration:.1f}s")
    log("INFO", "Next: run render_video.py --manifest " + str(manifest_path))


if __name__ == "__main__":
    main()
