"""
テクニカル指標統一算出・週足リサンプル・基準日以降答え合わせ集計モジュール

指標計算（SMA5/25/75/200, BB20, RSI14, MACD）は src/indicator_calculator を
片方向 import・キャッシュ無効（use_cache=False, write_cache=False）で呼び出し、
計算ロジックの重複を持たない。
"""

from __future__ import annotations

import math
from datetime import date
from typing import Any, Dict, List, Literal, Mapping, Optional, Sequence, Tuple

from src.indicator_calculator.calculator import IndicatorCalculator
from src.model.data_models import IndicatorSetModel, OhlcvModel


class _NoOpStorage:
    """viewer 側から IndicatorCalculator を使う際に data/ へ一切触れないためのダミーストレージ。"""

    def load_json(self, *_args: Any, **_kwargs: Any) -> None:
        return None

    def save_json(self, *_args: Any, **_kwargs: Any) -> None:
        return None


def create_viewer_indicator_calculator() -> IndicatorCalculator:
    """data/ ディレクトリ生成副作用のない IndicatorCalculator インスタンスを返す。"""
    return IndicatorCalculator(storage=_NoOpStorage())  # type: ignore[arg-type]


def _finite_float(val: Any) -> Optional[float]:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f_val = float(val)
    return f_val if math.isfinite(f_val) else None


def resample_to_weekly(daily_bars: Sequence[OhlcvModel]) -> List[OhlcvModel]:
    """
    日足 OhlcvModel 昇順列を ISO 週単位の週足 OhlcvModel へリサンプルする。
    週内の最終営業日バーの date を週足バーの代表日付として採用する。
    """
    if not daily_bars:
        return []

    sorted_bars = sorted(daily_bars, key=lambda b: b.date)
    groups: Dict[Tuple[int, int], List[OhlcvModel]] = {}
    order: List[Tuple[int, int]] = []

    for bar in sorted_bars:
        iso = bar.date.isocalendar()
        week_key = (int(iso.year), int(iso.week))
        if week_key not in groups:
            groups[week_key] = []
            order.append(week_key)
        groups[week_key].append(bar)

    weekly: List[OhlcvModel] = []
    for week_key in order:
        bars = groups[week_key]
        weekly.append(
            OhlcvModel.model_construct(
                symbol=bars[0].symbol,
                date=bars[-1].date,
                open=float(bars[0].open),
                high=max(float(b.high) for b in bars),
                low=min(float(b.low) for b in bars),
                close=float(bars[-1].close),
                volume=sum(int(b.volume) for b in bars),
            )
        )
    return weekly


def _find_base_bar(
    daily_bars: Sequence[OhlcvModel], as_of_date: Optional[date]
) -> Optional[OhlcvModel]:
    if not daily_bars:
        return None
    if as_of_date is None:
        return daily_bars[-1]
    eligible = [b for b in daily_bars if b.date <= as_of_date]
    return eligible[-1] if eligible else None


def extract_as_of_bb20(
    daily_bars: Sequence[OhlcvModel],
    daily_indicator_sets: Sequence[IndicatorSetModel],
    as_of_date: Optional[date],
) -> Optional[Dict[str, Any]]:
    """
    as_of_date 以前（未指定時は最新）の日足最終バー時点の BB20 サマリーを抽出する。
    先読みバイアスを防ぐため、as_of_date 以前の境界バーのみを参照する。
    """
    if not daily_bars or not daily_indicator_sets:
        return None

    target_bar = _find_base_bar(daily_bars, as_of_date)
    if target_bar is None:
        return None

    matched_ind: Optional[IndicatorSetModel] = None
    for ind in daily_indicator_sets:
        if ind.date == target_bar.date:
            matched_ind = ind
            break
    if matched_ind is None:
        eligible_inds = [ind for ind in daily_indicator_sets if ind.date <= target_bar.date]
        if not eligible_inds:
            return None
        matched_ind = eligible_inds[-1]

    raw_bb = matched_ind.indicators.get("BB20")
    if not isinstance(raw_bb, Mapping):
        return None

    middle = _finite_float(raw_bb.get("middle"))
    upper1 = _finite_float(raw_bb.get("upper1"))
    lower1 = _finite_float(raw_bb.get("lower1"))
    upper2 = _finite_float(raw_bb.get("upper2"))
    lower2 = _finite_float(raw_bb.get("lower2"))
    upper3 = _finite_float(raw_bb.get("upper3"))
    lower3 = _finite_float(raw_bb.get("lower3"))
    if None in (middle, upper1, lower1, upper2, lower2, upper3, lower3):
        return None

    return {
        "date": matched_ind.date.isoformat(),
        "close": _finite_float(target_bar.close),
        "middle": middle,
        "std": _finite_float(raw_bb.get("std")),
        "upper1": upper1,
        "lower1": lower1,
        "upper2": upper2,
        "lower2": lower2,
        "upper3": upper3,
        "lower3": lower3,
        "sigma_pos": _finite_float(raw_bb.get("sigma_pos")),
        "bandwidth_pct": _finite_float(raw_bb.get("bandwidth_pct")),
    }


