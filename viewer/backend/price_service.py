"""
Yahoo Finance 長期株価取得・ビューアー専用 Parquet キャッシュ管理モジュール

ビューアー専用ディレクトリ（既定: viewer/.cache/price/）のみを読み書きし、
既存の data/price/ には一切アクセスしない。
"""

from __future__ import annotations

import os
import re
import time
from datetime import date, datetime, time as dt_time, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple, Union

import pandas as pd
import yfinance as yf

from src.model.data_models import OhlcvModel

_JST = timezone(timedelta(hours=9))
_VALID_SYMBOL_PATTERN = re.compile(r"^[A-Za-z0-9.\-^=]{1,24}$")
_MARKET_CLOSE_CUTOFF = dt_time(15, 35)
_DEFAULT_LOOKBACK_DAYS = 1100  # 約3年分（SMA200・週足BB20を安定算出できる本数）
_DEFAULT_CACHE_TTL_SEC = 900.0


class InvalidSymbolError(ValueError):
    """銘柄ティッカー文字列が不正な場合の例外"""


class PriceFetchError(RuntimeError):
    """Yahoo Finance からの株価取得に失敗しキャッシュも無い場合の例外"""


def validate_symbol(symbol: str) -> str:
    """ティッカー文字列を検証・正規化する（パストラバーサル・記号単独防止）。"""
    cleaned = (symbol or "").strip().upper()
    if (
        not cleaned
        or ".." in cleaned
        or not _VALID_SYMBOL_PATTERN.fullmatch(cleaned)
        or not any(ch.isalnum() for ch in cleaned)
    ):
        raise InvalidSymbolError(f"不正な銘柄コードです: {symbol!r}")
    return cleaned


def latest_expected_trading_day(now_jst: Optional[datetime] = None) -> date:
    """土日および JST 15:35 カットオフを考慮した直近期待営業日を返す。"""
    current = now_jst if now_jst is not None else datetime.now(_JST)
    if current.tzinfo is None:
        current = current.replace(tzinfo=_JST)
    else:
        current = current.astimezone(_JST)

    candidate = current.date()
    if candidate.weekday() >= 5:
        while candidate.weekday() >= 5:
            candidate -= timedelta(days=1)
        return candidate

    if current.time() < _MARKET_CLOSE_CUTOFF:
        candidate -= timedelta(days=1)
        while candidate.weekday() >= 5:
            candidate -= timedelta(days=1)
    return candidate


def _flatten_ohlcv_columns(df: pd.DataFrame) -> pd.DataFrame:
    """yfinance の MultiIndex 列をフラット化し、小文字列名へ統一する。"""
    out = df.copy()
    if isinstance(out.columns, pd.MultiIndex):
        known = {"open", "high", "low", "close", "volume", "adj close", "date", "datetime"}
        level0 = [str(c).lower() for c in out.columns.get_level_values(0)]
        if any(name in known for name in level0):
            out.columns = out.columns.get_level_values(0)
        else:
            out.columns = out.columns.get_level_values(-1)
    out.columns = [str(col).strip().lower().replace(" ", "_") for col in out.columns]
    return out


