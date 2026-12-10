# tts-podcast

Generate single-voice documentary narration audio using local TTS.

## Setup

```bash
nix develop

```

## Usage

```bash
# Generate .wav audio from input/script.json
python main.py

# With a reference voice
python main.py --ref input/ref-lex.wav

```

## Script format

File: `input/script.json` — a single JSON object:

```json
{
  "hook": "Why store gift cards lose value slowly",
  "script": [
    "[expr:0.25] Unused retail gift cards lose purchasing power over time.",
    "[expr:0.3] Inflation steadily erodes the real value of stored money.",
    "[expr:0.25] Spend gift cards quickly instead of holding them."
  ]
}

```

* `hook` is used as the output filename.
* Optional `[expr:0.3]` prefix sets that line's exaggeration (defaults to `--exaggeration`, `0.25`).
* `NARRATOR:` prefixes and blank lines are handled automatically.

## Output

* Audio: `output/<name>.wav`

## Input assets

* `input/script.json` — script
* `input/ref-*.wav` — optional voice-cloning reference clip
