#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
task_python="${1:-python3.11}"
"$task_python" -m venv tools/asr
tools/asr/bin/python -m pip install 'faster-whisper==1.2.1'
echo 'Local Whisper installed. The configured model downloads on the first ASR run.'
