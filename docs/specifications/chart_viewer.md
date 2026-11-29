# 推奨銘柄チャートビューアー・ボリンジャーバンド仕様・設計書

## 1. 概要と目的・設計原則

### 1.1 背景と目的
Project Atlas は、GitHub Actions 上で平日大引け後にスクリーニングを実行し、高密度 Markdown ブリーフ（`gemini_brief_YYYY-MM-DD.md` / `gemini_brief_latest.md`）を Google ドライブへ自動配信する運用を行っている。
一方で、抽出された推奨銘柄・監視銘柄のエントリー判断や過去推奨銘柄の答え合わせを行う際、Markdown 内の数値・直近 15 営業日表だけでは中長期のトレンドやバンド位置、サポレジ水準との位置関係を視覚的に把握しづらい課題があった。

本仕様・設計書は、以下の 2 点を実現するための仕様とアーキテクチャを定義する。
1. **`gemini_brief_*.md` へのボリンジャーバンド（20日・±1σ / ±2σ / ±3σ）追記**
2. **手元の Mac で動作する独立ローカル Web チャートビューアー（`viewer/`）の構築**

### 1.2 設計原則（既存パイプラインへの影響ゼロと単一ソース化）
- **既存 CI・コアパイプラインへの非干渉**:
  - 既存の `.github/workflows/daily_gemini_brief.yml`、`config/`、ルート `requirements.txt`、ルート `venv/`、既存 `data/price/`、スクリーニングのスコア計算・抽出条件には一切影響を与えない。
  - ボリンジャーバンド（`BB20`）の計算責務は単一責務原則に従い `src/indicator_calculator/calculator.py`（`IndicatorCalculator`）へ一元化し、`src/presentation/gemini_brief.py` は算出済み `BB20` の参照・Markdown 整形に専念する（CI は `data/cache/` 非キャッシュのため計算追加の影響は実質ゼロ）。
- **独立ディレクトリ `viewer/` への隔離と片方向参照（計算の単一ソース化）**:
  - `src/` から `viewer/` への依存は完全ゼロを維持したまま、`viewer/` からは `src.indicator_calculator` を片方向 import・キャッシュ無効（`use_cache=False, write_cache=False`）で再利用し、`SMA / BB20 / RSI14 / MACD` の計算式を重複実装しない。
  - ローカル Web アプリ固有の依存定義（`viewer/requirements.txt`）・専用仮想環境（`viewer/.venv/`）・株価キャッシュ（`viewer/.cache/`）・除外設定（`viewer/.gitignore`）はすべて `viewer/` 配下に隔離し、既存の `data/` への書き込みは一切行わない。
- **疎結合データ連携**:
  - コアパイプラインとビューアーのデータ受け渡しは生成済みの `gemini_brief_*.md` を介して疎結合に行う。
- **先読みバイアス遮断**:
  - `gemini_brief_*.md` 側のボリンジャーバンド参照・フォールバック算出は必ず `as_of_date` 以前のバーのみを使用し、未来バーを一切参照しない。

---

## 2. 全体アーキテクチャとディレクトリ構成

### 2.1 データフロー全体図

```mermaid
flowchart LR
    GHA["GitHub Actions (既存定期実行・無変更)"] --> Drive["Google ドライブ (gemini_brief_*.md)"]
    Drive --> Sync["ローカル同期フォルダ (GoogleDrive-*/マイドライブ/ProjectAtlas)"]
    Output["ローカル出力 (output/ フォールバック)"] -.-> Parser
    Sync --> Parser["Markdown パーサー (viewer/backend)"]
    YFin["Yahoo Finance (yfinance)"] --> Cache["ビューアー専用キャッシュ (viewer/.cache/price/)"]
    Cache --> API["FastAPI サーバー (viewer/backend)"]
    IndCalc["IndicatorCalculator (src/indicator_calculator, 片方向参照・キャッシュ無効)"] --> API
    Parser --> API
    API --> UI["ブラウザ UI (TradingView Lightweight Charts)"]
    User["ユーザー (Finder ダブルクリック起動)"] --> Cmd["viewer/StartAtlasViewer.command"]
    Cmd --> API
    Cmd --> UI
```

