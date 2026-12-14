{ pkgs ? import <nixpkgs> {} }:

pkgs.mkShell {
  name = "s2v";

  buildInputs = [
    pkgs.uv
    pkgs.python312
    pkgs.stdenv.cc.cc.lib
    pkgs.zlib
    pkgs.portaudio
    pkgs.espeak-ng
  ];

  shellHook = ''
    export LD_LIBRARY_PATH="${pkgs.stdenv.cc.cc.lib}/lib:${pkgs.zlib}/lib:${pkgs.portaudio}/lib:$LD_LIBRARY_PATH"

    expected_venv="$(pwd)/.venv"

    if [ ! -d .venv ] || [ "$(grep -o "VIRTUAL_ENV='[^']*'" .venv/bin/activate | cut -d\' -f2)" != "$expected_venv" ]; then
      rm -rf .venv
      uv venv --python ${pkgs.python312}/bin/python .venv
    fi

    source .venv/bin/activate

    # CPU-only PyTorch
    uv pip install --python .venv/bin/python \
      torch torchaudio \
      --index-url https://download.pytorch.org/whl/cpu

    # Chatterbox Turbo dependencies
    uv pip install --python .venv/bin/python \
      chatterbox-tts soundfile huggingface_hub

    echo ""
    echo "Chatterbox Turbo environment ready."
    echo "cmd: python -m s2v"
    echo ""
  '';
}
