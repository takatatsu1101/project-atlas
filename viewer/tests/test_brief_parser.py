"""brief_locator と brief_parser の単体テスト"""

from __future__ import annotations

import os
import time
from datetime import date, timedelta
from pathlib import Path

import pytest

from src.model.data_models import (
    AnalysisResultModel,
    BenchmarkMetricsModel,
    FinancialModel,
    MarketContextModel,
    OhlcvModel,
    SectorMetricsModel,
)
from src.presentation.gemini_brief import (
    build_gemini_stock_brief_data,
    render_gemini_brief_markdown,
)
from viewer.backend.brief_locator import (
    list_brief_files,
    mask_sensitive_path,
    resolve_brief_source,
)
from viewer.backend.brief_parser import parse_brief_file, parse_brief_markdown


def _make_sample_ohlcv(symbol: str, days: int = 40, start_close: float = 2000.0) -> list[OhlcvModel]:
    bars: list[OhlcvModel] = []
    cur = date(2026, 9, 1)
    idx = 0
    while len(bars) < days:
        if cur.weekday() < 5:
            c = start_close + idx * 5.0 + (idx % 3) * 2.0
            bars.append(
                OhlcvModel(
                    symbol=symbol,
                    date=cur,
                    open=c - 10.0,
                    high=c + 20.0,
                    low=c - 20.0,
                    close=c,
                    volume=1_000_000 + idx * 10_000,
                )
            )
            idx += 1
        cur += timedelta(days=1)
    return bars


def test_parse_new_format_with_bollinger_and_watch() -> None:
    """BB20記載あり＋推奨・監視銘柄を含むブリーフが正確にパースされること。"""
    cand_ohlcv = _make_sample_ohlcv("7203.T", days=35, start_close=2100.0)
    watch_ohlcv = _make_sample_ohlcv("6758.T", days=35, start_close=3000.0)
    as_of = cand_ohlcv[-1].date

    cand_res = AnalysisResultModel(
        symbol="7203.T",
        company_name="トヨタ自動車（株）",
        total_score=84.5,
        rank=1,
        sector="輸送用機器",
        market="プライム",
        strategy_type="pullback",
        sub_scores={
            "pullback_strategy_score": 84.5,
            "breakout_strategy_score": 61.2,
            "trend_env_score": 80.1,
        },
        key_levels={"close": cand_ohlcv[-1].close},
        reasons=["ファンダ良好", "押し目売り枯れ反発"],
    )
    watch_res = AnalysisResultModel(
        symbol="6758.T",
        company_name="ソニーグループ",
        total_score=71.0,
        rank=None,
        sector="電気機器",
        market="プライム",
        strategy_type="breakout",
        sub_scores={
            "pullback_strategy_score": 65.0,
            "breakout_strategy_score": 71.0,
            "trend_env_score": 76.5,
        },
        key_levels={"close": watch_ohlcv[-1].close},
        reasons=["監視継続"],
    )

    mctx = MarketContextModel(
        as_of_date=as_of,
        is_active=True,
        regime="neutral",
        breadth_ratio=0.52,
        above_sma25_count=104,
        valid_sma25_count=200,
        universe_size=200,
        benchmark=BenchmarkMetricsModel(
            symbol="1306.T",
            close=410.0,
            sma25=405.0,
            above_sma25=True,
            sma75=398.0,
            above_sma75=True,
            return_20d=1.25,
            return_60d=3.40,
            return_120d=7.80,
        ),
        sector_metrics={
            "輸送用機器": SectorMetricsModel(
                sector_33="輸送用機器",
                member_count=12,
                avg_return_20d=4.5,
                above_sma25_ratio=0.75,
                sector_momentum_score=82.0,
                is_sufficient=True,
            ),
            "小売業": SectorMetricsModel(
                sector_33="小売業",
                member_count=8,
                avg_return_20d=-3.2,
                above_sma25_ratio=0.25,
                sector_momentum_score=22.5,
                is_sufficient=True,
            ),
        },
    )

    cand_item = build_gemini_stock_brief_data(
        cand_res,
        cand_ohlcv,
        financial_data=FinancialModel(
            symbol="7203.T",
            fiscal_date=date(2026, 3, 31),
            per=10.5,
            pbr=1.22,
            roe=12.4,
            revenue_growth=8.5,
            net_profit_growth=14.2,
            free_cash_flow=250_000_000_000.0,
            operating_cf_margin=11.3,
            total_payout_ratio=45.0,
            consecutive_dividend_increase_years=4,
        ),
        market_context=mctx,
        as_of_date=as_of,
    )
    watch_item = build_gemini_stock_brief_data(
        watch_res, watch_ohlcv, market_context=mctx, as_of_date=as_of, is_watch_symbol=True
    )

    md = render_gemini_brief_markdown(
        [cand_item],
        [watch_item],
        as_of_date=as_of,
        market_context=mctx,
        metadata={"processed_symbols_count": 200, "filtered_count": 1},
    )
    parsed = parse_brief_markdown(md, filename=f"gemini_brief_{as_of.isoformat()}.md")

    assert parsed.as_of_date == as_of.isoformat()
    assert parsed.candidate_count == 1
    assert parsed.watch_count == 1
    assert parsed.processed_symbols_count == 200
    assert parsed.filtered_count == 1

    assert parsed.market.is_active is True
    assert parsed.market.regime == "neutral"
    assert parsed.market.breadth_pct == pytest.approx(52.0)
    assert parsed.market.benchmark is not None
    assert parsed.market.benchmark.symbol == "1306.T"
    assert parsed.market.benchmark.close == pytest.approx(410.0)
    assert len(parsed.market.top_sectors) == 2

    assert len(parsed.candidate_stocks) == 1
    c = parsed.candidate_stocks[0]
    assert c.rank == 1
    assert c.symbol == "7203.T"
    assert c.company_name == "トヨタ自動車（株）"
    assert c.sector == "輸送用機器"
    assert c.market == "プライム"
    assert c.total_score == pytest.approx(84.5)
    assert c.strategy_type == "pullback"
    assert c.bb20 is not None
    assert c.bb20.middle == pytest.approx(round(cand_item.bb20.middle), abs=1.0)
    assert c.bb20.sigma_pos == pytest.approx(cand_item.bb20.sigma_pos, abs=0.02)
    assert c.bb20.bandwidth_pct == pytest.approx(cand_item.bb20.bandwidth_pct, abs=0.02)
    assert len(c.ma_metrics) == 4
    assert len(c.recent_ohlcv) == 15
    assert c.reasons == ["ファンダ良好", "押し目売り枯れ反発"]
    assert c.consecutive_dividend_increase_years == 4

    assert len(parsed.watch_stocks) == 1
    w = parsed.watch_stocks[0]
    assert w.is_watch_symbol is True
    assert w.symbol == "6758.T"
    assert w.bb20 is not None


