import json
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from unittest.mock import MagicMock

import requests

from src.indicator_calculator.calculator import IndicatorCalculator
from src.model.data_models import (
    AnalysisResultModel,
    BenchmarkMetricsModel,
    FinancialModel,
    IndicatorSetModel,
    MarketContextModel,
    OhlcvModel,
    SectorMetricsModel,
    SymbolMarketMetricsModel,
)
from src.presentation.gemini_brief import (
    GoogleDriveBriefDelivery,
    GoogleDriveDeliveryError,
    LocalCopyBriefDelivery,
    _build_multipart_related_body,
    _escape_drive_query_literal,
    build_gemini_stock_brief_data,
    compute_position_sizing_4tier,
    compute_recent_swing_levels,
    compute_volume_poc,
    export_gemini_brief,
    normalize_symbol,
    render_gemini_brief_markdown,
)
from src.presentation.presenter import Presenter


def _make_ohlcv_series(
    symbol: str,
    start_date: date,
    count: int,
    base_close: float = 1000.0,
) -> list[OhlcvModel]:
    bars: list[OhlcvModel] = []
    for i in range(count):
        d = start_date + timedelta(days=i)
        c = base_close + i * 5.0
        bars.append(
            OhlcvModel(
                symbol=symbol,
                date=d,
                open=c - 5.0,
                high=c + 15.0,
                low=c - 15.0,
                close=c,
                volume=100_000 + i * 1_000,
            )
        )
    return bars


