# 管理台帳スプレッドシート監視銘柄自動同期仕様書

## 1. 概要と背景・設計方針

### 1.1 背景と課題
Project Atlas の現行運用では、GitHub Actions が生成・アップロードした高密度 Markdown ブリーフ（`gemini_brief_*.md`）を後段 AI（Gemini アプリ）に読み込ませて 2 次選別を行い、選定された監視対象銘柄を Google スプレッドシート（`日本株スイング管理台帳`）へ記録している。

一方で、次回の 1 次スクリーニングで上位抽出候補から外れた監視銘柄については、明示的に `--watch-symbols` へ登録し直さない限りブリーフに載らないため、継続評価に必要な最新株価・テクニカル指標・ボリンジャーバンド・直近 15 営業日 OHLCV が不足する課題があった。

### 1.2 解決方針（パターン A: 銘柄コード自動連携のみ）
本仕様では、既存パイプラインへの影響と依存追加を最小化するため、**パターン A（証券コードの自動連携のみ）** を採用する。

- **Google Drive REST API v3 の CSV エクスポートを利用**: `GET /drive/v3/files/{fileId}/export?mimeType=text/csv` で管理台帳の先頭タブを読み取り、対象ステータスの証券コードのみを抽出して既存の `--watch-symbols` 経路へ自動合流させる。
- **追加ライブラリ・追加認証設定ゼロ**: 既存の `requests` と Python 標準ライブラリ `csv` / `unicodedata` のみで実装する（`google-api-python-client` 等の SDK 追加、Google Sheets API の追加有効化、OAuth リフレッシュトークンの再取得は不要）。
- **既存出力・スコア・ビューアーへの非干渉**: 既存の `## 2. 既存監視銘柄（継続評価対象・A〜D判定用）` フォーマット、スクリーニングのスコア計算・抽出条件、`viewer/` のパーサーには一切変更を加えない。

### 1.3 全体データフロー

```mermaid
flowchart LR
    Gemini["Gemini アプリ (2次選別)"] --> Sheet["管理台帳スプレッドシート (先頭タブ: 現行・監視中)"]
    Sheet -->|"Drive API v3 CSV export"| Loader["watch_sheet.py (親プロセス・1回取得)"]
    Manual["手動指定 (--watch-symbols / WATCH_SYMBOLS / YAML)"] --> Merge["重複排除マージ"]
    Loader --> Merge
    Merge --> Pipeline["src.main (既存監視銘柄処理)"]
    Pipeline --> Brief["gemini_brief_*.md (## 2. 既存監視銘柄)"]
    Brief --> Drive["Google ドライブ同期"]
    Brief --> Viewer["viewer/ (左サイドバー既存監視銘柄)"]
```

---

## 2. スプレッドシート構造・抽出および正規化ルール

### 2.1 対象タブと構造
- **対象タブ**: 先頭タブ（`現行・監視中`、`sheet_id=0`）
  - ※ Drive API の `export?mimeType=text/csv` は既定で先頭タブのみを出力するため、`監視解除履歴`・`決済履歴` といった別タブの履歴行は自然に除外される。
- **想定ヘッダー列**（`現行・監視中` タブ）:
  `更新日` / `ステータス` / `銘柄名` / `証券コード` / `業種` / `最新判定` / `株数` / `取得単価/目標指値` / `損切り逆指値` / `第1利確目標` / `第2利確目標` / `状況・メモ`

### 2.2 参照列（ヘッダー名柔軟一致）
列順の変更や列追加に耐えるため、列インデックス固定ではなく 1 行目のヘッダー名（前後空白・BOM 除去後、大文字小文字無視）で列を特定する。

| 用途 | 主ヘッダー名 | 許容エイリアス |
|---|---|---|
| 証券コード列 | `証券コード` | `銘柄コード`, `コード`, `symbol`, `code` |
| ステータス列 | `ステータス` | `status` |

必須列（証券コード列・ステータス列）が見つからない場合はフォーマット不整合としてエラーまたは警告扱いとする（4.3 参照）。

