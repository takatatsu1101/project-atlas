"""FastAPI エンドポイントと株価キャッシュサービスの結合テスト"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path
from typing import List

import pandas as pd
import pytest
from fastapi.testclient import TestClient

from viewer.backend.main import create_app
from viewer.backend.price_service import ViewerPriceService
from viewer.backend.technicals import create_viewer_indicator_calculator


def _make_sample_brief_md(as_of_str: str = "2026-11-20", close_str: str = "2,000円") -> str:
    return f"""# Project Atlas Gemini 連携ブリーフ ({as_of_str})

- **基準日 (`as_of_date`)**: {as_of_str}
- **生成日時**: {as_of_str} 19:00:00
- **1次スクリーニング抽出候補**: 1 件
- **既存監視銘柄（継続評価対象）**: 0 件

## 1. 市場環境・33業種ローテーション

- **地合いレジーム**: `neutral` | **Breadth (close > SMA25)**: 50.0% (50/100, ユニバース 100銘柄)

## 2. 既存監視銘柄（継続評価対象・A〜D判定用）

- 指定された既存監視銘柄はありません。

## 3. 1次スクリーニング上位抽出候補

### #1 7203.T トヨタ自動車（輸送用機器 / プライム）

- **スコア・戦略**: 総合 `82.0` / 戦略 `pullback` （押し目 `82.0` / ブレイク `60.0` / トレンド環境 `78.0`）
- **資金・流動性・リスク**: 終値 `{close_str}` | 1単元 `200,000円` | 20日平均売買代金 `500.0億円` | +3%見送り上限 `2,060円` | ATR14 `50円` (2.50%) | 出来高倍率 `1.10x`
"""


def _make_mock_price_df(start: date = date(2026, 9, 1), days: int = 75) -> pd.DataFrame:
    dates: List[pd.Timestamp] = []
    cur = start
    while len(dates) < days:
        if cur.weekday() < 5:
            dates.append(pd.Timestamp(cur))
        cur += timedelta(days=1)

    rows = []
    for idx, ts in enumerate(dates):
        base = 2000.0 + idx * 5.0
        rows.append(
            {
                "Open": base - 5.0,
                "High": base + 15.0,
                "Low": base - 15.0,
                "Close": base,
                "Volume": 1_000_000 + idx * 1_000,
            }
        )
    idx = pd.DatetimeIndex(dates, name="Date").tz_localize("Asia/Tokyo")
    return pd.DataFrame(rows, index=idx)


def test_api_endpoints_and_price_caching(tmp_path: Path) -> None:
    brief_dir = tmp_path / "briefs"
    brief_dir.mkdir()
    (brief_dir / "gemini_brief_2026-11-20.md").write_text(
        _make_sample_brief_md("2026-11-20"), encoding="utf-8"
    )
    (brief_dir / "gemini_brief_latest.md").write_text(
        _make_sample_brief_md("2026-11-20"), encoding="utf-8"
    )

    cache_dir = tmp_path / "price_cache"
    fetch_calls = {"count": 0, "should_fail": False}

    def mock_fetcher(symbol: str, start_date: date, end_date: date) -> pd.DataFrame:
        fetch_calls["count"] += 1
        if fetch_calls["should_fail"]:
            raise RuntimeError("Yahoo Finance temporary error")
        return _make_mock_price_df()

    price_service = ViewerPriceService(
        cache_dir=cache_dir,
        fetcher=mock_fetcher,
        ttl_seconds=3600.0,
    )
    app = create_app(
        brief_dir=brief_dir,
        price_service=price_service,
        calculator=create_viewer_indicator_calculator(),
    )
    client = TestClient(app)

    # インデックスおよび静的アセット
    resp_root = client.get("/")
    assert resp_root.status_code == 200
    assert "Project Atlas Chart Viewer" in resp_root.text
    assert client.get("/static/vendor/lightweight-charts.standalone.production.js").status_code == 200

    # ヘルスチェック
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"
    assert health.json()["brief_count"] == 1

    # ブリーフ一覧（重複統合済み）
    briefs = client.get("/api/briefs")
    assert briefs.status_code == 200
    brief_list = briefs.json()["briefs"]
    assert len(brief_list) == 1
    assert brief_list[0]["brief_date"] == "2026-11-20"
    assert brief_list[0]["regime"] == "neutral"

    # ブリーフ詳細（latest / 指定日 / 不存在 / パストラバーサル拒否）
    assert client.get("/api/briefs/2026-11-20").status_code == 200
    latest_res = client.get("/api/briefs/latest")
    assert latest_res.status_code == 200
    assert latest_res.json()["candidate_stocks"][0]["symbol"] == "7203.T"
    assert latest_res.json()["candidate_stocks"][0]["cached_return_pct"] is None
    assert client.get("/api/briefs/2099-01-01").status_code == 404
    assert client.get("/api/briefs/..%2F..%2Fetc%2Fpasswd").status_code == 404

    # チャート初回取得 -> yfinance 経路 & Parquet キャッシュ生成
    chart1 = client.get("/api/stocks/7203.T/chart?timeframe=daily&as_of_date=2026-11-20")
    assert chart1.status_code == 200
    body1 = chart1.json()
    assert body1["source"] == "yfinance"
    assert body1["warning"] is None
    assert len(body1["bars"]) == 75
    assert body1["as_of_bb20"] is not None
    assert body1["post_recommendation"] is not None
    assert fetch_calls["count"] == 1
    assert (cache_dir / "7203.T.parquet").is_file()

    # キャッシュ作成後は /api/briefs/2026-11-20 でも非通信で cached_return_pct が取得できる
    detail_after = client.get("/api/briefs/2026-11-20")
    assert detail_after.status_code == 200
    assert detail_after.json()["candidate_stocks"][0]["cached_return_pct"] is not None
    assert fetch_calls["count"] == 1

    # 2回目（refresh=false, TTL内）-> キャッシュヒット（ただし最新予想日付が先なら TTL 内なので cache）
    chart2 = client.get("/api/stocks/7203.T/chart?timeframe=weekly&as_of_date=2026-11-20")
    assert chart2.status_code == 200
    assert chart2.json()["source"] == "cache"
    assert chart2.json()["timeframe"] == "weekly"
    assert fetch_calls["count"] == 1

    # refresh=true かつ fetcher 障害 -> 既存キャッシュフォールバック + warning
    fetch_calls["should_fail"] = True
    chart3 = client.get("/api/stocks/7203.T/chart?refresh=true&as_of_date=2026-11-20")
    assert chart3.status_code == 200
    assert chart3.json()["source"] == "cache_fallback"
    assert chart3.json()["warning"] is not None
    assert fetch_calls["count"] == 2

    # キャッシュが存在しない銘柄の取得失敗 -> 502
    chart_err = client.get("/api/stocks/9999.T/chart")
    assert chart_err.status_code == 502

    # 不正シンボル（記号単独含む）・不正日付 -> 400
    assert client.get("/api/stocks/BAD$SYM/chart").status_code == 400
    assert client.get("/api/stocks/-/chart").status_code == 400
    assert client.get("/api/stocks/^/chart").status_code == 400
    assert client.get("/api/stocks/7203.T/chart?as_of_date=invalid-date").status_code == 400


def test_api_empty_dataframe_fallback_and_error(tmp_path: Path) -> None:
    """fetcher が空 DataFrame を返した場合、キャッシュ有無で cache_fallback / 502 が切り替わること。"""
    brief_dir = tmp_path / "briefs"
    brief_dir.mkdir()
    (brief_dir / "gemini_brief_2026-11-20.md").write_text(
        _make_sample_brief_md("2026-11-20"), encoding="utf-8"
    )
    cache_dir = tmp_path / "price_cache"
    mode = {"empty": False}

    def fetcher(symbol: str, start_date: date, end_date: date) -> pd.DataFrame:
        if mode["empty"]:
            return pd.DataFrame()
        return _make_mock_price_df()

    app = create_app(
        brief_dir=brief_dir,
        price_service=ViewerPriceService(cache_dir=cache_dir, fetcher=fetcher),
        calculator=create_viewer_indicator_calculator(),
    )
    client = TestClient(app)

    # 先にキャッシュ作成
    assert client.get("/api/stocks/7203.T/chart").status_code == 200

    # 空 DataFrame + キャッシュ有 -> 200 cache_fallback + warning
    mode["empty"] = True
    fallback_res = client.get("/api/stocks/7203.T/chart?refresh=true")
    assert fallback_res.status_code == 200
    assert fallback_res.json()["source"] == "cache_fallback"
    assert fallback_res.json()["warning"]

    # 空 DataFrame + キャッシュ無 -> 502
    assert client.get("/api/stocks/8058.T/chart").status_code == 502
