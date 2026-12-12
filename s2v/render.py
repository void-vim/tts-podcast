import json
import re
import shutil
import subprocess
from pathlib import Path

import torchaudio

from . import config
from .tts import cleanup_project


def log(level, message):
    print(f"[{level}] {message}")


def sanitize_filename(text):
    text = text.strip().replace(" ", "-")
    return re.sub(r"[^A-Za-z0-9_-]", "", text) or "video"


def _ffmpeg(cmd):
    log("INFO", "FFMPEG: " + " ".join(str(x) for x in cmd))
    subprocess.run(cmd, check=True)


def _input_dir(project_dir):
    return config.INPUT_DIR.resolve()


def _resolve_bg(bg, project_dir):
    input_dir = _input_dir(project_dir)

    if bg:
        path = Path(bg)
        candidates = (
            [path]
            if path.is_absolute()
            else [(project_dir / path).resolve(), (input_dir / path).resolve()]
        )
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        log("WARN", f"Background file not found: {candidates[0]}")

    for name in ["background.mp4", "bg.mp4", "bg.jpg", "bg.png"]:
        for candidate in (
            (input_dir / name).resolve(),
            Path(f"input/{name}").resolve(),
        ):
            if candidate.is_file():
                return candidate

    return None


def _resolve_bgm(bgm, project_dir):
    input_dir = _input_dir(project_dir)

    if bgm:
        path = Path(bgm)
        candidates = (
            [path]
            if path.is_absolute()
            else [(project_dir / path).resolve(), (input_dir / path).resolve()]
        )
        for candidate in candidates:
            if candidate.is_file():
                return candidate
        log("WARN", f"BGM file not found: {candidates[0]}")

    for name in ["background-music.webm", "bgm/audio.webm", "audio.webm"]:
        for candidate in (
            (input_dir / name).resolve(),
            Path(f"input/{name}").resolve(),
        ):
            if candidate.is_file():
                return candidate

    log("WARN", "BGM not found; rendering narration only.")
    return None


def _get_duration(narration_path, project_dir, gap):
    if narration_path.is_file():
        info = torchaudio.info(str(narration_path))
        if info.sample_rate > 0:
            return info.num_frames / info.sample_rate

    segments = sorted((project_dir / "segments").glob("*.wav"))
    if not segments:
        raise SystemExit(f"[ERROR] No narration.wav or segment WAVs in {project_dir}")

    total = 0.0
    for i, seg in enumerate(segments):
        info = torchaudio.info(str(seg))
        total += info.num_frames / info.sample_rate
        if i < len(segments) - 1:
            total += gap
    return total


def _mux_audio_and_video(silent_video, narration, output, bgm_path=None):
    cmd = [
        "ffmpeg", "-y",
        "-i", str(silent_video),
        "-i", str(narration),
    ]

    if bgm_path is not None:
        cmd += [
            "-stream_loop", "-1",
            "-i", str(bgm_path),
            "-filter_complex",
            (
                f"[2:a]volume={config.BGM_VOLUME}[bgm_base];"
                "[bgm_base][1:a]sidechaincompress=threshold=0.04:ratio=6:attack=50:release=400[bgm_ducked];"
                "[1:a][bgm_ducked]amix=inputs=2:duration=first:dropout_transition=2[aout]"
            ),
            "-map", "0:v:0",
            "-map", "[aout]",
        ]
    else:
        cmd += [
            "-map", "0:v:0",
            "-map", "1:a:0",
        ]

    cmd += [
        "-c:v", "copy",
        "-c:a", "aac",
        "-b:a", "192k",
        "-shortest",
        "-movflags", "+faststart",
        str(output),
    ]
    _ffmpeg(cmd)


def _read_hook(project_dir, manifest_path=None):
    candidates = []
    if manifest_path and manifest_path.is_file():
        candidates.append(manifest_path)
    candidates.append(project_dir / "manifest.json")

    for path in candidates:
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("hook"):
                    return sanitize_filename(str(data["hook"]))
            except json.JSONDecodeError as exc:
                log("WARN", f"Invalid manifest JSON at {path}: {exc}")
    return sanitize_filename(project_dir.name)


def run(project_dir, output=None, bg=None, bgm=None, gap=0.35, debug=None, hook_name=None):
    if debug is None:
        debug = config.DEBUG

    source_path = Path(project_dir).resolve()
    manifest_path = None
    if source_path.is_file():
        manifest_path = source_path
        project_dir = source_path.parent
    else:
        project_dir = source_path

    narration = project_dir / "narration.wav"

    if not shutil.which("ffmpeg"):
        raise SystemExit("[ERROR] FFmpeg is not installed or not on PATH.")

    if debug:
        log("DEBUG", f"Debug mode enabled for project: {project_dir}")

    total_duration = _get_duration(narration, project_dir, float(gap))
    silent_video = project_dir / "picture.mp4"

    cmd = ["ffmpeg", "-y"]
    bg_path = _resolve_bg(bg, project_dir)

    if bg_path is not None:
        if bg_path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}:
            cmd += ["-loop", "1", "-framerate", str(config.FPS), "-i", str(bg_path)]
        else:
            cmd += ["-stream_loop", "-1", "-i", str(bg_path)]
        bg_filter = (
            f"[0:v]scale={config.WIDTH}:{config.HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={config.WIDTH}:{config.HEIGHT},"
            f"eq=brightness=-0.15,"
            f"fps={config.FPS},"
            f"trim=duration={total_duration},"
            f"setpts=PTS-STARTPTS[vout]"
        )
    else:
        cmd += [
            "-f", "lavfi",
            "-i", f"color=c=0x0b0f19:s={config.WIDTH}x{config.HEIGHT}:r={config.FPS}:d={total_duration}",
        ]
        bg_filter = (
            f"[0:v]fps={config.FPS},"
            f"trim=duration={total_duration},"
            f"setpts=PTS-STARTPTS[vout]"
        )

    cmd += [
        "-filter_complex", bg_filter,
        "-map", "[vout]",
        "-t", str(total_duration),
        "-c:v", "libx264",
        "-preset", "veryfast",
        "-crf", "20",
        "-pix_fmt", "yuv420p",
        "-r", str(config.FPS),
        "-an",
        str(silent_video),
    ]
    _ffmpeg(cmd)

    if not narration.is_file():
        raise SystemExit(f"[ERROR] Narration audio not found: {narration}")

    bgm_path = _resolve_bgm(bgm, project_dir)
    if bgm_path is not None:
        log("INFO", f"Using BGM: {bgm_path}")

    resolved_hook = sanitize_filename(hook_name) if hook_name else _read_hook(project_dir, manifest_path)

    if output:
        final_output = Path(output).resolve()
    elif debug:
        final_output = project_dir / f"{resolved_hook}.mp4"
    else:
        final_output = config.OUTPUT_DIR.resolve() / f"{resolved_hook}.mp4"

    final_output.parent.mkdir(parents=True, exist_ok=True)
    _mux_audio_and_video(silent_video, narration, final_output, bgm_path=bgm_path)

    if not debug:
        cleanup_project(project_dir)
    elif silent_video.exists():
        silent_video.unlink()
        log("INFO", f"Removed {silent_video}")

    log("INFO", f"Done video: {final_output}")
    return final_output