### 2.3 対象ステータスと抽出ルール
- **コード既定値（後方互換）**: `watch_sheet.py`（`DEFAULT_WATCH_SHEET_STATUSES`）および `OutputConfig.watch_sheet_statuses` のデフォルト値は **`["発注予定", "監視中"]`** を維持する。
- **実運用プリセット（`config/screening_gemini.yaml`）**: 保有銘柄の継続監視・A〜D判定も含めるため、**`["保有中", "発注予定", "監視中"]`** を設定している。
  - ステータス比較時は前後空白および全角/半角差を正規化して完全一致判定する。
- **コード正規化ルール**:
  1. セル値に対して `unicodedata.normalize("NFKC", value)` を適用して全角英数字・記号を半角化し、前後空白を除去して大文字化する。
  2. 空欄・`-`・`N/A` などの未設定値は警告ログなしでスキップする。
  3. すでに市場サフィックス（`.`）を含むコード（例: `4768.T`）はそのまま検証して採用する。
  4. サフィックスを含まない東証コード（4 桁数字または英数字混在、例: `4768`, `130A`）には `.T` を付与してティッカー形式へ正規化する。
  5. 上記いずれにも合致しない不正な文字列は警告ログを出力してスキップする。
- **重複排除と順序保持**: 出現順を保持したまま重複を排除する。

---

## 3. モジュール設計（責務分離）

### 3.1 `src/presentation/gemini_brief.py`（`GoogleDriveBriefDelivery`）
既存の OAuth 2.0 アクセストークン更新・指数バックオフリトライ・シークレット秘匿ロジックを再利用し、ファイルエクスポート機能を追加する。

- **追加メソッド**: `export_file_text(file_id: str, mime_type: str = "text/csv") -> str`
  - `GET https://www.googleapis.com/drive/v3/files/{fileId}/export` に `params={"mimeType": mime_type}` と Bearer トークンを付けてリクエストする。
  - 応答バイト列を UTF-8（`utf-8-sig` 対応）でデコードして返す。
- **初期化経路の拡張**:
  - 配信（アップロード）ではなくエクスポート読取のみを行う場合でも `GOOGLE_DRIVE_FOLDER_ID` 未設定で初期化できるよう、`folder_id` 任意化のファクトリ経路（例: `from_env(..., require_folder_id=False)` 等）を用意する。
  - 既存の `from_env()` のデフォルト挙動（アップロード時は `folder_id` 必須）は維持する。

### 3.2 `src/data_collector/watch_sheet.py`（新規）
スプレッドシート CSV の解析と Drive からの取得を単一責務で担うモジュールを新設する。

- **定数**:
  - `DEFAULT_WATCH_SHEET_STATUSES: Tuple[str, ...] = ("発注予定", "監視中")`
  - `DEFAULT_CODE_COLUMNS: Tuple[str, ...] = ("証券コード", "銘柄コード", "コード", "symbol", "code")`
  - `DEFAULT_STATUS_COLUMNS: Tuple[str, ...] = ("ステータス", "status")`
- **公開関数**:
  - `parse_watch_symbols_from_csv(csv_text: str, target_statuses: Sequence[str] = DEFAULT_WATCH_SHEET_STATUSES, code_columns: Sequence[str] = DEFAULT_CODE_COLUMNS, status_columns: Sequence[str] = DEFAULT_STATUS_COLUMNS) -> List[str]`
    - 通信を伴わない純粋関数。UTF-8 BOM 付き CSV、改行コード差（CRLF/LF）、セル内改行・カンマ・ダブルクォートを標準 `csv.reader` で安全に処理する。
    - 必須列が見つからない場合は `ValueError` を送出する。
  - `fetch_watch_symbols_from_drive_sheet(sheet_id: str, delivery: Optional[GoogleDriveBriefDelivery] = None, target_statuses: Sequence[str] = DEFAULT_WATCH_SHEET_STATUSES) -> List[str]`
    - `delivery` 未指定時は `GoogleDriveBriefDelivery.from_env(require_folder_id=False)` を生成して `export_file_text(sheet_id, mime_type="text/csv")` を呼び出し、`parse_watch_symbols_from_csv()` の結果を返す。

