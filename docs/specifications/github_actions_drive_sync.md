# フェーズ6 PR #2 詳細設計・運用ガイド: GitHub Actions 定期実行＆Google Drive API 直接アップロード

## 1. 概要と目的

手元 Mac がスリープ／オフラインの状態でも、平日大引け後に GitHub Actions 上で ProjectAtlas のスクリーニングパイプラインを自動実行し、生成された Gemini 連携ブリーフ（`gemini_brief_YYYY-MM-DD.md` / `gemini_brief_latest.md`）を個人 Google アカウントのマイドライブへ直接アップロードする（方式B）。

ローカル運用（方式A: `LocalCopyBriefDelivery`）や既存のレポート出力（`screening_report_*`）とは疎結合に保ち、`src/presentation/gemini_brief.py` の `BriefDeliveryBackend` プロトコルを実装する形で拡張する。

---

## 2. アーキテクチャと設計決定事項

```mermaid
flowchart LR
    GHA["GitHub Actions (平日 JST 19:00 / 手動)"] --> Cache["actions/cache (data/price, financial, master)"]
    Sheet["管理台帳スプレッドシート (任意 / 先頭タブ: 現行・監視中)"] -->|"Drive API v3 CSV export (保有中・発注予定・監視中)"| Main["src.main (--config config/screening_gemini.yaml)"]
    Cache --> Main
    Vars["GitHub Variables (WATCH_SYMBOLS)"] --> Main
    Main --> Brief["output/gemini_brief_*.md / latest"]
    Brief --> Backend["GoogleDriveBriefDelivery (requests / Drive API v3)"]
    Secrets["GitHub Secrets (OAuth 2.0 + Folder ID + Sheet ID)"] --> Backend
    Backend --> Drive["個人 Google ドライブ (指定フォルダ)"]
    Brief --> Artifact["Actions Artifacts (14日保持)"]
```

### 2.1 Google Drive 認証・API 実装方針
- **認証方式**: **OAuth 2.0（Refresh Token 方式）**
  - 理由: Google Drive API の仕様上、サービスアカウントは個人マイドライブに対して保存容量（Storage Quota）を持たず新規ファイル作成が失敗するため。
- **実装ライブラリ**: **既存の `requests` で Drive REST API v3 を直接実装**
  - 理由: `requirements.txt`（現在 8 パッケージ）への推移的依存追加を避け、CI の高速性と既存テスト（`requests` モック）との統一性を維持するため。
- **同名ファイルの上書きルール**:
  1. `POST https://oauth2.googleapis.com/token` で `refresh_token` から `access_token` を取得。
  2. `GET https://www.googleapis.com/drive/v3/files` で指定フォルダ内の同名・未削除ファイル（`name = '...' and '<folder_id>' in parents and trashed = false`）を検索。
  3. 既存ファイルが見つかった場合は `PATCH https://www.googleapis.com/upload/drive/v3/files/{fileId}?uploadType=multipart` で上書き更新（ファイル ID を維持）。
  4. 見つからない場合は `POST https://www.googleapis.com/upload/drive/v3/files?uploadType=multipart` で新規作成。
  - ネットワーク一時エラー・429・5xx に対しては指数バックオフ付きリトライ（最大 3 回）を行う。

### 2.2 キャッシュ引き継ぎ方針（`actions/cache`）
- **対象ディレクトリ**: `data/price/`, `data/financial/`, `data/master/`（合計約 60MB）
  - ※ `data/cache/`（約 3.3GB）は評価用中間キャッシュのため除外する。
- **キー設計**:
  - `key: atlas-data-${{ github.run_id }}`
  - `restore-keys: |`
    `  atlas-data-`
- **挙動**: 平日毎日実行されるため通常は 7 日 TTL で失効せず直近キャッシュが復元される。
  - **銘柄マスタ（`data/master/`）**: 初回実行時やキャッシュ失効で空の場合は、ワークフロー側で自動で `--update-master` を付与して JPX から取得する。
  - **財務データ（`data/financial/`）**: IR BANK へのクラウドからの連続アクセス制限（HTTP 302 等）を発生させないため、GitHub Actions では常に `--no-irbank-download` を指定して IR BANK への通信を完全オフにする。初回実行時・キャッシュ失効時・または `refresh_financial_from_drive=true` 指定時は、手元で作成して Google ドライブ保存先フォルダに配置した `financial_data.zip`（`src/data_collector/financial_archive.py`）を Drive API 経由でダウンロード・検証展開して `actions/cache` へ引き継ぐ。