### 2.2 予定ディレクトリ構成（`viewer/`）

```text
ProjectAtlas/
├── ... (既存の src/, config/, data/, output/, .github/, requirements.txt 等は原則無変更)
└── viewer/                          # 独立ローカル Web チャートビューアー（完全隔離）
    ├── .gitignore                   # .venv/, .cache/, __pycache__/ 等を除外
    ├── requirements.txt             # fastapi, uvicorn, pandas, yfinance, httpx/pytest 等
    ├── StartAtlasViewer.command     # Finder ダブルクリック起動用 macOS スクリプト
    ├── backend/
    │   ├── __init__.py
    │   ├── main.py                  # FastAPI エントリポイント・静的ファイル配信・API ルータ
    │   ├── brief_locator.py         # ブリーフディレクトリ探索（環境変数 / Drive同期 / output）
    │   ├── brief_parser.py          # gemini_brief_*.md パーサー（旧形式 BB 未記載との互換対応）
    │   ├── price_service.py         # yfinance 長期株価取得・viewer/.cache/price/ キャッシュ管理
    │   └── technicals.py            # IndicatorCalculator を片方向呼び出し（キャッシュ無効）しつつ、週足リサンプル・MFE/MAE 集計・チャート用 JSON 整形を担当（計算式は重複実装しない）
    ├── frontend/
    │   ├── index.html               # ビルド不要 SPA エントリ（ダーク基調＋ライト切替）
    │   ├── styles.css               # 2カラムレイアウト・レスポンシブ・テーマ変数
    │   ├── app.js                   # 画面状態管理・API 連携・詳細パネル描画
    │   ├── chart.js                 # TradingView Lightweight Charts 描画・ペイン同期・ライン制御
    │   └── vendor/
    │       └── lightweight-charts.standalone.production.js  # 同梱静的ライブラリ（オフライン対応）
    └── tests/
        ├── test_brief_parser.py
        ├── test_technicals.py
        └── test_api.py
```

---

## 3. ボリンジャーバンド（20日・±1σ/±2σ/±3σ）算出仕様と `gemini_brief_*.md` 追記仕様

### 3.1 計算定義（Markdown ＆ チャート共通）
- **対象系列**: 終値（`close`）系列
- **期間 $N$**: `20`（日足は 20 営業日、週足表示時は週足終値 20 週）
- **標準偏差**: **母標準偏差（`ddof=0`）**（TradingView および主要証券ツール標準に準拠）
- **計算式**（時刻 $t$ における直近 $N=20$ 本の終値ウィンドウ $C_{t-19}, \dots, C_t$ に対して算出）：
  - 中心線（ミドルバンド）: $\mu_t = \text{SMA}_{20}(t) = \frac{1}{20} \sum_{i=0}^{19} C_{t-i}$
  - 母標準偏差: $\sigma_t = \sqrt{\frac{1}{20} \sum_{i=0}^{19} (C_{t-i} - \mu_t)^2}$
  - 各バンド:
    - $+k\sigma$ バンド: $\mu_t + k \cdot \sigma_t \quad (k \in \{1, 2, 3\})$
    - $-k\sigma$ バンド: $\mu_t - k \cdot \sigma_t \quad (k \in \{1, 2, 3\})$
  - 現在位置（$\sigma$ スコア）: $z_t = \frac{C_t - \mu_t}{\sigma_t}$（$\sigma_t = 0$ の場合は `None`）
  - バンド幅（$\pm 2\sigma$ 幅 %）: $\text{BBW}_t = \frac{(\mu_t + 2\sigma_t) - (\mu_t - 2\sigma_t)}{\mu_t} \times 100 = \frac{4\sigma_t}{\mu_t} \times 100$（$\mu_t \le 0$ の場合は `None`）