class TestGeminiBrief(unittest.TestCase):
    def test_normalize_symbol(self):
        self.assertEqual(normalize_symbol("7203"), "7203.T")
        self.assertEqual(normalize_symbol("7203.t"), "7203.T")
        self.assertEqual(normalize_symbol(" 1306.T "), "1306.T")

    def test_compute_recent_swing_levels_prevents_lookahead_at_edge(self):
        """右端 pivot_window 本が未確定のバーはスイング高値・安値として確定させない"""
        base = date(2026, 1, 1)
        highs = [100, 105, 110, 120, 112, 108, 104, 103, 102, 130]
        lows = [95, 98, 92, 99, 101, 90, 96, 97, 98, 80]
        bars = [
            OhlcvModel(
                symbol="7203.T",
                date=base + timedelta(days=i),
                open=100.0,
                high=float(highs[i]),
                low=float(lows[i]),
                close=100.0,
                volume=100_000,
            )
            for i in range(len(highs))
        ]
        sh, sh_d, sl, sl_d = compute_recent_swing_levels(
            bars, lookback_bars=20, pivot_window=2
        )
        # index=9 (high=130, low=80) は右側2本がないため未確定。index=3 (120) と index=5 (90) が選ばれる
        self.assertEqual(sh, 120.0)
        self.assertEqual(sh_d, base + timedelta(days=3))
        self.assertEqual(sl, 90.0)
        self.assertEqual(sl_d, base + timedelta(days=5))

    def test_compute_volume_poc(self):
        """出来高が集中した価格帯の中心が POC として返る"""
        base = date(2026, 1, 1)
        bars = [
            OhlcvModel(symbol="7203.T", date=base, open=1000, high=1020, low=980, close=1000, volume=10_000),
            OhlcvModel(symbol="7203.T", date=base + timedelta(days=1), open=1200, high=1220, low=1180, close=1200, volume=500_000),
            OhlcvModel(symbol="7203.T", date=base + timedelta(days=2), open=1400, high=1420, low=1380, close=1400, volume=20_000),
        ]
        poc = compute_volume_poc(bars, lookback_bars=60, bins=10)
        self.assertIsNotNone(poc)
        self.assertGreater(poc, 1150.0)
        self.assertLess(poc, 1250.0)

    def test_build_gemini_stock_brief_data_as_of_date_isolation(self):
        """未来バーが混入していても as_of_date 以前のバーのみ参照して指標・15日OHLCVを構築する"""
        as_of = date(2026, 8, 28)
        # 210日分 + 未来5日分
        bars = _make_ohlcv_series("7203.T", as_of - timedelta(days=209), 215, base_close=2000.0)
        # 未来バーの終値を極端な値にする
        for future_bar in bars[-5:]:
            future_bar.close = 99999.0
            future_bar.high = 99999.0

        as_of_bar = [b for b in bars if b.date == as_of][0]
        res = AnalysisResultModel(
            rank=1,
            symbol="7203.T",
            company_name="トヨタ自動車",
            market="プライム",
            sector="輸送用機器",
            date=as_of,
            total_score=78.5,
            strategy_type="pullback",
            sub_scores={
                "pullback_strategy_score": 78.5,
                "breakout_strategy_score": 60.0,
                "trend_env_score": 72.0,
            },
            key_levels={"close": as_of_bar.close},
            reasons=["25日線押し目"],
        )
        fin = FinancialModel(
            symbol="7203.T",
            fiscal_date=date(2026, 3, 31),
            per=11.5,
            pbr=1.05,
            roe=12.4,
            revenue_growth=8.2,
            free_cash_flow=500_000_000_000.0,
            total_payout_ratio=45.0,
            consecutive_dividend_increase_years=4,
        )
        ctx = MarketContextModel(
            as_of_date=as_of,
            is_active=True,
            universe_size=100,
            valid_sma25_count=100,
            above_sma25_count=65,
            breadth_ratio=0.65,
            regime="bullish",
            symbol_metrics={
                "7203.T": SymbolMarketMetricsModel(
                    symbol="7203.T",
                    rs_percentile=82.0,
                    sector_momentum_score=74.0,
                    relative_valuation_z=0.45,
                )
            },
        )

        brief = build_gemini_stock_brief_data(
            result=res,
            ohlcv_list=bars,
            financial_data=fin,
            market_context=ctx,
            as_of_date=as_of,
        )
        self.assertFalse(brief.data_missing)
        self.assertAlmostEqual(brief.unit_capital, as_of_bar.close * 100.0)
        self.assertAlmostEqual(brief.gap_up_limit_price, as_of_bar.close * 1.03)
        self.assertEqual(len(brief.recent_ohlcv), 15)
        self.assertEqual(brief.recent_ohlcv[-1].date, as_of)
        self.assertNotEqual(brief.recent_ohlcv[-1].close, 99999.0)
        self.assertEqual([m.period for m in brief.ma_metrics], [5, 25, 75, 200])
        self.assertTrue(all(m.value is not None for m in brief.ma_metrics))
        self.assertEqual(brief.rs_percentile, 82.0)

    def test_render_and_export_gemini_brief_with_copy_fallback(self):
        """ブリーフレンダリング・latest出力・同期先コピー・未マウント警告フォールバックを検証する"""
        as_of = date(2026, 8, 28)
        bars = _make_ohlcv_series("6758.T", as_of - timedelta(days=69), 70, base_close=3000.0)
        watch_bars = _make_ohlcv_series("9984.T", as_of - timedelta(days=69), 70, base_close=4000.0)

        cand_res = AnalysisResultModel(
            rank=1,
            symbol="6758.T",
            company_name="ソニーG",
            market="プライム",
            sector="電気機器",
            date=as_of,
            total_score=80.0,
            strategy_type="breakout",
            key_levels={"close": bars[-1].close},
        )
        watch_res = AnalysisResultModel(
            rank=0,
            symbol="9984.T",
            company_name="ソフトバンクG",
            market="プライム",
            sector="情報・通信業",
            date=as_of,
            total_score=55.0,
            strategy_type="watch",
            key_levels={"close": watch_bars[-1].close},
        )
        ctx = MarketContextModel(
            as_of_date=as_of,
            is_active=True,
            universe_size=50,
            valid_sma25_count=50,
            above_sma25_count=32,
            breadth_ratio=0.64,
            regime="bullish",
            benchmark=BenchmarkMetricsModel(
                symbol="1306.T",
                close=2800.0,
                sma25=2750.0,
                sma75=2700.0,
                above_sma25=True,
                above_sma75=True,
                return_20d=3.5,
                return_60d=6.2,
                return_120d=-1.4,
            ),
            sector_metrics={
                "電気機器": SectorMetricsModel(
                    sector_33="電気機器",
                    member_count=10,
                    is_sufficient=True,
                    avg_return_20d=5.0,
                    above_sma25_ratio=0.80,
                    sector_momentum_score=85.0,
                ),
                "海運業": SectorMetricsModel(
                    sector_33="海運業",
                    member_count=6,
                    is_sufficient=True,
                    avg_return_20d=-3.0,
                    above_sma25_ratio=0.20,
                    sector_momentum_score=20.0,
                ),
            },
        )

        cand_brief = build_gemini_stock_brief_data(cand_res, bars, market_context=ctx, as_of_date=as_of)
        watch_brief = build_gemini_stock_brief_data(
            watch_res, watch_bars, market_context=ctx, as_of_date=as_of, is_watch_symbol=True
        )

        md = render_gemini_brief_markdown(
            candidate_items=[cand_brief],
            watch_items=[watch_brief],
            as_of_date=as_of,
            market_context=ctx,
            metadata={"processed_symbols_count": 50, "filtered_count": 5},
        )
        self.assertIn("1306.T", md)
        self.assertIn("20d=+3.50%, 60d=+6.20%, 120d=-1.40%", md)
        self.assertIn("電気機器", md)
        self.assertIn("+5.00%", md)
        self.assertIn("海運業", md)
        self.assertIn("-3.00%", md)
        self.assertIn("6758.T", md)
        self.assertIn("9984.T", md)
        self.assertIn("直近15営業日 OHLCV", md)

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "output"
            copy_dir = Path(tmpdir) / "gdrive_sync"
            copy_dir.mkdir(parents=True, exist_ok=True)

            presenter = Presenter()
            paths = presenter.export_gemini_brief(
                candidate_items=[cand_brief],
                watch_items=[watch_brief],
                output_dir=out_dir,
                as_of_date=as_of,
                market_context=ctx,
                copy_dir=copy_dir,
            )
            self.assertTrue((out_dir / "gemini_brief_2026-08-28.md").exists())
            self.assertTrue((out_dir / "gemini_brief_latest.md").exists())
            self.assertTrue((copy_dir / "gemini_brief_2026-08-28.md").exists())
            self.assertTrue((copy_dir / "gemini_brief_latest.md").exists())
            self.assertIn("gemini_copy", paths)

            # 存在しない親ディレクトリ（未マウント想定）でもローカル出力は成功する
            unmounted = Path(tmpdir) / "nonexistent_mount" / "sub"
            fallback_paths = export_gemini_brief(
                md,
                output_dir=out_dir,
                as_of_date=as_of,
                deliveries=[LocalCopyBriefDelivery(unmounted)],
            )
            self.assertTrue(fallback_paths["gemini"].exists())
            self.assertNotIn("gemini_copy", fallback_paths)
            self.assertFalse(unmounted.exists())

    def test_edge_cases_and_delivery_exception_isolation(self):
        """breadth_ratio=None・空OHLCV・短期データ・indicator_sets指定・配信例外隔離を検証する"""
        as_of = date(2026, 8, 28)

        # lookback_bars <= 0 ガード
        bars_short = _make_ohlcv_series("7203.T", as_of - timedelta(days=4), 5, base_close=1000.0)
        self.assertEqual(compute_recent_swing_levels(bars_short, lookback_bars=0), (None, None, None, None))
        self.assertIsNone(compute_volume_poc(bars_short, lookback_bars=0))

        # 空 OHLCV -> data_missing=True
        empty_res = AnalysisResultModel(
            rank=1,
            symbol="7203.T",
            company_name="トヨタ",
            date=as_of,
            total_score=0.0,
            strategy_type="watch",
        )
        empty_brief = build_gemini_stock_brief_data(empty_res, [], as_of_date=as_of)
        self.assertTrue(empty_brief.data_missing)

        # 5日短期データ + indicator_sets 明示指定 + consecutive_dividend_increase_years=None
        inds = [
            IndicatorSetModel(
                symbol="7203.T",
                date=b.date,
                indicators={"SMA5": 1005.0, "ATR14": 25.0},
            )
            for b in bars_short
        ]
        short_res = AnalysisResultModel(
            rank=1,
            symbol="7203.T",
            company_name="トヨタ",
            date=as_of,
            total_score=70.0,
            strategy_type="pullback",
            key_levels={"close": bars_short[-1].close},
            financial_summary={"consecutive_dividend_increase_years": None},
        )
        short_brief = build_gemini_stock_brief_data(
            short_res, bars_short, indicator_sets=inds, as_of_date=as_of
        )
        self.assertFalse(short_brief.data_missing)
        self.assertEqual(short_brief.atr14, 25.0)
        self.assertEqual(len(short_brief.recent_ohlcv), 5)

        # breadth_ratio=None の MarketContext レンダリング
        ctx_none_breadth = MarketContextModel(
            as_of_date=as_of,
            is_active=True,
            universe_size=25,
            valid_sma25_count=10,
            above_sma25_count=5,
            breadth_ratio=None,
            regime="neutral",
        )
        md = render_gemini_brief_markdown(
            candidate_items=[short_brief, empty_brief],
            watch_items=[],
            as_of_date=as_of,
            market_context=ctx_none_breadth,
        )
        self.assertIn("Breadth (close > SMA25)**: N/A", md)
        self.assertIn("連続増配 `N/A`", md)
        self.assertNotIn("None年", md)

        # 配信バックエンドが例外を投げてもローカル出力は成功する
        class _BrokenDelivery:
            def deliver(self, files, as_of_date):
                raise RuntimeError("upload error")

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "output"
            exported = export_gemini_brief(
                md,
                output_dir=out_dir,
                as_of_date=as_of,
                deliveries=[_BrokenDelivery()],
            )
            self.assertTrue(exported["gemini"].exists())
            self.assertTrue(exported["gemini_latest"].exists())

    def test_bollinger_bands_from_indicator_sets_and_fallback(self):
        """indicator_sets 参照・フォールバック算出の一致と推奨/監視双方への出力を検証する"""
        as_of = date(2026, 8, 28)
        bars = _make_ohlcv_series("7203.T", as_of - timedelta(days=29), 30, base_close=2000.0)
        watch_bars = _make_ohlcv_series("9984.T", as_of - timedelta(days=29), 30, base_close=3000.0)

        calc = IndicatorCalculator()
        ind_sets = calc.calculate_indicators(bars, use_cache=False)

        cand_res = AnalysisResultModel(
            rank=1,
            symbol="7203.T",
            company_name="トヨタ自動車",
            market="プライム",
            sector="輸送用機器",
            date=as_of,
            total_score=80.0,
            strategy_type="pullback",
            key_levels={"close": bars[-1].close},
        )
        watch_res = AnalysisResultModel(
            rank=0,
            symbol="9984.T",
            company_name="ソフトバンクG",
            market="プライム",
            sector="情報・通信業",
            date=as_of,
            total_score=60.0,
            strategy_type="watch",
            key_levels={"close": watch_bars[-1].close},
        )

        brief_from_ind = build_gemini_stock_brief_data(
            cand_res, bars, indicator_sets=ind_sets, as_of_date=as_of
        )
        brief_fallback = build_gemini_stock_brief_data(
            cand_res, bars, indicator_sets=None, as_of_date=as_of
        )
        self.assertIsNotNone(brief_from_ind.bb20)
        self.assertIsNotNone(brief_fallback.bb20)
        self.assertAlmostEqual(brief_from_ind.bb20.middle, brief_fallback.bb20.middle, places=10)
        self.assertAlmostEqual(brief_from_ind.bb20.upper2, brief_fallback.bb20.upper2, places=10)
        self.assertAlmostEqual(brief_from_ind.bb20.lower2, brief_fallback.bb20.lower2, places=10)
        self.assertAlmostEqual(brief_from_ind.bb20.sigma_pos, brief_fallback.bb20.sigma_pos, places=10)
        self.assertAlmostEqual(
            brief_from_ind.bb20.bandwidth_pct, brief_fallback.bb20.bandwidth_pct, places=10
        )

        # indicator_sets に明示 BB20 が渡された場合は再計算せず優先参照する
        custom_inds = [
            IndicatorSetModel(
                symbol="7203.T",
                date=b.date,
                indicators={
                    "BB20": {
                        "middle": 2140.0,
                        "std": 60.0,
                        "upper1": 2200.0,
                        "lower1": 2080.0,
                        "upper2": 2260.0,
                        "lower2": 2020.0,
                        "upper3": 2320.0,
                        "lower3": 1960.0,
                        "sigma_pos": 1.07,
                        "bandwidth_pct": 11.21,
                    }
                },
            )
            for b in bars
        ]
        brief_custom = build_gemini_stock_brief_data(
            cand_res, bars, indicator_sets=custom_inds, as_of_date=as_of
        )
        self.assertEqual(brief_custom.bb20.middle, 2140.0)
        self.assertEqual(brief_custom.bb20.sigma_pos, 1.07)

        watch_brief = build_gemini_stock_brief_data(
            watch_res, watch_bars, as_of_date=as_of, is_watch_symbol=True
        )
        md = render_gemini_brief_markdown(
            candidate_items=[brief_custom],
            watch_items=[watch_brief],
            as_of_date=as_of,
        )
        self.assertEqual(md.count("- **ボリンジャーバンド(20日)**:"), 2)
        self.assertIn(
            "- **ボリンジャーバンド(20日)**: 中心 `2,140円` | ±1σ `2,080円 〜 2,200円` | "
            "±2σ `2,020円 〜 2,260円` | ±3σ `1,960円 〜 2,320円` | "
            "現在位置 `+1.07σ` | バンド幅(±2σ) `11.21%`",
            md,
        )
        lines = md.splitlines()
        struct_indices = [i for i, ln in enumerate(lines) if ln.startswith("- **構造節目**:")]
        self.assertEqual(len(struct_indices), 2)
        for idx in struct_indices:
            self.assertTrue(lines[idx + 1].startswith("- **ボリンジャーバンド(20日)**:"))

    def test_bollinger_bands_as_of_date_isolation(self):
        """未来バー・未来 IndicatorSetModel が混入しても as_of_date 以前の値のみ使う"""
        as_of = date(2026, 8, 28)
        bars = _make_ohlcv_series("7203.T", as_of - timedelta(days=29), 35, base_close=2000.0)
        for fb in bars[-5:]:
            fb.close = 99999.0
            fb.high = 99999.0

        res = AnalysisResultModel(
            rank=1,
            symbol="7203.T",
            company_name="トヨタ自動車",
            date=as_of,
            total_score=75.0,
            strategy_type="pullback",
            key_levels={"close": [b for b in bars if b.date == as_of][0].close},
        )

        # 未来日を含む indicator_sets（as_of 時点は既知値、未来日は汚染値）
        eligible = [b for b in bars if b.date <= as_of]
        inds = IndicatorCalculator().calculate_indicators(eligible, use_cache=False)
        for fb in bars[-5:]:
            inds.append(
                IndicatorSetModel(
                    symbol="7203.T",
                    date=fb.date,
                    indicators={
                        "BB20": {
                            "middle": 99999.0,
                            "std": 100.0,
                            "upper1": 100099.0,
                            "lower1": 99899.0,
                            "upper2": 100199.0,
                            "lower2": 99799.0,
                            "upper3": 100299.0,
                            "lower3": 99699.0,
                            "sigma_pos": 9.99,
                            "bandwidth_pct": 50.0,
                        }
                    },
                )
            )

        brief_with_ind = build_gemini_stock_brief_data(
            res, bars, indicator_sets=inds, as_of_date=as_of
        )
        brief_no_ind = build_gemini_stock_brief_data(
            res, bars, indicator_sets=None, as_of_date=as_of
        )
        self.assertLess(brief_with_ind.bb20.middle, 3000.0)
        self.assertLess(brief_no_ind.bb20.middle, 3000.0)
        self.assertAlmostEqual(brief_with_ind.bb20.middle, brief_no_ind.bb20.middle, places=10)

    def test_bollinger_bands_edge_cases_short_and_zero_variance(self):
        """20本未満データ・ゼロ分散時の安全な N/A / 0.00% ハンドリングを検証する"""
        as_of = date(2026, 8, 28)

        # 19本データ -> bb20 is None -> 全 N/A 行
        bars_19 = _make_ohlcv_series("7203.T", as_of - timedelta(days=18), 19, base_close=1500.0)
        res_19 = AnalysisResultModel(
            rank=1,
            symbol="7203.T",
            company_name="短期銘柄",
            date=as_of,
            total_score=65.0,
            strategy_type="watch",
            key_levels={"close": bars_19[-1].close},
        )
        brief_19 = build_gemini_stock_brief_data(res_19, bars_19, as_of_date=as_of)
        self.assertIsNone(brief_19.bb20)

        # 25本・終値同一 -> sigma_pos=None, bandwidth_pct=0.0
        flat_bars = [
            OhlcvModel(
                symbol="8306.T",
                date=as_of - timedelta(days=24 - i),
                open=1000.0,
                high=1005.0,
                low=995.0,
                close=1000.0,
                volume=100_000,
            )
            for i in range(25)
        ]
        res_flat = AnalysisResultModel(
            rank=2,
            symbol="8306.T",
            company_name="横ばい銘柄",
            date=as_of,
            total_score=60.0,
            strategy_type="watch",
            key_levels={"close": 1000.0},
        )
        brief_flat = build_gemini_stock_brief_data(res_flat, flat_bars, as_of_date=as_of)
        self.assertIsNotNone(brief_flat.bb20)
        self.assertEqual(brief_flat.bb20.middle, 1000.0)
        self.assertIsNone(brief_flat.bb20.sigma_pos)
        self.assertEqual(brief_flat.bb20.bandwidth_pct, 0.0)

        md = render_gemini_brief_markdown(
            candidate_items=[brief_19, brief_flat],
            watch_items=[],
            as_of_date=as_of,
        )
        self.assertIn(
            "- **ボリンジャーバンド(20日)**: 中心 `N/A` | ±1σ `N/A 〜 N/A` | "
            "±2σ `N/A 〜 N/A` | ±3σ `N/A 〜 N/A` | 現在位置 `N/A` | バンド幅(±2σ) `N/A`",
            md,
        )
        self.assertIn(
            "- **ボリンジャーバンド(20日)**: 中心 `1,000円` | ±1σ `1,000円 〜 1,000円` | "
            "±2σ `1,000円 〜 1,000円` | ±3σ `1,000円 〜 1,000円` | 現在位置 `N/A` | バンド幅(±2σ) `0.00%`",
            md,
        )

        # indicator_sets 内の BB20 に NaN / inf / bool 等が混入しても安全に除外してフォールバック算出する
        corrupt_inds = [
            IndicatorSetModel(
                symbol="7203.T",
                date=b.date,
                indicators={
                    "BB20": {
                        "middle": True,
                        "upper1": float("nan"),
                        "lower1": float("inf"),
                        "upper2": 1100.0,
                        "lower2": 900.0,
                        "upper3": 1200.0,
                        "lower3": 800.0,
                    }
                },
            )
            for b in flat_bars
        ]
        brief_corrupt_ind = build_gemini_stock_brief_data(
            res_flat, flat_bars, indicator_sets=corrupt_inds, as_of_date=as_of
        )
        self.assertIsNotNone(brief_corrupt_ind.bb20)
        self.assertEqual(brief_corrupt_ind.bb20.middle, 1000.0)
        self.assertIsNone(brief_corrupt_ind.bb20.sigma_pos)

        # data_missing=True の銘柄ブロックにはボリンジャーバンド行を出力しない
        missing_res = AnalysisResultModel(
            rank=3,
            symbol="9999.T",
            company_name="欠損銘柄",
            date=as_of,
            total_score=0.0,
            strategy_type="watch",
        )
        missing_brief = build_gemini_stock_brief_data(missing_res, [], as_of_date=as_of)
        md_missing = render_gemini_brief_markdown(
            candidate_items=[missing_brief],
            watch_items=[],
            as_of_date=as_of,
        )
        self.assertNotIn("ボリンジャーバンド(20日)", md_missing)


