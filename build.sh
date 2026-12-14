#!/bin/sh
set -eu
cd "$(dirname "$0")"
: "${TMPDIR:=/tmp}"
BUILD=$(mktemp -d "$TMPDIR/hubrelay-build.XXXXXXXX")
export PYINSTALLER_CONFIG_DIR="$BUILD/config"
format=--onefile
destination=$PWD/dist/0.2.0
if [ "${1:-}" = "directory" ]; then
  format=--onedir
  destination=$PWD/dist/0.2.0/portable
fi
name=hubrelay
if [ "${1:-}" = "core" ]; then
  name=hubrelay-core
  set --
else
  set -- --add-data "$PWD/hubrelay_web:hubrelay_web"
fi
if [ "$(uname)" = Darwin ]; then
  set -- "$@" --hidden-import keyring.backends.macOS --copy-metadata keyring
fi
python -m PyInstaller "$@" --noconfirm "$format" --name "$name" \
 --specpath "$BUILD" --workpath "$BUILD/work" --distpath "$destination" \
 --paths "$PWD" --collect-all huggingface_hub --collect-all modelscope_hub \
 --collect-all zeroconf --collect-all ifaddr --collect-all iroh --collect-all hf_xet --collect-all httpx2 --collect-all httpcore2 \
 --copy-metadata filelock --copy-metadata cryptography --copy-metadata requests \
 --hidden-import=relay_net --hidden-import=relay_tls --hidden-import=witness \
 "$PWD/launch.py"