def normalize_price_dataframe(df: Optional[pd.DataFrame]) -> pd.DataFrame:
    """OHLCV DataFrame を正規化・クレンジング（NaN/inf/非正価格除去・昇順化）する。"""
    expected_cols = ["date", "open", "high", "low", "close", "volume"]
    if df is None or df.empty:
        return pd.DataFrame(columns=expected_cols)

    out = _flatten_ohlcv_columns(df)
    if "date" not in out.columns:
        out = out.reset_index()
        out = _flatten_ohlcv_columns(out)
        if "date" not in out.columns:
            for alt in ("datetime", "index"):
                if alt in out.columns:
                    out = out.rename(columns={alt: "date"})
                    break

    if "date" not in out.columns:
        return pd.DataFrame(columns=expected_cols)

    required = ["open", "high", "low", "close"]
    if not all(col in out.columns for col in required):
        return pd.DataFrame(columns=expected_cols)

    # 日付を date 型へ統一
    if pd.api.types.is_datetime64_any_dtype(out["date"]):
        out["date"] = out["date"].dt.date
    else:
        parsed_dates: List[Optional[date]] = []
        for raw_d in out["date"].tolist():
            if raw_d is None or (isinstance(raw_d, float) and pd.isna(raw_d)):
                parsed_dates.append(None)
            elif isinstance(raw_d, datetime):
                parsed_dates.append(raw_d.date())
            elif isinstance(raw_d, date):
                parsed_dates.append(raw_d)
            else:
                ts = pd.to_datetime(raw_d, errors="coerce")
                parsed_dates.append(None if pd.isna(ts) else ts.date())
        out["date"] = parsed_dates

    out = out[out["date"].notna()]
    if out.empty:
        return pd.DataFrame(columns=expected_cols)

    for col in required:
        out[col] = pd.to_numeric(out[col], errors="coerce")

    # inf / NaN および 0 以下の不正価格を除外
    finite_mask = pd.Series(True, index=out.index)
    for col in required:
        series = out[col]
        finite_mask &= series.notna() & (series > 0) & (~series.isin([float("inf"), float("-inf")]))
    out = out[finite_mask]
    if out.empty:
        return pd.DataFrame(columns=expected_cols)

    if "volume" not in out.columns:
        out["volume"] = 0
    out["volume"] = (
        pd.to_numeric(out["volume"], errors="coerce")
        .fillna(0)
        .clip(lower=0)
        .round()
        .astype("int64")
    )

    out = out[expected_cols].sort_values("date", ascending=True)
    out = out.drop_duplicates(subset=["date"], keep="last").reset_index(drop=True)
    return out


def dataframe_to_ohlcv_models(symbol: str, df: pd.DataFrame) -> List[OhlcvModel]:
    """正規化済み DataFrame を OhlcvModel の昇順リストへ変換する。"""
    if df is None or df.empty:
        return []
    models: List[OhlcvModel] = []
    for d, o, h, l, c, v in zip(
        df["date"].tolist(),
        df["open"].tolist(),
        df["high"].tolist(),
        df["low"].tolist(),
        df["close"].tolist(),
        df["volume"].tolist(),
    ):
        bar_date = d.date() if isinstance(d, datetime) else d
        models.append(
            OhlcvModel.model_construct(
                symbol=symbol,
                date=bar_date,
                open=float(o),
                high=float(h),
                low=float(l),
                close=float(c),
                volume=int(v),
            )
        )
    return models


def _default_yfinance_fetcher(symbol: str, start_date: date, end_date: date) -> pd.DataFrame:
    """yfinance から調整後 OHLCV を取得するデフォルトフェッチャー。"""
    ticker = yf.Ticker(symbol)
    yf_end = (end_date + timedelta(days=1)).strftime("%Y-%m-%d")
    return ticker.history(
        start=start_date.strftime("%Y-%m-%d"),
        end=yf_end,
        auto_adjust=True,
    )