### 3.2 算出責務とエッジケース・先読みバイアス防止
- **算出担当（`IndicatorCalculator`）**:
  - `src/indicator_calculator/calculator.py` に `_compute_bollinger_bands(close_series, period=20)` / `calculate_bollinger_bands(...)` を実装し、`calculate_indicators()` で `IndicatorSetModel.indicators["BB20"]` として一括ベクトル算出する（`required_cache_keys` にも `"BB20"` を追加して旧キャッシュ混入を防止する）。
- **表示担当（`gemini_brief.py`）**:
  - `build_gemini_stock_brief_data()` は既存の `ATR14` / `SMA` と同様に、渡された `indicator_sets` から `BB20` を参照して整形するのみとし、`indicator_sets` 未指定時のみ `IndicatorCalculator.calculate_bollinger_bands()` へフォールバックする（計算ロジックの重複を持たない）。
- **データ不足（20 本未満）**: `BB20` は未格納（`None`）とし、Markdown 出力では `N/A` を表示する（例外送出しない）。
- **ゼロ分散（$\sigma_t = 0$）**: バンド各線は $\mu_t$ と同値、バンド幅は `0.00%`、現在位置はゼロ除算を避けて `N/A`（`None`）とする。
- **先読みバイアス遮断**: `build_gemini_stock_brief_data()` 内で `as_of_date` 以下へ防御的スライス済みの `eligible_ohlcv` / `sorted_inds` のみを用いて参照・算出する。
- **既存スコア・抽出条件への非干渉**: `S002_StrategyScore` のスコア計算や `Screener` 閾値には変更を加えない。

### 3.3 `gemini_brief_*.md` への追記仕様
各銘柄詳細ブロック（`3. 1次スクリーニング上位抽出候補` および `2. 既存監視銘柄` の双方）内の `#### 多層サポート・レジスタンス＆MA傾き` セクション、`構造節目` の直下に以下の形式で 1 行追記する。

```markdown
- **期間高安**: 20日 `2,034円 〜 2,325円` | 60日 `1,924円 〜 2,325円` | 250日 `1,649円 〜 2,412円`
- **構造節目**: 直近戻り高値 `2,325円` (2026-11-10) | 直近押し安値 `2,060円` (2026-11-02) | 直近60日POC `2,094円`
- **ボリンジャーバンド(20日)**: 中心 `2,140円` | ±1σ `2,080円 〜 2,200円` | ±2σ `2,020円 〜 2,260円` | ±3σ `1,960円 〜 2,320円` | 現在位置 `+1.07σ` | バンド幅(±2σ) `11.21%`
```

- すべて `N/A` になる場合（例：データ長 20 未満）は `中心 N/A` 等の安全な表示とし、パーサー側でも読込可能とする。

---

## 4. データソース解決・Markdown パーサー・株価取得／キャッシュ設計

### 4.1 ブリーフディレクトリの解決優先順位
個人メールアドレス等を含む環境固有パスをソースコードへハードコードしないため、以下の順で参照ディレクトリを解決する。
1. **環境変数 `ATLAS_BRIEF_DIR`**（指定され、ディレクトリが存在する場合）
2. **macOS Google ドライブ同期フォルダの自動検出**:
   - `~/Library/CloudStorage/GoogleDrive-*/マイドライブ/ProjectAtlas`
   - `~/Library/CloudStorage/GoogleDrive-*/My Drive/ProjectAtlas`
   - 複数候補がある場合は更新日時が新しい `gemini_brief_*.md` を含むディレクトリを優先
3. **ローカルリポジトリ出力へのフォールバック**: `<repo_root>/output`

