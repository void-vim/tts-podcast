import json
import shutil
import subprocess
from pathlib import Path

WIDTH = 1080
HEIGHT = 1920
FPS = 30
BGM_VOLUME = 0.22


def log(level, message):
    print(f"[{level}] {message}")


def _ffmpeg(cmd):
    log("INFO", "FFMPEG: " + " ".join(str(x) for x in cmd))
    subprocess.run(cmd, check=True)


def _resolve_bg(bg_manifest, project_dir):
    candidate = bg_manifest
    if candidate:
        path = Path(candidate)
        if not path.is_absolute():
            path = (project_dir / path).resolve()
        if path.is_file():
            return path
        log("WARN", f"Background file not found: {path}")

    for name in ["background.mp4", "bg.mp4", "bg.jpg", "bg.png"]:
        p = (project_dir / f"../assets/{name}").resolve()
        if p.is_file():
            return p
        p2 = Path(f"assets/{name}").resolve()
        if p2.is_file():
            return p2

    return None


def _resolve_bgm(bgm, manifest_bgm, project_dir):
    candidate = bgm if bgm is not None else manifest_bgm
    if candidate:
        path = Path(candidate)
        if not path.is_absolute():
            path = (project_dir / path).resolve()
        if path.is_file():
            return path
        log("WARN", f"BGM file not found: {path}")

    for name in ["background-music.webm", "bgm/audio.webm", "audio.webm"]:
        p = (project_dir / f"../assets/{name}").resolve()
        if p.is_file():
            return p
        p2 = Path(f"assets/{name}").resolve()
        if p2.is_file():
            return p2

    log("WARN", "BGM not found; rendering narration only.")
    return None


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
                f"[2:a]volume={BGM_VOLUME}[bgm_base];"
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


def run(manifest_path, output=None, bgm=None):
    manifest_path = Path(manifest_path).resolve()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    gap = float(manifest.get("gap", 0.35))
    scenes = manifest["scenes"]

    project_dir = manifest_path.parent

    if not shutil.which("ffmpeg"):
        raise SystemExit("[ERROR] FFmpeg is not installed or not on PATH.")

    current_time = 0.0
    for i, item in enumerate(scenes):
        duration = float(item["audio_duration"])
        current_time += duration
        if i < len(scenes) - 1:
            current_time += gap

    total_duration = current_time

    cmd = ["ffmpeg", "-y"]

    bg_path = _resolve_bg(manifest.get("bg"), project_dir)
    if bg_path and Path(bg_path).is_file():
        bg_path = Path(bg_path)
        if bg_path.suffix.lower() in {".jpg", ".jpeg", ".png", ".webp", ".bmp"}:
            cmd += ["-loop", "1", "-framerate", str(FPS), "-i", str(bg_path)]
        else:
            cmd += ["-stream_loop", "-1", "-i", str(bg_path)]
    else:
        cmd += [
            "-f", "lavfi",
            "-i", f"color=c=0x0b0f19:s={WIDTH}x{HEIGHT}:r={FPS}:d={total_duration}"
        ]

    if bg_path and Path(bg_path).is_file():
        bg_filter = (
            f"[0:v]scale={WIDTH}:{HEIGHT}:force_original_aspect_ratio=increase,"
            f"crop={WIDTH}:{HEIGHT},"
            f"eq=brightness=-0.15,"
            f"fps={FPS},"
            f"trim=duration={total_duration},"
            f"setpts=PTS-STARTPTS[vout]"
        )
    else:
        bg_filter = (
            f"[0:v]fps={FPS},"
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
        "-r", str(FPS),
        "-an",
        str(project_dir / "picture.mp4"),
    ]

    _ffmpeg(cmd)

    silent_video = project_dir / "picture.mp4"

    narration = Path(manifest["narration"])
    if not narration.is_absolute():
        narration = (project_dir / narration).resolve()

    if not narration.is_file():
        candidate = project_dir / "narration.wav"
        if candidate.is_file():
            log("WARN", f"Stale narration path {narration}, using {candidate}")
            narration = candidate
        else:
            raise SystemExit(f"[ERROR] Narration audio not found: {narration}")

    bgm_path = _resolve_bgm(bgm, manifest.get("bgm"), project_dir)
    if bgm_path is not None:
        log("INFO", f"Using BGM: {bgm_path}")

    output = Path(output).resolve() if output else project_dir / "documentary.mp4"
    output.parent.mkdir(parents=True, exist_ok=True)

    _mux_audio_and_video(silent_video, narration, output, bgm_path=bgm_path)

    log("INFO", f"Done video: {output}")
    return output