def compute_post_recommendation(
    daily_bars: Sequence[OhlcvModel],
    as_of_date: Optional[date],
    timeframe: Literal["daily", "weekly"] = "daily",
    weekly_bars: Optional[Sequence[OhlcvModel]] = None,
) -> Optional[Dict[str, Any]]:
    """
    基準日（as_of_date）終値から最新終値までの答え合わせ成績を算出する。
    週足表示時でも基準日当日の高安が誤混入しないよう、リターン・MFE・MAE は日足ベースで計算する。
    """
    if as_of_date is None or not daily_bars:
        return None

    sorted_daily = sorted(daily_bars, key=lambda b: b.date)
    base_bar = _find_base_bar(sorted_daily, as_of_date)
    if base_bar is None or base_bar.close <= 0:
        return None

    after_daily = [b for b in sorted_daily if b.date > base_bar.date]
    if not after_daily:
        return None

    base_close = float(base_bar.close)
    latest_bar = after_daily[-1]
    latest_close = float(latest_bar.close)

    max_high = max(float(b.high) for b in after_daily)
    min_low = min(float(b.low) for b in after_daily)

    return_pct = (latest_close - base_close) / base_close * 100.0
    mfe_pct = (max_high - base_close) / base_close * 100.0
    mae_pct = (min_low - base_close) / base_close * 100.0

    if timeframe == "weekly" and weekly_bars is not None:
        base_iso = (int(base_bar.date.isocalendar().year), int(base_bar.date.isocalendar().week))
        elapsed_bars = sum(
            1
            for wb in weekly_bars
            if (int(wb.date.isocalendar().year), int(wb.date.isocalendar().week)) > base_iso
        )
        elapsed_unit = "weeks"
    else:
        elapsed_bars = len(after_daily)
        elapsed_unit = "days"

    return {
        "base_date": base_bar.date.isoformat(),
        "base_close": base_close,
        "latest_date": latest_bar.date.isoformat(),
        "latest_close": latest_close,
        "return_pct": return_pct,
        "mfe_pct": mfe_pct,
        "mae_pct": mae_pct,
        "elapsed_bars": elapsed_bars,
        "elapsed_unit": elapsed_unit,
    }


def _resolve_marker_time(
    display_bars: Sequence[OhlcvModel],
    base_bar: Optional[OhlcvModel],
    timeframe: Literal["daily", "weekly"],
) -> Optional[str]:
    if base_bar is None or not display_bars:
        return None
    if timeframe == "daily":
        return base_bar.date.isoformat()

    base_iso = (int(base_bar.date.isocalendar().year), int(base_bar.date.isocalendar().week))
    for wb in display_bars:
        wb_iso = (int(wb.date.isocalendar().year), int(wb.date.isocalendar().week))
        if wb_iso == base_iso:
            return wb.date.isoformat()
    eligible = [wb for wb in display_bars if wb.date <= base_bar.date]
    return eligible[-1].date.isoformat() if eligible else None


