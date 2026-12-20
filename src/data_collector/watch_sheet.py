"""
管理台帳スプレッドシート（Google Drive API v3 CSV エクスポート）からの監視銘柄抽出モジュール

追加 SDK に依存せず、既存の GoogleDriveBriefDelivery（requests + OAuth 2.0）および
標準ライブラリ csv / unicodedata のみで実装する。
"""

from __future__ import annotations

import csv
import io
import re
import unicodedata
from typing import List, Optional, Sequence, Tuple

from src.common.logger import get_logger
from src.presentation.gemini_brief import GoogleDriveBriefDelivery

logger = get_logger(__name__)

DEFAULT_WATCH_SHEET_STATUSES: Tuple[str, ...] = ("発注予定", "監視中")
DEFAULT_CODE_COLUMNS: Tuple[str, ...] = ("証券コード", "銘柄コード", "コード", "symbol", "code")
DEFAULT_STATUS_COLUMNS: Tuple[str, ...] = ("ステータス", "status")

_EMPTY_CODE_MARKERS = frozenset({"", "-", "ー", "―", "N/A", "NONE"})
_SUFFIXED_SYMBOL_PATTERN = re.compile(r"^[0-9A-Z]{1,10}\.[A-Z]{1,4}$")
_TSE_CODE_PATTERN = re.compile(r"^[0-9][0-9A-Z]{3}$")


def _normalize_text(value: str) -> str:
    """全角・半角を NFKC 正規化し、前後空白を除去する。"""
    return unicodedata.normalize("NFKC", str(value or "")).strip()


def _normalize_header(value: str) -> str:
    """CSV ヘッダーセルを BOM 除去・NFKC 正規化・小文字化する。"""
    return _normalize_text(str(value or "").lstrip("\ufeff")).lower()


def _find_column_index(
    headers: Sequence[str],
    candidates: Sequence[str],
) -> Optional[int]:
    """ヘッダー行から候補名リスト（優先順）に一致する最初の列インデックスを返す。"""
    normalized_headers = [_normalize_header(h) for h in headers]
    for candidate in candidates:
        norm_cand = _normalize_header(candidate)
        if not norm_cand:
            continue
        for idx, header in enumerate(normalized_headers):
            if header == norm_cand:
                return idx
    return None


def _normalize_sheet_symbol(raw_code: str) -> Optional[str]:
    """スプレッドシートの証券コードセルを東証ティッカー形式（例: 4768.T / 130A.T）へ正規化する。"""
    cleaned = _normalize_text(raw_code).upper()
    if cleaned in _EMPTY_CODE_MARKERS:
        return None
    if _SUFFIXED_SYMBOL_PATTERN.fullmatch(cleaned):
        return cleaned
    if _TSE_CODE_PATTERN.fullmatch(cleaned):
        return f"{cleaned}.T"
    logger.warning(f"管理台帳の不正な証券コード形式のためスキップします: {raw_code!r}")
    return None


def parse_watch_symbols_from_csv(
    csv_text: str,
    target_statuses: Sequence[str] = DEFAULT_WATCH_SHEET_STATUSES,
    code_columns: Sequence[str] = DEFAULT_CODE_COLUMNS,
    status_columns: Sequence[str] = DEFAULT_STATUS_COLUMNS,
) -> List[str]:
    """
    管理台帳先頭タブの CSV 文字列から対象ステータスの証券コードを抽出し、
    出現順を保持・重複排除したティッカーリストを返す純粋関数。
    """
    if not isinstance(csv_text, str):
        raise ValueError("csv_text は文字列で指定してください。")

    cleaned_csv = csv_text.lstrip("\ufeff")
    reader = csv.reader(io.StringIO(cleaned_csv, newline=""))

    header_row: Optional[List[str]] = None
    for row in reader:
        if any(_normalize_text(cell) for cell in row):
            header_row = row
            break

    if header_row is None:
        raise ValueError("管理台帳 CSV にヘッダー行が見つかりません。")

    code_idx = _find_column_index(header_row, code_columns)
    status_idx = _find_column_index(header_row, status_columns)
    missing_cols: List[str] = []
    if code_idx is None:
        missing_cols.append(f"証券コード列({', '.join(code_columns)})")
    if status_idx is None:
        missing_cols.append(f"ステータス列({', '.join(status_columns)})")
    if missing_cols:
        raise ValueError(
            f"管理台帳 CSV に必須列が見つかりません: {', '.join(missing_cols)}"
        )

    assert code_idx is not None and status_idx is not None
    target_status_set = {
        _normalize_text(st) for st in target_statuses if _normalize_text(st)
    }
    if not target_status_set:
        return []

    symbols: List[str] = []
    seen: set[str] = set()
    for row in reader:
        if not any(_normalize_text(cell) for cell in row):
            continue
        status_val = _normalize_text(row[status_idx]) if status_idx < len(row) else ""
        if status_val not in target_status_set:
            continue
        raw_code = row[code_idx] if code_idx < len(row) else ""
        symbol = _normalize_sheet_symbol(raw_code)
        if symbol and symbol not in seen:
            seen.add(symbol)
            symbols.append(symbol)

    return symbols


def fetch_watch_symbols_from_drive_sheet(
    sheet_id: str,
    delivery: Optional[GoogleDriveBriefDelivery] = None,
    target_statuses: Sequence[str] = DEFAULT_WATCH_SHEET_STATUSES,
) -> List[str]:
    """
    Google ドライブ上の管理台帳スプレッドシート先頭タブを CSV エクスポートで取得し、
    対象ステータスの監視銘柄コード一覧を返す。
    """
    clean_sheet_id = str(sheet_id or "").strip()
    if not clean_sheet_id:
        raise ValueError("管理台帳スプレッドシートの sheet_id を指定してください。")

    client = (
        delivery
        if delivery is not None
        else GoogleDriveBriefDelivery.from_env(require_folder_id=False)
    )
    csv_text = client.export_file_text(clean_sheet_id, mime_type="text/csv")
    symbols = parse_watch_symbols_from_csv(csv_text, target_statuses=target_statuses)
    status_label = ", ".join(target_statuses) if target_statuses else "(なし)"
    logger.info(
        f"管理台帳スプレッドシートから監視銘柄を取得しました: {len(symbols)} 件 (対象ステータス: {status_label})"
    )
    return symbols
