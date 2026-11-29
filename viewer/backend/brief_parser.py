"""
gemini_brief_*.md パーサーモジュール

新規ブリーフ（ボリンジャーバンド記載あり）および過去ブリーフ（BB未記載）を
後方互換を保って構造化データ（ParsedBrief）へ変換する。
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Dict, List, Optional

from pydantic import BaseModel, Field


class ParsedBenchmark(BaseModel):
    """ベンチマーク（例: 1306.T）サマリー"""

    symbol: str
    close: Optional[float] = None
    sma25: Optional[float] = None
    sma25_pos: Optional[str] = None
    sma75: Optional[float] = None
    sma75_pos: Optional[str] = None
    return_20d: Optional[float] = None
    return_60d: Optional[float] = None
    return_120d: Optional[float] = None


class ParsedSectorRow(BaseModel):
    """33業種ローテーション行"""

    rank: int
    sector: str
    member_count: int
    avg_return_20d: Optional[float] = None
    above_sma25_ratio_pct: Optional[float] = None
    momentum_score: Optional[float] = None


class ParsedMarketSection(BaseModel):
    """市場環境・33業種ローテーションセクション"""

    is_active: bool = True
    inactive_reason: Optional[str] = None
    regime: Optional[str] = None
    breadth_pct: Optional[float] = None
    above_sma25_count: Optional[int] = None
    valid_sma25_count: Optional[int] = None
    universe_size: Optional[int] = None
    breakout_threshold_delta: Optional[float] = None
    breakout_score_penalty: Optional[float] = None
    benchmark: Optional[ParsedBenchmark] = None
    top_sectors: List[ParsedSectorRow] = Field(default_factory=list)
    bottom_sectors: List[ParsedSectorRow] = Field(default_factory=list)


class ParsedMovingAverageRow(BaseModel):
    """MA表の1行（SMA5/25/75/200）"""

    period: int
    value: Optional[float] = None
    deviation_pct: Optional[float] = None
    slope_5d_pct: Optional[float] = None
    slope_label: str = "N/A"


class ParsedBollingerBand(BaseModel):
    """ボリンジャーバンド(20日)パース結果"""

    period: int = 20
    middle: Optional[float] = None
    lower1: Optional[float] = None
    upper1: Optional[float] = None
    lower2: Optional[float] = None
    upper2: Optional[float] = None
    lower3: Optional[float] = None
    upper3: Optional[float] = None
    sigma_pos: Optional[float] = None
    bandwidth_pct: Optional[float] = None


class ParsedOhlcvRow(BaseModel):
    """直近15営業日OHLCV表の1行"""

    date: str
    open: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    close: Optional[float] = None
    change_pct: Optional[float] = None
    volume_ratio: Optional[float] = None


class ParsedStockBrief(BaseModel):
    """1銘柄分の詳細パース結果"""

    rank: Optional[int] = None
    symbol: str
    company_name: str
    sector: Optional[str] = None
    market: Optional[str] = None
    is_watch_symbol: bool = False
    data_missing: bool = False

    total_score: Optional[float] = None
    strategy_type: Optional[str] = None
    pullback_score: Optional[float] = None
    breakout_score: Optional[float] = None
    trend_env_score: Optional[float] = None

    close: Optional[float] = None
    unit_capital: Optional[float] = None
    avg_trading_value_20d_oku: Optional[float] = None
    gap_up_limit_price: Optional[float] = None
    atr14: Optional[float] = None
    atr14_pct: Optional[float] = None
    volume_ratio: Optional[float] = None

    rs_percentile: Optional[float] = None
    sector_momentum_score: Optional[float] = None
    relative_valuation_z: Optional[float] = None
    per: Optional[float] = None
    pbr: Optional[float] = None
    roe: Optional[float] = None

    revenue_growth: Optional[float] = None
    net_profit_growth: Optional[float] = None
    fcf_oku: Optional[float] = None
    operating_cf_margin: Optional[float] = None
    total_payout_ratio: Optional[float] = None
    consecutive_dividend_increase_years: Optional[int] = None

    ma_metrics: List[ParsedMovingAverageRow] = Field(default_factory=list)
    low_20d: Optional[float] = None
    high_20d: Optional[float] = None
    low_60d: Optional[float] = None
    high_60d: Optional[float] = None
    low_250d: Optional[float] = None
    high_250d: Optional[float] = None

    swing_high: Optional[float] = None
    swing_high_date: Optional[str] = None
    swing_low: Optional[float] = None
    swing_low_date: Optional[str] = None
    poc_60d: Optional[float] = None

    bb20: Optional[ParsedBollingerBand] = None
    reasons: List[str] = Field(default_factory=list)
    recent_ohlcv: List[ParsedOhlcvRow] = Field(default_factory=list)


class ParsedBrief(BaseModel):
    """1日分のブリーフ全体パース結果"""

    filename: str = ""
    as_of_date: Optional[str] = None
    generated_at: Optional[str] = None
    candidate_count: int = 0
    watch_count: int = 0
    processed_symbols_count: Optional[int] = None
    filtered_count: Optional[int] = None
    market: ParsedMarketSection = Field(default_factory=ParsedMarketSection)
    watch_stocks: List[ParsedStockBrief] = Field(default_factory=list)
    candidate_stocks: List[ParsedStockBrief] = Field(default_factory=list)


_NUM_CLEAN_PATTERN = re.compile(r"[,`円%億倍xσ年+\s]")


def _parse_float(raw: Optional[str]) -> Optional[float]:
    if raw is None:
        return None
    s = raw.strip().strip("`")
    if not s or s in ("N/A", "-", "None", "nan", "NaN"):
        return None
    # 先頭符号は保持し、単位・カンマ等を除去
    sign = ""
    if s[0] in ("+", "-"):
        sign = s[0]
        s = s[1:]
    cleaned = (
        s.replace(",", "")
        .replace("億円", "")
        .replace("億", "")
        .replace("円", "")
        .replace("%", "")
        .replace("倍", "")
        .replace("x", "")
        .replace("σ", "")
        .replace("年", "")
        .strip()
    )
    if not cleaned or cleaned in ("N/A", "-"):
        return None
    try:
        val = float(sign + cleaned)
        return val if math.isfinite(val) else None
    except ValueError:
        return None


def _parse_int(raw: Optional[str]) -> Optional[int]:
    val = _parse_float(raw)
    if val is None:
        return None
    return int(round(val))


def _parse_range_pair(raw: str) -> tuple[Optional[float], Optional[float]]:
    parts = [p.strip() for p in raw.split("〜", 1)]
    if len(parts) != 2:
        return None, None
    return _parse_float(parts[0]), _parse_float(parts[1])


def _split_md_table_row(line: str) -> List[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [cell.strip() for cell in stripped.split("|")]


def _is_md_separator_row(cells: List[str]) -> bool:
    if not cells:
        return False
    return all(re.fullmatch(r":?-{2,}:?", c.replace(" ", "")) is not None for c in cells)


_STOCK_HEADING_PATTERN = re.compile(
    r"^###\s+(?:\[監視\]\s+|#(\d+)\s+)(\S+)\s+(.+?)（([^/）]+)\s*/\s*([^）]+)）\s*$"
)
_MA_ROW_PERIOD_PATTERN = re.compile(r"^SMA(\d+)$")


def _parse_market_lines(lines: List[str]) -> ParsedMarketSection:
    section = ParsedMarketSection()
    mode: Optional[str] = None

    for line in lines:
        s = line.strip()
        if not s:
            continue

        m_inactive = re.match(r"^- 状態:\s*無効\s*/\s*中立フォールバック（理由:\s*(.+)）$", s)
        if m_inactive:
            section.is_active = False
            section.inactive_reason = m_inactive.group(1).strip()
            continue

        m_regime = re.match(
            r"^- \*\*地合いレジーム\*\*:\s*`([^`]+)`\s*\|\s*\*\*Breadth \(close > SMA25\)\*\*:\s*([^\s]+)\s*\((\d+)/(\d+),\s*ユニバース\s*(\d+)銘柄\)",
            s,
        )
        if m_regime:
            section.is_active = True
            section.regime = m_regime.group(1).strip()
            section.breadth_pct = _parse_float(m_regime.group(2))
            section.above_sma25_count = int(m_regime.group(3))
            section.valid_sma25_count = int(m_regime.group(4))
            section.universe_size = int(m_regime.group(5))
            continue

        m_guard = re.match(
            r"^- \*\*地合いガード\*\*:\s*ブレイクアウト要求閾値\s*`([^`]+)`\s*/\s*減点\s*`([^`]+)`",
            s,
        )
        if m_guard:
            section.breakout_threshold_delta = _parse_float(m_guard.group(1))
            section.breakout_score_penalty = _parse_float(m_guard.group(2))
            continue

        m_bm = re.match(
            r"^- \*\*ベンチマーク\s*\(`([^`]+)`\)\*\*:\s*終値\s*([^|]+)\|\s*SMA25\(([^)]+)\):\s*([^|]+)\|\s*SMA75\(([^)]+)\):\s*([^|]+)\|\s*騰落率\s*20d=([^,]+),\s*60d=([^,]+),\s*120d=(.+)$",
            s,
        )
        if m_bm:
            section.benchmark = ParsedBenchmark(
                symbol=m_bm.group(1).strip(),
                close=_parse_float(m_bm.group(2)),
                sma25_pos=m_bm.group(3).strip(),
                sma25=_parse_float(m_bm.group(4)),
                sma75_pos=m_bm.group(5).strip(),
                sma75=_parse_float(m_bm.group(6)),
                return_20d=_parse_float(m_bm.group(7)),
                return_60d=_parse_float(m_bm.group(8)),
                return_120d=_parse_float(m_bm.group(9)),
            )
            continue

        if s.startswith("### 33業種モメンタム 上位"):
            mode = "top"
            continue
        if s.startswith("### 33業種モメンタム 下位"):
            mode = "bottom"
            continue

        if mode in ("top", "bottom") and s.startswith("|"):
            cells = _split_md_table_row(s)
            if len(cells) >= 6 and not _is_md_separator_row(cells) and cells[0] != "順位":
                rank_val = _parse_int(cells[0])
                cnt_val = _parse_int(cells[2])
                if rank_val is not None and cnt_val is not None:
                    row = ParsedSectorRow(
                        rank=rank_val,
                        sector=cells[1],
                        member_count=cnt_val,
                        avg_return_20d=_parse_float(cells[3]),
                        above_sma25_ratio_pct=_parse_float(cells[4]),
                        momentum_score=_parse_float(cells[5]),
                    )
                    if mode == "top":
                        section.top_sectors.append(row)
                    else:
                        section.bottom_sectors.append(row)

    return section


def _parse_stock_block(
    rank: Optional[int],
    symbol: str,
    company_name: str,
    sector: Optional[str],
    market: Optional[str],
    is_watch_symbol: bool,
    lines: List[str],
) -> ParsedStockBrief:
    stock = ParsedStockBrief(
        rank=rank,
        symbol=symbol.strip(),
        company_name=company_name.strip(),
        sector=None if sector in (None, "-", "") else sector.strip(),
        market=None if market in (None, "-", "") else market.strip(),
        is_watch_symbol=is_watch_symbol,
    )

    table_mode: Optional[str] = None

    for line in lines:
        s = line.strip()
        if not s:
            continue

        if s.startswith("- **状態**:") and "OHLCV データが取得できない" in s:
            stock.data_missing = True
            continue

        m_score = re.match(
            r"^- \*\*スコア・戦略\*\*:\s*総合\s*`([^`]+)`\s*/\s*戦略\s*`([^`]+)`\s*（押し目\s*`([^`]+)`\s*/\s*ブレイク\s*`([^`]+)`\s*/\s*トレンド環境\s*`([^`]+)`）",
            s,
        )
        if m_score:
            stock.total_score = _parse_float(m_score.group(1))
            stock.strategy_type = m_score.group(2).strip()
            stock.pullback_score = _parse_float(m_score.group(3))
            stock.breakout_score = _parse_float(m_score.group(4))
            stock.trend_env_score = _parse_float(m_score.group(5))
            continue

        m_fund_risk = re.match(
            r"^- \*\*資金・流動性・リスク\*\*:\s*終値\s*`([^`]+)`\s*\|\s*1単元\s*`([^`]+)`\s*\|\s*20日平均売買代金\s*`([^`]+)`\s*\|\s*\+3%見送り上限\s*`([^`]+)`\s*\|\s*ATR14\s*`([^`]+)`\s*\(([^)]+)\)\s*\|\s*出来高倍率\s*`([^`]+)`",
            s,
        )
        if m_fund_risk:
            stock.close = _parse_float(m_fund_risk.group(1))
            stock.unit_capital = _parse_float(m_fund_risk.group(2))
            stock.avg_trading_value_20d_oku = _parse_float(m_fund_risk.group(3))
            stock.gap_up_limit_price = _parse_float(m_fund_risk.group(4))
            stock.atr14 = _parse_float(m_fund_risk.group(5))
            stock.atr14_pct = _parse_float(m_fund_risk.group(6))
            stock.volume_ratio = _parse_float(m_fund_risk.group(7))
            continue

        m_rel = re.match(
            r"^- \*\*相対評価・財務\*\*:\s*対TOPIX RS順位\s*`([^`]+)`\s*\|\s*業種モメンタム\s*`([^`]+)`\s*\|\s*業種内相対バリュエーションZ\s*`([^`]+)`\s*\|\s*PER\s*`([^`]+)`\s*/\s*PBR\s*`([^`]+)`\s*/\s*ROE\s*`([^`]+)`",
            s,
        )
        if m_rel:
            stock.rs_percentile = _parse_float(m_rel.group(1))
            stock.sector_momentum_score = _parse_float(m_rel.group(2))
            stock.relative_valuation_z = _parse_float(m_rel.group(3))
            stock.per = _parse_float(m_rel.group(4))
            stock.pbr = _parse_float(m_rel.group(5))
            stock.roe = _parse_float(m_rel.group(6))
            continue

        m_growth = re.match(
            r"^- \*\*成長・キャッシュ・株主還元\*\*:\s*売上成長\s*`([^`]+)`\s*/\s*純利益成長\s*`([^`]+)`\s*/\s*FCF\s*`([^`]+)`\s*/\s*営業CFマージン\s*`([^`]+)`\s*/\s*総還元性向\s*`([^`]+)`\s*/\s*連続増配\s*`([^`]+)`",
            s,
        )
        if m_growth:
            stock.revenue_growth = _parse_float(m_growth.group(1))
            stock.net_profit_growth = _parse_float(m_growth.group(2))
            stock.fcf_oku = _parse_float(m_growth.group(3))
            stock.operating_cf_margin = _parse_float(m_growth.group(4))
            stock.total_payout_ratio = _parse_float(m_growth.group(5))
            stock.consecutive_dividend_increase_years = _parse_int(m_growth.group(6))
            continue

        if s.startswith("#### 多層サポート・レジスタンス＆MA傾き"):
            table_mode = "ma"
            continue
        if s.startswith("#### 直近15営業日 OHLCV"):
            table_mode = "ohlcv"
            continue

        m_hl = re.match(
            r"^- \*\*期間高安\*\*:\s*20日\s*`([^`]+)`\s*\|\s*60日\s*`([^`]+)`\s*\|\s*250日\s*`([^`]+)`",
            s,
        )
        if m_hl:
            table_mode = None
            stock.low_20d, stock.high_20d = _parse_range_pair(m_hl.group(1))
            stock.low_60d, stock.high_60d = _parse_range_pair(m_hl.group(2))
            stock.low_250d, stock.high_250d = _parse_range_pair(m_hl.group(3))
            continue

        m_struct = re.match(
            r"^- \*\*構造節目\*\*:\s*直近戻り高値\s*`([^`]+)`\s*\(([^)]+)\)\s*\|\s*直近押し安値\s*`([^`]+)`\s*\(([^)]+)\)\s*\|\s*直近60日POC\s*`([^`]+)`",
            s,
        )
        if m_struct:
            table_mode = None
            stock.swing_high = _parse_float(m_struct.group(1))
            sh_date = m_struct.group(2).strip()
            stock.swing_high_date = None if sh_date == "N/A" else sh_date
            stock.swing_low = _parse_float(m_struct.group(3))
            sl_date = m_struct.group(4).strip()
            stock.swing_low_date = None if sl_date == "N/A" else sl_date
            stock.poc_60d = _parse_float(m_struct.group(5))
            continue

        m_bb = re.match(
            r"^- \*\*ボリンジャーバンド\(20日\)\*\*:\s*中心\s*`([^`]+)`\s*\|\s*±1σ\s*`([^`]+)`\s*\|\s*±2σ\s*`([^`]+)`\s*\|\s*±3σ\s*`([^`]+)`\s*\|\s*現在位置\s*`([^`]+)`\s*\|\s*バンド幅\(±2σ\)\s*`([^`]+)`",
            s,
        )
        if m_bb:
            table_mode = None
            middle = _parse_float(m_bb.group(1))
            l1, u1 = _parse_range_pair(m_bb.group(2))
            l2, u2 = _parse_range_pair(m_bb.group(3))
            l3, u3 = _parse_range_pair(m_bb.group(4))
            sigma_pos = _parse_float(m_bb.group(5))
            bw_pct = _parse_float(m_bb.group(6))
            if any(v is not None for v in (middle, l1, u1, l2, u2, l3, u3, sigma_pos, bw_pct)):
                stock.bb20 = ParsedBollingerBand(
                    period=20,
                    middle=middle,
                    lower1=l1,
                    upper1=u1,
                    lower2=l2,
                    upper2=u2,
                    lower3=l3,
                    upper3=u3,
                    sigma_pos=sigma_pos,
                    bandwidth_pct=bw_pct,
                )
            continue

        if s.startswith("- **判定根拠**:"):
            table_mode = None
            raw_reasons = s[len("- **判定根拠**:") :].strip()
            if raw_reasons:
                stock.reasons = [r.strip() for r in raw_reasons.split(" / ") if r.strip()]
            continue

        if s.startswith("|") and table_mode == "ma":
            cells = _split_md_table_row(s)
            if len(cells) >= 5 and not _is_md_separator_row(cells) and cells[0] != "指標":
                m_period = _MA_ROW_PERIOD_PATTERN.match(cells[0])
                if m_period:
                    stock.ma_metrics.append(
                        ParsedMovingAverageRow(
                            period=int(m_period.group(1)),
                            value=_parse_float(cells[1]),
                            deviation_pct=_parse_float(cells[2]),
                            slope_5d_pct=_parse_float(cells[3]),
                            slope_label=cells[4],
                        )
                    )
            continue

        if s.startswith("|") and table_mode == "ohlcv":
            cells = _split_md_table_row(s)
            if len(cells) >= 7 and not _is_md_separator_row(cells) and cells[0] != "日付":
                stock.recent_ohlcv.append(
                    ParsedOhlcvRow(
                        date=cells[0],
                        open=_parse_float(cells[1]),
                        high=_parse_float(cells[2]),
                        low=_parse_float(cells[3]),
                        close=_parse_float(cells[4]),
                        change_pct=_parse_float(cells[5]),
                        volume_ratio=_parse_float(cells[6]),
                    )
                )
            continue

    return stock


def parse_brief_markdown(text: str, filename: str = "") -> ParsedBrief:
    """
    gemini_brief_*.md の Markdown 全文を ParsedBrief へパースする。
    """
    brief = ParsedBrief(filename=filename)
    lines = text.splitlines()

    # トップレベル見出しセクションで分割
    market_lines: List[str] = []
    watch_lines: List[str] = []
    candidate_lines: List[str] = []
    current_section = "meta"

    for line in lines:
        s = line.strip()
        if s.startswith("## 1."):
            current_section = "market"
            continue
        if s.startswith("## 2."):
            current_section = "watch"
            continue
        if s.startswith("## 3."):
            current_section = "candidate"
            continue

        if current_section == "meta":
            m_asof = re.search(
                r"(?:基準日\s*\(`?as_of_date`?\)\*\*:\s*|Project Atlas Gemini 連携ブリーフ\s*\()(\d{4}-\d{2}-\d{2})",
                s,
            )
            if m_asof and brief.as_of_date is None:
                brief.as_of_date = m_asof.group(1)

            m_gen = re.match(r"^- \*\*生成日時\*\*:\s*(.+)$", s)
            if m_gen:
                brief.generated_at = m_gen.group(1).strip()

            m_cand = re.match(r"^- \*\*1次スクリーニング抽出候補\*\*:\s*(\d+)\s*件", s)
            if m_cand:
                brief.candidate_count = int(m_cand.group(1))

            m_watch = re.match(r"^- \*\*既存監視銘柄（継続評価対象）\*\*:\s*(\d+)\s*件", s)
            if m_watch:
                brief.watch_count = int(m_watch.group(1))

            m_proc = re.match(
                r"^- \*\*対象処理銘柄数\*\*:\s*([^/]+)\s*/\s*通過件数:\s*(.+)$", s
            )
            if m_proc:
                brief.processed_symbols_count = _parse_int(m_proc.group(1))
                brief.filtered_count = _parse_int(m_proc.group(2))
        elif current_section == "market":
            market_lines.append(line)
        elif current_section == "watch":
            watch_lines.append(line)
        elif current_section == "candidate":
            candidate_lines.append(line)

    brief.market = _parse_market_lines(market_lines)

    def _parse_section_stocks(section_lines: List[str], is_watch: bool) -> List[ParsedStockBrief]:
        parsed: List[ParsedStockBrief] = []
        current_match: Optional[re.Match[str]] = None
        buffer: List[str] = []

        def _flush() -> None:
            if current_match is None:
                return
            rank_str = current_match.group(1)
            parsed.append(
                _parse_stock_block(
                    rank=int(rank_str) if rank_str is not None else None,
                    symbol=current_match.group(2),
                    company_name=current_match.group(3),
                    sector=current_match.group(4),
                    market=current_match.group(5),
                    is_watch_symbol=is_watch,
                    lines=buffer,
                )
            )

        for raw_line in section_lines:
            m_head = _STOCK_HEADING_PATTERN.match(raw_line.strip())
            if m_head:
                _flush()
                current_match = m_head
                buffer = []
            elif current_match is not None:
                buffer.append(raw_line)
        _flush()
        return parsed

    brief.watch_stocks = _parse_section_stocks(watch_lines, is_watch=True)
    brief.candidate_stocks = _parse_section_stocks(candidate_lines, is_watch=False)

    # メタ行に件数が無い場合でも実配列件数で補完
    if brief.candidate_count == 0 and brief.candidate_stocks:
        brief.candidate_count = len(brief.candidate_stocks)
    if brief.watch_count == 0 and brief.watch_stocks:
        brief.watch_count = len(brief.watch_stocks)

    return brief


def parse_brief_file(path: Path) -> ParsedBrief:
    """Markdown ファイルを読み込んで ParsedBrief へパースする。"""
    text = path.read_text(encoding="utf-8")
    return parse_brief_markdown(text, filename=path.name)
