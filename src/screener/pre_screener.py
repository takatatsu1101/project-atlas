"""
事前スクリーニング（ユニバース・財務・流動性フィルタ）モジュール
"""

from datetime import date, datetime
import math
from typing import Dict, List, Optional, Tuple
from pydantic import BaseModel

from src.common.logger import get_logger
from src.data_collector.master import normalize_market_name
from src.model.data_models import FinancialModel, OhlcvModel, StockMasterModel

logger = get_logger(__name__)


def _normalize_date(value: date) -> date:
    """date / datetime を date 型へ正規化する。"""
    return value.date() if isinstance(value, datetime) else value


class PreScreeningCriteria(BaseModel):
    """事前スクリーニング条件"""
    target_markets: List[str] = ["プライム", "スタンダード"]
    min_revenue: Optional[float] = 10_000_000_000.0  # 最低売上高（100億円）
    min_total_assets: Optional[float] = None  # 最低総資産
    require_positive_operating_profit: bool = True  # 営業黒字必須
    require_positive_net_profit: bool = True  # 最終黒字必須
    min_roe: Optional[float] = 5.0  # 最低ROE（%）
    min_equity_ratio: Optional[float] = 20.0  # 最低自己資本比率（%）
    liquidity_lookback_days: int = 20  # 流動性判定の直近営業日数
    min_avg_trading_value: Optional[float] = 100_000_000.0  # 最低平均売買代金（1億円）
    min_avg_volume: Optional[int] = None  # 最低平均出来高
    min_close: Optional[float] = None  # 株価下限（円、例: 500.0）
    max_close: Optional[float] = None  # 株価上限（円、例: 5000.0 で1単元50万円以下）
    # 500〜999円帯などの低位帯品質ガード（デフォルト None で後方互換維持）
    low_price_upper_bound: Optional[float] = None
    low_price_min_avg_trading_value: Optional[float] = None
    low_price_min_atr_pct: Optional[float] = None
    low_price_max_atr_pct: Optional[float] = None
    # 通常帯の ATR14(%) 足切り（デフォルト None で後方互換維持）
    min_atr_pct: Optional[float] = None
    max_atr_pct: Optional[float] = None


