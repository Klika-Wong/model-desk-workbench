#!/bin/sh
# Use the selected checkout and its virtual environment, including paths with spaces.
set -eu
cd -P "$(dirname "$0")"
if [ "$(uname -s)" != Darwin ]; then
    echo "This launcher is for macOS." >&2
    exit 2
fi
python=.runtime/venv/bin/python
if [ ! -x "$python" ]; then
    echo "请按 README 的 macOS 步骤创建 .runtime/venv 并安装依赖。" >&2
    exit 1
fi
if [ "$#" -eq 1 ] && [ "$1" = --check ]; then
    exec "$python" -X utf8 -m unittest discover -s 应用/协作核心 -p test_macos_v6.py -v
fi
if [ "$#" -ne 0 ]; then
    echo "Usage: ./start-workbench.command [--check]" >&2
    exit 2
fi
if ! "$python" -c "from PySide6.QtWebEngineWidgets import QWebEngineView"; then
    echo "桌面模式需要完整依赖，请执行 .runtime/venv/bin/python -m pip install -r .runtime/requirements.lock" >&2
    exit 1
fi
exec "$python" -X utf8 launch.py