def _make_mock_response(
    status_code: int = 200,
    json_data: Optional[Dict[str, Any]] = None,
    json_error: Optional[Exception] = None,
    reason: str = "OK",
) -> MagicMock:
    resp = MagicMock()
    resp.status_code = status_code
    resp.reason = reason
    if json_error is not None:
        resp.json.side_effect = json_error
    else:
        resp.json.return_value = json_data if json_data is not None else {}
    return resp


def _parse_multipart_related(
    content_type_header: str, body: bytes
) -> Tuple[Dict[str, Any], str, bytes]:
    prefix = "multipart/related; boundary="
    assert content_type_header.startswith(prefix), content_type_header
    boundary = content_type_header[len(prefix) :].encode("ascii")
    delimiter = b"--" + boundary
    raw_parts = body.split(delimiter)
    # 先頭(空), part1(metadata), part2(content), 末尾(--\r\n)
    part1 = raw_parts[1].lstrip(b"\r\n")
    part2 = raw_parts[2].lstrip(b"\r\n")
    _, meta_raw = part1.split(b"\r\n\r\n", 1)
    part2_headers, content_raw = part2.split(b"\r\n\r\n", 1)
    if content_raw.endswith(b"\r\n"):
        content_raw = content_raw[:-2]
    meta_json = json.loads(meta_raw.rstrip(b"\r\n").decode("utf-8"))
    return meta_json, part2_headers.decode("utf-8"), content_raw


