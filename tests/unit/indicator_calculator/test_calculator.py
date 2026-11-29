
import math
import tempfile
import unittest
from datetime import date, timedelta
import pandas as pd
import numpy as np

from src.common.storage import StorageManager
from src.indicator_calculator.calculator import IndicatorCalculator, calculate_indicators
from src.model.data_models import OhlcvModel, IndicatorSetModel

class TestIndicatorCalculator(unittest.TestCase):

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.calculator = IndicatorCalculator()
        self.calculator.storage = StorageManager(base_dir=self.temp_dir.name)
        self.symbol = "TEST"
        self.ohlcv_data = [
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 1), open=100.0, high=105.0, low=98.0, close=103.0, volume=1000),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 2), open=103.0, high=107.0, low=102.0, close=106.0, volume=1100),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 3), open=106.0, high=110.0, low=105.0, close=109.0, volume=1200),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 4), open=109.0, high=112.0, low=108.0, close=111.0, volume=1300),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 5), open=111.0, high=115.0, low=110.0, close=114.0, volume=1400),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 6), open=114.0, high=118.0, low=113.0, close=117.0, volume=1500),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 7), open=117.0, high=120.0, low=116.0, close=119.0, volume=1600),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 8), open=119.0, high=123.0, low=118.0, close=122.0, volume=1700),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 9), open=122.0, high=125.0, low=121.0, close=124.0, volume=1800),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 10), open=124.0, high=127.0, low=123.0, close=126.0, volume=1900),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 11), open=126.0, high=129.0, low=125.0, close=128.0, volume=2000),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 12), open=128.0, high=131.0, low=127.0, close=130.0, volume=2100),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 13), open=130.0, high=133.0, low=129.0, close=132.0, volume=2200),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 14), open=132.0, high=135.0, low=131.0, close=134.0, volume=2300),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 15), open=134.0, high=137.0, low=133.0, close=136.0, volume=2400),
            OhlcvModel(symbol=self.symbol, date=date(2025, 1, 16), open=136.0, high=139.0, low=135.0, close=138.0, volume=2500),
        ]

    def test_calculate_sma(self):
        sma_5 = self.calculator.calculate_sma(self.ohlcv_data, 5)
        self.assertEqual(len(sma_5), len(self.ohlcv_data))
        # SMAは最初のperiod-1個はNaNになることを確認
        for i in range(4):
            self.assertTrue(np.isnan(sma_5[i]))
        self.assertFalse(np.isnan(sma_5[4]))
        # 期待値との比較 (手動で計算)
        self.assertAlmostEqual(sma_5[4], (103.0 + 106.0 + 109.0 + 111.0 + 114.0) / 5.0)
        self.assertAlmostEqual(sma_5[5], (106.0 + 109.0 + 111.0 + 114.0 + 117.0) / 5.0)

    def test_calculate_rsi(self):
        rsi_14 = self.calculator.calculate_rsi(self.ohlcv_data, 14)
        self.assertEqual(len(rsi_14), len(self.ohlcv_data))
        # RSIの具体的な値は計算が複雑なため、NaNでないことと範囲内であることを確認
        self.assertFalse(np.isnan(rsi_14[-1]))
        self.assertGreaterEqual(rsi_14[-1], 0)
        self.assertLessEqual(rsi_14[-1], 100)

    def test_calculate_macd(self):
        macd_data = self.calculator.calculate_macd(self.ohlcv_data)
        self.assertEqual(len(macd_data), len(self.ohlcv_data))
        self.assertIn("macd", macd_data[-1])
        self.assertIn("signal", macd_data[-1])
        self.assertIn("histogram", macd_data[-1])

    def test_calculate_indicators_integration(self):
        indicator_sets = self.calculator.calculate_indicators(self.ohlcv_data)
        self.assertEqual(len(indicator_sets), len(self.ohlcv_data))
        self.assertIsInstance(indicator_sets[0], IndicatorSetModel)
        self.assertIn("SMA5", indicator_sets[-1].indicators)
        self.assertIn("RSI14", indicator_sets[-1].indicators)
        self.assertIn("MACD", indicator_sets[-1].indicators)

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_calculate_indicators_empty_data(self):
        indicator_sets = self.calculator.calculate_indicators([])
        self.assertEqual(len(indicator_sets), 0)

    def test_calculate_highest_high_and_lowest_low(self):
        highest = self.calculator.calculate_highest_high(self.ohlcv_data, 20)
        lowest = self.calculator.calculate_lowest_low(self.ohlcv_data, 20)
        self.assertEqual(len(highest), len(self.ohlcv_data))
        self.assertEqual(len(lowest), len(self.ohlcv_data))
        self.assertAlmostEqual(highest[0], 105.0)
        self.assertAlmostEqual(highest[-1], 139.0)
        self.assertAlmostEqual(lowest[0], 98.0)
        self.assertAlmostEqual(lowest[-1], 98.0)

    def test_calculate_atr_and_volume_ratio(self):
        atr = self.calculator.calculate_atr(self.ohlcv_data, 14)
        vol_ratio = self.calculator.calculate_volume_ratio(self.ohlcv_data, 20)
        self.assertEqual(len(atr), len(self.ohlcv_data))
        self.assertEqual(len(vol_ratio), len(self.ohlcv_data))
        # 初日のTRは high - low = 105 - 98 = 7.0
        self.assertAlmostEqual(atr[0], 7.0)
        self.assertGreater(atr[-1], 0.0)
        # 初日の出来高倍率は 1000 / 1000 = 1.0
        self.assertAlmostEqual(vol_ratio[0], 1.0)
        # 最終日の出来高倍率は 2500 / mean(1000..2500=1750)
        self.assertAlmostEqual(vol_ratio[-1], 2500.0 / 1750.0)

    def test_volume_ratio_zero_division(self):
        zero_vol_data = [
            OhlcvModel(symbol="ZERO", date=date(2025, 1, 1), open=100.0, high=105.0, low=95.0, close=100.0, volume=0),
            OhlcvModel(symbol="ZERO", date=date(2025, 1, 2), open=100.0, high=105.0, low=95.0, close=100.0, volume=0),
        ]
        indicator_sets = self.calculator.calculate_indicators(zero_vol_data)
        self.assertEqual(len(indicator_sets), 2)
        self.assertIn("HIGHEST_HIGH_20", indicator_sets[-1].indicators)
        self.assertIn("LOWEST_LOW_20", indicator_sets[-1].indicators)
        self.assertIn("ATR14", indicator_sets[-1].indicators)
        self.assertNotIn("VOLUME_RATIO", indicator_sets[-1].indicators)

    def test_stale_cache_without_lowest_low_recalculates(self):
        # LOWEST_LOW_20 を含まない旧形式キャッシュを作成
        stale_cache = [
            {
                "symbol": self.symbol,
                "date": o.date.isoformat(),
                "indicators": {"SMA5": 100.0},
            }
            for o in self.ohlcv_data
        ]
        self.calculator.storage.save_json(stale_cache, f"cache/indicators_{self.symbol}.json")

        indicator_sets = self.calculator.calculate_indicators(self.ohlcv_data)
        self.assertEqual(len(indicator_sets), len(self.ohlcv_data))
        self.assertIn("HIGHEST_HIGH_20", indicator_sets[-1].indicators)
        self.assertIn("LOWEST_LOW_20", indicator_sets[-1].indicators)
        self.assertIn("ATR14", indicator_sets[-1].indicators)
        self.assertIn("VOLUME_RATIO", indicator_sets[-1].indicators)

    def test_cache_miss_when_intermediate_date_differs(self):
        """長さ・最終日が同じでも途中の日付列が異なる場合は誤ってキャッシュヒットしない"""
        self.calculator.calculate_indicators(self.ohlcv_data)

        # 2番目の日付だけ別日に差し替え（長さ・最終日は同一）
        shifted = list(self.ohlcv_data)
        shifted[1] = OhlcvModel(
            symbol=self.symbol,
            date=date(2024, 12, 31),
            open=103.0,
            high=107.0,
            low=102.0,
            close=500.0,
            volume=1100,
        )
        recalculated = self.calculator.calculate_indicators(shifted)
        self.assertEqual(recalculated[1].date, date(2024, 12, 31))
        self.assertNotAlmostEqual(
            recalculated[4].indicators["SMA5"],
            (103.0 + 106.0 + 109.0 + 111.0 + 114.0) / 5.0,
        )

    def test_cache_key_suffix_isolates_cache_files(self):
        """cache_key_suffix 指定時は通常キャッシュと別ファイルに保存・参照される"""
        self.calculator.calculate_indicators(self.ohlcv_data, cache_key_suffix="asof_2025-01-16")

        suffix_path = self.calculator.storage.base_dir / f"cache/indicators_{self.symbol}_asof_2025-01-16.json"
        default_path = self.calculator.storage.base_dir / f"cache/indicators_{self.symbol}.json"
        self.assertTrue(suffix_path.exists())
        self.assertFalse(default_path.exists())

    def test_use_cache_false_skips_read_and_write(self):
        """use_cache=False の場合は既存キャッシュを読まず、新規保存もしない"""
        # 偽キャッシュ（close=9999 で作ったようなダミー値）を配置
        fake_cache = [
            {
                "symbol": self.symbol,
                "date": o.date.isoformat(),
                "indicators": {"SMA5": 9999.0, "LOWEST_LOW_20": 9999.0},
            }
            for o in self.ohlcv_data
        ]
        self.calculator.storage.save_json(fake_cache, f"cache/indicators_{self.symbol}.json")

        # use_cache=False なら偽キャッシュを使わずに再計算する
        res = self.calculator.calculate_indicators(self.ohlcv_data, use_cache=False)
        self.assertAlmostEqual(
            res[4].indicators["SMA5"],
            (103.0 + 106.0 + 109.0 + 111.0 + 114.0) / 5.0,
        )

        # suffix 付きで use_cache=False ならキャッシュファイルを作成しない
        self.calculator.calculate_indicators(
            self.ohlcv_data, use_cache=False, cache_key_suffix="nocache_test"
        )
        nocache_path = (
            self.calculator.storage.base_dir
            / f"cache/indicators_{self.symbol}_nocache_test.json"
        )
        self.assertFalse(nocache_path.exists())

    def test_module_level_calculate_indicators_forwards_cache_args(self):
        """モジュールレベル calculate_indicators が use_cache / cache_key_suffix を引き継ぐ"""
        from src.indicator_calculator import calculator as calc_mod

        orig_storage = calc_mod.indicator_calculator.storage
        try:
            calc_mod.indicator_calculator.storage = StorageManager(base_dir=self.temp_dir.name)
            res = calculate_indicators(
                self.ohlcv_data, use_cache=True, cache_key_suffix="mod_test"
            )
            self.assertEqual(len(res), len(self.ohlcv_data))
            expected_path = (
                calc_mod.indicator_calculator.storage.base_dir
                / f"cache/indicators_{self.symbol}_mod_test.json"
            )
            self.assertTrue(expected_path.exists())
        finally:
            calc_mod.indicator_calculator.storage = orig_storage

    def test_vectorized_calculate_indicators_matches_individual_methods_all_dates(self):
        """一括ベクトル版 calculate_indicators と個別メソッドが全日付・全16指標で完全一致する"""
        bars = []
        base = date(2025, 1, 1)
        for i in range(100):
            close = 1000.0 + (i % 7) * 5.0 + i * 2.0
            bars.append(
                OhlcvModel(
                    symbol="VEC",
                    date=base + timedelta(days=i),
                    open=close - 3.0,
                    high=close + 6.0,
                    low=close - 6.0,
                    close=close,
                    volume=0 if i == 0 else 1000 + i * 50,
                )
            )

        ind_sets = self.calculator.calculate_indicators(bars, use_cache=True)
        self.assertEqual(len(ind_sets), len(bars))

        sma5 = self.calculator.calculate_sma(bars, 5)
        sma25 = self.calculator.calculate_sma(bars, 25)
        sma75 = self.calculator.calculate_sma(bars, 75)
        sma200 = self.calculator.calculate_sma(bars, 200)
        rsi5 = self.calculator.calculate_rsi(bars, 5)
        rsi14 = self.calculator.calculate_rsi(bars, 14)
        macd = self.calculator.calculate_macd(bars)
        hh20 = self.calculator.calculate_highest_high(bars, 20)
        hh60 = self.calculator.calculate_highest_high(bars, 60)
        hh250 = self.calculator.calculate_highest_high(bars, 250)
        ll20 = self.calculator.calculate_lowest_low(bars, 20)
        atr5 = self.calculator.calculate_atr(bars, 5)
        atr14 = self.calculator.calculate_atr(bars, 14)
        atr20 = self.calculator.calculate_atr(bars, 20)
        vr20 = self.calculator.calculate_volume_ratio(bars, 20)
        bb20 = self.calculator.calculate_bollinger_bands(bars, 20)

        bb_keys = (
            "middle",
            "std",
            "upper1",
            "lower1",
            "upper2",
            "lower2",
            "upper3",
            "lower3",
            "sigma_pos",
            "bandwidth_pct",
        )

        for i, ind_set in enumerate(ind_sets):
            ind = ind_set.indicators
            for key, arr in (
                ("SMA5", sma5),
                ("SMA25", sma25),
                ("SMA75", sma75),
                ("SMA200", sma200),
                ("RSI5", rsi5),
                ("RSI14", rsi14),
                ("HIGHEST_HIGH_20", hh20),
                ("HIGHEST_HIGH_60", hh60),
                ("HIGHEST_HIGH_250", hh250),
                ("LOWEST_LOW_20", ll20),
                ("ATR5", atr5),
                ("ATR14", atr14),
                ("ATR20", atr20),
            ):
                if math.isnan(arr[i]):
                    self.assertNotIn(key, ind)
                else:
                    self.assertIs(type(ind[key]), float)
                    self.assertAlmostEqual(ind[key], arr[i], places=12)

            self.assertEqual(set(ind["MACD"].keys()), {"macd", "signal", "histogram"})
            for m_key in ("macd", "signal", "histogram"):
                self.assertIs(type(ind["MACD"][m_key]), float)
                self.assertAlmostEqual(ind["MACD"][m_key], macd[i][m_key], places=12)

            if vr20[i] is None:
                self.assertNotIn("VOLUME_RATIO", ind)
            else:
                self.assertIs(type(ind["VOLUME_RATIO"]), float)
                self.assertAlmostEqual(ind["VOLUME_RATIO"], vr20[i], places=12)

            if bb20[i] is None:
                self.assertNotIn("BB20", ind)
            else:
                self.assertIn("BB20", ind)
                self.assertEqual(set(ind["BB20"].keys()), set(bb_keys))
                for b_key in bb_keys:
                    val = ind["BB20"][b_key]
                    if bb20[i][b_key] is None:
                        self.assertIsNone(val)
                    else:
                        self.assertIs(type(val), float)
                        self.assertAlmostEqual(val, bb20[i][b_key], places=12)

        # キャッシュ再読込でも全日付・全16指標・型が一致することを確認
        cached_sets = self.calculator.calculate_indicators(bars, use_cache=True)
        self.assertEqual(len(cached_sets), len(ind_sets))
        for orig, cached in zip(ind_sets, cached_sets):
            self.assertEqual(cached.symbol, orig.symbol)
            self.assertEqual(cached.date, orig.date)
            self.assertEqual(set(cached.indicators.keys()), set(orig.indicators.keys()))
            for k, orig_val in orig.indicators.items():
                cached_val = cached.indicators[k]
                if k == "MACD":
                    for m_key in ("macd", "signal", "histogram"):
                        self.assertIs(type(cached_val[m_key]), float)
                        self.assertAlmostEqual(cached_val[m_key], orig_val[m_key], places=12)
                elif k == "BB20":
                    self.assertEqual(set(cached_val.keys()), set(orig_val.keys()))
                    for b_key in bb_keys:
                        if orig_val[b_key] is None:
                            self.assertIsNone(cached_val[b_key])
                        else:
                            self.assertIs(type(cached_val[b_key]), float)
                            self.assertAlmostEqual(cached_val[b_key], orig_val[b_key], places=12)
                else:
                    self.assertIs(type(cached_val), float)
                    self.assertAlmostEqual(cached_val, orig_val, places=12)

    def test_write_cache_false_reads_existing_cache_without_writing(self):
        """write_cache=False の場合、キャッシュ未存在時は保存せず、既存キャッシュがあれば読み込む"""
        cache_path = (
            self.calculator.storage.base_dir
            / f"cache/indicators_{self.symbol}_ro_test.json"
        )
        res_no_write = self.calculator.calculate_indicators(
            self.ohlcv_data,
            use_cache=True,
            cache_key_suffix="ro_test",
            write_cache=False,
        )
        self.assertEqual(len(res_no_write), len(self.ohlcv_data))
        self.assertFalse(cache_path.exists())

        # 既存キャッシュ（判別しやすいダミー値）を配置すると write_cache=False でも読み込む
        fake_cache = [
            {
                "symbol": self.symbol,
                "date": o.date.isoformat(),
                "indicators": {
                    "SMA5": 7777.0,
                    "LOWEST_LOW_20": 7777.0,
                    "RSI5": 50.0,
                    "ATR5": 5.0,
                    "ATR20": 5.0,
                    "HIGHEST_HIGH_60": 8000.0,
                    "HIGHEST_HIGH_250": 8000.0,
                },
            }
            for o in self.ohlcv_data
        ]
        self.calculator.storage.save_json(
            fake_cache, f"cache/indicators_{self.symbol}_ro_test.json"
        )
        res_read = self.calculator.calculate_indicators(
            self.ohlcv_data,
            use_cache=True,
            cache_key_suffix="ro_test",
            write_cache=False,
        )
        self.assertEqual(res_read[-1].indicators["SMA5"], 7777.0)

    def test_stale_cache_without_new_keys_recalculates(self):
        """LOWEST_LOW_20 はあるが新指標 (RSI5等) が無い旧キャッシュは再計算される"""
        stale_cache = [
            {
                "symbol": self.symbol,
                "date": o.date.isoformat(),
                "indicators": {"SMA5": 9999.0, "LOWEST_LOW_20": 9999.0},
            }
            for o in self.ohlcv_data
        ]
        self.calculator.storage.save_json(stale_cache, f"cache/indicators_{self.symbol}.json")

        recalculated = self.calculator.calculate_indicators(self.ohlcv_data, use_cache=True)
        for key in ("RSI5", "ATR5", "ATR20", "HIGHEST_HIGH_60", "HIGHEST_HIGH_250"):
            self.assertIn(key, recalculated[-1].indicators)
        self.assertNotEqual(recalculated[-1].indicators["SMA5"], 9999.0)

    def test_sma200_calculated_when_sufficient_length(self):
        """200本以上のデータで SMA200 が計算され、199本までは欠落する"""
        bars = [
            OhlcvModel(
                symbol="SMA200T",
                date=date(2024, 1, 1) + timedelta(days=i),
                open=100.0 + i,
                high=105.0 + i,
                low=95.0 + i,
                close=100.0 + i,
                volume=1000,
            )
            for i in range(205)
        ]
        ind_sets = self.calculator.calculate_indicators(bars, use_cache=False)
        self.assertNotIn("SMA200", ind_sets[198].indicators)
        self.assertIn("SMA200", ind_sets[199].indicators)
        self.assertAlmostEqual(ind_sets[199].indicators["SMA200"], sum(100.0 + i for i in range(200)) / 200.0)

    def test_calculate_bollinger_bands_values_and_short_series(self):
        """BB20 の ddof=0 計算値・20本未満未格納・空データ・period バリデーションを検証する"""
        self.assertEqual(self.calculator.calculate_bollinger_bands([]), [])
        with self.assertRaises(ValueError):
            self.calculator.calculate_bollinger_bands(self.ohlcv_data, period=0)

        # 16本データでは BB20 が未格納
        short_sets = self.calculator.calculate_indicators(self.ohlcv_data, use_cache=False)
        self.assertTrue(all("BB20" not in item.indicators for item in short_sets))

        # 25本データで先頭19本が None、index 19 以降が ddof=0 手動計算と一致
        base = date(2025, 1, 1)
        bars = [
            OhlcvModel(
                symbol="BB20T",
                date=base + timedelta(days=i),
                open=100.0 + i * 2.0,
                high=105.0 + i * 2.0,
                low=95.0 + i * 2.0,
                close=100.0 + i * 2.0 + (i % 3) * 3.0,
                volume=1000,
            )
            for i in range(25)
        ]
        bb_list = self.calculator.calculate_bollinger_bands(bars, period=20)
        self.assertEqual(len(bb_list), 25)
        self.assertTrue(all(v is None for v in bb_list[:19]))
        self.assertIsNotNone(bb_list[19])

        window = [b.close for b in bars[:20]]
        mean = sum(window) / 20.0
        variance = sum((x - mean) ** 2 for x in window) / 20.0
        std = math.sqrt(variance)
        expected_sigma = (bars[19].close - mean) / std
        expected_bw = ((mean + 2.0 * std) - (mean - 2.0 * std)) / mean * 100.0

        bb19 = bb_list[19]
        self.assertAlmostEqual(bb19["middle"], mean, places=12)
        self.assertAlmostEqual(bb19["std"], std, places=12)
        self.assertAlmostEqual(bb19["upper1"], mean + std, places=12)
        self.assertAlmostEqual(bb19["lower1"], mean - std, places=12)
        self.assertAlmostEqual(bb19["upper2"], mean + 2.0 * std, places=12)
        self.assertAlmostEqual(bb19["lower2"], mean - 2.0 * std, places=12)
        self.assertAlmostEqual(bb19["upper3"], mean + 3.0 * std, places=12)
        self.assertAlmostEqual(bb19["lower3"], mean - 3.0 * std, places=12)
        self.assertAlmostEqual(bb19["sigma_pos"], expected_sigma, places=12)
        self.assertAlmostEqual(bb19["bandwidth_pct"], expected_bw, places=12)

    def test_calculate_bollinger_bands_zero_variance_and_cache_roundtrip(self):
        """ゼロ分散時は sigma_pos=None・bandwidth_pct=0.0 となり、JSON キャッシュ往復後も保持される"""
        base = date(2025, 1, 1)
        flat_bars = [
            OhlcvModel(
                symbol="FLATBB",
                date=base + timedelta(days=i),
                open=1500.0,
                high=1500.0,
                low=1500.0,
                close=1500.0,
                volume=1000,
            )
            for i in range(25)
        ]
        first = self.calculator.calculate_indicators(flat_bars, use_cache=True)
        bb = first[-1].indicators["BB20"]
        self.assertAlmostEqual(bb["middle"], 1500.0)
        self.assertEqual(bb["std"], 0.0)
        self.assertAlmostEqual(bb["upper1"], 1500.0)
        self.assertAlmostEqual(bb["lower3"], 1500.0)
        self.assertIsNone(bb["sigma_pos"])
        self.assertEqual(bb["bandwidth_pct"], 0.0)

        cached = self.calculator.calculate_indicators(flat_bars, use_cache=True)
        cached_bb = cached[-1].indicators["BB20"]
        self.assertIsNone(cached_bb["sigma_pos"])
        self.assertEqual(cached_bb["bandwidth_pct"], 0.0)

    def test_stale_cache_without_bb20_recalculates_for_20_plus_bars(self):
        """20本以上データに対して BB20 を欠く旧キャッシュは再計算される"""
        base = date(2025, 1, 1)
        bars = [
            OhlcvModel(
                symbol="STALEBB",
                date=base + timedelta(days=i),
                open=1000.0 + i,
                high=1010.0 + i,
                low=990.0 + i,
                close=1000.0 + i,
                volume=1000,
            )
            for i in range(25)
        ]
        stale_cache = [
            {
                "symbol": "STALEBB",
                "date": o.date.isoformat(),
                "indicators": {
                    "SMA5": 9999.0,
                    "LOWEST_LOW_20": 9999.0,
                    "RSI5": 50.0,
                    "ATR5": 5.0,
                    "ATR20": 5.0,
                    "HIGHEST_HIGH_60": 8000.0,
                    "HIGHEST_HIGH_250": 8000.0,
                },
            }
            for o in bars
        ]
        self.calculator.storage.save_json(stale_cache, "cache/indicators_STALEBB.json")

        recalculated = self.calculator.calculate_indicators(bars, use_cache=True)
        self.assertIn("BB20", recalculated[-1].indicators)
        self.assertIsInstance(recalculated[-1].indicators["BB20"], dict)
        self.assertNotEqual(recalculated[-1].indicators["SMA5"], 9999.0)

    def test_bollinger_bands_zero_variance_after_fluctuation_and_non_finite_guards(self):
        """先行変動後のゼロ分散・write_cache=False旧キャッシュ保護・middle=0・inf/オーバーフローを検証する"""
        base = date(2024, 1, 1)

        # 1) 先行期間に値動きがある後に同一終値が25本続くケース（小数含む）
        for const_price in (100.1, 1234.56, 2140.0):
            with self.subTest(const_price=const_price):
                bars = []
                for i in range(60):
                    c = const_price * (1.0 + 0.08 * math.sin(i * 0.7))
                    bars.append(
                        OhlcvModel(
                            symbol="DRIFTZ",
                            date=base + timedelta(days=i),
                            open=c,
                            high=c * 1.01,
                            low=c * 0.99,
                            close=c,
                            volume=1000,
                        )
                    )
                for j in range(25):
                    bars.append(
                        OhlcvModel(
                            symbol="DRIFTZ",
                            date=base + timedelta(days=60 + j),
                            open=const_price,
                            high=const_price,
                            low=const_price,
                            close=const_price,
                            volume=1000,
                        )
                    )
                bb_list = self.calculator.calculate_bollinger_bands(bars, period=20)
                last_bb = bb_list[-1]
                self.assertIsNotNone(last_bb)
                self.assertEqual(last_bb["middle"], const_price)
                self.assertEqual(last_bb["std"], 0.0)
                self.assertEqual(last_bb["upper1"], const_price)
                self.assertEqual(last_bb["lower3"], const_price)
                self.assertIsNone(last_bb["sigma_pos"])
                self.assertEqual(last_bb["bandwidth_pct"], 0.0)

        # 2) close=0.0 (middle <= 0) のときは bandwidth_pct=None
        zero_close_bars = [
            OhlcvModel(
                symbol="ZCLOSE",
                date=base + timedelta(days=i),
                open=0.0,
                high=0.0,
                low=0.0,
                close=0.0,
                volume=1000,
            )
            for i in range(25)
        ]
        zero_bb = self.calculator.calculate_bollinger_bands(zero_close_bars, period=20)[-1]
        self.assertIsNotNone(zero_bb)
        self.assertEqual(zero_bb["middle"], 0.0)
        self.assertEqual(zero_bb["std"], 0.0)
        self.assertIsNone(zero_bb["sigma_pos"])
        self.assertIsNone(zero_bb["bandwidth_pct"])

        # 3) inf / オーバーフロー混入時は None を返す
        inf_bars = [
            OhlcvModel(
                symbol="INFBB",
                date=base + timedelta(days=i),
                open=100.0,
                high=100.0,
                low=100.0,
                close=(1e200 if i < 24 else 2e200),
                volume=1000,
            )
            for i in range(25)
        ]
        inf_bb_list = self.calculator.calculate_bollinger_bands(inf_bars, period=20)
        self.assertIsNone(inf_bb_list[-1])

        inf_series = pd.Series([100.0] * 19 + [float("inf")], dtype="float64")
        self.assertIsNone(self.calculator._compute_bollinger_bands(inf_series, 20)[-1])

        # 4) 20本以上データ + write_cache=False + BB20 欠損旧キャッシュでは再計算しつつファイルは書き換えない
        bars_ro = [
            OhlcvModel(
                symbol="ROBB20",
                date=base + timedelta(days=i),
                open=1000.0 + i,
                high=1010.0 + i,
                low=990.0 + i,
                close=1000.0 + i,
                volume=1000,
            )
            for i in range(25)
        ]
        stale_cache = [
            {
                "symbol": "ROBB20",
                "date": o.date.isoformat(),
                "indicators": {
                    "SMA5": 9999.0,
                    "LOWEST_LOW_20": 9999.0,
                    "RSI5": 50.0,
                    "ATR5": 5.0,
                    "ATR20": 5.0,
                    "HIGHEST_HIGH_60": 8000.0,
                    "HIGHEST_HIGH_250": 8000.0,
                },
            }
            for o in bars_ro
        ]
        cache_rel = "cache/indicators_ROBB20.json"
        self.calculator.storage.save_json(stale_cache, cache_rel)
        before_raw = (self.calculator.storage.base_dir / cache_rel).read_text(encoding="utf-8")

        ro_sets = self.calculator.calculate_indicators(
            bars_ro, use_cache=True, write_cache=False
        )
        self.assertIn("BB20", ro_sets[-1].indicators)
        self.assertNotEqual(ro_sets[-1].indicators["SMA5"], 9999.0)
        after_raw = (self.calculator.storage.base_dir / cache_rel).read_text(encoding="utf-8")
        self.assertEqual(after_raw, before_raw)

if __name__ == '__main__':
    unittest.main()
