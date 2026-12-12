import argparse
from pathlib import Path

from . import config
from .render import run as run_render
from .tts import run as run_tts


def _parse_args():
    parser = argparse.ArgumentParser()
    parser.add_argument("--render", type=Path, default=None)
    parser.add_argument("--debug", action="store_true", default=None)
    return parser.parse_args()


def main():
    args = _parse_args()
    debug = config.DEBUG if args.debug is None else args.debug

    if args.render is not None:
        run_render(args.render, debug=debug)
        return

    manifest, hook_name = run_tts(debug=debug)
    run_render(manifest, debug=debug, hook_name=hook_name)


if __name__ == "__main__":
    main()