### 4.2 ブリーフファイル一覧化と重複整理
- 対象ファイル: `gemini_brief_YYYY-MM-DD.md` および `gemini_brief_latest.md`。
- 各ファイルをパースして `as_of_date` を取得し、日付ベースで一覧化する。
- `gemini_brief_YYYY-MM-DD.md` と `gemini_brief_latest.md` が同じ `as_of_date` を指す場合は、日付付きファイル（または生成日時が新しい方）に統合して UI 上の重複表示を防ぐ。
- `gemini_brief_latest.md` のみが存在する場合は `latest` として扱う。

### 4.3 Markdown パーサーと後方互換性
- パース対象セクション：
  - メタヘッダー（基準日 `as_of_date`、生成日時、抽出候補数、監視銘柄数、処理銘柄数／通過件数）
  - `## 1. 市場環境・33業種ローテーション`（地合いレジーム、Breadth、地合いガード、ベンチマーク `1306.T`、業種モメンタム上位・下位）
  - `## 2. 既存監視銘柄（継続評価対象・A〜D判定用）`
  - `## 3. 1次スクリーニング上位抽出候補`
  - 各銘柄詳細ブロック（順位・コード・銘柄名・業種・市場・スコア・戦略・資金/流動性/リスク・相対評価/財務・成長/キャッシュ/株主還元・多層サポレジ＆MA傾き表・期間高安・構造節目・**ボリンジャーバンド(20日)**・判定根拠・直近 15 営業日 OHLCV）
- **過去 Markdown（BB 未記載）との後方互換**:
  - `ボリンジャーバンド(20日)` 行が存在しない過去の `gemini_brief_*.md` もエラーにせず正常パースする。
  - UI 上では、チャート用に取得した長期株価から `as_of_date` 時点のボリンジャーバンド(20) を算出して補完表示し、「算出値（md未記載）」として参照できるようにする。

### 4.4 Yahoo Finance 長期株価取得とキャッシュ設計
- **取得対象**: UI で選択された銘柄（または一覧で表示中の銘柄）のみオンデマンド取得。
- **取得期間**: 基準日から過去約 2〜3 年分（`SMA200` および週足 `BB20` を安定して算出できる本数、目安 750〜1,000 営業日分）〜最新営業日まで。
- **キャッシュ保存先**: `viewer/.cache/price/{symbol}.parquet`（または CSV/JSON。`viewer/` 外の `data/price/` には一切読み書きしない）。
- **キャッシュ更新ルール**:
  - 未キャッシュ、またはキャッシュ最終日付が直近完了営業日より前（かつ前回取得から一定時間経過）の場合は `yfinance` から取得して更新する。
  - UI 上の「株価更新」ボタン（`refresh=true`）押下時はキャッシュを強制リフレッシュする。
  - Yahoo Finance 一時障害時は、既存キャッシュがあればフォールバック返却し、警告メッセージを返す。

---

## 5. バックエンド API 設計（FastAPI）

### 5.1 エンドポイント一覧

| メソッド | パス | 概要 |
|---|---|---|
| `GET` | `/api/health` | ヘルスチェック・参照中ブリーフディレクトリ・キャッシュ状況返却 |
| `GET` | `/api/briefs` | 利用可能な `gemini_brief_*.md` の日付一覧・件数・地合い概要を返却 |
| `GET` | `/api/briefs/{brief_date}` | 指定基準日（または `latest`）のパース済みブリーフ全体（市場環境・監視銘柄・推奨銘柄詳細）を返却 |
| `GET` | `/api/stocks/{symbol}/chart` | 指定銘柄のローソク足・出来高・テクニカル指標系列・Atlas 価格ライン・基準日以降パフォーマンスを返却 |

### 5.2 `/api/stocks/{symbol}/chart` クエリ・レスポンス仕様
- **クエリパラメータ**:
  - `timeframe`: `daily`（デフォルト）または `weekly`
  - `as_of_date`: 任意の `YYYY-MM-DD`（推奨基準日マーカーおよび基準日以降の答え合わせ計測基準日）
  - `refresh`: `true` の場合、Yahoo Finance から株価を強制再取得