### 2.3 ワークフロー実行・監視銘柄（`watch_symbols`）・CLI オプション
- **実行スケジュール**:
  - `schedule`: `cron: '0 10 * * 1-5'`（平日 JST 19:00 頃＝東証大引け・Yahoo Finance 当日足反映後）
  - `workflow_dispatch`: 任意のタイミングで手動実行可能。以下の入力をサポートする:
    - `watch_symbols`: 継続監視する銘柄コード（空白・カンマ・読点区切り対応）
    - `as_of_date`: 分析基準日 `YYYY-MM-DD`（空欄時は直近完了営業日）
    - `update_master`: JPX 東証上場銘柄マスタの強制更新フラグ（`boolean`）
    - `refresh_financial_from_drive`: Google ドライブ上の `financial_data.zip` から財務データを強制再取得するフラグ（`boolean`、決算期の ZIP 更新後に使用）
    - `skip_drive_upload`: Google Drive API ブリーフアップロードをスキップするドライラン用フラグ（`boolean`）
    - `skip_watch_sheet`: 管理台帳スプレッドシートからの監視銘柄自動取得をスキップするフラグ（`boolean`）
- **CLI オプション連携（`src/main.py`）**:
  - `--brief-drive-folder-id`: Drive API 配信先フォルダ ID（優先順位: CLI 引数 ＞ `config` YAML `output.gemini_brief_drive_folder_id` ＞ 環境変数 `GOOGLE_DRIVE_FOLDER_ID`）。
  - `--strict-brief-delivery`: Google Drive API 等の外部配信や必須環境変数検証に失敗した際、警告ログのみで終わらせず終了コード `1` でパイプラインを失敗させるフラグ（GitHub Actions の `daily_gemini_brief.yml` で使用。この場合もローカルの `output/` 生成とキャッシュ保全・Artifacts アップロードは完了した状態で終了する）。
  - `--watch-file`: 監視銘柄リストファイル（JSON 配列 / `{"symbols": [...]}` / テキスト・CSV）を指定するオプション（ローカル運用・手動検証向け、YAML `output.watch_file` でも指定可能）。
- **監視銘柄の解決・マージルール（フェーズ8〜9 反映済み）**:
  - 手動指定分は以下の優先順位で解決する:
    1. `workflow_dispatch` の入力値（指定時）
    2. GitHub Repository Variables の `WATCH_SYMBOLS`（例: `7203.T,6758.T,8035.T` またはスペース区切り）
    3. `config/screening_gemini.yaml` の `output.watch_symbols`
  - ファイル指定分（`--watch-file` / YAML `output.watch_file`）がある場合はそれも読み込む。
  - さらに `GOOGLE_DRIVE_WATCH_SHEET_ID` が設定され `skip_watch_sheet` が無効な場合は、管理台帳スプレッドシート（先頭タブ `現行・監視中`）から `config/screening_gemini.yaml` の `output.watch_sheet_statuses`（現在 **`保有中`・`発注予定`・`監視中`**、コード既定は `発注予定`・`監視中`）に一致する証券コードを Drive API CSV エクスポートで自動抽出し、手動指定分・ファイル指定分と**順序保持・重複排除で和集合マージ**する（詳細: [watch_sheet_sync.md](watch_sheet_sync.md)）。

---

## 3. GitHub Secrets / Variables 設定一覧

### 3.1 GitHub Secrets（リポジトリの `Settings > Secrets and variables > Actions > Secrets`）
| Secret 名 | 内容 |
|---|---|
| `GOOGLE_DRIVE_CLIENT_ID` | Google Cloud OAuth 2.0 クライアント ID |
| `GOOGLE_DRIVE_CLIENT_SECRET` | Google Cloud OAuth 2.0 クライアントシークレット |
| `GOOGLE_DRIVE_REFRESH_TOKEN` | Drive スコープ認可済みのリフレッシュトークン |
| `GOOGLE_DRIVE_FOLDER_ID` | アップロード先 Google ドライブフォルダの ID（URL 末尾の文字列） |
| `GOOGLE_DRIVE_WATCH_SHEET_ID` | （任意・フェーズ8）管理台帳スプレッドシートの ID（URL `/d/<SPREADSHEET_ID>/edit` の ID 部分） |