def test_parse_legacy_format_without_bollinger_bands() -> None:
    """BB20記載がない過去形式ブリーフをエラーなくパースし bb20=None を返すこと。"""
    legacy_md = """# Project Atlas Gemini 連携ブリーフ (2026-11-20)

- **基準日 (`as_of_date`)**: 2026-11-20
- **生成日時**: 2026-11-20 23:10:54
- **1次スクリーニング抽出候補**: 1 件
- **既存監視銘柄（継続評価対象）**: 0 件
- **対象処理銘柄数**: 186 / 通過件数: 7

## 1. 市場環境・33業種ローテーション

- 状態: 無効 / 中立フォールバック（理由: 少数銘柄）

## 2. 既存監視銘柄（継続評価対象・A〜D判定用）

- 指定された既存監視銘柄はありません。

## 3. 1次スクリーニング上位抽出候補

### #1 7269.T スズキ（輸送用機器 / プライム）

- **スコア・戦略**: 総合 `87.2` / 戦略 `pullback` （押し目 `87.2` / ブレイク `59.6` / トレンド環境 `79.8`）
- **資金・流動性・リスク**: 終値 `2,204円` | 1単元 `220,400円` | 20日平均売買代金 `207.9億円` | +3%見送り上限 `2,270円` | ATR14 `82円` (3.70%) | 出来高倍率 `1.02x`
- **相対評価・財務**: 対TOPIX RS順位 `74.1` | 業種モメンタム `38.6` | 業種内相対バリュエーションZ `+0.27` | PER `10.2倍` / PBR `1.43倍` / ROE `14.0%`
- **成長・キャッシュ・株主還元**: 売上成長 `+8.7%` / 純利益成長 `+31.2%` / FCF `+3,251.0億円` / 営業CFマージン `11.5%` / 総還元性向 `0.0%` / 連続増配 `5年`

#### 多層サポート・レジスタンス＆MA傾き
| 指標 | 価格 | 終値からの乖離率 | 5日傾き | 向き |
|---|---:|---:|---:|---|
| SMA5 | 2,168円 | +1.67% | -2.38% | 下向き |
- **期間高安**: 20日 `2,034円 〜 2,325円` | 60日 `1,924円 〜 2,325円` | 250日 `1,649円 〜 2,412円`
- **構造節目**: 直近戻り高値 `2,325円` (2026-11-10) | 直近押し安値 `2,060円` (2026-11-02) | 直近60日POC `2,094円`
- **判定根拠**: 第1関門を通過しました。
"""
    parsed = parse_brief_markdown(legacy_md, filename="gemini_brief_2026-11-20.md")
    assert parsed.as_of_date == "2026-11-20"
    assert parsed.market.is_active is False
    assert parsed.market.inactive_reason == "少数銘柄"
    assert len(parsed.candidate_stocks) == 1
    st = parsed.candidate_stocks[0]
    assert st.symbol == "7269.T"
    assert st.bb20 is None
    assert st.poc_60d == pytest.approx(2094.0)
    assert st.swing_high == pytest.approx(2325.0)
    assert st.swing_low == pytest.approx(2060.0)