- **主なレスポンス項目**:
  - `symbol`, `timeframe`, `as_of_date`, `last_bar_date`, `source`（`cache` / `yfinance`）
  - `bars`: `[{ time, open, high, low, close, volume }]`
  - `indicators`（`IndicatorCalculator` を `use_cache=False, write_cache=False` で片方向呼び出しして統一算出）:
    - `sma5`, `sma25`, `sma75`, `sma200`: `[{ time, value }]`
    - `bb20`: `{ upper3, upper2, upper1, middle, lower1, lower2, lower3 }`（各系列 `[{ time, value }]`）
    - `rsi14`: `[{ time, value }]`
    - `macd`: `{ macd, signal, histogram }`
  - `as_of_bb20`: `as_of_date` 時点（または直近以前バー）の `BB20` サマリー（`middle`, `upper1..3`, `lower1..3`, `sigma_pos`, `bandwidth_pct`）
  - `post_recommendation`: `as_of_date` 指定時かつ基準日以降のバーが存在する場合の答え合わせ指標：
    - `base_date`, `base_close`, `latest_date`, `latest_close`
    - `return_pct`（基準日終値 → 最新終値の騰落率 %）
    - `mfe_pct`（基準日翌日以降の最高値ベース最大上昇率 %）
    - `mae_pct`（基準日翌日以降の最安値ベース最大下落率 %）
    - `elapsed_bars`（経過営業日数／週数）

---

## 6. フロントエンド UI・チャート仕様

### 6.1 全体レイアウトとテーマ
- **カラーテーマ**: ダークテーマ基調（右上のトグルでライトテーマへ即時切替、設定は `localStorage` に保持）。
- **2カラム構成**:
  - **上部ヘッダー**: ブリーフ基準日切替セレクト、地合いレジームバッジ（`bullish` / `neutral` / `bearish`）・Breadth・ベンチマーク（`1306.T`）要約、ブリーフ再読込・株価更新・テーマ切替ボタン。
  - **左サイドバー**:
    - 「1次スクリーニング推奨銘柄」と「既存監視銘柄」のグループ表示
    - 各カードに順位・コード・銘柄名・戦略バッジ（`pullback` / `breakout`）・総合スコア・基準日終値、および過去ブリーフ選択時の現在騰落率バッジを表示
  - **右メインエリア**:
    - 上段：チャートツールバー ＋ メイン/サブチャート領域
    - 下段：選択銘柄の詳細パネル

### 6.2 チャート機能（TradingView Lightweight Charts）
- **時間軸・表示範囲コントロール**:
  - 時間軸切替：`日足` / `週足`
  - 表示期間ショートカット：`3M` / `6M` / `1Y` / `2Y` / `ALL`
- **オーバーレイ ON/OFF チェックボックス**:
  - `SMA (5 / 25 / 75 / 200)`
  - `ボリンジャーバンド (20日・±1σ / ±2σ / ±3σ)`（中心線・±1σ・±2σ・±3σ を色・破線スタイルで視認性高く描画）
  - `Atlas 価格ライン`（直近 60 日 POC、直近戻り高値・押し安値、`+3%` 見送り上限価格の水平ライン＋ラベル）
  - `推奨基準日ライン`（`as_of_date` 位置の縦線・マーカー表示）
  - `出来高`
- **サブペイン（ON/OFF 切替・メインチャートと横軸ズーム/スクロール同期）**:
  - `RSI (14)`（`70` / `30` 水平ガイド線付き）
  - `MACD (12, 26, 9)`（MACD 線・シグナル線・ヒストグラム）
- **答え合わせバー**:
  - 過去ブリーフ選択時、チャート上部に「基準日終値 → 最新終値（騰落率%）」「最大上昇（MFE%）」「最大下落（MAE%）」「経過本数」を表示。