def _format_chart_indicators(
    bars: Sequence[OhlcvModel], indicator_sets: Sequence[IndicatorSetModel]
) -> Dict[str, Any]:
    sma5: List[Dict[str, Any]] = []
    sma25: List[Dict[str, Any]] = []
    sma75: List[Dict[str, Any]] = []
    sma200: List[Dict[str, Any]] = []
    rsi14: List[Dict[str, Any]] = []

    bb_keys = ("upper3", "upper2", "upper1", "middle", "lower1", "lower2", "lower3")
    bb20: Dict[str, List[Dict[str, Any]]] = {k: [] for k in bb_keys}
    macd: Dict[str, List[Dict[str, Any]]] = {"macd": [], "signal": [], "histogram": []}

    for bar, ind_set in zip(bars, indicator_sets):
        t = bar.date.isoformat()
        inds = ind_set.indicators

        for key, target_list in (
            ("SMA5", sma5),
            ("SMA25", sma25),
            ("SMA75", sma75),
            ("SMA200", sma200),
            ("RSI14", rsi14),
        ):
            v = _finite_float(inds.get(key))
            if v is not None:
                target_list.append({"time": t, "value": v})

        raw_bb = inds.get("BB20")
        if isinstance(raw_bb, Mapping):
            for bk in bb_keys:
                bv = _finite_float(raw_bb.get(bk))
                if bv is not None:
                    bb20[bk].append({"time": t, "value": bv})

        raw_macd = inds.get("MACD")
        if isinstance(raw_macd, Mapping):
            for mk in ("macd", "signal", "histogram"):
                mv = _finite_float(raw_macd.get(mk))
                if mv is not None:
                    macd[mk].append({"time": t, "value": mv})

    return {
        "sma5": sma5,
        "sma25": sma25,
        "sma75": sma75,
        "sma200": sma200,
        "bb20": bb20,
        "rsi14": rsi14,
        "macd": macd,
    }


def build_chart_payload(
    symbol: str,
    daily_bars: Sequence[OhlcvModel],
    timeframe: Literal["daily", "weekly"] = "daily",
    as_of_date: Optional[date] = None,
    source: str = "cache",
    warning: Optional[str] = None,
    calculator: Optional[IndicatorCalculator] = None,
) -> Dict[str, Any]:
    """
    指定銘柄の日足バーから、IndicatorCalculator（キャッシュ無効）を用いて
    日足/週足チャート・全テクニカル指標・as_of_bb20・答え合わせ指標のレスポンス JSON を構築する。
    """
    calc = calculator if calculator is not None else create_viewer_indicator_calculator()
    sorted_daily = sorted(daily_bars, key=lambda b: b.date)

    # 先読み遮断しつつ as_of_date 時点の BB20 を日足から算出（全バー算出も各日窓計算のため等価だが、
    # 念のため明示的に as_of_date 以前スライス境界に注意して参照する）
    daily_indicators = calc.calculate_indicators(
        sorted_daily, use_cache=False, write_cache=False
    )

    if timeframe == "weekly":
        display_bars = resample_to_weekly(sorted_daily)
        display_indicators = calc.calculate_indicators(
            display_bars, use_cache=False, write_cache=False
        )
    else:
        display_bars = sorted_daily
        display_indicators = daily_indicators

    base_bar = _find_base_bar(sorted_daily, as_of_date) if as_of_date is not None else None
    as_of_bb20 = extract_as_of_bb20(sorted_daily, daily_indicators, as_of_date)
    post_rec = compute_post_recommendation(
        sorted_daily,
        as_of_date=as_of_date,
        timeframe=timeframe,
        weekly_bars=display_bars if timeframe == "weekly" else None,
    )
    as_of_marker_time = _resolve_marker_time(display_bars, base_bar, timeframe)

    bars_json = [
        {
            "time": b.date.isoformat(),
            "open": float(b.open),
            "high": float(b.high),
            "low": float(b.low),
            "close": float(b.close),
            "volume": int(b.volume),
        }
        for b in display_bars
    ]

    return {
        "symbol": symbol,
        "timeframe": timeframe,
        "as_of_date": as_of_date.isoformat() if as_of_date is not None else None,
        "as_of_marker_time": as_of_marker_time,
        "last_bar_date": display_bars[-1].date.isoformat() if display_bars else None,
        "source": source,
        "warning": warning,
        "bars": bars_json,
        "indicators": _format_chart_indicators(display_bars, display_indicators),
        "as_of_bb20": as_of_bb20,
        "post_recommendation": post_rec,
    }