def test_parse_real_legacy_output_file_if_present() -> None:
    """output/gemini_brief_2026-11-20.md が存在すれば実ファイルも問題なくパースできること。"""
    sample_path = Path(__file__).resolve().parents[2] / "output" / "gemini_brief_2026-11-20.md"
    if not sample_path.is_file():
        pytest.skip("output/gemini_brief_2026-11-20.md が存在しない環境のためスキップ")
    parsed = parse_brief_file(sample_path)
    assert parsed.as_of_date == "2026-11-20"
    assert len(parsed.candidate_stocks) == 7
    assert parsed.candidate_stocks[0].symbol == "7269.T"
    assert parsed.candidate_stocks[0].bb20 is None


def test_parse_bb_na_and_data_missing() -> None:
    """BB全N/A・OHLCV欠損銘柄・候補0件が安全にパースされること。"""
    md = """# Project Atlas Gemini 連携ブリーフ (2026-11-25)

- **基準日 (`as_of_date`)**: 2026-11-25
- **生成日時**: 2026-11-25 19:00:00
- **1次スクリーニング抽出候補**: 1 件
- **既存監視銘柄（継続評価対象）**: 1 件

## 1. 市場環境・33業種ローテーション

- **地合いレジーム**: `bearish` | **Breadth (close > SMA25)**: 30.0% (60/200, ユニバース 200銘柄)
- **地合いガード**: ブレイクアウト要求閾値 `+8.0` / 減点 `-6.0`

## 2. 既存監視銘柄（継続評価対象・A〜D判定用）

### [監視] 9999.T 欠損テスト（情報・通信業 / プライム）

- **状態**: OHLCV データが取得できないため詳細指標を算出できません。

## 3. 1次スクリーニング上位抽出候補

### #1 1111.T 短期間テスト（化学 / プライム）

- **スコア・戦略**: 総合 `68.0` / 戦略 `pullback` （押し目 `68.0` / ブレイク `50.0` / トレンド環境 `60.0`）
- **資金・流動性・リスク**: 終値 `1,000円` | 1単元 `100,000円` | 20日平均売買代金 `35.0億円` | +3%見送り上限 `1,030円` | ATR14 `N/A` (N/A) | 出来高倍率 `N/A`
- **ボリンジャーバンド(20日)**: 中心 `N/A` | ±1σ `N/A 〜 N/A` | ±2σ `N/A 〜 N/A` | ±3σ `N/A 〜 N/A` | 現在位置 `N/A` | バンド幅(±2σ) `N/A`
"""
    parsed = parse_brief_markdown(md)
    assert parsed.market.breakout_threshold_delta == pytest.approx(8.0)
    assert parsed.market.breakout_score_penalty == pytest.approx(-6.0)
    assert parsed.watch_stocks[0].data_missing is True
    assert parsed.candidate_stocks[0].bb20 is None


def test_parse_bb_zero_variance_sigma_na() -> None:
    """ゼロ分散（sigma_posのみN/A、中心・バンド値あり・バンド幅0.00%）が正しくパースされること。"""
    md = """# Project Atlas Gemini 連携ブリーフ (2026-11-26)

- **基準日 (`as_of_date`)**: 2026-11-26
- **生成日時**: 2026-11-26 19:00:00
- **1次スクリーニング抽出候補**: 1 件
- **既存監視銘柄（継続評価対象）**: 0 件

## 1. 市場環境・33業種ローテーション

- 状態: 無効 / 中立フォールバック（理由: テスト）

## 2. 既存監視銘柄（継続評価対象・A〜D判定用）

- 指定された既存監視銘柄はありません。

## 3. 1次スクリーニング上位抽出候補

### #1 2222.T ゼロ分散銘柄（食料品 / プライム）

- **スコア・戦略**: 総合 `70.0` / 戦略 `pullback` （押し目 `70.0` / ブレイク `50.0` / トレンド環境 `65.0`）
- **ボリンジャーバンド(20日)**: 中心 `2,000円` | ±1σ `2,000円 〜 2,000円` | ±2σ `2,000円 〜 2,000円` | ±3σ `2,000円 〜 2,000円` | 現在位置 `N/A` | バンド幅(±2σ) `0.00%`
"""
    parsed = parse_brief_markdown(md)
    assert len(parsed.candidate_stocks) == 1
    bb = parsed.candidate_stocks[0].bb20
    assert bb is not None
    assert bb.middle == pytest.approx(2000.0)
    assert bb.upper2 == pytest.approx(2000.0)
    assert bb.lower2 == pytest.approx(2000.0)
    assert bb.sigma_pos is None
    assert bb.bandwidth_pct == pytest.approx(0.0)


