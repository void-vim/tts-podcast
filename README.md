# tts-podcast

Generate a two-person podcast dialogue script using local TTS.

## Setup

```bash
nix develop
```

## Usage

```bash
# Generate .wav audio from input/batch.json
python tts_podcast.py

# With reference voices
python tts_podcast.py --ref-a input/ref-lex.wav --ref-b input/ref-sarah.wav
```

## Script format

File: `input/batch.json` — a JSON array of items:

```json
[
  {
    "hook": "Sleep is a scam",
    "script": [
      "HOOK: Sleep is a scam",
      "HOST: Today we are discussing sleep. Most of you do it wrong.",
      "GUEST: Wait, what's wrong with sleep? It's basic biology.",
      "HOST: You lie down in a bed. You close your eyes.",
      "GUEST: That's literally the point of resting."
    ]
  }
]
```

- The `HOOK:` line is optional and is used as the output filename.
- Only `HOST:` and `GUEST:` lines are spoken.
- Optional `[expr:0.8]` prefix on a line sets that line's exaggeration.
- Blank lines and unparsed lines are ignored.

## Output

- Audio: `output/<name>.wav` (the only artifact produced)

## Input assets

- `input/batch.json` — scripts
- `input/ref-*.wav` — optional voice-cloning reference clips

## TODO
- make a short script
- research footage and fact
- tts
- assemble
