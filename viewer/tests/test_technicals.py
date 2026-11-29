"""viewer/backend/technicals.py の単体テスト"""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any, List

import pytest

from src.indicator_calculator.calculator import IndicatorCalculator
from src.model.data_models import OhlcvModel
from viewer.backend.technicals import (
    build_chart_payload,
    compute_post_recommendation,
    create_viewer_indicator_calculator,
    resample_to_weekly,
)


def _make_daily_bars(symbol: str = "7203.T", n_bars: int = 80) -> List[OhlcvModel]:
    bars: List[OhlcvModel] = []
    cur = date(2026, 6, 1)
    idx = 0
    while len(bars) < n_bars:
        if cur.weekday() < 5:
            c = 2000.0 + idx * 8.0 + ((idx % 5) - 2) * 5.0
            bars.append(
                OhlcvModel(
                    symbol=symbol,
                    date=cur,
                    open=c - 6.0,
                    high=c + 15.0,
                    low=c - 15.0,
                    close=c,
                    volume=500_000 + idx * 5_000,
                )
            )
            idx += 1
        cur += timedelta(days=1)
    return bars


class _ForbiddenStorage:
    def load_json(self, *_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("viewer から data/ キャッシュ読込は禁止です")

    def save_json(self, *_args: Any, **_kwargs: Any) -> None:
        raise AssertionError("viewer から data/ キャッシュ保存は禁止です")


def test_indicator_calculator_unidirectional_no_cache_and_exact_match() -> None:
    """IndicatorCalculator をキャッシュ無効で呼び出し、全指標が直接計算と完全一致すること。"""
    bars = _make_daily_bars(n_bars=85)
    calc = IndicatorCalculator(storage=_ForbiddenStorage())  # type: ignore[arg-type]

    calls: List[tuple[bool, bool]] = []
    orig_fn = calc.calculate_indicators

    def spy_calc(ohlcv_data: List[OhlcvModel], use_cache: bool = True, **kwargs: Any):
        calls.append((use_cache, bool(kwargs.get("write_cache", True))))
        return orig_fn(ohlcv_data, use_cache=use_cache, **kwargs)

    calc.calculate_indicators = spy_calc  # type: ignore[method-assign]

    as_of = bars[50].date
    payload_daily = build_chart_payload(
        "7203.T",
        bars,
        timeframe="daily",
        as_of_date=as_of,
        calculator=calc,
    )
    assert calls == [(False, False)]

    # 直接呼び出しと比較
    direct_daily = orig_fn(bars, use_cache=False, write_cache=False)
    assert payload_daily["indicators"]["sma5"][-1]["value"] == pytest.approx(
        direct_daily[-1].indicators["SMA5"]
    )
    assert payload_daily["indicators"]["bb20"]["upper2"][-1]["value"] == pytest.approx(
        direct_daily[-1].indicators["BB20"]["upper2"]
    )
    assert payload_daily["indicators"]["rsi14"][-1]["value"] == pytest.approx(
        direct_daily[-1].indicators["RSI14"]
    )
    assert payload_daily["indicators"]["macd"]["macd"][-1]["value"] == pytest.approx(
        direct_daily[-1].indicators["MACD"]["macd"]
    )

    # 週足も IndicatorCalculator(use_cache=False, write_cache=False) を用いること
    calls.clear()
    payload_weekly = build_chart_payload(
        "7203.T",
        bars,
        timeframe="weekly",
        as_of_date=as_of,
        calculator=calc,
    )
    assert calls == [(False, False), (False, False)]
    assert len(payload_weekly["bars"]) < len(payload_daily["bars"])


def test_resample_to_weekly_aggregates_correctly() -> None:
    """日足5営業日が1本の週足OHLCVへ正しく集約されること。"""
    mon = date(2026, 11, 9)
    daily = [
        OhlcvModel(symbol="7203.T", date=mon, open=100, high=110, low=95, close=105, volume=1000),
        OhlcvModel(symbol="7203.T", date=mon + timedelta(days=1), open=105, high=125, low=102, close=120, volume=1500),
        OhlcvModel(symbol="7203.T", date=mon + timedelta(days=4), open=119, high=121, low=90, close=115, volume=2000),
    ]
    weekly = resample_to_weekly(daily)
    assert len(weekly) == 1
    w = weekly[0]
    assert w.date == mon + timedelta(days=4)
    assert w.open == 100
    assert w.high == 125
    assert w.low == 90
    assert w.close == 115
    assert w.volume == 4500


def test_as_of_bb20_prevents_lookahead_bias() -> None:
    """as_of_date より後の未来バーを追加・改変しても as_of_bb20 が完全に不変であること。"""
    base_bars = _make_daily_bars(n_bars=40)
    as_of = base_bars[30].date
    calc = create_viewer_indicator_calculator()

    payload_past_only = build_chart_payload(
        "7203.T",
        base_bars[:31],
        timeframe="daily",
        as_of_date=as_of,
        calculator=calc,
    )

    future_spiked = list(base_bars[:31])
    for idx, bar in enumerate(base_bars[31:], start=1):
        future_spiked.append(
            OhlcvModel(
                symbol=bar.symbol,
                date=bar.date,
                open=bar.open * 2.5,
                high=bar.high * 2.5,
                low=bar.low * 2.5,
                close=bar.close * 2.5 + idx * 500.0,
                volume=bar.volume * 10,
            )
        )

    payload_with_future = build_chart_payload(
        "7203.T",
        future_spiked,
        timeframe="daily",
        as_of_date=as_of,
        calculator=calc,
    )

    assert payload_past_only["as_of_bb20"] is not None
    assert payload_with_future["as_of_bb20"] == payload_past_only["as_of_bb20"]


def test_post_recommendation_metrics_and_holiday_fallback() -> None:
    """基準日以降の騰落率・MFE・MAE・休場日フォールバック・週足当日の非混入を検証する。"""
    # 基準週: 月(2026-11-02)に暴騰暴落、金(2026-11-06)が基準日、次週水(2026-11-11)と木(2026-11-12)が検証期間
    bars = [
        OhlcvModel(symbol="7203.T", date=date(2026, 11, 2), open=900, high=2000, low=500, close=950, volume=100),
        OhlcvModel(symbol="7203.T", date=date(2026, 11, 6), open=980, high=1020, low=970, close=1000, volume=100),
        OhlcvModel(symbol="7203.T", date=date(2026, 11, 11), open=1010, high=1150, low=960, close=1100, volume=100),
        OhlcvModel(symbol="7203.T", date=date(2026, 11, 12), open=1100, high=1120, low=920, close=1050, volume=100),
    ]
    # 基準日 2026-11-07 (土曜・休場) -> 直前営業日 2026-11-06 (終値 1000) が基準
    weekly = resample_to_weekly(bars)
    post_daily = compute_post_recommendation(bars, as_of_date=date(2026, 11, 7), timeframe="daily")
    post_weekly = compute_post_recommendation(
        bars, as_of_date=date(2026, 11, 7), timeframe="weekly", weekly_bars=weekly
    )

    assert post_daily is not None
    assert post_daily["base_date"] == "2026-11-06"
    assert post_daily["base_close"] == pytest.approx(1000.0)
    assert post_daily["latest_date"] == "2026-11-12"
    assert post_daily["latest_close"] == pytest.approx(1050.0)
    assert post_daily["return_pct"] == pytest.approx(5.0)
    # 11-02 の high=2000 / low=500 は基準日前なので混入しない
    assert post_daily["mfe_pct"] == pytest.approx(15.0)
    assert post_daily["mae_pct"] == pytest.approx(-8.0)
    assert post_daily["elapsed_bars"] == 2
    assert post_daily["elapsed_unit"] == "days"

    assert post_weekly is not None
    assert post_weekly["return_pct"] == pytest.approx(5.0)
    assert post_weekly["mfe_pct"] == pytest.approx(15.0)
    assert post_weekly["mae_pct"] == pytest.approx(-8.0)
    assert post_weekly["elapsed_bars"] == 1
    assert post_weekly["elapsed_unit"] == "weeks"

    # 基準日以降のバーが存在しない場合は None
    assert compute_post_recommendation(bars, as_of_date=date(2026, 11, 12), timeframe="daily") is None


def test_short_series_under_20_bars_handles_bb20_safely() -> None:
    """日足20本未満でも例外を送出せず as_of_bb20=None・bb20系列空で返却すること。"""
    short_bars = _make_daily_bars(n_bars=15)
    calc = create_viewer_indicator_calculator()
    payload = build_chart_payload(
        "7203.T",
        short_bars,
        timeframe="daily",
        as_of_date=short_bars[-1].date,
        calculator=calc,
    )
    assert len(payload["bars"]) == 15
    assert payload["as_of_bb20"] is None
    assert payload["indicators"]["bb20"]["middle"] == []
    assert payload["indicators"]["bb20"]["upper2"] == []
