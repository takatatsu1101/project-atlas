"""viewer テスト収集設定。

ルートのプロジェクト仮想環境（viewer 固有依存を含まない隔離外環境）から
引数なし `pytest` を実行した際に viewer 固有テストを誤収集しないよう制御する。
"""

from __future__ import annotations

import importlib.util

_REQUIRED_VIEWER_MODULES = (
    "fastapi",
    "pydantic",
    "pandas",
    "pyarrow",
    "yfinance",
    "httpx",
)

if any(importlib.util.find_spec(mod) is None for mod in _REQUIRED_VIEWER_MODULES):
    collect_ignore_glob = ["test_*.py"]
