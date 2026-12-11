from s2v.tts import run as run_tts
from s2v.render import run as run_render

def main():
    manifest = run_tts()
    run_render(manifest)

if __name__ == "__main__":
    main()
