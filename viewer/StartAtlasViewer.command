#!/usr/bin/env bash
set -euo pipefail

# Finder ダブルクリック時は非対話シェルのため Homebrew 等を PATH に追加する
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
cd "$SCRIPT_DIR"

HOST="127.0.0.1"
PORT="${ATLAS_VIEWER_PORT:-8765}"
URL="http://${HOST}:${PORT}"

# すでに稼働中の場合は二重起動せずブラウザのみ開く
if curl -sf --max-time 2 "${URL}/api/health" >/dev/null 2>&1; then
    echo "Project Atlas Chart Viewer はすでに ${URL} で稼働中です。ブラウザを開きます..."
    open "$URL"
    exit 0
fi

VENV_DIR="${SCRIPT_DIR}/.venv"
VENV_PYTHON="${VENV_DIR}/bin/python"
VENV_UVICORN="${VENV_DIR}/bin/uvicorn"

if [[ ! -x "$VENV_PYTHON" ]]; then
    if command -v python3.13 >/dev/null 2>&1; then
        PYTHON_BIN="python3.13"
    elif command -v python3 >/dev/null 2>&1; then
        PYTHON_BIN="python3"
    else
        echo "エラー: python3.13 または python3 が見つかりません。" >&2
        exit 1
    fi

    echo "初回セットアップ: viewer/.venv を作成しています (${PYTHON_BIN})..."
    "$PYTHON_BIN" -m venv "$VENV_DIR"
    "$VENV_PYTHON" -m pip install --upgrade pip
    "$VENV_PYTHON" -m pip install -r "${SCRIPT_DIR}/requirements.txt"
fi

if [[ ! -x "$VENV_UVICORN" ]]; then
    echo "依存パッケージが不足しているため再インストールします..."
    "$VENV_PYTHON" -m pip install -r "${SCRIPT_DIR}/requirements.txt"
fi

# src.indicator_calculator への片方向参照のみ可能にする
export PYTHONPATH="${REPO_ROOT}${PYTHONPATH:+:$PYTHONPATH}"

UVICORN_PID=""
cleanup() {
    if [[ -n "${UVICORN_PID}" ]] && kill -0 "${UVICORN_PID}" 2>/dev/null; then
        echo ""
        echo "Project Atlas Chart Viewer を停止しています..."
        kill "${UVICORN_PID}" 2>/dev/null || true
        wait "${UVICORN_PID}" 2>/dev/null || true
    fi
}
trap cleanup EXIT INT TERM

echo "Project Atlas Chart Viewer を起動しています (${URL})..."
"$VENV_UVICORN" viewer.backend.main:app --host "$HOST" --port "$PORT" &
UVICORN_PID=$!

# 最大30秒（0.5秒×60回）ヘルスチェック待機
READY=0
for _ in $(seq 1 60); do
    if ! kill -0 "$UVICORN_PID" 2>/dev/null; then
        echo "エラー: サーバープロセスの起動に失敗しました。" >&2
        exit 1
    fi
    if curl -sf --max-time 1 "${URL}/api/health" >/dev/null 2>&1; then
        READY=1
        break
    fi
    sleep 0.5
done

if [[ "$READY" -ne 1 ]]; then
    echo "エラー: サーバーのヘルスチェック応答がタイムアウトしました (${URL}/api/health)。" >&2
    exit 1
fi

echo "起動完了: ${URL} をブラウザで開きます（終了するにはこのウィンドウを閉じるか Ctrl+C を押してください）。"
open "$URL"

wait "$UVICORN_PID"