### 3.2 GitHub Variables（`Settings > Secrets and variables > Actions > Variables`）
| Variable 名 | 内容 | 例 |
|---|---|---|
| `WATCH_SYMBOLS` | 継続監視する銘柄コード一覧（任意） | `7203.T 6758.T` |

---

## 4. OAuth 2.0 リフレッシュトークン初期取得手順（事前準備）

1. **Google Cloud Console の設定**:
   - プロジェクトを作成し、**Google Drive API** を有効化する。
   - 「OAuth 同意画面」を設定する（External、スコープに `https://www.googleapis.com/auth/drive.file` または `https://www.googleapis.com/auth/drive` を追加）。
   - **【重要】リフレッシュトークンの 7 日失効対策**: OAuth 同意画面の公開ステータスが「テスト中（Testing）」のままだとリフレッシュトークンが 7 日間で失効するため、自分専用アプリとして**「本番環境に公開（In production）」**へ切り替える（利用者が自分のみであれば Google の審査なしで使用可能）。
   - 「認証情報」から **OAuth クライアント ID**（デスクトップアプリ または Web アプリケーション）を作成し、`Client ID` と `Client Secret` を控える。
2. **リフレッシュトークンの取得**:
   - OAuth 2.0 Playground またはローカルのワンショットスクリプトで認可コードを取得し、`refresh_token` を発行して GitHub Secrets へ登録する。
3. **アップロード先フォルダ ID の確認と初回財務データ ZIP の配置**:
   - Google ドライブ上で保存先フォルダ（例: `マイドライブ/ProjectAtlas`）を開き、URL `https://drive.google.com/drive/folders/<FOLDER_ID>` の `<FOLDER_ID>` を `GOOGLE_DRIVE_FOLDER_ID` へ登録する。
   - 手元 Mac で `python -m src.data_collector.financial_archive --pack` を実行して生成される `output/financial_data.zip` を、同じ Google ドライブ保存先フォルダへ配置する（または環境変数設定後に `--upload` で直接アップロード可能。決算期の手元データ更新時は Google ドライブ上の `financial_data.zip` を差し替え、Actions 手動実行時に `refresh_financial_from_drive=true` を指定して反映する）。
   - ※ `https://www.googleapis.com/auth/drive` スコープを使用することで、ブラウザから手動配置した `financial_data.zip` の読み取りにも対応できる。

---

## 5. PR #2 実装タスク分割

1. **`GoogleDriveBriefDelivery` 実装**（`src/presentation/gemini_brief.py`）
   - OAuth アクセストークン取得、フォルダ内同名検索、`files.create` / `files.update`（`multipart/related`、更新時は `parents` 除外）、指数バックオフリトライ、機密値非露出のエラーハンドリング。
2. **CLI・Presenter・設定統合**（`src/presentation/presenter.py`, `src/main.py`, `src/config/screening_config.py`, `config/screening_gemini.yaml`）
   - `--brief-drive-folder-id` / `--strict-brief-delivery` / 環境変数連携、`BriefDeliveryBackend` 複数併用時のキー分離、コールドスタート時の IR BANK 事前ウォームアップ。
3. **単体・結合テスト整備**（`tests/unit/presentation/test_gemini_brief.py`, `test_presenter.py`, `tests/unit/config/test_screening_config.py`, `tests/integration/test_pipeline_integration.py`）
   - `requests` モックで新規作成・上書き更新・トークン更新失敗・リトライ・機密非露出・ローカル出力保護・strict 失敗を網羅。
4. **GitHub Actions ワークフロー追加**（`.github/workflows/daily_gemini_brief.yml`, `.gitignore`）
   - `actions/cache`、`TZ=Asia/Tokyo`、初回 `data/master` 空時自動 `--update-master`、`WATCH_SYMBOLS` 解決、`--strict-brief-delivery`、`actions/upload-artifact`（失敗時もキャッシュ＆Artifacts を保全）。
5. **動作確認**:
   - 全単体・結合テストパス確認、ワークフロー YAML 構文検証、および GitHub Secrets 登録後の `workflow_dispatch` 疎通確認。