class ViewerPriceService:
    """ビューアー専用の長期株価取得・Parquet キャッシュ管理サービス"""

    def __init__(
        self,
        cache_dir: Optional[Union[str, Path]] = None,
        fetcher: Optional[Callable[[str, date, date], pd.DataFrame]] = None,
        ttl_seconds: float = _DEFAULT_CACHE_TTL_SEC,
        now_provider: Optional[Callable[[], datetime]] = None,
    ):
        if cache_dir is None:
            self.cache_dir = Path(__file__).resolve().parent.parent / ".cache" / "price"
        else:
            self.cache_dir = Path(cache_dir).expanduser().resolve()
        self._fetcher = fetcher or _default_yfinance_fetcher
        self.ttl_seconds = float(ttl_seconds)
        self._now_provider = now_provider or (lambda: datetime.now(_JST))

    def _cache_path(self, symbol: str) -> Path:
        safe_symbol = validate_symbol(symbol)
        return self.cache_dir / f"{safe_symbol}.parquet"

    def count_cached_symbols(self) -> int:
        if not self.cache_dir.is_dir():
            return 0
        return sum(1 for p in self.cache_dir.glob("*.parquet") if p.is_file())

    def _read_cache(self, path: Path) -> Optional[pd.DataFrame]:
        if not path.is_file():
            return None
        try:
            raw = pd.read_parquet(path)
            norm = normalize_price_dataframe(raw)
            return norm if not norm.empty else None
        except Exception:
            return None

    def _write_cache(self, path: Path, df: pd.DataFrame) -> None:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{time.time_ns()}.tmp")
        try:
            df.to_parquet(tmp_path, index=False)
            os.replace(tmp_path, path)
        finally:
            if tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

    def get_cached_return_since(
        self, symbol: str, as_of_date_str: Optional[str]
    ) -> Optional[float]:
        """
        通信を行わずローカルキャッシュのみを用いて基準日終値→最新終値の騰落率(%)を算出する。
        キャッシュ不在または基準日後データがない場合は None を返す。
        """
        if not as_of_date_str:
            return None
        try:
            as_of_d = date.fromisoformat(as_of_date_str)
            path = self._cache_path(symbol)
        except (ValueError, InvalidSymbolError):
            return None

        cached = self._read_cache(path)
        if cached is None or cached.empty:
            return None

        eligible = cached[cached["date"] <= as_of_d]
        if eligible.empty:
            return None
        base_row = eligible.iloc[-1]
        base_date = base_row["date"]
        base_close = float(base_row["close"])
        if base_close <= 0:
            return None

        after = cached[cached["date"] > base_date]
        if after.empty:
            return None
        latest_close = float(after.iloc[-1]["close"])
        return (latest_close - base_close) / base_close * 100.0

    def get_price_history(
        self,
        symbol: str,
        as_of_date: Optional[date] = None,
        refresh: bool = False,
    ) -> Tuple[List[OhlcvModel], str, Optional[str]]:
        """
        指定銘柄の日足 OHLCV 履歴を返す。
        戻り値: (OhlcvModelリスト, source["cache"|"yfinance"|"cache_fallback"], warningメッセージ)
        """
        clean_symbol = validate_symbol(symbol)
        cache_path = self._cache_path(clean_symbol)
        cached_df = self._read_cache(cache_path)

        now_jst = self._now_provider()
        if now_jst.tzinfo is None:
            now_jst = now_jst.replace(tzinfo=_JST)
        else:
            now_jst = now_jst.astimezone(_JST)
        today_jst = now_jst.date()

        cache_age = float("inf")
        if cache_path.is_file():
            try:
                cache_age = max(0.0, time.time() - cache_path.stat().st_mtime)
            except OSError:
                cache_age = float("inf")

        expected_latest = latest_expected_trading_day(now_jst)

        needs_fetch = False
        if refresh or cached_df is None or cached_df.empty:
            needs_fetch = True
        else:
            last_cached = cached_df["date"].max()
            first_cached = cached_df["date"].min()
            stale_latest = last_cached < expected_latest and cache_age >= self.ttl_seconds
            insufficient_past = (
                as_of_date is not None
                and first_cached > (as_of_date - timedelta(days=400))
                and cache_age >= self.ttl_seconds
            )
            if stale_latest or insufficient_past:
                needs_fetch = True

        if not needs_fetch and cached_df is not None:
            return dataframe_to_ohlcv_models(clean_symbol, cached_df), "cache", None

        anchor_date = min(today_jst, as_of_date) if as_of_date is not None else today_jst
        start_date = anchor_date - timedelta(days=_DEFAULT_LOOKBACK_DAYS)
        end_date = today_jst

        try:
            raw_df = self._fetcher(clean_symbol, start_date, end_date)
            norm_df = normalize_price_dataframe(raw_df)
            if norm_df.empty:
                raise ValueError(f"{clean_symbol} の取得結果が空です")

            # 既存キャッシュと日付統合し、過去区間の保持と最新化を両立
            if cached_df is not None and not cached_df.empty and not refresh:
                merged = pd.concat([cached_df, norm_df], ignore_index=True)
                merged = merged.sort_values("date", ascending=True)
                merged = merged.drop_duplicates(subset=["date"], keep="last").reset_index(
                    drop=True
                )
            else:
                merged = norm_df

            self._write_cache(cache_path, merged)
            return dataframe_to_ohlcv_models(clean_symbol, merged), "yfinance", None
        except Exception as exc:
            if cached_df is not None and not cached_df.empty:
                warning = (
                    f"Yahoo Finance からの最新株価取得に失敗したため、キャッシュデータを表示しています ({exc})"
                )
                return (
                    dataframe_to_ohlcv_models(clean_symbol, cached_df),
                    "cache_fallback",
                    warning,
                )
            raise PriceFetchError(
                f"{clean_symbol} の株価データ取得に失敗しました: {exc}"
            ) from exc
