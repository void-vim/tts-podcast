
import gc
import json
import re
import shutil
import time
from pathlib import Path

import torch
import scipy.io.wavfile

from pocket_tts import TTSModel

from . import config


DEFAULT_VOICE = "hf://kyutai/tts-voices/alba-mackenna/casual.wav"


def log(level, message):
    print(f"[{level}] {message}")


def sanitize_filename(text):
    text = text.strip().replace(" ", "-")
    return re.sub(r"[^A-Za-z0-9_-]", "", text) or "video"


def find_script():
    scripts = sorted(config.INPUT_DIR.glob("*.json"))

    if not scripts:
        raise SystemExit("[ERROR] No script JSON found in input/")

    if len(scripts) > 1:
        raise SystemExit(
            "[ERROR] Multiple JSON files found in input/. "
            "Keep only one script JSON."
        )

    return scripts[0].resolve()


def normalize_script_item(item):
    if isinstance(item, str):
        match = re.match(
            r"^\[(?:expr:)?([0-9]*\.?[0-9]+)\]\s*(.*)$",
            item.strip()
        )

        if match:
            return (
                match.group(2).strip(),
                max(0.0, min(1.0, float(match.group(1))))
            )

        return item.strip(), config.EXAGGERATION

    if not isinstance(item, dict):
        raise ValueError(
            "Each script item must be a string or an object"
        )

    raw_text = str(item.get("text", "")).strip()

    exaggeration = item.get(
        "exaggeration",
        config.EXAGGERATION
    )

    match = re.match(
        r"^\[(?:expr:)?([0-9]*\.?[0-9]+)\]\s*(.*)$",
        raw_text
    )

    if match:
        if "exaggeration" not in item:
            exaggeration = float(match.group(1))

        raw_text = match.group(2).strip()

    exaggeration = max(
        0.0,
        min(1.0, float(exaggeration))
    )

    return raw_text, exaggeration


def load_voice(model, ref):
    voice_source = ref or DEFAULT_VOICE

    log("INFO", f"Loading voice: {voice_source}")

    return model.get_state_for_audio_prompt(voice_source)


def save_audio(path, audio, sample_rate):
    audio = audio.detach().cpu().numpy().astype("float32")

    scipy.io.wavfile.write(
        str(path),
        sample_rate,
        audio
    )


def run(debug=None):
    if debug is None:
        debug = config.DEBUG

    input_path = find_script()

    log("INFO", f"Script: {input_path.name}")

    if debug:
        log("DEBUG", "Debug mode enabled")

    try:
        data = json.loads(
            input_path.read_text(encoding="utf-8")
        )
    except json.JSONDecodeError as exc:
        raise SystemExit(f"[ERROR] Invalid JSON: {exc}")

    if not isinstance(data, dict):
        raise SystemExit(
            "[ERROR] Input JSON must be an object"
        )

    raw_script = data.get("script")

    if not isinstance(raw_script, list) or not raw_script:
        raise SystemExit(
            "[ERROR] Input JSON needs a non-empty 'script' array"
        )

    ref = data.get("ref")

    if ref:
        ref_path = Path(ref)

        if not ref_path.is_absolute():
            ref_path = (
                input_path.parent / ref_path
            ).resolve()

        if not ref_path.is_file():
            raise SystemExit(
                f"[ERROR] Reference audio not found: {ref_path}"
            )

        ref = str(ref_path)

    bg = data.get("bg")

    if bg:
        bg_path = Path(bg)

        if not bg_path.is_absolute():
            bg_path = (
                input_path.parent / bg_path
            ).resolve()

        if bg_path.is_file():
            bg = str(bg_path)
        else:
            log(
                "WARN",
                f"Background file not found: {bg_path}"
            )
            bg = None

    hook = data.get("hook", "video")
    project = sanitize_filename(hook)

    project_dir = config.OUTPUT_DIR / project
    segment_dir = project_dir / "segments"

    segment_dir.mkdir(
        parents=True,
        exist_ok=True
    )

    valid_items = [
        item for item in raw_script
        if (
            isinstance(item, str) and item.strip()
        ) or (
            isinstance(item, dict)
            and str(item.get("text", "")).strip()
        )
    ]

    if not valid_items:
        raise SystemExit(
            "[ERROR] No valid narration segments found"
        )

    if config.DEVICE == "cpu":
        threads = max(
            1,
            torch.get_num_threads() // 2
        )

        torch.set_num_threads(threads)

        log(
            "INFO",
            f"CPU threads set to {threads}"
        )

    log("INFO", "Loading Pocket TTS...")

    model = TTSModel.load_model()

    sample_rate = model.sample_rate

    voice_state = load_voice(model, ref)

    manifest = {
        "hook": hook,
        "format": data.get("format", "vertical"),
        "width": config.WIDTH,
        "height": config.HEIGHT,
        "fps": config.FPS,
        "sample_rate": sample_rate,
        "input_file": str(input_path),
        "ref": ref,
        "bg": bg,
        "tts_engine": "pocket-tts",
        "scenes": []
    }

    audio_parts = []
    total_audio_duration = 0.0

    for index, item in enumerate(valid_items, start=1):
        text, line_exaggeration = normalize_script_item(item)

        log(
            "INFO",
            f"Generating segment {index}: {text[:72]}"
        )

        # Use no_grad instead of inference_mode.
        # Pocket TTS updates its attention KV cache in-place.
        with torch.no_grad():
            audio = model.generate_audio(
                voice_state,
                text,
                copy_state=True
            )

        if audio.ndim != 1:
            raise RuntimeError(
                f"Unexpected waveform shape for segment "
                f"{index}: {tuple(audio.shape)}"
            )

        audio = audio.detach().cpu()

        duration = audio.shape[0] / sample_rate

        wav_path = segment_dir / f"{index:03d}.wav"

        save_audio(
            wav_path,
            audio,
            sample_rate
        )

        manifest["scenes"].append({
            "index": index,
            "text": text,
            "audio": str(wav_path.resolve()),
            "audio_duration": duration,
            "exaggeration": line_exaggeration,
        })

        audio_parts.append(audio)

        total_audio_duration += duration

        if config.DELAY > 0 and index < len(valid_items):
            log(
                "DEBUG",
                f"Sleeping {config.DELAY}s before next segment"
            )

            time.sleep(config.DELAY)

    combined_audio = torch.cat(
        audio_parts,
        dim=0
    )

    narration_path = project_dir / "narration.wav"

    save_audio(
        narration_path,
        combined_audio,
        sample_rate
    )

    manifest["narration"] = str(
        narration_path.resolve()
    )

    manifest["estimated_duration"] = total_audio_duration

    manifest_path = project_dir / "manifest.json"

    manifest_path.write_text(
        json.dumps(
            manifest,
            indent=2,
            ensure_ascii=False
        ),
        encoding="utf-8"
    )

    log("INFO", f"Narration: {narration_path}")
    log("INFO", f"Manifest: {manifest_path}")

    log(
        "INFO",
        f"Segments: {len(manifest['scenes'])}; "
        f"duration: {total_audio_duration:.1f}s"
    )

    del voice_state
    del model
    del audio_parts
    del combined_audio

    gc.collect()

    return manifest_path, project


def cleanup_project(project_dir):
    project_dir = Path(project_dir).resolve()

    if project_dir.exists():
        shutil.rmtree(project_dir)

        log(
            "INFO",
            f"Removed {project_dir}"
        )