def test_brief_locator_priority_and_deduplication(tmp_path: Path) -> None:
    """ディレクトリ解決優先順位・個人情報マスク・重複統合が正しく動作すること。"""
    env_dir = tmp_path / "env_briefs"
    env_dir.mkdir()
    cs_root = tmp_path / "CloudStorage"
    drive_old = cs_root / "GoogleDrive-dummy_old@example.invalid" / "マイドライブ" / "ProjectAtlas"
    drive_new = cs_root / "GoogleDrive-dummy_new@example.invalid" / "My Drive" / "ProjectAtlas"
    drive_old.mkdir(parents=True)
    drive_new.mkdir(parents=True)
    fallback_dir = tmp_path / "output"
    fallback_dir.mkdir()

    old_file = drive_old / "gemini_brief_2026-11-18.md"
    old_file.write_text("- **基準日 (`as_of_date`)**: 2026-11-18\n", encoding="utf-8")
    new_file = drive_new / "gemini_brief_2026-11-20.md"
    new_file.write_text("- **基準日 (`as_of_date`)**: 2026-11-20\n", encoding="utf-8")
    now = time.time()
    os.utime(old_file, (now - 100, now - 100))
    os.utime(new_file, (now, now))

    # 1. 環境変数優先
    src_env = resolve_brief_source(
        env={"ATLAS_BRIEF_DIR": str(env_dir)},
        cloud_storage_root=cs_root,
        fallback_output_dir=fallback_dir,
    )
    assert src_env.source_type == "env"
    assert src_env.directory == env_dir.resolve()

    # 2. Google Drive 自動検出（最新 mtime 優先＋個人メール部マスク）
    src_drive = resolve_brief_source(
        env={},
        cloud_storage_root=cs_root,
        fallback_output_dir=fallback_dir,
    )
    assert src_drive.source_type == "google_drive"
    assert src_drive.directory == drive_new.resolve()
    assert "dummy_new@example.invalid" not in src_drive.display_path
    assert "GoogleDrive-***" in src_drive.display_path
    assert "example.invalid" not in mask_sensitive_path(drive_old)

    # 3. Google Drive に該当ファイルがない場合は output フォールバック
    src_fallback = resolve_brief_source(
        env={},
        cloud_storage_root=tmp_path / "no_cloud",
        fallback_output_dir=fallback_dir,
    )
    assert src_fallback.source_type == "local_output"
    assert src_fallback.directory == fallback_dir.resolve()

    # 4. 日付付きと gemini_brief_latest.md の重複統合
    briefs_dir = tmp_path / "dedup"
    briefs_dir.mkdir()
    (briefs_dir / "gemini_brief_2026-11-19.md").write_text(
        "- **基準日 (`as_of_date`)**: 2026-11-19\n- **生成日時**: 2026-11-19 19:00:00\n",
        encoding="utf-8",
    )
    (briefs_dir / "gemini_brief_2026-11-20.md").write_text(
        "- **基準日 (`as_of_date`)**: 2026-11-20\n- **生成日時**: 2026-11-20 19:00:00\n",
        encoding="utf-8",
    )
    (briefs_dir / "gemini_brief_latest.md").write_text(
        "- **基準日 (`as_of_date`)**: 2026-11-20\n- **生成日時**: 2026-11-20 19:00:00\n",
        encoding="utf-8",
    )
    entries = list_brief_files(briefs_dir)
    assert [e.brief_date for e in entries] == ["2026-11-20", "2026-11-19"]
    assert entries[0].is_latest is True
    assert entries[0].filename == "gemini_brief_2026-11-20.md"
    assert entries[1].is_latest is False

    # 5. gemini_brief_latest.md の方が同日付ファイルより生成日時が新しい場合は latest 側を採用
    briefs_newer_latest = tmp_path / "dedup_newer_latest"
    briefs_newer_latest.mkdir()
    (briefs_newer_latest / "gemini_brief_2026-11-20.md").write_text(
        "- **基準日 (`as_of_date`)**: 2026-11-20\n- **生成日時**: 2026-11-20 18:00:00\n",
        encoding="utf-8",
    )
    (briefs_newer_latest / "gemini_brief_latest.md").write_text(
        "- **基準日 (`as_of_date`)**: 2026-11-20\n- **生成日時**: 2026-11-20 19:30:00\n",
        encoding="utf-8",
    )
    entries_newer = list_brief_files(briefs_newer_latest)
    assert len(entries_newer) == 1
    assert entries_newer[0].brief_date == "2026-11-20"
    assert entries_newer[0].filename == "gemini_brief_latest.md"
    assert entries_newer[0].is_latest is True