### 3.3 `src/config/screening_config.py`（`OutputConfig`）
YAML 設定モデルに以下の 2 項目を追加する（既存 YAML との完全後方互換を維持）。

- `watch_sheet_id: Optional[str] = None`
- `watch_sheet_statuses: List[str] = Field(default_factory=lambda: ["発注予定", "監視中"])`

### 3.4 `src/main.py`
CLI 引数とセットアップ段階の統合を行う。

- **追加 CLI 引数**:
  - `--watch-sheet-id`: 管理台帳スプレッドシート ID
  - `--watch-sheet-statuses`: 抽出対象ステータス（空白またはカンマ区切り、例: `発注予定 監視中`）
  - `--strict-watch-sheet`: スプレッドシート取得・パース失敗時に警告のみで続行せず終了コード `1` で失敗させるフラグ
- **設定解決優先順位**:
  - `watch_sheet_id`: CLI `--watch-sheet-id` ＞ YAML `output.watch_sheet_id` ＞ 環境変数 `GOOGLE_DRIVE_WATCH_SHEET_ID`
  - `watch_sheet_statuses`: CLI `--watch-sheet-statuses` ＞ YAML `output.watch_sheet_statuses` ＞ デフォルト `["発注予定", "監視中"]`

---

## 4. マージ規則・障害時フォールバック・システム制約

### 4.1 監視銘柄のマージ規則
1. 手動指定分を既存の優先順位（CLI `--watch-symbols` ＞ 環境変数 / YAML `output.watch_symbols`）で解決する。
2. ファイル指定分（CLI `--watch-file` ＞ YAML `output.watch_file`：JSON配列・辞書・テキスト/CSV）が指定されている場合は読み込んで正規化する。
3. スプレッドシート ID が有効な場合のみ、`fetch_watch_symbols_from_drive_sheet()` を 1 回呼び出して抽出結果を取得する。
4. **手動指定分 ＋ ファイル指定分 ＋ スプレッドシート抽出分**を、出現順を保持したまま重複排除して和集合マージする（`_merge_unique_symbols`）。

### 4.2 未指定時の挙動
- `watch_sheet_id` が未設定・空文字の場合は Google Drive API 通信を一切行わず、既存の挙動を 100% 維持する。

### 4.3 障害時フォールバック
- Drive API の通信障害、認証エラー、HTTP 403/404、または必須ヘッダー列欠如が発生した場合:
  - **デフォルト（`strict_watch_sheet=False`）**: エラー詳細（シークレット秘匿済み）を警告ログへ出力した上で空リスト扱いとし、日次スクリーニングおよびブリーフ生成・配信自体は止めずに完了させる。
  - **`--strict-watch-sheet` 指定時**: 例外を送出してパイプラインを終了コード `1` で停止させる（テストや手動検証用）。

### 4.4 先読みバイアス防止・並列ワーカー制約
- スプレッドシート取得は**親プロセスのセットアップ段階（並列評価ワーカー起動前）で 1 回のみ**実施し、`ProcessPoolExecutor` のワーカープロセス内からは一切通信しない。
- 取得した監視銘柄コードは既存の `resolved_watch_symbols` へ合流するため、OHLCV 取得・指標計算・ブリーフ描画における `as_of_date` 防御的スライスおよびキャッシュ整合性ルールがそのまま適用される。

---

## 5. GitHub Actions・運用設定・将来拡張

### 5.1 GitHub Secrets / Variables
| 種別 | 名前 | 必須/任意 | 内容 |
|---|---|---|---|
| Secret | `GOOGLE_DRIVE_WATCH_SHEET_ID` | 任意 | 管理台帳スプレッドシートの ID（URL `https://docs.google.com/spreadsheets/d/<SPREADSHEET_ID>/edit` の `<SPREADSHEET_ID>` 部分） |

※ 実際のスプレッドシート ID や個人メールアドレスを含むパスはリポジトリ・ドキュメントへハードコードしない。

