from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
INPUT_DIR = PROJECT_ROOT / "input"
OUTPUT_DIR = PROJECT_ROOT / "output"

DEVICE = "cpu"
EXAGGERATION = 0.5
TEMPERATURE = 0.8
DELAY = 10

WIDTH = 1080
HEIGHT = 1920
FPS = 30
BGM_VOLUME = 0.22
DEBUG = False