### 6.3 下部詳細パネル
選択中銘柄のブリーフ情報を整理して表示する。
1. **スコア＆戦略サマリー**: 総合スコア、押し目／ブレイク／トレンド環境スコア、判定根拠リスト。
2. **多層サポレジ＆MA傾き・ボリンジャーバンド表**: `SMA5/25/75/200`（価格・乖離率・5日傾き・向き）、期間高安（20/60/250日）、構造節目（戻り高値・押し安値・60日 POC）、ボリンジャーバンド(20日) 各バンド価格・現在σ位置・バンド幅%。
3. **資金・流動性・リスク・財務サマリー**: 1単元資金、20日売買代金、`+3%` 上限、ATR14、出来高倍率、RS 順位、業種モメンタム、PER/PBR/ROE、成長率・FCF・株主還元指標。

---

## 7. 起動・運用手順（macOS）

### 7.1 Finder ダブルクリック起動（`viewer/StartAtlasViewer.command`）
`viewer/StartAtlasViewer.command` に実行権限（`chmod +x`）を付与し、ダブルクリックで以下を自動実行する。
1. リポジトリ内 `viewer/` へ移動。
2. `viewer/.venv/` が未作成であれば、Python 3.13（フォールバック `python3`）で仮想環境を作成し、`pip install -r viewer/requirements.txt` を実行。
3. 対象ポート（例：`127.0.0.1:8765`）で既にサーバーが稼働中の場合は、二重起動せずブラウザで `http://127.0.0.1:8765` を開く。
4. 未稼働の場合はリポジトリルートを `PYTHONPATH` に設定した上で `viewer/.venv/bin/uvicorn` を起動し（`src.indicator_calculator` の片方向参照を可能にする）、ヘルスチェック応答を待ってからブラウザで `http://127.0.0.1:8765` を自動で開く。

### 7.2 起動時のカスタマイズ（環境変数）
- `ATLAS_BRIEF_DIR`: 読み込む `gemini_brief_*.md` のディレクトリを明示指定する場合に設定。
- `ATLAS_VIEWER_PORT`: デフォルトポート（`8765`）を変更する場合に設定。

---

## 8. PR 分割（1要件1PR）とテスト方針

フェーズ 7 として以下の 2 つの PR に分割して段階的に実装・検証する。

### 8.1 PR #1: `gemini_brief_*.md` へのボリンジャーバンド追記（`feat/brief-bollinger-bands`）
- **変更対象**: `src/indicator_calculator/calculator.py`, `tests/unit/indicator_calculator/test_calculator.py`, `src/presentation/gemini_brief.py`, `tests/unit/presentation/test_gemini_brief.py`
- **完了条件**:
  - `IndicatorCalculator` で `BB20`（20日・`ddof=0`・中心線・±1σ/±2σ/±3σ・現在σ位置・バンド幅%）が一括算出され、`required_cache_keys` 検証が正しく動作すること。
  - `gemini_brief.py` で推奨銘柄・監視銘柄の双方に正しく参照・出力されること（`indicator_sets` 未指定時のフォールバック含む）。
  - 先読みバイアス遮断（`as_of_date` 以降のバー無視）、20日未満データ・ゼロ分散のエッジケーステスト、および既存全テストがパスすること。

### 8.2 PR #2: 独立ローカル Web チャートビューアー構築（`feat/local-chart-viewer`）
- **変更対象**: `viewer/` 配下のみ（既存 `src/`, `config/`, `requirements.txt`, `.github/` は無変更）
- **完了条件**:
  - `brief_parser`（BB 記載あり／なし双方）、`technicals`（`IndicatorCalculator` 片方向呼び出し・キャッシュ無効・週足変換・MFE/MAE）、FastAPI エンドポイント（`yfinance` モック含む）の単体・結合テストがパスすること。
  - macOS 上で `StartAtlasViewer.command` により起動し、Google ドライブ同期フォルダの実ブリーフとチャート描画・過去ブリーフ答え合わせが正常動作すること。
  - 既存のルート全テストスイートが引き続き全件パスすること。
