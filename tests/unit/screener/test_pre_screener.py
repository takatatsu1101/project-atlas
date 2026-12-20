import time
import unittest
from datetime import date, timedelta

from src.model.data_models import FinancialModel, OhlcvModel, StockMasterModel
from src.screener.pre_screener import PreScreener, PreScreeningCriteria


class TestPreScreener(unittest.TestCase):

    def setUp(self):
        self.screener = PreScreener()
        self.master_stocks = [
            StockMasterModel(code="7203", symbol="7203.T", name="プライム優良", market="プライム（内国株式）"),
            StockMasterModel(code="2001", symbol="2001.T", name="スタンダード優良", market="スタンダード"),
            StockMasterModel(code="3001", symbol="3001.T", name="グロース除外", market="グロース（内国株式）"),
            StockMasterModel(code="4001", symbol="4001.T", name="赤字企業", market="プライム"),
            StockMasterModel(code="5001", symbol="5001.T", name="小規模企業", market="プライム"),
            StockMasterModel(code="6001", symbol="6001.T", name="財務欠損", market="プライム"),
        ]
        self.financial_snapshot = {
            "7203": FinancialModel(
                symbol="7203.T",
                fiscal_date=date(2025, 3, 31),
                revenue=50_000_000_000.0,
                total_assets=80_000_000_000.0,
                operating_profit=5_000_000_000.0,
                net_profit=3_500_000_000.0,
                roe=12.0,
                equity_ratio=45.0,
            ),
            "2001": FinancialModel(
                symbol="2001.T",
                fiscal_date=date(2025, 3, 31),
                revenue=15_000_000_000.0,
                total_assets=20_000_000_000.0,
                operating_profit=1_000_000_000.0,
                net_profit=600_000_000.0,
                roe=6.0,
                equity_ratio=25.0,
            ),
            "3001": FinancialModel(
                symbol="3001.T",
                fiscal_date=date(2025, 3, 31),
                revenue=20_000_000_000.0,
                operating_profit=2_000_000_000.0,
                net_profit=1_000_000_000.0,
                roe=15.0,
                equity_ratio=50.0,
            ),
            "4001": FinancialModel(
                symbol="4001.T",
                fiscal_date=date(2025, 3, 31),
                revenue=30_000_000_000.0,
                operating_profit=-100_000_000.0,
                net_profit=-200_000_000.0,
                roe=-5.0,
                equity_ratio=30.0,
            ),
            "5001": FinancialModel(
                symbol="5001.T",
                fiscal_date=date(2025, 3, 31),
                revenue=2_000_000_000.0,
                operating_profit=200_000_000.0,
                net_profit=100_000_000.0,
                roe=8.0,
                equity_ratio=40.0,
            ),
        }

    def test_filter_universe_market_and_financials(self):
        filtered = self.screener.filter_universe(self.master_stocks, self.financial_snapshot)
        codes = [s.code for s in filtered]
        self.assertEqual(codes, ["7203", "2001"])

    def test_filter_universe_with_total_assets(self):
        criteria = PreScreeningCriteria(min_total_assets=50_000_000_000.0)
        filtered = self.screener.filter_universe(self.master_stocks, self.financial_snapshot, criteria=criteria)
        self.assertEqual([s.code for s in filtered], ["7203"])

    def test_filter_universe_performance_4000_stocks(self):
        """4,000銘柄規模のフィルタリングが高速（1秒未満）に完了すること"""
        stocks = [
            StockMasterModel(
                code=f"{1000 + i}",
                symbol=f"{1000 + i}.T",
                name=f"銘柄{i}",
                market="プライム" if i % 2 == 0 else "グロース",
            )
            for i in range(4000)
        ]
        snapshot = {
            f"{1000 + i}": FinancialModel(
                symbol=f"{1000 + i}.T",
                fiscal_date=date(2025, 3, 31),
                revenue=20_000_000_000.0,
                operating_profit=1_000_000_000.0,
                net_profit=600_000_000.0,
                roe=10.0,
                equity_ratio=35.0,
            )
            for i in range(4000)
        }

        start = time.perf_counter()
        filtered = self.screener.filter_universe(stocks, snapshot)
        elapsed = time.perf_counter() - start

        self.assertEqual(len(filtered), 2000)
        self.assertLess(elapsed, 1.0)

    def test_check_liquidity_and_as_of_date(self):
        base_date = date(2025, 1, 1)
        # 2025-01-01 ~ 01-20 は売買代金 5,000万円（基準1億円未満）
        # 2025-01-21 ~ 01-25 は売買代金 5億円（未来データ）
        bars = []
        for i in range(20):
            bars.append(
                OhlcvModel(
                    symbol="7203.T",
                    date=base_date + timedelta(days=i),
                    open=1000.0,
                    high=1010.0,
                    low=990.0,
                    close=1000.0,
                    volume=50_000,  # 売買代金 5,000万円
                )
            )
        for i in range(20, 25):
            bars.append(
                OhlcvModel(
                    symbol="7203.T",
                    date=base_date + timedelta(days=i),
                    open=1000.0,
                    high=1010.0,
                    low=990.0,
                    close=1000.0,
                    volume=500_000,  # 売買代金 5億円
                )
            )

        criteria = PreScreeningCriteria(liquidity_lookback_days=20, min_avg_trading_value=100_000_000.0)
        # as_of_date=2025-01-20 時点では不合格
        self.assertFalse(self.screener.check_liquidity(bars, as_of_date=date(2025, 1, 20), criteria=criteria))
        # as_of_date=2025-01-25 時点では直近20日の平均売買代金が基準超で合格
        self.assertTrue(self.screener.check_liquidity(bars, as_of_date=date(2025, 1, 25), criteria=criteria))

    def test_check_liquidity_insufficient_days_returns_false(self):
        """営業日数が liquidity_lookback_days 未満の場合は False を返す"""
        bars = [
            OhlcvModel(
                symbol="7203.T",
                date=date(2025, 1, 1) + timedelta(days=i),
                open=1000.0,
                high=1010.0,
                low=990.0,
                close=1000.0,
                volume=500_000,  # 売買代金 5億円
            )
            for i in range(5)
        ]
        criteria = PreScreeningCriteria(liquidity_lookback_days=20, min_avg_trading_value=100_000_000.0)
        self.assertFalse(self.screener.check_liquidity(bars, as_of_date=date(2025, 1, 10), criteria=criteria))

    def test_filter_by_liquidity(self):
        ohlcv_map = {
            "7203.T": [
                OhlcvModel(symbol="7203.T", date=date(2025, 1, 10), open=2000, high=2050, low=1980, close=2000.0, volume=100_000),
            ],
            "9999.T": [
                OhlcvModel(symbol="9999.T", date=date(2025, 1, 10), open=500, high=510, low=490, close=500.0, volume=1_000),
            ],
        }
        criteria = PreScreeningCriteria(liquidity_lookback_days=1, min_avg_trading_value=100_000_000.0, min_avg_volume=50_000)
        passed = self.screener.filter_by_liquidity(ohlcv_map, as_of_date=date(2025, 1, 10), criteria=criteria)
        self.assertEqual(passed, ["7203.T"])

    def test_check_liquidity_max_close_with_as_of_date(self):
        """max_close 指定時は as_of_date 時点の直近終値で上限判定を行い先読みしない"""
        bars = [
            OhlcvModel(symbol="7203.T", date=date(2025, 1, 10), open=4800, high=4950, low=4750, close=4900.0, volume=1_000_000),
            OhlcvModel(symbol="7203.T", date=date(2025, 1, 11), open=5100, high=5250, low=5050, close=5200.0, volume=1_000_000),
        ]
        criteria = PreScreeningCriteria(
            liquidity_lookback_days=1,
            min_avg_trading_value=100_000_000.0,
            max_close=5000.0,
        )
        # 1/10時点では 4900 <= 5000 のため合格
        self.assertTrue(self.screener.check_liquidity(bars, as_of_date=date(2025, 1, 10), criteria=criteria))
        # 1/11時点では 5200 > 5000 のため不合格
        self.assertFalse(self.screener.check_liquidity(bars, as_of_date=date(2025, 1, 11), criteria=criteria))

        # 境界値 close == max_close は合格
        exact_bar = [
            OhlcvModel(symbol="7203.T", date=date(2025, 1, 10), open=4950, high=5050, low=4900, close=5000.0, volume=1_000_000)
        ]
        self.assertTrue(self.screener.check_liquidity(exact_bar, as_of_date=date(2025, 1, 10), criteria=criteria))

        # max_close=None の場合は高値でも合格
        no_cap = PreScreeningCriteria(liquidity_lookback_days=1, min_avg_trading_value=100_000_000.0, max_close=None)
        self.assertTrue(self.screener.check_liquidity(bars, as_of_date=date(2025, 1, 11), criteria=no_cap))

    def _make_bars_with_range(self, symbol: str, close: float, hl_half: float, volume: int, days: int = 25):
        from datetime import timedelta
        base = date(2025, 1, 1)
        return [
            OhlcvModel(
                symbol=symbol,
                date=base + timedelta(days=i),
                open=close,
                high=close + hl_half,
                low=close - hl_half,
                close=close,
                volume=volume,
            )
            for i in range(days)
        ]

    def test_price_band_low_quality_and_atr_guards(self):
        """下限500円・500〜999円帯品質ガード・通常帯ATRフィルタと基本流動性2層分離を検証"""
        criteria = PreScreeningCriteria(
            liquidity_lookback_days=20,
            min_avg_trading_value=3_000_000_000.0,
            min_close=500.0,
            max_close=5000.0,
            low_price_upper_bound=1000.0,
            low_price_min_avg_trading_value=5_000_000_000.0,
            low_price_min_atr_pct=2.0,
            low_price_max_atr_pct=4.0,
            min_atr_pct=1.2,
            max_atr_pct=4.5,
        )

        # 1. 500円未満（NTT型）: 基本流動性は通過、価格帯で除外
        sub500 = self._make_bars_with_range("9432.T", close=176.0, hl_half=1.76, volume=200_000_000)
        self.assertTrue(self.screener.check_base_liquidity(sub500, criteria=criteria))
        base_ok, reasons = self.screener.evaluate_liquidity_and_quality_reasons(sub500, criteria=criteria)
        self.assertTrue(base_ok)
        self.assertIn("株価帯外(<500円)", reasons)

        # 2. 500〜999円帯: 売買代金60億・ATR 3.0% -> 通過
        low_ok = self._make_bars_with_range("4689.T", close=600.0, hl_half=9.0, volume=10_000_000)
        base_ok, reasons = self.screener.evaluate_liquidity_and_quality_reasons(low_ok, criteria=criteria)
        self.assertTrue(base_ok)
        self.assertEqual(reasons, [])

        # 3. 500〜999円帯: 売買代金40億(<50億)・ATR 1.5%(<2.0%) -> 両理由タグ
        low_ng = self._make_bars_with_range("3231.T", close=800.0, hl_half=6.0, volume=5_000_000)
        base_ok, reasons = self.screener.evaluate_liquidity_and_quality_reasons(low_ng, criteria=criteria)
        self.assertTrue(base_ok)
        self.assertTrue(any("低位帯売買代金不足" in r for r in reasons))
        self.assertTrue(any("低位帯ATR範囲外" in r for r in reasons))

        # 4. 通常帯（1,000〜5,000円）: ATR 5.0%(>4.5%) -> 除外、ATR 1.0%(<1.2%) -> 除外
        mid_high_atr = self._make_bars_with_range("3697.T", close=1200.0, hl_half=30.0, volume=4_000_000)
        base_ok, reasons = self.screener.evaluate_liquidity_and_quality_reasons(mid_high_atr, criteria=criteria)
        self.assertTrue(base_ok)
        self.assertTrue(any("ATR範囲外" in r for r in reasons))

        mid_low_atr = self._make_bars_with_range("1111.T", close=2000.0, hl_half=10.0, volume=2_000_000)
        base_ok, reasons = self.screener.evaluate_liquidity_and_quality_reasons(mid_low_atr, criteria=criteria)
        self.assertTrue(base_ok)
        self.assertTrue(any("ATR範囲外" in r for r in reasons))

        # 5. 境界値: ちょうど500円・1000円・5000円
        exact_500 = self._make_bars_with_range("5000.T", close=500.0, hl_half=7.5, volume=11_000_000)
        self.assertTrue(self.screener.check_liquidity(exact_500, criteria=criteria))
        exact_1000 = self._make_bars_with_range("1000.T", close=1000.0, hl_half=7.5, volume=4_000_000)  # 通常帯ATR=1.5%, TV=40億
        self.assertTrue(self.screener.check_liquidity(exact_1000, criteria=criteria))
        exact_5000 = self._make_bars_with_range("5001.T", close=5000.0, hl_half=50.0, volume=1_000_000)  # ATR=2.0%
        self.assertTrue(self.screener.check_liquidity(exact_5000, criteria=criteria))

    def test_evaluate_universe_reasons_matches_filter_universe(self):
        """evaluate_universe_reasons が市場・財務・赤字の除外理由タグを正確に返す"""
        criteria = PreScreeningCriteria(target_markets=["プライム"], min_roe=5.0)
        bad_stock = StockMasterModel(code="9999", symbol="9999.T", name="グロース", market="グロース")
        bad_fin = FinancialModel(
            symbol="9999.T",
            fiscal_date=date(2025, 3, 31),
            revenue=1_000_000_000.0,
            operating_profit=-100.0,
            net_profit=-200.0,
            roe=1.0,
            equity_ratio=10.0,
        )
        reasons = self.screener.evaluate_universe_reasons(bad_stock, bad_fin, criteria=criteria)
        self.assertIn("市場外(グロース)", reasons)
        self.assertIn("売上高不足", reasons)
        self.assertIn("営業赤字", reasons)
        self.assertIn("最終赤字", reasons)
        self.assertIn("ROE不足", reasons)
        self.assertIn("自己資本比率不足", reasons)
        self.assertEqual(self.screener.filter_universe([bad_stock], {"9999": bad_fin}, criteria=criteria), [])

    def test_price_band_outside_no_spurious_atr_tag_and_non_finite_guard(self):
        """価格帯外(500円未満・5,000円超)で不要なATRタグが付かず、NaN/inf入力が安全に拒否される"""
        criteria = PreScreeningCriteria(
            liquidity_lookback_days=20,
            min_avg_trading_value=3_000_000_000.0,
            min_close=500.0,
            max_close=5000.0,
            low_price_upper_bound=1000.0,
            low_price_min_avg_trading_value=5_000_000_000.0,
            low_price_min_atr_pct=2.0,
            low_price_max_atr_pct=4.0,
            min_atr_pct=1.2,
            max_atr_pct=4.5,
        )

        # 500円未満かつ低ATR(0.8%) -> 株価帯外(<500円) のみ
        sub500_low_atr = self._make_bars_with_range("1111.T", close=176.0, hl_half=0.7, volume=200_000_000)
        base_ok, reasons = self.screener.evaluate_liquidity_and_quality_reasons(sub500_low_atr, criteria=criteria)
        self.assertTrue(base_ok)
        self.assertEqual(reasons, ["株価帯外(<500円)"])

        # 5,000円超かつ高ATR(6.0%) -> 株価帯外(>5,000円) のみ
        over5000_high_atr = self._make_bars_with_range("2222.T", close=6000.0, hl_half=180.0, volume=1_000_000)
        base_ok, reasons = self.screener.evaluate_liquidity_and_quality_reasons(over5000_high_atr, criteria=criteria)
        self.assertTrue(base_ok)
        self.assertEqual(reasons, ["株価帯外(>5,000円)"])

        # 基本流動性NGかつ低位帯 -> 低位帯売買代金不足は重複しない
        low_base_ng = self._make_bars_with_range("3333.T", close=800.0, hl_half=12.0, volume=1_000_000)  # TV=8億
        base_ok, reasons = self.screener.evaluate_liquidity_and_quality_reasons(low_base_ng, criteria=criteria)
        self.assertFalse(base_ok)
        self.assertTrue(any(r.startswith("売買代金不足(") for r in reasons))
        self.assertFalse(any("低位帯売買代金不足" in r for r in reasons))

        # NaN close 混入時は base_ok=False かつ データ異常
        nan_bars = self._make_bars_with_range("4444.T", close=2000.0, hl_half=20.0, volume=2_000_000)
        nan_bars[-1] = nan_bars[-1].model_copy(update={"close": float("nan")})
        self.assertFalse(self.screener.check_base_liquidity(nan_bars, criteria=criteria))
        base_ok, reasons = self.screener.evaluate_liquidity_and_quality_reasons(nan_bars, criteria=criteria)
        self.assertFalse(base_ok)
        self.assertEqual(reasons, ["データ異常"])


if __name__ == "__main__":
    unittest.main()