### 5.2 `.github/workflows/daily_gemini_brief.yml` への統合予定
- `workflow_dispatch` 入力に `skip_watch_sheet`（`boolean`, 既定 `false`）を追加し、一時的に台帳同期をスキップして手動実行できるようにする。
- `skip_watch_sheet != true` かつ `GOOGLE_DRIVE_WATCH_SHEET_ID` が設定されている場合、`--watch-sheet-id="${WATCH_SHEET_ID_TRIMMED}"` を自動付与する。
- 既存の `WATCH_SYMBOLS`（GitHub Variables）や `watch_symbols`（手動入力）もそのまま併用でき、重複排除の上で合算される。

### 5.3 OAuth スコープ上の注意点
- 現行の `https://www.googleapis.com/auth/drive` スコープを使用している場合、追加の Google Cloud 設定やトークン再取得なしでそのまま CSV エクスポートが可能。
- 万一、最小権限の `https://www.googleapis.com/auth/drive.file` のみに絞っている場合、Gemini アプリやブラウザ経由で作成・編集した外部スプレッドシートの読取は 403/404 になるため、事前にスコープ状態を確認する。

### 5.4 将来拡張（パターン B への移行余地）
将来的にブリーフ単体での乖離確認やチャート上での指値可視化が必要になった場合は、本仕様の `watch_sheet.py` を拡張して同一 CSV から `ステータス`・`最新判定`・`取得単価/目標指値`・`損切り逆指値`・`第1利確目標`・`第2利確目標` を構造化抽出し、別 PR でブリーフ併記および `viewer/` 水平価格ライン描画へつなげることができる。

---

## 6. テスト方針・完了条件

### 6.1 テスト項目
1. **`tests/unit/data_collector/test_watch_sheet.py`（新規）**:
   - `発注予定`・`監視中` の行のみ抽出され、`保有中`・その他ステータス行が除外されること。
   - 列順変更・エイリアスヘッダー（`コード`, `status` 等）・UTF-8 BOM・空行・セル内改行/カンマが正しく処理されること。
   - 全角英数字・前後空白・`.T` なしコード・英字混在コード（例: `130A`）が正しく正規化され、重複が順序保持で排除されること。
   - `-`・空欄は静かにスキップされ、不正コードは警告ログを出してスキップされること。
   - 必須列欠如時に `ValueError` が送出されること。
   - `fetch_watch_symbols_from_drive_sheet()` が `export_file_text()` を `mime_type="text/csv"` で呼び出すこと。
2. **`tests/unit/presentation/test_gemini_brief.py`**:
   - `GoogleDriveBriefDelivery.export_file_text()` の正常応答・UTF-8 BOM デコード・一時エラーリトライ・エラー時シークレット非露出。
   - `from_env(require_folder_id=False)` で `GOOGLE_DRIVE_FOLDER_ID` 未設定時でも読取専用初期化できること。
3. **`tests/unit/config/test_screening_config.py` / `tests/integration/test_pipeline_integration.py`**:
   - `OutputConfig` の `watch_sheet_id`・`watch_sheet_statuses` デフォルト値と YAML 読み込み。
   - 手動指定 `watch_symbols` とスプレッドシート抽出分の重複排除マージ。
   - `watch_sheet_id` 未設定時の無通信、通信失敗/パース失敗時のフォールバック続行（デフォルト）および `--strict-watch-sheet` 指定時の失敗終了。

### 6.2 完了条件
- [x] 上記単体・結合テストおよび既存のルート全テストスイートが全件パスすること。
- [x] GitHub Actions ワークフロー（`daily_gemini_brief.yml`）の YAML 構文・条件分岐が整合していること。
- [x] GitHub Secrets へ `GOOGLE_DRIVE_WATCH_SHEET_ID` を登録した後の `workflow_dispatch` 実行（Run `#50586263474`）で、`## 2. 既存監視銘柄` に `発注予定`・`監視中` 銘柄の最新データが出力されることを確認済み（2026-12-20 完了）。その後 `config/screening_gemini.yaml` では `保有中` も対象ステータスへ追加済み。
