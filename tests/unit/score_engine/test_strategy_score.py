import unittest
from datetime import date, timedelta
from typing import Dict, List, Optional

import src.score_engine  # レジストリ登録を確認するためパッケージをインポート
from src.model.data_models import (
    FeatureResultModel,
    FeatureSetModel,
    IndicatorSetModel,
    MarketContextModel,
    OhlcvModel,
    PatternResultModel,
    PatternSetModel,
    SymbolMarketMetricsModel,
)
from src.score_engine.manager import ScoreManager
from src.score_engine.registry import score_registry
from src.score_engine.scores.strategy import (
    FUNDAMENTAL_FEATURE_IDS,
    StrategyScoreCalculator,
    StrategyScoreConfig,
)


class TestStrategyScoreCalculator(unittest.TestCase):
    def setUp(self):
        self.calculator = StrategyScoreCalculator()
        self.symbol = "7203.T"
        self.target_date = date(2025, 2, 1)

    def _build_feature_set(
        self,
        scores: Dict[str, float],
        metadata_map: Optional[Dict[str, Dict]] = None,
    ) -> FeatureSetModel:
        metadata_map = metadata_map or {}
        results = [
            FeatureResultModel(
                feature_id=fid,
                feature_name=fid,
                score=val,
                raw_value=val,
                metadata=metadata_map.get(fid, {}),
                date=self.target_date,
            )
            for fid, val in scores.items()
        ]
        return FeatureSetModel(symbol=self.symbol, date=self.target_date, results=results)

    def _build_pattern_set(self, patterns: Dict[str, float]) -> PatternSetModel:
        results = [
            PatternResultModel(
                pattern_id=pid,
                pattern_name=pid,
                confidence=conf,
                metadata={"date": self.target_date},
            )
            for pid, conf in patterns.items()
        ]
        return PatternSetModel(symbol=self.symbol, date=self.target_date, results=results)

    def test_missing_core_features_returns_watch_zero(self):
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 90.0,
                "T001_TrendStrengthScore": 85.0,
                "P001_PullbackScore": 80.0,
                # P002_BreakoutScore を意図的に欠損させる
            }
        )
        results = self.calculator.calculate([fs], [])
        self.assertEqual(len(results), 1)
        res = results[0]
        self.assertEqual(res.score_id, "S002_StrategyScore")
        self.assertEqual(res.total_score, 0.0)
        self.assertEqual(res.strategy_type, "watch")
        self.assertTrue(any("P002_BreakoutScore" in r for r in res.reasons))

    def test_gate1_failed_by_low_trend_env_score(self):
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 30.0,
                "T001_TrendStrengthScore": 40.0,  # trend_env = 35.0 < 50.0
                "P001_PullbackScore": 90.0,
                "P002_BreakoutScore": 90.0,
                "O001_MomentumScore": 80.0,
                "V001_VolumeScore": 80.0,
            }
        )
        res = self.calculator.calculate([fs], [])[0]
        self.assertEqual(res.strategy_type, "watch")
        self.assertLessEqual(res.total_score, 35.0)
        self.assertFalse(res.metadata["gate1_passed"])

    def test_gate1_failed_by_close_below_sma75(self):
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 80.0,
                "T001_TrendStrengthScore": 80.0,  # trend_env = 80.0
                "P001_PullbackScore": 90.0,
                "P002_BreakoutScore": 90.0,
            },
            metadata_map={
                "P001_PullbackScore": {
                    "close": 950.0,
                    "sma5": 980.0,
                    "sma25": 990.0,
                    "sma75": 1000.0,
                }
            },
        )
        res = self.calculator.calculate([fs], [])[0]
        self.assertEqual(res.strategy_type, "watch")
        self.assertLessEqual(res.total_score, 35.0)
        self.assertFalse(res.metadata["gate1_passed"])
        self.assertTrue(any("75日移動平均線" in r for r in res.reasons))

    def test_double_top_normal_penalty(self):
        base_scores = {
            "M001_MAAlignmentScore": 80.0,
            "T001_TrendStrengthScore": 80.0,
            "P001_PullbackScore": 85.0,
            "P002_BreakoutScore": 60.0,
            "O001_MomentumScore": 70.0,
            "V001_VolumeScore": 70.0,
            "R001_VolatilityScore": 50.0,
        }
        fs = self._build_feature_set(base_scores)
        no_dt_res = self.calculator.calculate([fs], [])[0]

        ps = self._build_pattern_set({"R002_DoubleTop": 50.0})
        dt_res = self.calculator.calculate([fs], [ps])[0]

        expected_penalty = 50.0 * 0.35
        self.assertAlmostEqual(dt_res.sub_scores["penalty_score"], expected_penalty)
        self.assertAlmostEqual(dt_res.total_score, no_dt_res.total_score - expected_penalty)

    def test_double_top_high_confidence_cap_and_watch(self):
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 90.0,
                "T001_TrendStrengthScore": 90.0,
                "P001_PullbackScore": 95.0,
                "P002_BreakoutScore": 95.0,
                "O001_MomentumScore": 90.0,
                "V001_VolumeScore": 90.0,
            }
        )
        ps = self._build_pattern_set({"R002_DoubleTop": 80.0})
        res = self.calculator.calculate([fs], [ps])[0]

        self.assertAlmostEqual(res.sub_scores["penalty_score"], 80.0 * 0.35)
        self.assertLessEqual(res.total_score, 40.0)
        self.assertEqual(res.strategy_type, "watch")

    def test_extreme_volatility_penalty(self):
        # 新R001は高いほど安定・低リスクのため、低スコア(<=10.0)で異常過熱ペナルティが発動する
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 80.0,
                "T001_TrendStrengthScore": 80.0,
                "P001_PullbackScore": 80.0,
                "P002_BreakoutScore": 80.0,
                "R001_VolatilityScore": 8.0,
            }
        )
        res = self.calculator.calculate([fs], [])[0]
        self.assertAlmostEqual(res.sub_scores["penalty_score"], 10.0)
        self.assertAlmostEqual(res.metadata["volatility_stability"], 8.0)
        self.assertTrue(any("異常ボラティリティ" in r for r in res.reasons))

    def test_extreme_volatility_penalty_by_volatility_ratio(self):
        # R001スコアが中程度でも volatility_ratio >= 2.0 なら異常過熱ペナルティが発動する
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 80.0,
                "T001_TrendStrengthScore": 80.0,
                "P001_PullbackScore": 80.0,
                "P002_BreakoutScore": 80.0,
                "R001_VolatilityScore": 60.0,
            },
            metadata_map={
                "R001_VolatilityScore": {"volatility_ratio": 2.2},
            },
        )
        res = self.calculator.calculate([fs], [])[0]
        self.assertAlmostEqual(res.sub_scores["penalty_score"], 10.0)
        self.assertAlmostEqual(res.metadata["volatility_stability"], 60.0)
        self.assertTrue(any("異常ボラティリティ" in r for r in res.reasons))

    def test_pullback_strategy_dominant_with_bonuses(self):
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 90.0,
                "T001_TrendStrengthScore": 80.0,  # trend_env = 85.0
                "P001_PullbackScore": 90.0,
                "P002_BreakoutScore": 40.0,
                "O001_MomentumScore": 70.0,
                "V001_VolumeScore": 50.0,
                "R001_VolatilityScore": 50.0,  # vol_stability = 50.0
                "F001_ProfitabilityScore": 80.0,
                "F002_GrowthScore": 80.0,
            }
        )
        ps = self._build_pattern_set(
            {
                "R001_DoubleBottom": 80.0,  # +8.0
                "P001_Hammer": 60.0,  # +3.0
            }
        )
        res = self.calculator.calculate([fs], [ps])[0]
        self.assertEqual(res.strategy_type, "pullback")
        self.assertAlmostEqual(res.sub_scores["pullback_strategy_score"], 89.9)
        self.assertAlmostEqual(res.sub_scores["breakout_strategy_score"], 55.5)
        self.assertAlmostEqual(res.total_score, 89.9)

    def test_breakout_strategy_dominant(self):
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 80.0,
                "T001_TrendStrengthScore": 80.0,  # trend_env = 80.0
                "P001_PullbackScore": 40.0,
                "P002_BreakoutScore": 95.0,
                "O001_MomentumScore": 80.0,
                "V001_VolumeScore": 90.0,
                "R001_VolatilityScore": 50.0,
                "F001_ProfitabilityScore": 70.0,
            }
        )
        res = self.calculator.calculate([fs], [])[0]
        self.assertEqual(res.strategy_type, "breakout")
        self.assertAlmostEqual(res.sub_scores["breakout_strategy_score"], 87.5)
        self.assertAlmostEqual(res.sub_scores["pullback_strategy_score"], 61.3)
        self.assertAlmostEqual(res.total_score, 87.5)

    def test_missing_fundamentals_neutral_50(self):
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 80.0,
                "T001_TrendStrengthScore": 80.0,
                "P001_PullbackScore": 80.0,
                "P002_BreakoutScore": 60.0,
            }
        )
        res = self.calculator.calculate([fs], [])[0]
        self.assertAlmostEqual(res.sub_scores["fundamental_score"], 50.0)
        self.assertTrue(any("中立値(50.0)" in r for r in res.reasons))

    def test_key_levels_and_risk_metrics_with_ohlcv_and_indicators(self):
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 80.0,
                "T001_TrendStrengthScore": 80.0,
                "P001_PullbackScore": 80.0,
                "P002_BreakoutScore": 70.0,
                "R001_VolatilityScore": 60.0,
            },
            metadata_map={
                "R001_VolatilityScore": {"tr_today": 30.0, "avg_atr": 20.0},
            },
        )
        ohlcv = OhlcvModel(
            symbol=self.symbol,
            date=self.target_date,
            open=1080.0,
            high=1120.0,
            low=1070.0,
            close=1100.0,
            volume=3000,
        )
        ind_set = IndicatorSetModel(
            symbol=self.symbol,
            date=self.target_date,
            indicators={
                "SMA5": 1050.0,
                "SMA25": 1000.0,
                "SMA75": 950.0,
                "HIGHEST_HIGH_20": 1150.0,
                "LOWEST_LOW_20": 920.0,
                "ATR14": 22.0,
                "VOLUME_RATIO": 1.8,
            },
        )
        res = self.calculator.calculate([fs], [], ohlcv_data=[ohlcv], indicator_sets=[ind_set])[0]
        self.assertAlmostEqual(res.key_levels["close"], 1100.0)
        self.assertAlmostEqual(res.key_levels["sma25"], 1000.0)
        self.assertAlmostEqual(res.key_levels["highest_high"], 1150.0)
        self.assertAlmostEqual(res.key_levels["lowest_low"], 920.0)
        self.assertAlmostEqual(res.key_levels["sma25_deviation_pct"], 10.0)
        self.assertAlmostEqual(res.risk_metrics["atr"], 22.0)
        self.assertAlmostEqual(res.risk_metrics["atr_pct"], (22.0 / 1100.0) * 100.0)
        self.assertAlmostEqual(res.risk_metrics["volatility_ratio"], 1.5)
        self.assertAlmostEqual(res.risk_metrics["volume_ratio"], 1.8)

    def test_key_levels_and_risk_metrics_fallback_from_metadata(self):
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 80.0,
                "T001_TrendStrengthScore": 80.0,
                "P001_PullbackScore": 80.0,
                "P002_BreakoutScore": 70.0,
                "V001_VolumeScore": 75.0,
                "R001_VolatilityScore": 60.0,
            },
            metadata_map={
                "P001_PullbackScore": {
                    "close": 1020.0,
                    "sma5": 1010.0,
                    "sma25": 1000.0,
                    "sma75": 900.0,
                },
                "P002_BreakoutScore": {
                    "close": 1020.0,
                    "highest_high": 1050.0,
                },
                "R001_VolatilityScore": {
                    "close": 1020.0,
                    "tr_today": 24.0,
                    "avg_atr": 20.0,
                },
                "V001_VolumeScore": {
                    "volume": 2000,
                    "avg_volume_25": 1000.0,
                },
            },
        )
        res = self.calculator.calculate([fs], [])[0]
        self.assertAlmostEqual(res.key_levels["close"], 1020.0)
        self.assertAlmostEqual(res.key_levels["sma25"], 1000.0)
        self.assertAlmostEqual(res.key_levels["highest_high"], 1050.0)
        self.assertIsNone(res.key_levels["lowest_low"])
        self.assertAlmostEqual(res.key_levels["sma25_deviation_pct"], 2.0)
        self.assertAlmostEqual(res.risk_metrics["atr"], 20.0)
        self.assertAlmostEqual(res.risk_metrics["atr_pct"], (20.0 / 1020.0) * 100.0)
        self.assertAlmostEqual(res.risk_metrics["volatility_ratio"], 1.2)
        self.assertAlmostEqual(res.risk_metrics["volume_ratio"], 2.0)

    def test_score_manager_integration_and_registry(self):
        registered_ids = [s["score_id"] for s in score_registry.list_score_calculators()]
        self.assertIn("S001_OverallScore", registered_ids)
        self.assertIn("S002_StrategyScore", registered_ids)

        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 85.0,
                "T001_TrendStrengthScore": 85.0,
                "P001_PullbackScore": 85.0,
                "P002_BreakoutScore": 65.0,
            }
        )
        ps = self._build_pattern_set({"R001_DoubleBottom": 50.0})
        ohlcv = OhlcvModel(
            symbol=self.symbol,
            date=self.target_date,
            open=1000.0,
            high=1030.0,
            low=990.0,
            close=1020.0,
            volume=1500,
        )
        ind_set = IndicatorSetModel(
            symbol=self.symbol,
            date=self.target_date,
            indicators={
                "SMA5": 1010.0,
                "SMA25": 1000.0,
                "SMA75": 950.0,
                "HIGHEST_HIGH_20": 1050.0,
                "LOWEST_LOW_20": 930.0,
                "ATR14": 18.0,
                "VOLUME_RATIO": 1.3,
            },
        )

        manager = ScoreManager()
        all_results = manager.calculate_scores(
            [fs], [ps], ohlcv_data=[ohlcv], indicator_sets=[ind_set]
        )
        result_ids = {r.score_id for r in all_results}
        self.assertEqual(result_ids, {"S001_OverallScore", "S002_StrategyScore"})

        strategy_only = manager.calculate_scores(
            [fs],
            [ps],
            score_ids=["S002_StrategyScore"],
            ohlcv_data=[ohlcv],
            indicator_sets=[ind_set],
        )
        self.assertEqual(len(strategy_only), 1)
        self.assertAlmostEqual(strategy_only[0].key_levels["lowest_low"], 930.0)
        self.assertAlmostEqual(strategy_only[0].risk_metrics["volume_ratio"], 1.3)

    def test_gate2_only_breakout_eligible_uses_breakout_score_as_total(self):
        # 押し目スコアの方が高く見えても P001 < 55 で押し目不成立、P002 >= 55 でブレイクアウト成立時は breakout スコアを採用
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 100.0,
                "T001_TrendStrengthScore": 100.0,
                "P001_PullbackScore": 50.0,   # < 55 (押し目セットアップ未達)
                "P002_BreakoutScore": 65.0,   # >= 55 (ブレイクアウト成立)
                "V001_VolumeScore": 75.0,
                "O001_MomentumScore": 90.0,
                "R001_VolatilityScore": 50.0,
                "F001_ProfitabilityScore": 90.0,
            }
        )
        # DoubleBottom と Hammer で押し目スコアを意図的にブレイクアウトより高く押し上げる
        ps = self._build_pattern_set({"R001_DoubleBottom": 100.0, "P001_Hammer": 100.0})
        res = self.calculator.calculate([fs], [ps])[0]
        self.assertGreater(res.sub_scores["pullback_strategy_score"], res.sub_scores["breakout_strategy_score"])
        self.assertEqual(res.strategy_type, "breakout")
        self.assertAlmostEqual(res.total_score, res.sub_scores["breakout_strategy_score"])

    def test_gate2_both_setups_ineligible_returns_watch_and_capped_score(self):
        # トレンド環境・ファンダが良好でも P001 < 55 かつ P002 < 55 なら watch かつ watch_score_cap(59.0) 以下
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 100.0,
                "T001_TrendStrengthScore": 100.0,
                "P001_PullbackScore": 50.0,   # < 55
                "P002_BreakoutScore": 50.0,   # < 55
                "V001_VolumeScore": 90.0,
                "O001_MomentumScore": 90.0,
                "R001_VolatilityScore": 50.0,
                "F001_ProfitabilityScore": 90.0,
            }
        )
        ps = self._build_pattern_set({"R001_DoubleBottom": 100.0})
        res = self.calculator.calculate([fs], [ps])[0]
        self.assertEqual(res.strategy_type, "watch")
        self.assertLessEqual(res.total_score, self.calculator.config.watch_score_cap)
        self.assertTrue(any("主軸セットアップ条件" in r for r in res.reasons))

    def test_strategy_specific_rsi_bell_and_overheat_penalty(self):
        base_scores = {
            "M001_MAAlignmentScore": 80.0,
            "T001_TrendStrengthScore": 80.0,
            "P001_PullbackScore": 75.0,
            "P002_BreakoutScore": 75.0,
            "O001_MomentumScore": 60.0,
            "V001_VolumeScore": 70.0,
            "R001_VolatilityScore": 60.0,
        }
        # RSI14=48 (押し目理想帯 40〜60 内、ブレイク理想帯 55〜75 未満)
        fs_pullback_rsi = self._build_feature_set(
            base_scores,
            metadata_map={"O001_MomentumScore": {"rsi14": 48.0}},
        )
        res_pb = self.calculator.calculate([fs_pullback_rsi], [])[0]

        # RSI14=70 (ブレイク理想帯 55〜75 内、押し目理想帯超え)
        fs_breakout_rsi = self._build_feature_set(
            base_scores,
            metadata_map={"O001_MomentumScore": {"rsi14": 70.0}},
        )
        res_bo = self.calculator.calculate([fs_breakout_rsi], [])[0]

        self.assertGreater(
            res_pb.sub_scores["pullback_strategy_score"],
            res_bo.sub_scores["pullback_strategy_score"],
        )
        self.assertGreater(
            res_bo.sub_scores["breakout_strategy_score"],
            res_pb.sub_scores["breakout_strategy_score"],
        )

        # indicator_set フォールバック＋RSI14 > 80 過熱減点
        fs_no_meta_rsi = self._build_feature_set(base_scores)
        ind_overheat = IndicatorSetModel(
            symbol=self.symbol,
            date=self.target_date,
            indicators={"RSI14": 85.0},
        )
        res_overheat = self.calculator.calculate(
            [fs_no_meta_rsi], [], indicator_sets=[ind_overheat]
        )[0]
        self.assertAlmostEqual(
            res_overheat.sub_scores["penalty_score"],
            self.calculator.config.rsi_overheat_penalty,
        )
        self.assertTrue(any("RSI過熱" in r for r in res_overheat.reasons))

    def test_short_rsi_rebound_bonus(self):
        base_scores = {
            "M001_MAAlignmentScore": 80.0,
            "T001_TrendStrengthScore": 80.0,
            "P001_PullbackScore": 75.0,
            "P002_BreakoutScore": 75.0,
            "O001_MomentumScore": 65.0,
            "V001_VolumeScore": 65.0,
            "R001_VolatilityScore": 60.0,
        }
        fs_no_rebound = self._build_feature_set(
            base_scores,
            metadata_map={"O001_MomentumScore": {"prev_short_rsi": 40.0, "short_rsi": 50.0}},
        )
        fs_rebound = self._build_feature_set(
            base_scores,
            metadata_map={"O001_MomentumScore": {"prev_short_rsi": 30.0, "short_rsi": 42.0}},
        )
        res_base = self.calculator.calculate([fs_no_rebound], [])[0]
        res_reb = self.calculator.calculate([fs_rebound], [])[0]

        self.assertAlmostEqual(
            res_reb.sub_scores["pullback_strategy_score"] - res_base.sub_scores["pullback_strategy_score"],
            self.calculator.config.short_rsi_rebound_bonus,
        )
        self.assertAlmostEqual(
            res_reb.sub_scores["breakout_strategy_score"],
            res_base.sub_scores["breakout_strategy_score"],
        )
        self.assertTrue(any("短期RSI反転" in r for r in res_reb.reasons))

    def test_pullback_dryup_rebound_bonus(self):
        base_scores = {
            "M001_MAAlignmentScore": 80.0,
            "T001_TrendStrengthScore": 80.0,
            "P001_PullbackScore": 75.0,
            "P002_BreakoutScore": 75.0,
            "O001_MomentumScore": 65.0,
            "V001_VolumeScore": 65.0,
            "R001_VolatilityScore": 60.0,
        }
        fs_normal = self._build_feature_set(
            base_scores,
            metadata_map={"V001_VolumeScore": {"pullback_dryup_rebound": False}},
        )
        fs_dryup = self._build_feature_set(
            base_scores,
            metadata_map={"V001_VolumeScore": {"pullback_dryup_rebound": True}},
        )
        res_normal = self.calculator.calculate([fs_normal], [])[0]
        res_dryup = self.calculator.calculate([fs_dryup], [])[0]

        self.assertAlmostEqual(
            res_dryup.sub_scores["pullback_strategy_score"] - res_normal.sub_scores["pullback_strategy_score"],
            self.calculator.config.pullback_dryup_rebound_bonus,
        )
        self.assertAlmostEqual(
            res_dryup.sub_scores["breakout_strategy_score"],
            res_normal.sub_scores["breakout_strategy_score"],
        )
        self.assertTrue(any("押し目売り枯れ" in r for r in res_dryup.reasons))

    def test_sma75_dev_overheat_penalty(self):
        base_scores = {
            "M001_MAAlignmentScore": 80.0,
            "T001_TrendStrengthScore": 80.0,
            "P001_PullbackScore": 75.0,
            "P002_BreakoutScore": 75.0,
            "O001_MomentumScore": 70.0,
            "V001_VolumeScore": 70.0,
            "R001_VolatilityScore": 60.0,
        }
        # 乖離率 (1150 - 1000)/1000 = 15% <= 25% (ペナルティなし)
        fs_ok = self._build_feature_set(
            base_scores,
            metadata_map={"P001_PullbackScore": {"close": 1150.0, "sma75": 1000.0}},
        )
        # 乖離率 (1300 - 1000)/1000 = 30% > 25% (ペナルティあり)
        fs_overheat = self._build_feature_set(
            base_scores,
            metadata_map={"P001_PullbackScore": {"close": 1300.0, "sma75": 1000.0}},
        )
        res_ok = self.calculator.calculate([fs_ok], [])[0]
        res_oh = self.calculator.calculate([fs_overheat], [])[0]

        expected_pen = self.calculator.config.sma75_dev_overheat_penalty
        self.assertAlmostEqual(res_oh.sub_scores["penalty_score"], expected_pen)
        self.assertAlmostEqual(
            res_ok.sub_scores["pullback_strategy_score"] - res_oh.sub_scores["pullback_strategy_score"],
            expected_pen,
        )
        self.assertAlmostEqual(
            res_ok.sub_scores["breakout_strategy_score"] - res_oh.sub_scores["breakout_strategy_score"],
            expected_pen,
        )
        self.assertTrue(any("75日線乖離過熱" in r for r in res_oh.reasons))

    def test_gap_up_overheat_penalty(self):
        base_scores = {
            "M001_MAAlignmentScore": 80.0,
            "T001_TrendStrengthScore": 80.0,
            "P001_PullbackScore": 75.0,
            "P002_BreakoutScore": 80.0,
            "O001_MomentumScore": 70.0,
            "V001_VolumeScore": 75.0,
            "R001_VolatilityScore": 60.0,
        }
        fs_normal = self._build_feature_set(
            base_scores,
            metadata_map={"P002_BreakoutScore": {"gap_pct": 0.03}},
        )
        fs_gap = self._build_feature_set(
            base_scores,
            metadata_map={"P002_BreakoutScore": {"gap_pct": 0.09}},
        )
        res_normal = self.calculator.calculate([fs_normal], [])[0]
        res_gap = self.calculator.calculate([fs_gap], [])[0]

        self.assertAlmostEqual(
            res_normal.sub_scores["breakout_strategy_score"] - res_gap.sub_scores["breakout_strategy_score"],
            self.calculator.config.gap_up_overheat_penalty,
        )
        # 押し目戦略には影響しない
        self.assertAlmostEqual(
            res_gap.sub_scores["pullback_strategy_score"],
            res_normal.sub_scores["pullback_strategy_score"],
        )
        self.assertTrue(any("大幅ギャップアップ過熱" in r for r in res_gap.reasons))

    def test_nan_and_inf_guards(self):
        # _calc_rsi_bell_score に NaN/inf を渡しても満点にならず中立 50.0 を返す
        self.assertEqual(self.calculator._calc_rsi_bell_score(float("nan"), 40.0, 60.0), 50.0)
        self.assertEqual(self.calculator._calc_rsi_bell_score(float("inf"), 40.0, 60.0), 50.0)

        # metadata に NaN/inf が混入しても None として安全にフォールバックし例外・不正満点にならない
        fs_nan = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 80.0,
                "T001_TrendStrengthScore": 80.0,
                "P001_PullbackScore": 75.0,
                "P002_BreakoutScore": 75.0,
                "O001_MomentumScore": 60.0,
                "V001_VolumeScore": 70.0,
                "R001_VolatilityScore": 60.0,
            },
            metadata_map={
                "O001_MomentumScore": {
                    "rsi14": float("nan"),
                    "short_rsi": float("inf"),
                    "prev_short_rsi": 20.0,
                },
                "P002_BreakoutScore": {"gap_pct": float("nan")},
                "R001_VolatilityScore": {"volatility_ratio": float("inf")},
            },
        )
        fs_plain = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 80.0,
                "T001_TrendStrengthScore": 80.0,
                "P001_PullbackScore": 75.0,
                "P002_BreakoutScore": 75.0,
                "O001_MomentumScore": 60.0,
                "V001_VolumeScore": 70.0,
                "R001_VolatilityScore": 60.0,
            }
        )
        res_nan = self.calculator.calculate([fs_nan], [])[0]
        res_plain = self.calculator.calculate([fs_plain], [])[0]
        self.assertAlmostEqual(
            res_nan.sub_scores["pullback_strategy_score"],
            res_plain.sub_scores["pullback_strategy_score"],
        )
        self.assertAlmostEqual(
            res_nan.sub_scores["breakout_strategy_score"],
            res_plain.sub_scores["breakout_strategy_score"],
        )
        self.assertAlmostEqual(res_nan.sub_scores["penalty_score"], 0.0)

    def test_fundamental_score_includes_f006_shareholder_return_score(self):
        self.assertIn("F006_ShareholderReturnScore", FUNDAMENTAL_FEATURE_IDS)
        self.assertEqual(len(FUNDAMENTAL_FEATURE_IDS), 6)

        base_tech = {
            "M001_MAAlignmentScore": 80.0,
            "T001_TrendStrengthScore": 80.0,
            "P001_PullbackScore": 80.0,
            "P002_BreakoutScore": 60.0,
            "O001_MomentumScore": 70.0,
            "V001_VolumeScore": 70.0,
            "R001_VolatilityScore": 60.0,
        }
        fs_all_f = self._build_feature_set(
            {
                **base_tech,
                "F001_ProfitabilityScore": 60.0,
                "F002_GrowthScore": 60.0,
                "F003_ValuationScore": 60.0,
                "F004_FinancialHealthScore": 60.0,
                "F005_EarningsQualityScore": 60.0,
                "F006_ShareholderReturnScore": 90.0,
            }
        )
        fs_f001_to_f005 = self._build_feature_set(
            {
                **base_tech,
                "F001_ProfitabilityScore": 60.0,
                "F002_GrowthScore": 60.0,
                "F003_ValuationScore": 60.0,
                "F004_FinancialHealthScore": 60.0,
                "F005_EarningsQualityScore": 60.0,
            }
        )
        res_all = self.calculator.calculate([fs_all_f], [])[0]
        res_5 = self.calculator.calculate([fs_f001_to_f005], [])[0]

        self.assertAlmostEqual(res_all.sub_scores["fundamental_score"], 65.0)
        self.assertAlmostEqual(res_5.sub_scores["fundamental_score"], 60.0)
        self.assertGreater(res_all.total_score, res_5.total_score)

    def test_market_context_adjustment_and_bearish_breakout_threshold(self):
        """MarketContext 注入時の加減点・sub_scores/metadata記録・bearishレジーム時のブレイクアウト閾値引き上げを検証"""
        base_tech = {
            "M001_MAAlignmentScore": 70.0,
            "T001_TrendStrengthScore": 70.0,
            "P001_PullbackScore": 70.0,
            "P002_BreakoutScore": 65.0,
            "O001_MomentumScore": 65.0,
            "V001_VolumeScore": 65.0,
            "R001_VolatilityScore": 65.0,
        }
        fs = self._build_feature_set(base_tech)
        base_res = self.calculator.calculate([fs], [])[0]
        base_bo_score = base_res.sub_scores["breakout_strategy_score"]
        base_pb_score = base_res.sub_scores["pullback_strategy_score"]

        # 1. プラス補正 (+5.0) & bullish レジーム -> 両戦略とも +5.0 点され、sub_scores / metadata / reasons に記録される
        bull_ctx = MarketContextModel(
            as_of_date=self.target_date,
            is_active=True,
            universe_size=30,
            breadth_ratio=0.72,
            regime="bullish",
            breakout_threshold_delta=0.0,
            symbol_metrics={
                self.symbol: SymbolMarketMetricsModel(
                    symbol=self.symbol,
                    bar_date=self.target_date,
                    sector_33="電気機器",
                    rs_percentile=88.0,
                    sector_momentum_score=76.0,
                    relative_valuation_z=1.25,
                    relative_valuation_score=75.0,
                    rs_adjustment=3.0,
                    sector_momentum_adjustment=1.0,
                    relative_valuation_adjustment=1.0,
                    total_adjustment=5.0,
                )
            },
        )
        bull_res = self.calculator.calculate([fs], [], market_context=bull_ctx)[0]
        self.assertAlmostEqual(bull_res.sub_scores["pullback_strategy_score"], base_pb_score + 5.0)
        self.assertAlmostEqual(bull_res.sub_scores["breakout_strategy_score"], base_bo_score + 5.0)
        self.assertAlmostEqual(bull_res.sub_scores["market_context_adjustment"], 5.0)
        self.assertAlmostEqual(bull_res.sub_scores["rs_score"], 88.0)
        self.assertAlmostEqual(bull_res.sub_scores["sector_momentum_score"], 76.0)
        self.assertAlmostEqual(bull_res.sub_scores["relative_valuation_score"], 75.0)
        self.assertEqual(bull_res.metadata["market_regime"], "bullish")
        self.assertAlmostEqual(bull_res.metadata["market_breadth_ratio"], 0.72)
        self.assertTrue(any("市場コンテキスト補正" in r for r in bull_res.reasons))

        # 2. bearish レジーム (breakout_threshold_delta=8.0):
        #    ブレイクアウト専用銘柄 (breakout_score=65.0 >= 60.0 だが < 68.0) は watch 落ちし、
        #    押し目買い銘柄 (pullback_score=65.0 >= 60.0) は通常閾値のまま pullback 採用される
        fs_bo_only = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 70.0,
                "T001_TrendStrengthScore": 70.0,
                "P001_PullbackScore": 40.0,  # < 55
                "P002_BreakoutScore": 70.0,  # >= 55
                "O001_MomentumScore": 65.0,
                "V001_VolumeScore": 65.0,
                "R001_VolatilityScore": 65.0,
            }
        )
        fs_pb_only = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 70.0,
                "T001_TrendStrengthScore": 70.0,
                "P001_PullbackScore": 70.0,  # >= 55
                "P002_BreakoutScore": 40.0,  # < 55
                "O001_MomentumScore": 65.0,
                "V001_VolumeScore": 65.0,
                "R001_VolatilityScore": 65.0,
            }
        )
        bear_ctx = MarketContextModel(
            as_of_date=self.target_date,
            is_active=True,
            universe_size=30,
            breadth_ratio=0.30,
            regime="bearish",
            breakout_threshold_delta=8.0,
            symbol_metrics={
                self.symbol: SymbolMarketMetricsModel(
                    symbol=self.symbol,
                    bar_date=self.target_date,
                    total_adjustment=0.0,
                )
            },
        )
        res_bo_bear = self.calculator.calculate([fs_bo_only], [], market_context=bear_ctx)[0]
        res_pb_bear = self.calculator.calculate([fs_pb_only], [], market_context=bear_ctx)[0]
        self.assertGreaterEqual(res_bo_bear.sub_scores["breakout_strategy_score"], 60.0)
        self.assertLess(res_bo_bear.sub_scores["breakout_strategy_score"], 68.0)
        self.assertEqual(res_bo_bear.strategy_type, "watch")
        self.assertTrue(any("地合い悪化レジーム" in r for r in res_bo_bear.reasons))
        self.assertEqual(res_pb_bear.strategy_type, "pullback")

        # 3. 第1関門未達キャップ (35.0) や高信頼度ダブルトップキャップ (40.0) は +10.0 補正後も維持される
        fs_gate1_fail = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 30.0,
                "T001_TrendStrengthScore": 30.0,
                "P001_PullbackScore": 90.0,
                "P002_BreakoutScore": 90.0,
            }
        )
        boost_ctx = MarketContextModel(
            as_of_date=self.target_date,
            is_active=True,
            universe_size=30,
            regime="bullish",
            symbol_metrics={
                self.symbol: SymbolMarketMetricsModel(
                    symbol=self.symbol,
                    bar_date=self.target_date,
                    total_adjustment=10.0,
                )
            },
        )
        res_cap = self.calculator.calculate([fs_gate1_fail], [], market_context=boost_ctx)[0]
        self.assertLessEqual(res_cap.total_score, self.calculator.config.gate1_failed_cap)
        self.assertEqual(res_cap.strategy_type, "watch")

        # 4. 過去日データや is_active=False の MarketContext では無補正結果と一致する
        past_dt = self.target_date - timedelta(days=5)
        fs_past = FeatureSetModel(symbol=self.symbol, date=past_dt, results=fs.results)
        res_past_plain = self.calculator.calculate([fs_past], [])[0]
        res_past_with_ctx = self.calculator.calculate([fs_past], [], market_context=bull_ctx)[0]
        self.assertEqual(res_past_with_ctx.total_score, res_past_plain.total_score)
        self.assertNotIn("market_context_adjustment", res_past_with_ctx.sub_scores)

        inactive_ctx = MarketContextModel(
            as_of_date=self.target_date,
            is_active=False,
            inactive_reason="insufficient_universe",
            universe_size=5,
        )
        res_inactive = self.calculator.calculate([fs], [], market_context=inactive_ctx)[0]
        self.assertEqual(res_inactive.total_score, base_res.total_score)
        self.assertNotIn("market_context_adjustment", res_inactive.sub_scores)

        # 5. pullback_adjustment / breakout_adjustment の戦略別適用と breakout_score_penalty のブレイク限定減点
        asym_ctx = MarketContextModel(
            as_of_date=self.target_date,
            is_active=True,
            universe_size=30,
            breadth_ratio=0.30,
            regime="bearish",
            breakout_threshold_delta=8.0,
            breakout_score_penalty=6.0,
            symbol_metrics={
                self.symbol: SymbolMarketMetricsModel(
                    symbol=self.symbol,
                    bar_date=self.target_date,
                    pullback_adjustment=2.5,
                    breakout_adjustment=5.0,
                    total_adjustment=5.0,
                )
            },
        )
        res_asym = self.calculator.calculate([fs], [], market_context=asym_ctx)[0]
        self.assertAlmostEqual(res_asym.sub_scores["pullback_strategy_score"], base_pb_score + 2.5)
        self.assertAlmostEqual(
            res_asym.sub_scores["breakout_strategy_score"],
            base_bo_score + 5.0 - 6.0,
        )
        self.assertEqual(res_asym.metadata["market_context"]["breakout_score_penalty"], 6.0)
        self.assertAlmostEqual(res_asym.metadata["market_context"]["pullback_adjustment"], 2.5)
        self.assertAlmostEqual(res_asym.metadata["market_context"]["breakout_adjustment"], 5.0)

        # 6. bar_date=None かつ as_of_date != feature_set.date の場合は過去日へ誤適用されない
        future_as_of = self.target_date + timedelta(days=3)
        none_bar_future_ctx = MarketContextModel(
            as_of_date=future_as_of,
            is_active=True,
            universe_size=30,
            regime="bearish",
            breakout_threshold_delta=8.0,
            breakout_score_penalty=6.0,
            symbol_metrics={
                self.symbol: SymbolMarketMetricsModel(
                    symbol=self.symbol,
                    bar_date=None,
                    pullback_adjustment=5.0,
                    breakout_adjustment=5.0,
                    total_adjustment=5.0,
                )
            },
        )
        res_mismatch = self.calculator.calculate(
            [fs], [], market_context=none_bar_future_ctx
        )[0]
        self.assertAlmostEqual(res_mismatch.total_score, base_res.total_score)
        self.assertNotIn("market_context_adjustment", res_mismatch.sub_scores)

        # 7. MarketContext 内の補正・閾値・ペナルティに NaN/inf が混入しても 100.0 へ化けず 0.0 フォールバック
        nan_ctx = MarketContextModel(
            as_of_date=self.target_date,
            is_active=True,
            universe_size=30,
            regime="bearish",
            breakout_threshold_delta=float("nan"),
            breakout_score_penalty=float("inf"),
            symbol_metrics={
                self.symbol: SymbolMarketMetricsModel(
                    symbol=self.symbol,
                    bar_date=self.target_date,
                    pullback_adjustment=float("nan"),
                    breakout_adjustment=float("inf"),
                    total_adjustment=float("nan"),
                )
            },
        )
        res_nan_ctx = self.calculator.calculate([fs], [], market_context=nan_ctx)[0]
        self.assertAlmostEqual(res_nan_ctx.sub_scores["pullback_strategy_score"], base_pb_score)
        self.assertAlmostEqual(res_nan_ctx.sub_scores["breakout_strategy_score"], base_bo_score)
        self.assertAlmostEqual(res_nan_ctx.sub_scores["market_context_adjustment"], 0.0)

    def test_fundamental_weighted_average_and_fallbacks(self):
        """ファンダメンタルズ特徴量別重み（加重平均・欠損時再配分・非正/非有限重みガード）を検証する"""
        base_tech = {
            "M001_MAAlignmentScore": 80.0,
            "T001_TrendStrengthScore": 80.0,
            "P001_PullbackScore": 75.0,
            "P002_BreakoutScore": 50.0,
            "O001_MomentumScore": 65.0,
            "V001_VolumeScore": 60.0,
            "R001_VolatilityScore": 70.0,
        }
        full_fund = {
            "F001_ProfitabilityScore": 40.0,
            "F002_GrowthScore": 80.0,
            "F003_ValuationScore": 100.0,
            "F004_FinancialHealthScore": 20.0,
            "F005_EarningsQualityScore": 60.0,
            "F006_ShareholderReturnScore": 60.0,
        }
        fs_full = self._build_feature_set({**base_tech, **full_fund})

        # 1. デフォルト設定（全て 1.0）では単純平均 (40+80+100+20+60+60)/6 = 60.0 と一致
        res_default = self.calculator.calculate([fs_full], [])[0]
        self.assertAlmostEqual(res_default.sub_scores["fundamental_score"], 60.0, places=4)

        # 2. 非均等重み付けで加重平均が正しく算出される
        weighted_cfg = StrategyScoreConfig(
            fundamental_weight_f001=0.05,
            fundamental_weight_f002=0.20,
            fundamental_weight_f003=0.50,
            fundamental_weight_f004=0.05,
            fundamental_weight_f005=0.05,
            fundamental_weight_f006=0.15,
        )
        weighted_calc = StrategyScoreCalculator(config=weighted_cfg)
        res_weighted = weighted_calc.calculate([fs_full], [])[0]
        expected_full = (
            40.0 * 0.05
            + 80.0 * 0.20
            + 100.0 * 0.50
            + 20.0 * 0.05
            + 60.0 * 0.05
            + 60.0 * 0.15
        ) / 1.0
        self.assertAlmostEqual(
            res_weighted.sub_scores["fundamental_score"], expected_full, places=4
        )

        # 3. 一部欠損（F003, F006 のみ存在）時は取得可能項目の重み合計(0.65)で自動再配分
        fs_partial = self._build_feature_set(
            {
                **base_tech,
                "F003_ValuationScore": 100.0,
                "F006_ShareholderReturnScore": 60.0,
            }
        )
        res_partial = weighted_calc.calculate([fs_partial], [])[0]
        expected_partial = (100.0 * 0.50 + 60.0 * 0.15) / (0.50 + 0.15)
        self.assertAlmostEqual(
            res_partial.sub_scores["fundamental_score"], expected_partial, places=4
        )

        # 4. すべての重みが 0 以下 / 非有限の場合は中立 50.0 へフォールバックする
        zero_cfg = StrategyScoreConfig(
            fundamental_weight_f001=0.0,
            fundamental_weight_f002=-1.0,
            fundamental_weight_f003=float("nan"),
            fundamental_weight_f004=float("inf"),
            fundamental_weight_f005=0.0,
            fundamental_weight_f006=0.0,
        )
        zero_calc = StrategyScoreCalculator(config=zero_cfg)
        res_zero = zero_calc.calculate([fs_full], [])[0]
        self.assertAlmostEqual(res_zero.sub_scores["fundamental_score"], 50.0, places=4)
        self.assertTrue(any("中立値(50.0)" in r for r in res_zero.reasons))

        # 5. 一部の特徴量スコアが NaN / inf の場合は当該項目のみ除外し残りで加重平均する
        fs_nan_score = self._build_feature_set(
            {
                **base_tech,
                "F002_GrowthScore": float("nan"),
                "F003_ValuationScore": 100.0,
                "F004_FinancialHealthScore": float("inf"),
                "F006_ShareholderReturnScore": 60.0,
            }
        )
        res_nan_score = weighted_calc.calculate([fs_nan_score], [])[0]
        self.assertAlmostEqual(
            res_nan_score.sub_scores["fundamental_score"], expected_partial, places=4
        )

    def _build_bars(
        self,
        closes: list[float],
        opens: list[float] | None = None,
        volumes: list[int] | None = None,
        high_pad: float = 10.0,
        low_pad: float = 10.0,
        end_date: date | None = None,
    ) -> list[OhlcvModel]:
        from datetime import timedelta

        n = len(closes)
        last_dt = end_date or self.target_date
        start_dt = last_dt - timedelta(days=n - 1)
        bars: list[OhlcvModel] = []
        for idx in range(n):
            c = closes[idx]
            o = opens[idx] if opens is not None else c
            v = volumes[idx] if volumes is not None else 1_000_000
            bars.append(
                OhlcvModel(
                    symbol=self.symbol,
                    date=start_dt + timedelta(days=idx),
                    open=o,
                    high=max(o, c) + high_pad,
                    low=min(o, c) - low_pad,
                    close=c,
                    volume=v,
                )
            )
        return bars

    def test_new_guards_atr_selling_pressure_stall_upside_and_weak_sector(self):
        """ATR軽微減点・売り圧力(exclude/penalty)・当日陰線出来高増・高値圏失速・pullback上値余地・下位業種(地合い別)を検証"""
        from src.model.data_models import SectorMetricsModel

        base_tech = {
            "M001_MAAlignmentScore": 80.0,
            "T001_TrendStrengthScore": 80.0,
            "P001_PullbackScore": 75.0,
            "P002_BreakoutScore": 70.0,
            "O001_MomentumScore": 70.0,
            "V001_VolumeScore": 70.0,
            "R001_VolatilityScore": 70.0,
        }
        fs = self._build_feature_set(base_tech)
        plain_res = self.calculator.calculate([fs], [])[0]

        # 1. ATR 3.5〜4.5% 軽微減点（1,000円以上）
        atr_cfg = StrategyScoreConfig(
            atr_elevated_price_floor=1000.0,
            atr_elevated_min_pct=3.5,
            atr_elevated_max_pct=4.5,
            atr_elevated_penalty=4.0,
        )
        atr_ind = IndicatorSetModel(
            symbol=self.symbol,
            date=self.target_date,
            indicators={"ATR14": 80.0},  # 80 / 2000 = 4.0%
        )
        atr_bar = self._build_bars([2000.0])
        atr_res = StrategyScoreCalculator(atr_cfg).calculate([fs], [], ohlcv_data=atr_bar, indicator_sets=[atr_ind])[0]
        self.assertAlmostEqual(atr_res.sub_scores["penalty_score"], 4.0, places=4)

        # 2. 直近5営業日売り圧力（exclude と penalty 切替）＋当日陰線出来高増
        closes = [2000.0] * 30
        closes[-3] = 1920.0  # 前日比 -4.0%
        closes[-2] = 1940.0
        closes[-1] = 1930.0
        opens = list(closes)
        opens[-1] = 1950.0  # 当日陰線
        vols = [1_000_000] * 30
        vols[-3] = 1_500_000  # 1.5x
        vols[-1] = 1_300_000  # 1.3x
        sp_bars = self._build_bars(closes, opens=opens, volumes=vols)

        sp_exc_cfg = StrategyScoreConfig(
            selling_pressure_lookback_days=5,
            selling_pressure_drop_pct=-3.0,
            selling_pressure_volume_ratio=1.2,
            selling_pressure_mode="exclude",
            today_bearish_volume_ratio=1.2,
            today_bearish_volume_penalty=8.0,
        )
        sp_exc_res = StrategyScoreCalculator(sp_exc_cfg).calculate([fs], [], ohlcv_data=sp_bars)[0]
        self.assertTrue(any(r.startswith("売り圧力(") for r in sp_exc_res.metadata["hard_exclusion_reasons"]))
        self.assertAlmostEqual(sp_exc_res.sub_scores["penalty_score"], 8.0, places=4)

        sp_pen_cfg = sp_exc_cfg.model_copy(
            update={"selling_pressure_mode": "penalty", "selling_pressure_penalty": 20.0}
        )
        sp_pen_res = StrategyScoreCalculator(sp_pen_cfg).calculate([fs], [], ohlcv_data=sp_bars)[0]
        self.assertEqual(sp_pen_res.metadata["hard_exclusion_reasons"], [])
        self.assertAlmostEqual(sp_pen_res.sub_scores["penalty_score"], 28.0, places=4)

        # 3. 高値圏失速（60日安値比 +25% かつ SMA25傾き -0.5%）
        stall_bars = self._build_bars([1600.0] + [2000.0] * 29)
        stall_inds = [
            IndicatorSetModel(
                symbol=self.symbol,
                date=bar.date,
                indicators={"SMA25": 2020.0 if idx < 25 else 2000.0},
            )
            for idx, bar in enumerate(stall_bars)
        ]
        stall_cfg = StrategyScoreConfig(
            high_zone_stall_gain_pct=20.0,
            high_zone_stall_max_sma25_slope_pct=0.0,
            high_zone_stall_mode="penalty",
            high_zone_stall_penalty=15.0,
        )
        stall_res = StrategyScoreCalculator(stall_cfg).calculate([fs], [], ohlcv_data=stall_bars, indicator_sets=stall_inds)[0]
        self.assertTrue(stall_res.metadata["guard_metrics"]["high_zone_stall"])
        self.assertAlmostEqual(stall_res.sub_scores["penalty_score"], 15.0, places=4)

        # 4. pullback 上値余地不足（breakout スコアには非適用）
        upside_bars = self._build_bars([2000.0] * 20, high_pad=20.0)  # 高値2020 -> +1.0%
        upside_cfg = StrategyScoreConfig(
            pullback_min_upside_pct=4.5,
            pullback_low_upside_penalty=12.0,
        )
        upside_res = StrategyScoreCalculator(upside_cfg).calculate([fs], [], ohlcv_data=upside_bars)[0]
        self.assertAlmostEqual(
            upside_res.sub_scores["pullback_strategy_score"],
            plain_res.sub_scores["pullback_strategy_score"] - 12.0,
            places=4,
        )
        self.assertAlmostEqual(
            upside_res.sub_scores["breakout_strategy_score"],
            plain_res.sub_scores["breakout_strategy_score"],
            places=4,
        )

        # 5. 下位業種ガード: neutral では除外、bearish では軽微減点のみ
        ws_cfg = StrategyScoreConfig(
            weak_sector_momentum_threshold=30.0,
            weak_sector_above_sma25_threshold=0.25,
            weak_sector_mode="exclude",
            weak_sector_penalty=15.0,
            weak_sector_bearish_penalty=3.0,
        )
        sec_weak = SectorMetricsModel(
            sector_33="医薬品",
            member_count=10,
            is_sufficient=True,
            avg_return_20d=-2.0,
            above_sma25_ratio=0.10,
            sector_momentum_score=16.0,
        )
        neutral_ctx = MarketContextModel(
            as_of_date=self.target_date,
            is_active=True,
            universe_size=50,
            regime="neutral",
            sector_metrics={"医薬品": sec_weak},
            symbol_metrics={
                self.symbol: SymbolMarketMetricsModel(
                    symbol=self.symbol,
                    bar_date=self.target_date,
                    sector_33="医薬品",
                    sector_momentum_score=16.0,
                )
            },
        )
        ws_neutral = StrategyScoreCalculator(ws_cfg).calculate([fs], [], market_context=neutral_ctx)[0]
        self.assertIn("下位業種(医薬品:16.0)", ws_neutral.metadata["hard_exclusion_reasons"])

        bear_ctx = neutral_ctx.model_copy(update={"regime": "bearish"})
        ws_bear = StrategyScoreCalculator(ws_cfg).calculate([fs], [], market_context=bear_ctx)[0]
        self.assertEqual(ws_bear.metadata["hard_exclusion_reasons"], [])
        self.assertAlmostEqual(ws_bear.sub_scores["penalty_score"], 3.0, places=4)

    def test_breakout_consistency_guard_blocks_ana_pattern_and_reason_consistent(self):
        """2日続落・当日下落陰線・薄商いでは breakout 採用を抑止し、watch 理由文言に矛盾が出ないことを検証"""
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 88.0,
                "T001_TrendStrengthScore": 88.0,
                "P001_PullbackScore": 54.0,  # < 55
                "P002_BreakoutScore": 60.0,  # >= 55
                "O001_MomentumScore": 85.0,
                "V001_VolumeScore": 55.0,
                "R001_VolatilityScore": 65.0,
            }
        )
        closes = [3500.0] * 28 + [3480.0, 3455.0]  # 2日続落
        opens = [3500.0] * 28 + [3490.0, 3470.0]   # 当日陰線
        vols = [4_000_000] * 29 + [2_200_000]      # 0.55x
        bars = self._build_bars(closes, opens=opens, volumes=vols)

        cfg = StrategyScoreConfig(
            breakout_block_consecutive_down_days=2,
            breakout_block_bearish_down_day=True,
            breakout_min_volume_ratio=0.8,
        )
        res = StrategyScoreCalculator(cfg).calculate([fs], [], ohlcv_data=bars)[0]
        self.assertEqual(res.strategy_type, "watch")
        self.assertLessEqual(res.total_score, cfg.watch_score_cap)
        self.assertTrue(any("2日続落" in b for b in res.metadata["breakout_blocked_reasons"]))
        self.assertTrue(any("当日下落陰線" in b for b in res.metadata["breakout_blocked_reasons"]))
        self.assertTrue(any("出来高不足" in b for b in res.metadata["breakout_blocked_reasons"]))
        self.assertTrue(any("ブレイクアウト整合性ガード抑止" in r for r in res.reasons))
        self.assertFalse(any("エントリー基準" in r for r in res.reasons))

    def test_guard_edge_cases_validation_no_double_penalty_lookahead_and_reason(self):
        """モード検証・当日売り圧力二重減点防止・未来日非参照・押し目基準未達+breakout抑止文言を検証"""
        from datetime import timedelta
        from pydantic import ValidationError

        # 1. 不正な mode 文字列は ValidationError
        with self.assertRaises(ValidationError):
            StrategyScoreConfig(selling_pressure_mode="exlude")  # type: ignore[arg-type]

        # 2. 当日バーが急落陰線+出来高急増のとき、penalty モードでも二重減点しない
        closes = [2000.0] * 29 + [1900.0]  # 当日 -5.0%
        opens = [2000.0] * 29 + [1980.0]   # 当日陰線
        vols = [1_000_000] * 29 + [1_500_000]  # 1.5x
        bars_today_hit = self._build_bars(closes, opens=opens, volumes=vols)
        fs = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 80.0,
                "T001_TrendStrengthScore": 80.0,
                "P001_PullbackScore": 70.0,
                "P002_BreakoutScore": 70.0,
                "O001_MomentumScore": 70.0,
                "V001_VolumeScore": 70.0,
                "R001_VolatilityScore": 70.0,
            }
        )
        cfg_pen = StrategyScoreConfig(
            selling_pressure_lookback_days=5,
            selling_pressure_drop_pct=-3.0,
            selling_pressure_volume_ratio=1.2,
            selling_pressure_mode="penalty",
            selling_pressure_penalty=20.0,
            today_bearish_volume_ratio=1.2,
            today_bearish_volume_penalty=8.0,
        )
        res_pen = StrategyScoreCalculator(cfg_pen).calculate([fs], [], ohlcv_data=bars_today_hit)[0]
        self.assertAlmostEqual(res_pen.sub_scores["penalty_score"], 20.0, places=4)

        # 3. fs_date より未来日に急落大陰線・出来高急増を混入しても結果が変わらない（先読み防止）
        future_bars = list(self._build_bars([2000.0] * 30)) + [
            OhlcvModel(
                symbol=self.symbol,
                date=self.target_date + timedelta(days=1),
                open=2000.0,
                high=2005.0,
                low=1800.0,
                close=1800.0,
                volume=5_000_000,
            )
        ]
        cfg_exc = StrategyScoreConfig(
            selling_pressure_lookback_days=5,
            selling_pressure_drop_pct=-3.0,
            selling_pressure_volume_ratio=1.2,
            selling_pressure_mode="exclude",
        )
        res_clean = StrategyScoreCalculator(cfg_exc).calculate([fs], [], ohlcv_data=future_bars[:-1])[0]
        res_with_future = StrategyScoreCalculator(cfg_exc).calculate([fs], [], ohlcv_data=future_bars)[0]
        self.assertEqual(res_clean.metadata["hard_exclusion_reasons"], [])
        self.assertEqual(res_with_future.metadata["hard_exclusion_reasons"], [])
        self.assertAlmostEqual(res_clean.total_score, res_with_future.total_score, places=6)

        # 4. pullback セットアップOK(基準未達) かつ breakout セットアップOK(整合性ガード抑止) 時の理由文言
        fs_both_setup = self._build_feature_set(
            {
                "M001_MAAlignmentScore": 70.0,
                "T001_TrendStrengthScore": 70.0,
                "P001_PullbackScore": 56.0,  # >= 55 だがスコアは < 60
                "P002_BreakoutScore": 85.0,  # >= 55 かつ高スコアだがブロックされる
                "O001_MomentumScore": 45.0,
                "V001_VolumeScore": 45.0,
                "R001_VolatilityScore": 45.0,
            }
        )
        bars_block = self._build_bars(
            [3500.0] * 28 + [3480.0, 3455.0],
            opens=[3500.0] * 28 + [3490.0, 3470.0],
            volumes=[4_000_000] * 29 + [2_200_000],
        )
        cfg_block = StrategyScoreConfig(
            breakout_block_consecutive_down_days=2,
            breakout_block_bearish_down_day=True,
            breakout_min_volume_ratio=0.8,
        )
        res_block = StrategyScoreCalculator(cfg_block).calculate([fs_both_setup], [], ohlcv_data=bars_block)[0]
        self.assertEqual(res_block.strategy_type, "watch")
        self.assertTrue(any("ブレイクアウトは整合性ガードにより抑止され" in r for r in res_block.reasons))


if __name__ == "__main__":
    unittest.main()