class PreScreener:
    """通信前のユニバース絞り込みおよび流動性・品質ガード判定を行うクラス"""

    @staticmethod
    def compute_atr14_pct(
        ohlcv_list: List[OhlcvModel],
        as_of_date: Optional[date] = None,
        period: int = 14,
    ) -> Optional[float]:
        """
        as_of_date 以前の OHLCV から True Range の単純移動平均（IndicatorCalculator の ATR14 と同一式）で
        ATR(%) = ATR / latest_close * 100.0 を算出する。
        """
        if not ohlcv_list or period <= 0:
            return None

        norm_as_of = _normalize_date(as_of_date) if as_of_date is not None else None
        if norm_as_of is not None:
            eligible = [bar for bar in ohlcv_list if _normalize_date(bar.date) <= norm_as_of]
        else:
            eligible = list(ohlcv_list)

        if len(eligible) < period:
            return None

        eligible.sort(key=lambda bar: _normalize_date(bar.date))
        latest_close = float(eligible[-1].close)
        if not math.isfinite(latest_close) or latest_close <= 0.0:
            return None

        start_idx = len(eligible) - period
        true_ranges: List[float] = []
        for idx in range(start_idx, len(eligible)):
            bar = eligible[idx]
            high = float(bar.high)
            low = float(bar.low)
            if idx > 0:
                prev_close = float(eligible[idx - 1].close)
                tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
            else:
                tr = high - low
            if not math.isfinite(tr):
                return None
            true_ranges.append(tr)

        if len(true_ranges) < period:
            return None

        atr = sum(true_ranges) / period
        return (atr / latest_close) * 100.0

    def evaluate_universe_reasons(
        self,
        stock: StockMasterModel,
        financial_data: Optional[FinancialModel],
        criteria: Optional[PreScreeningCriteria] = None,
    ) -> List[str]:
        """
        単一銘柄に対して事前スクリーニング（市場区分・財務・規模）の除外理由タグリストを返す。
        空リストであれば通過。
        """
        cond = criteria or PreScreeningCriteria()
        target_markets_set = {normalize_market_name(m) for m in cond.target_markets}
        reasons: List[str] = []

        if target_markets_set and normalize_market_name(stock.market) not in target_markets_set:
            reasons.append(f"市場外({stock.market or '不明'})")

        if financial_data is None:
            reasons.append("財務データ欠損")
            return reasons

        if cond.min_revenue is not None:
            if financial_data.revenue is None or financial_data.revenue < cond.min_revenue:
                reasons.append("売上高不足")

        if cond.min_total_assets is not None:
            if financial_data.total_assets is None or financial_data.total_assets < cond.min_total_assets:
                reasons.append("総資産不足")

        if cond.require_positive_operating_profit:
            if financial_data.operating_profit is None or financial_data.operating_profit <= 0:
                reasons.append("営業赤字")

        if cond.require_positive_net_profit:
            if financial_data.net_profit is None or financial_data.net_profit <= 0:
                reasons.append("最終赤字")

        if cond.min_roe is not None:
            if financial_data.roe is None or financial_data.roe < cond.min_roe:
                reasons.append("ROE不足")

        if cond.min_equity_ratio is not None:
            if financial_data.equity_ratio is None or financial_data.equity_ratio < cond.min_equity_ratio:
                reasons.append("自己資本比率不足")

        return reasons

    def filter_universe(
        self,
        master_stocks: List[StockMasterModel],
        financial_snapshot: Dict[str, FinancialModel],
        criteria: Optional[PreScreeningCriteria] = None,
    ) -> List[StockMasterModel]:
        """
        市場区分（正規化して比較）と財務・規模条件で対象銘柄を高速フィルタリングする。
        財務データが欠損している銘柄は除外する。
        """
        if not master_stocks:
            return []

        cond = criteria or PreScreeningCriteria()
        filtered: List[StockMasterModel] = []
        for stock in master_stocks:
            fin = financial_snapshot.get(stock.code) or financial_snapshot.get(stock.symbol)
            if not self.evaluate_universe_reasons(stock, fin, criteria=cond):
                filtered.append(stock)

        logger.debug(f"ユニバース事前スクリーニング完了: {len(master_stocks)}件 -> {len(filtered)}件")
        return filtered

    def _prepare_recent_bars(
        self,
        ohlcv_list: List[OhlcvModel],
        as_of_date: Optional[date],
        lookback_days: int,
    ) -> Tuple[List[OhlcvModel], List[OhlcvModel]]:
        """as_of_date 以前の全昇順バーと直近 lookback_days 営業日分を返す。"""
        if not ohlcv_list or lookback_days <= 0:
            return [], []

        norm_as_of = _normalize_date(as_of_date) if as_of_date is not None else None
        if norm_as_of is not None:
            eligible = [bar for bar in ohlcv_list if _normalize_date(bar.date) <= norm_as_of]
        else:
            eligible = list(ohlcv_list)

        if not eligible:
            return [], []

        eligible.sort(key=lambda bar: _normalize_date(bar.date))
        recent = eligible[-lookback_days:]
        return eligible, recent

    @staticmethod
    def _format_oku(value: float) -> str:
        oku = value / 1e8
        return f"{oku:.0f}億" if abs(oku - round(oku)) < 1e-9 else f"{oku:.1f}億"

    def check_base_liquidity(
        self,
        ohlcv_list: List[OhlcvModel],
        as_of_date: Optional[date] = None,
        criteria: Optional[PreScreeningCriteria] = None,
    ) -> bool:
        """
        株価帯・低位品質・ATR を含めない基本流動性（営業日数・売買代金・出来高）のみを判定する。
        MarketContext（業種モメンタム等）の母集団判定に使用する。
        """
        cond = criteria or PreScreeningCriteria()
        _, recent = self._prepare_recent_bars(
            ohlcv_list, as_of_date=as_of_date, lookback_days=cond.liquidity_lookback_days
        )
        if len(recent) < cond.liquidity_lookback_days:
            return False

        count = len(recent)
        latest_close = float(recent[-1].close)
        if not math.isfinite(latest_close):
            return False

        if cond.min_avg_trading_value is not None:
            trading_values = [float(bar.close) * float(bar.volume) for bar in recent]
            if not all(math.isfinite(v) for v in trading_values):
                return False
            avg_trading_value = sum(trading_values) / count
            if not math.isfinite(avg_trading_value) or avg_trading_value < cond.min_avg_trading_value:
                return False

        if cond.min_avg_volume is not None:
            volumes = [float(bar.volume) for bar in recent]
            if not all(math.isfinite(v) for v in volumes):
                return False
            avg_volume = sum(volumes) / count
            if not math.isfinite(avg_volume) or avg_volume < cond.min_avg_volume:
                return False

        return True

    def evaluate_liquidity_and_quality_reasons(
        self,
        ohlcv_list: List[OhlcvModel],
        as_of_date: Optional[date] = None,
        criteria: Optional[PreScreeningCriteria] = None,
        atr14_pct: Optional[float] = None,
    ) -> Tuple[bool, List[str]]:
        """
        基本流動性通過フラグと、流動性・価格帯・低位品質ガード・ATR フィルタの除外理由タグリストを返す。
        """
        cond = criteria or PreScreeningCriteria()
        eligible, recent = self._prepare_recent_bars(
            ohlcv_list, as_of_date=as_of_date, lookback_days=cond.liquidity_lookback_days
        )
        reasons: List[str] = []

        if len(recent) < cond.liquidity_lookback_days:
            return False, ["データ不足"]

        count = len(recent)
        latest_close = float(recent[-1].close)
        trading_values = [float(bar.close) * float(bar.volume) for bar in recent]
        volumes = [float(bar.volume) for bar in recent]
        if (
            not math.isfinite(latest_close)
            or not all(math.isfinite(v) for v in trading_values)
            or not all(math.isfinite(v) for v in volumes)
        ):
            return False, ["データ異常"]

        avg_trading_value = sum(trading_values) / count
        avg_volume = sum(volumes) / count
        if not math.isfinite(avg_trading_value) or not math.isfinite(avg_volume):
            return False, ["データ異常"]

        base_liquidity_passed = True
        if cond.min_avg_trading_value is not None and avg_trading_value < cond.min_avg_trading_value:
            base_liquidity_passed = False
            reasons.append(
                f"売買代金不足({avg_trading_value / 1e8:.1f}億<{self._format_oku(cond.min_avg_trading_value)})"
            )

        if cond.min_avg_volume is not None and avg_volume < cond.min_avg_volume:
            base_liquidity_passed = False
            reasons.append("出来高不足")

        # 株価帯チェック
        below_min_close = cond.min_close is not None and latest_close < cond.min_close
        above_max_close = cond.max_close is not None and latest_close > cond.max_close
        if below_min_close:
            reasons.append(f"株価帯外(<{cond.min_close:,.0f}円)")
        if above_max_close:
            reasons.append(f"株価帯外(>{cond.max_close:,.0f}円)")
        in_price_band = not below_min_close and not above_max_close

        # ATR14(%) は価格帯内のときのみ計算・適用（価格帯外へ不要な ATR タグを混入させない）
        need_atr = in_price_band and any(
            v is not None
            for v in (
                cond.low_price_min_atr_pct,
                cond.low_price_max_atr_pct,
                cond.min_atr_pct,
                cond.max_atr_pct,
            )
        )
        resolved_atr_pct = atr14_pct
        if resolved_atr_pct is None and need_atr:
            resolved_atr_pct = self.compute_atr14_pct(eligible, as_of_date=as_of_date)

        # 低位帯品質ガード（例: 500〜999円帯）
        is_low_price_band = (
            in_price_band
            and cond.low_price_upper_bound is not None
            and latest_close < cond.low_price_upper_bound
        )
        if is_low_price_band:
            if (
                base_liquidity_passed
                and cond.low_price_min_avg_trading_value is not None
                and avg_trading_value < cond.low_price_min_avg_trading_value
            ):
                reasons.append(
                    f"低位帯売買代金不足({avg_trading_value / 1e8:.1f}億<{self._format_oku(cond.low_price_min_avg_trading_value)})"
                )
            if cond.low_price_min_atr_pct is not None or cond.low_price_max_atr_pct is not None:
                if resolved_atr_pct is None or not math.isfinite(resolved_atr_pct):
                    reasons.append("低位帯ATR範囲外(N/A)")
                elif (
                    (cond.low_price_min_atr_pct is not None and resolved_atr_pct < cond.low_price_min_atr_pct)
                    or (cond.low_price_max_atr_pct is not None and resolved_atr_pct > cond.low_price_max_atr_pct)
                ):
                    reasons.append(f"低位帯ATR範囲外({resolved_atr_pct:.2f}%)")
        elif in_price_band:
            # 通常帯（1,000〜5,000円帯等）の ATR フィルタ
            if cond.min_atr_pct is not None or cond.max_atr_pct is not None:
                if resolved_atr_pct is None or not math.isfinite(resolved_atr_pct):
                    reasons.append("ATR範囲外(N/A)")
                elif (
                    (cond.min_atr_pct is not None and resolved_atr_pct < cond.min_atr_pct)
                    or (cond.max_atr_pct is not None and resolved_atr_pct > cond.max_atr_pct)
                ):
                    reasons.append(f"ATR範囲外({resolved_atr_pct:.2f}%)")

        return base_liquidity_passed, reasons

    def check_liquidity(
        self,
        ohlcv_list: List[OhlcvModel],
        as_of_date: Optional[date] = None,
        criteria: Optional[PreScreeningCriteria] = None,
    ) -> bool:
        """
        as_of_date 以前の直近営業日データに基づき、流動性・価格帯・品質ガード・ATR 条件を判定する。
        """
        base_ok, reasons = self.evaluate_liquidity_and_quality_reasons(
            ohlcv_list, as_of_date=as_of_date, criteria=criteria
        )
        return base_ok and not reasons

    def filter_by_liquidity(
        self,
        ohlcv_map: Dict[str, List[OhlcvModel]],
        as_of_date: Optional[date] = None,
        criteria: Optional[PreScreeningCriteria] = None,
    ) -> List[str]:
        """
        ohlcv_map から流動性条件を満たすシンボル（またはコード）のリストを抽出する。
        """
        cond = criteria or PreScreeningCriteria()
        return [
            key
            for key, ohlcv_list in ohlcv_map.items()
            if self.check_liquidity(ohlcv_list, as_of_date=as_of_date, criteria=cond)
        ]