class TestGoogleDriveBriefDelivery(unittest.TestCase):
    def test_query_escape_and_multipart_builder(self):
        """Drive クエリエスケープと multipart/related ボディ構造を検証する"""
        self.assertEqual(
            _escape_drive_query_literal("brief'2026\\test.md"),
            "brief\\'2026\\\\test.md",
        )
        body, boundary = _build_multipart_related_body(
            metadata={"name": "日本語ブリーフ.md", "parents": ["fld_1"]},
            content="テスト本文\n".encode("utf-8"),
            boundary="test_boundary_123",
        )
        meta, headers, content = _parse_multipart_related(
            f"multipart/related; boundary={boundary}", body
        )
        self.assertEqual(meta, {"name": "日本語ブリーフ.md", "parents": ["fld_1"]})
        self.assertIn("Content-Type: text/markdown; charset=utf-8", headers)
        self.assertEqual(content.decode("utf-8"), "テスト本文\n")

    def test_init_and_from_env_validation(self):
        """必須パラメータ・数値制約バリデーションとシークレット非露出、from_env 優先順位を検証する"""
        with self.assertRaises(ValueError) as ctx:
            GoogleDriveBriefDelivery(
                client_id="secret_cid",
                client_secret="   ",
                refresh_token="secret_rt_do_not_leak",
                folder_id="fld_1",
            )
        msg = str(ctx.exception)
        self.assertIn("client_secret", msg)
        self.assertNotIn("secret_cid", msg)
        self.assertNotIn("secret_rt_do_not_leak", msg)

        for bad_kwargs in (
            {"timeout": 0},
            {"timeout": True},
            {"timeout": float("nan")},
            {"timeout": float("inf")},
            {"timeout": "30"},
            {"max_retries": -1},
            {"max_retries": True},
            {"backoff_base": -0.1},
            {"backoff_base": False},
            {"backoff_base": float("nan")},
            {"backoff_base": float("inf")},
            {"backoff_base": "1"},
        ):
            with self.subTest(bad_kwargs=bad_kwargs):
                with self.assertRaises(ValueError):
                    GoogleDriveBriefDelivery(
                        client_id="cid",
                        client_secret="csec",
                        refresh_token="rt",
                        folder_id="fld",
                        **bad_kwargs,
                    )

        with self.assertRaises(ValueError) as missing_ctx:
            GoogleDriveBriefDelivery.from_env(
                environ={
                    "GOOGLE_DRIVE_CLIENT_ID": "cid",
                    "GOOGLE_DRIVE_CLIENT_SECRET": "csec",
                }
            )
        missing_msg = str(missing_ctx.exception)
        self.assertIn("GOOGLE_DRIVE_REFRESH_TOKEN", missing_msg)
        self.assertIn("GOOGLE_DRIVE_FOLDER_ID", missing_msg)
        self.assertNotIn("csec", missing_msg)

        # 引数 folder_id が環境変数より優先される
        delivery = GoogleDriveBriefDelivery.from_env(
            folder_id="override_folder",
            environ={
                "GOOGLE_DRIVE_CLIENT_ID": "cid",
                "GOOGLE_DRIVE_CLIENT_SECRET": "csec",
                "GOOGLE_DRIVE_REFRESH_TOKEN": "rt",
                "GOOGLE_DRIVE_FOLDER_ID": "env_folder",
            },
        )
        self.assertEqual(delivery.folder_id, "override_folder")

    def test_deliver_create_multiple_files_single_token(self):
        """新規作成（POST + parents あり + text/markdown）と複数ファイルでトークン取得1回を検証"""
        mock_session = MagicMock(spec=requests.Session)
        mock_session.request.side_effect = [
            _make_mock_response(200, {"access_token": "acc_tok_123"}),
            _make_mock_response(200, {"files": []}),
            _make_mock_response(200, {"id": "created_dated_id", "name": "gemini_brief_2026-08-28.md"}),
            _make_mock_response(200, {"files": []}),
            _make_mock_response(200, {"id": "created_latest_id", "name": "gemini_brief_latest.md"}),
        ]
        delivery = GoogleDriveBriefDelivery(
            client_id="cid",
            client_secret="csec",
            refresh_token="rt",
            folder_id="folder_target",
            session=mock_session,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            dated_path = Path(tmpdir) / "gemini_brief_2026-08-28.md"
            latest_path = Path(tmpdir) / "gemini_brief_latest.md"
            dated_path.write_text("# dated brief", encoding="utf-8")
            latest_path.write_text("# latest brief", encoding="utf-8")

            delivered = delivery.deliver(
                {"gemini": dated_path, "gemini_latest": latest_path},
                as_of_date=date(2026, 8, 28),
            )

        self.assertEqual(
            delivered,
            {
                "gemini": "gdrive://created_dated_id",
                "gemini_latest": "gdrive://created_latest_id",
            },
        )
        self.assertEqual(mock_session.request.call_count, 5)
        token_call = mock_session.request.call_args_list[0]
        self.assertEqual(token_call.args[0], "POST")
        self.assertEqual(token_call.args[1], "https://oauth2.googleapis.com/token")

        upload_call = mock_session.request.call_args_list[2]
        self.assertEqual(upload_call.args[0], "POST")
        self.assertEqual(upload_call.args[1], "https://www.googleapis.com/upload/drive/v3/files")
        self.assertEqual(upload_call.kwargs["headers"]["Authorization"], "Bearer acc_tok_123")
        meta, part_headers, body_bytes = _parse_multipart_related(
            upload_call.kwargs["headers"]["Content-Type"],
            upload_call.kwargs["data"],
        )
        self.assertEqual(meta["name"], "gemini_brief_2026-08-28.md")
        self.assertEqual(meta["parents"], ["folder_target"])
        self.assertEqual(meta["mimeType"], "text/markdown")
        self.assertIn("Content-Type: text/markdown; charset=utf-8", part_headers)
        self.assertEqual(body_bytes.decode("utf-8"), "# dated brief")

    def test_deliver_update_existing_excludes_parents_and_picks_latest(self):
        """同名既存（複数ヒット含む）では先頭1件へ PATCH 上書きし、メタデータに parents を含めない"""
        mock_session = MagicMock(spec=requests.Session)
        mock_session.request.side_effect = [
            _make_mock_response(200, {"access_token": "acc_tok_patch"}),
            _make_mock_response(
                200,
                {
                    "files": [
                        {"id": "newest_file_id", "name": "gemini_brief_latest.md"},
                        {"id": "older_file_id", "name": "gemini_brief_latest.md"},
                    ]
                },
            ),
            _make_mock_response(200, {"id": "newest_file_id", "name": "gemini_brief_latest.md"}),
        ]
        delivery = GoogleDriveBriefDelivery(
            client_id="cid",
            client_secret="csec",
            refresh_token="rt",
            folder_id="folder_target",
            session=mock_session,
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            latest_path = Path(tmpdir) / "gemini_brief_latest.md"
            latest_path.write_text("# updated brief", encoding="utf-8")
            delivered = delivery.deliver(
                {"gemini_latest": latest_path},
                as_of_date=date(2026, 8, 28),
            )

        self.assertEqual(delivered, {"gemini_latest": "gdrive://newest_file_id"})
        patch_call = mock_session.request.call_args_list[2]
        self.assertEqual(patch_call.args[0], "PATCH")
        self.assertEqual(
            patch_call.args[1],
            "https://www.googleapis.com/upload/drive/v3/files/newest_file_id",
        )
        meta, _, _ = _parse_multipart_related(
            patch_call.kwargs["headers"]["Content-Type"],
            patch_call.kwargs["data"],
        )
        self.assertNotIn("parents", meta)
        self.assertEqual(meta["mimeType"], "text/markdown")

    def test_deliver_retry_backoff_and_exhaustion(self):
        """429 / 503 / ConnectionError で指数バックオフリトライし、上限超過で GoogleDriveDeliveryError"""
        sleeps: List[float] = []
        mock_session = MagicMock(spec=requests.Session)
        mock_session.request.side_effect = [
            _make_mock_response(200, {"access_token": "acc_retry"}),
            requests.ConnectionError("temporary network glitch"),
            _make_mock_response(429, {"error": {"message": "rate limit"}}),
            _make_mock_response(503, {"error": {"message": "backend unavailable"}}),
            _make_mock_response(200, {"files": []}),
            _make_mock_response(200, {"id": "ok_after_retry"}),
        ]
        delivery = GoogleDriveBriefDelivery(
            client_id="cid",
            client_secret="csec",
            refresh_token="rt",
            folder_id="fld",
            max_retries=3,
            backoff_base=1.0,
            session=mock_session,
            sleep_fn=sleeps.append,
        )
        with tempfile.TemporaryDirectory() as tmpdir:
            latest_path = Path(tmpdir) / "gemini_brief_latest.md"
            latest_path.write_text("ok", encoding="utf-8")
            delivered = delivery.deliver(
                {"gemini_latest": latest_path},
                as_of_date=date(2026, 8, 28),
            )
            self.assertEqual(delivered, {"gemini_latest": "gdrive://ok_after_retry"})
            self.assertEqual(sleeps, [1.0, 2.0, 4.0])

            # リトライ上限超過ケース
            sleeps_fail: List[float] = []
            mock_fail_session = MagicMock(spec=requests.Session)
            mock_fail_session.request.side_effect = [
                _make_mock_response(503, {"error": {"message": "down"}}),
                _make_mock_response(503, {"error": {"message": "still down"}}),
                _make_mock_response(503, {"error": {"message": "always down"}}),
            ]
            delivery_fail = GoogleDriveBriefDelivery(
                client_id="cid",
                client_secret="super_secret_val",
                refresh_token="super_refresh_val",
                folder_id="fld",
                max_retries=2,
                backoff_base=0.5,
                session=mock_fail_session,
                sleep_fn=sleeps_fail.append,
            )
            with self.assertRaises(GoogleDriveDeliveryError):
                delivery_fail.deliver(
                    {"gemini_latest": latest_path},
                    as_of_date=date(2026, 8, 28),
                )
            self.assertEqual(sleeps_fail, [0.5, 1.0])
            self.assertEqual(mock_fail_session.request.call_count, 3)

    def test_deliver_non_retryable_errors_token_failures_and_missing_files(self):
        """4xx即失敗・トークン欠損停止・機密非露出・実在ファイル0件スキップを検証"""
        with tempfile.TemporaryDirectory() as tmpdir:
            latest_path = Path(tmpdir) / "gemini_brief_latest.md"
            latest_path.write_text("body", encoding="utf-8")
            missing_path = Path(tmpdir) / "does_not_exist.md"

            # 1) 実在ファイル 0 件なら通信ゼロで {}
            empty_session = MagicMock(spec=requests.Session)
            empty_delivery = GoogleDriveBriefDelivery(
                "cid", "csec", "rt", "fld", session=empty_session
            )
            self.assertEqual(
                empty_delivery.deliver({"missing": missing_path}, date(2026, 8, 28)),
                {},
            )
            empty_session.request.assert_not_called()

            # 2) トークン取得 400 -> リトライせず即失敗し検索/アップロードへ進まない
            sleeps: List[float] = []
            token_err_session = MagicMock(spec=requests.Session)
            token_err_session.request.return_value = _make_mock_response(
                400,
                {
                    "error": "invalid_grant",
                    "error_description": "Bad Request csec_secret rt_secret",
                },
            )
            token_err_delivery = GoogleDriveBriefDelivery(
                "cid",
                "csec_secret",
                "rt_secret",
                "fld",
                max_retries=3,
                session=token_err_session,
                sleep_fn=sleeps.append,
            )
            with self.assertRaises(GoogleDriveDeliveryError) as ctx_tok:
                token_err_delivery.deliver({"latest": latest_path}, date(2026, 8, 28))
            self.assertEqual(token_err_session.request.call_count, 1)
            self.assertEqual(sleeps, [])
            self.assertNotIn("csec_secret", str(ctx_tok.exception))
            self.assertNotIn("rt_secret", str(ctx_tok.exception))

            # 3) access_token 欠損時も検索へ進まない
            missing_tok_session = MagicMock(spec=requests.Session)
            missing_tok_session.request.return_value = _make_mock_response(200, {"token_type": "Bearer"})
            missing_tok_delivery = GoogleDriveBriefDelivery(
                "cid", "csec", "rt", "fld", session=missing_tok_session
            )
            with self.assertRaises(GoogleDriveDeliveryError):
                missing_tok_delivery.deliver({"latest": latest_path}, date(2026, 8, 28))
            self.assertEqual(missing_tok_session.request.call_count, 1)

            # 4) 検索 403/401 で即座に GoogleDriveDeliveryError（access_token も非露出）
            authz_session = MagicMock(spec=requests.Session)
            authz_session.request.side_effect = [
                _make_mock_response(200, {"access_token": "acc_leak_guard"}),
                _make_mock_response(
                    403,
                    {"error": {"message": "Permission denied for acc_leak_guard"}},
                ),
            ]
            authz_delivery = GoogleDriveBriefDelivery(
                "cid",
                "csec",
                "rt",
                "fld",
                max_retries=3,
                session=authz_session,
                sleep_fn=sleeps.append,
            )
            with self.assertRaises(GoogleDriveDeliveryError) as ctx_authz:
                authz_delivery.deliver({"latest": latest_path}, date(2026, 8, 28))
            self.assertEqual(authz_session.request.call_count, 2)
            self.assertEqual(sleeps, [])
            self.assertNotIn("acc_leak_guard", str(ctx_authz.exception))

    def test_export_gemini_brief_multiple_backends_and_strict_mode(self):
        """LocalCopy と GoogleDrive 併用時のキー分離と fail_on_delivery_error 挙動を検証する"""
        mock_session = MagicMock(spec=requests.Session)
        mock_session.request.side_effect = [
            _make_mock_response(200, {"access_token": "acc_ok"}),
            _make_mock_response(200, {"files": []}),
            _make_mock_response(200, {"id": "id_dated"}),
            _make_mock_response(200, {"files": []}),
            _make_mock_response(200, {"id": "id_latest"}),
        ]
        drive_delivery = GoogleDriveBriefDelivery(
            "cid", "csec", "rt", "fld", session=mock_session
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            out_dir = Path(tmpdir) / "out"
            copy_dir = Path(tmpdir) / "local_sync"
            copy_dir.mkdir(parents=True, exist_ok=True)
            local_delivery = LocalCopyBriefDelivery(copy_dir)

            exported = export_gemini_brief(
                markdown_content="# multi delivery brief",
                output_dir=out_dir,
                as_of_date=date(2026, 8, 28),
                deliveries=[local_delivery, drive_delivery],
            )
            self.assertTrue(Path(exported["gemini"]).exists())
            self.assertTrue(Path(exported["gemini_latest"]).exists())
            self.assertTrue(Path(exported["gemini_copy"]).exists())
            self.assertTrue(Path(exported["gemini_latest_copy"]).exists())
            self.assertEqual(exported["gemini_drive"], "gdrive://id_dated")
            self.assertEqual(exported["gemini_latest_drive"], "gdrive://id_latest")

            # fail_on_delivery_error=False では配信失敗してもローカル出力が返る
            fail_session = MagicMock(spec=requests.Session)
            fail_session.request.return_value = _make_mock_response(401, {"error": "unauthorized"})
            broken_drive = GoogleDriveBriefDelivery(
                "cid", "csec", "rt", "fld", max_retries=0, session=fail_session
            )
            out_soft = Path(tmpdir) / "out_soft"
            soft_exported = export_gemini_brief(
                markdown_content="# soft fail brief",
                output_dir=out_soft,
                as_of_date=date(2026, 8, 29),
                deliveries=[broken_drive],
                fail_on_delivery_error=False,
            )
            self.assertTrue(Path(soft_exported["gemini"]).exists())
            self.assertNotIn("gemini_drive", soft_exported)

            # fail_on_delivery_error=True ではローカルファイル生成後に送出する
            out_strict = Path(tmpdir) / "out_strict"
            with self.assertRaises(GoogleDriveDeliveryError):
                export_gemini_brief(
                    markdown_content="# strict fail brief",
                    output_dir=out_strict,
                    as_of_date=date(2026, 8, 30),
                    deliveries=[broken_drive],
                    fail_on_delivery_error=True,
                )
            self.assertTrue((out_strict / "gemini_brief_2026-08-30.md").exists())
            self.assertTrue((out_strict / "gemini_brief_latest.md").exists())

    def test_download_named_file_and_upload_single_zip(self):
        """download_named_file (alt=media) と upload_single_file (.zip MIME) を検証する"""
        dl_resp = _make_mock_response(200)
        dl_resp.content = b"PK\x03\x04dummy_zip"
        mock_session = MagicMock(spec=requests.Session)
        mock_session.request.side_effect = [
            _make_mock_response(200, {"access_token": "acc_dl"}),
            _make_mock_response(
                200, {"files": [{"id": "file_zip_1", "name": "financial_data.zip"}]}
            ),
            dl_resp,
            _make_mock_response(200, {"access_token": "acc_miss"}),
            _make_mock_response(200, {"files": []}),
            _make_mock_response(200, {"access_token": "acc_up"}),
            _make_mock_response(200, {"files": []}),
            _make_mock_response(200, {"id": "uploaded_zip_id", "name": "financial_data.zip"}),
        ]
        delivery = GoogleDriveBriefDelivery(
            "cid", "csec", "rt", "fld", session=mock_session
        )

        with tempfile.TemporaryDirectory() as tmpdir:
            dest_zip = Path(tmpdir) / "dl" / "financial_data.zip"
            saved = delivery.download_named_file("financial_data.zip", dest_zip)
            self.assertEqual(saved, dest_zip)
            self.assertEqual(dest_zip.read_bytes(), b"PK\x03\x04dummy_zip")
            media_call = mock_session.request.call_args_list[2]
            self.assertEqual(media_call.args[0], "GET")
            self.assertEqual(
                media_call.args[1], "https://www.googleapis.com/drive/v3/files/file_zip_1"
            )
            self.assertEqual(media_call.kwargs["params"], {"alt": "media"})

            # 存在しないファイルは None
            missing = delivery.download_named_file(
                "nonexistent.zip", Path(tmpdir) / "none.zip"
            )
            self.assertIsNone(missing)

            with self.assertRaises(ValueError):
                delivery.download_named_file("   ", dest_zip)

            # 単一 ZIP アップロードの MIME 検証
            file_id = delivery.upload_single_file(dest_zip)
            self.assertEqual(file_id, "uploaded_zip_id")
            up_call = mock_session.request.call_args_list[7]
            meta, part_headers, _ = _parse_multipart_related(
                up_call.kwargs["headers"]["Content-Type"],
                up_call.kwargs["data"],
            )
            self.assertEqual(meta["mimeType"], "application/zip")
            self.assertIn("Content-Type: application/zip", part_headers)

            with self.assertRaises(FileNotFoundError):
                delivery.upload_single_file(Path(tmpdir) / "no_file.zip")

    def test_export_file_text_and_from_env_without_folder_id(self):
        """export_file_text の BOM 除去・リトライ・機密非露出および require_folder_id=False を検証"""
        csv_resp = _make_mock_response(200)
        csv_resp.content = "\ufeffステータス,証券コード\n発注予定,4768\n".encode("utf-8")
        sleeps: List[float] = []
        mock_session = MagicMock(spec=requests.Session)
        mock_session.request.side_effect = [
            _make_mock_response(200, {"access_token": "acc_exp_secret"}),
            _make_mock_response(429, {"error": {"message": "rate limit"}}),
            csv_resp,
        ]
        delivery = GoogleDriveBriefDelivery.from_env(
            environ={
                "GOOGLE_DRIVE_CLIENT_ID": "cid_env",
                "GOOGLE_DRIVE_CLIENT_SECRET": "csec_env",
                "GOOGLE_DRIVE_REFRESH_TOKEN": "rt_env",
            },
            require_folder_id=False,
            max_retries=2,
            backoff_base=0.5,
            session=mock_session,
            sleep_fn=sleeps.append,
        )
        self.assertEqual(delivery.folder_id, "")

        text = delivery.export_file_text("dummy_sheet_id", mime_type="text/csv")
        self.assertEqual(text, "ステータス,証券コード\n発注予定,4768\n")
        self.assertEqual(sleeps, [0.5])
        exp_call = mock_session.request.call_args_list[2]
        self.assertEqual(exp_call.args[0], "GET")
        self.assertEqual(
            exp_call.args[1],
            "https://www.googleapis.com/drive/v3/files/dummy_sheet_id/export",
        )
        self.assertEqual(exp_call.kwargs["params"], {"mimeType": "text/csv"})
        self.assertEqual(exp_call.kwargs["headers"]["Authorization"], "Bearer acc_exp_secret")

        # 入力バリデーション
        with self.assertRaises(ValueError):
            delivery.export_file_text("   ")
        with self.assertRaises(ValueError):
            delivery.export_file_text("dummy_sheet_id", mime_type="  ")

        # folder_id 未設定のまま deliver() 等を呼ぶと ValueError
        with tempfile.TemporaryDirectory() as tmpdir:
            sample = Path(tmpdir) / "gemini_brief_latest.md"
            sample.write_text("# test", encoding="utf-8")
            with self.assertRaises(ValueError):
                delivery.deliver({"gemini_latest": sample}, date(2026, 12, 20))
            with self.assertRaises(ValueError):
                delivery.upload_single_file(sample)
            with self.assertRaises(ValueError):
                delivery.download_named_file("a.zip", Path(tmpdir) / "a.zip")

        # エラー時の access_token / file_id 非露出（403）
        err_session = MagicMock(spec=requests.Session)
        err_session.request.side_effect = [
            _make_mock_response(200, {"access_token": "tok_must_hide"}),
            _make_mock_response(
                403,
                {"error": {"message": "denied tok_must_hide for secret_sheet_id_99"}},
            ),
        ]
        err_delivery = GoogleDriveBriefDelivery(
            "cid", "csec", "rt", require_folder_id=False, max_retries=0, session=err_session
        )
        with self.assertRaises(GoogleDriveDeliveryError) as ctx:
            err_delivery.export_file_text("secret_sheet_id_99")
        self.assertNotIn("tok_must_hide", str(ctx.exception))
        self.assertNotIn("secret_sheet_id_99", str(ctx.exception))

        # RequestException に URL / file_id が含まれても非露出
        req_err_session = MagicMock(spec=requests.Session)
        req_err_session.request.side_effect = [
            _make_mock_response(200, {"access_token": "tok_req_hide"}),
            requests.ConnectionError(
                "failed GET https://www.googleapis.com/drive/v3/files/secret_sheet_id_req/export"
            ),
        ]
        req_err_delivery = GoogleDriveBriefDelivery(
            "cid", "csec", "rt", require_folder_id=False, max_retries=0, session=req_err_session
        )
        with self.assertRaises(GoogleDriveDeliveryError) as ctx_req:
            req_err_delivery.export_file_text("secret_sheet_id_req")
        self.assertNotIn("tok_req_hide", str(ctx_req.exception))
        self.assertNotIn("secret_sheet_id_req", str(ctx_req.exception))

        # UTF-8 デコード失敗時は GoogleDriveDeliveryError（file_id 非露出）
        bad_utf8_resp = _make_mock_response(200)
        bad_utf8_resp.content = b"\xff\xfe\x00\x01"
        bad_utf8_session = MagicMock(spec=requests.Session)
        bad_utf8_session.request.side_effect = [
            _make_mock_response(200, {"access_token": "acc_bad_utf8"}),
            bad_utf8_resp,
        ]
        bad_utf8_delivery = GoogleDriveBriefDelivery(
            "cid", "csec", "rt", require_folder_id=False, max_retries=0, session=bad_utf8_session
        )
        with self.assertRaises(GoogleDriveDeliveryError) as ctx_utf8:
            bad_utf8_delivery.export_file_text("secret_sheet_id_utf8")
        self.assertNotIn("secret_sheet_id_utf8", str(ctx_utf8.exception))


class TestTier4AndBriefExtensions(unittest.TestCase):
    def test_compute_position_sizing_4tier_boundaries(self):
        """4区分ポジションサイジングの全境界値・小数・範囲外を検証する"""
        cases = [
            (499.0, None, None, "対象外", None),
            (500.0, 600, "2分割", "600株（2分割）", 300_000.0),
            (625.0, 600, "2分割", "600株（2分割）", 375_000.0),
            (625.5, 400, "2分割", "400株（2分割）", 250_200.0),
            (626.0, 400, "2分割", "400株（2分割）", 250_400.0),
            (1250.0, 400, "2分割", "400株（2分割）", 500_000.0),
            (1250.5, 200, "2分割", "200株（2分割）", 250_100.0),
            (1251.0, 200, "2分割", "200株（2分割）", 250_200.0),
            (2500.0, 200, "2分割", "200株（2分割）", 500_000.0),
            (2500.5, 100, "一括", "100株（一括）", 250_050.0),
            (2501.0, 100, "一括", "100株（一括）", 250_100.0),
            (5000.0, 100, "一括", "100株（一括）", 500_000.0),
            (5001.0, None, None, "対象外", None),
            (-100.0, None, None, "対象外", None),
            (True, None, None, "対象外", None),
            (None, None, None, "対象外", None),
            (float("nan"), None, None, "対象外", None),
            (float("inf"), None, None, "対象外", None),
        ]
        for close, exp_shares, exp_mode, exp_label, exp_cap in cases:
            with self.subTest(close=close):
                info = compute_position_sizing_4tier(close)
                self.assertEqual(info.shares, exp_shares)
                self.assertEqual(info.mode, exp_mode)
                self.assertEqual(info.label, exp_label)
                if exp_cap is None:
                    self.assertIsNone(info.required_capital)
                else:
                    self.assertAlmostEqual(info.required_capital or 0.0, exp_cap, places=4)

    def test_brief_renders_tier4_watch_reasons_na_sectors_and_parser_compatible(self):
        """ブリーフ出力の4区分・監視銘柄除外理由タグ・N/A業種表記・brief_parser互換性を検証"""
        from viewer.backend.brief_parser import parse_brief_markdown

        as_of = date(2026, 12, 18)
        bars = _make_ohlcv_series("4612.T", as_of - timedelta(days=30), 30, base_close=1340.0)
        res_cand = AnalysisResultModel(
            rank=1,
            symbol="4612.T",
            company_name="テスト化学",
            market="プライム",
            sector="化学",
            date=as_of,
            total_score=85.0,
            strategy_type="pullback",
            sub_scores={"pullback_strategy_score": 85.0, "breakout_strategy_score": 65.0, "trend_env_score": 88.0},
            key_levels={"close": bars[-1].close},
            reasons=["テスト根拠"],
        )
        res_watch = AnalysisResultModel(
            rank=0,
            symbol="9432.T",
            company_name="テスト通信",
            market="プライム",
            sector="情報・通信業",
            date=as_of,
            total_score=78.0,
            strategy_type="breakout",
            sub_scores={"pullback_strategy_score": 50.0, "breakout_strategy_score": 78.0, "trend_env_score": 80.0},
            key_levels={"close": 176.0},
            reasons=["監視テスト"],
        )
        bars_watch = _make_ohlcv_series("9432.T", as_of - timedelta(days=30), 30, base_close=160.0)
        mctx = MarketContextModel(
            as_of_date=as_of,
            is_active=True,
            universe_size=50,
            valid_sma25_count=50,
            above_sma25_count=28,
            breadth_ratio=0.56,
            regime="neutral",
            benchmark=BenchmarkMetricsModel(symbol="1306.T", available=True, close=400.0, sma25=395.0, sma75=390.0, above_sma25=True, above_sma75=True),
            sector_metrics={
                "電気機器": SectorMetricsModel(sector_33="電気機器", member_count=10, is_sufficient=True, avg_return_20d=5.0, above_sma25_ratio=0.8, sector_momentum_score=90.0),
                "鉱業": SectorMetricsModel(sector_33="鉱業", member_count=1, is_sufficient=False),
            },
            symbol_metrics={
                "4612.T": SymbolMarketMetricsModel(symbol="4612.T", bar_date=as_of, sector_33="化学", rs_percentile=90.0, sector_momentum_score=70.0),
            },
        )
        cand_item = build_gemini_stock_brief_data(
            res_cand, bars, market_context=mctx, as_of_date=as_of, is_watch_symbol=False, passed_primary_screening=True
        )
        watch_item = build_gemini_stock_brief_data(
            res_watch, bars_watch, market_context=mctx, as_of_date=as_of, is_watch_symbol=True, passed_primary_screening=False, exclusion_reasons=["株価帯外(<500円)"]
        )

        md = render_gemini_brief_markdown([cand_item], [watch_item], as_of_date=as_of, market_context=mctx)
        self.assertIn("業種モメンタム算出対象外（銘柄数不足）", md)
        self.assertIn("鉱業(1銘柄)", md)
        self.assertIn("200株（2分割）", md)
        self.assertIn("除外: 株価帯外(<500円)", md)
        self.assertIn("- **1次スクリーニング判定**: `除外`（理由: `株価帯外(<500円)`）", md)
        self.assertIn("- **4区分・推奨ポジション**: `対象外` | 必要資金 `N/A`", md)

        # viewer/backend/brief_parser.py 後方互換パース
        parsed = parse_brief_markdown(md, filename="gemini_brief_2026-12-18.md")
        self.assertEqual(parsed.as_of_date, "2026-12-18")
        self.assertEqual(len(parsed.candidate_stocks), 1)
        self.assertEqual(len(parsed.watch_stocks), 1)
        self.assertAlmostEqual(parsed.candidate_stocks[0].close or 0.0, bars[-1].close, places=1)
        self.assertEqual(parsed.watch_stocks[0].symbol, "9432.T")


if __name__ == "__main__":
    unittest.main()
