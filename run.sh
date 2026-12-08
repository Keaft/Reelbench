#!/usr/bin/env bash
# Start Reelbench.
#
#   ./run.sh                    start the web app and open your browser
#   ./run.sh --port 9000        extra options go to "serve" (--host, --port, --no-browser)
#   ./run.sh scan /some/folder  any Reelbench command works too (scan, probe, joincut, render)
#
# It needs Python 3.10+, ffmpeg and (for lossless joins/cuts) mkvmerge.  If something is
# missing and Nix is installed (NixOS or otherwise), it fetches them into a temporary
# shell for you; otherwise it tells you what to install.  Nothing is installed globally.
set -uo pipefail
cd "$(dirname "$(readlink -f "$0")")"

say() { printf 'reelbench: %s\n' "$*" >&2; }

py_ok() { command -v python3 >/dev/null 2>&1 && python3 -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; }

missing=()
py_ok || missing+=("python3 (3.10+)")
for t in ffmpeg ffprobe mkvmerge; do command -v "$t" >/dev/null 2>&1 || missing+=("$t"); done

# --- missing tools: try Nix once, then re-run ourselves inside it ---------------------
if [ ${#missing[@]} -gt 0 ] && [ -z "${REELBENCH_IN_NIX:-}" ] && command -v nix >/dev/null 2>&1; then
  say "missing: ${missing[*]}; trying to get them with Nix..."
  nixcmd=(nix --extra-experimental-features "nix-command flakes" shell
          nixpkgs#python3 nixpkgs#ffmpeg nixpkgs#mkvtoolnix-cli)
  # check it works first, so a failed download can't be mistaken for Reelbench failing
  if "${nixcmd[@]}" --command true >/dev/null 2>&1; then
    exec "${nixcmd[@]}" --command env REELBENCH_IN_NIX=1 "$0" "$@"
  fi
  say "Nix couldn't provide them (offline, or flakes unavailable)."
fi

# --- still missing? say how to fix, and carry on if we can ----------------------------
if [ ${#missing[@]} -gt 0 ]; then
  say "missing: ${missing[*]}"
  cat >&2 <<'MSG'
  Debian/Ubuntu:  sudo apt install python3 ffmpeg mkvtoolnix
  Fedora:         sudo dnf install python3 ffmpeg mkvtoolnix
  macOS (brew):   brew install python ffmpeg mkvtoolnix
  NixOS:          nix shell nixpkgs#python3 nixpkgs#ffmpeg nixpkgs#mkvtoolnix-cli
MSG
  py_ok || { say "Python 3.10 or newer is required."; exit 1; }
  command -v ffmpeg >/dev/null 2>&1 || { say "ffmpeg is required."; exit 1; }
  say "continuing anyway: features that need the missing tool will say so when used."
fi

if command -v ffmpeg >/dev/null 2>&1 && ! ffmpeg -hide_banner -encoders 2>/dev/null | grep -q libx265; then
  say "note: this ffmpeg has no libx265 encoder; Reelbench will download a full build for its own use (set REELBENCH_NO_DOWNLOAD=1 to prevent that)."
fi

# no arguments, or only options, means "serve"
if [ $# -eq 0 ] || [ "${1#-}" != "$1" ]; then
  set -- serve "$@"
fi
# put the terminal back as it was even if something we started changed it (no echo after Ctrl+C)
if [ -t 0 ]; then
  _saved_tty=$(stty -g 2>/dev/null)
  trap '[ -n "$_saved_tty" ] && stty "$_saved_tty" 2>/dev/null' EXIT
fi
python3 reelbench.py "$@"
