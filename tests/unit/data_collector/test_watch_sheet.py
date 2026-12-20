"""管理台帳スプレッドシート CSV パーサー・Drive 取得の単体テスト"""

import unittest
from unittest.mock import MagicMock, patch

from src.data_collector.watch_sheet import (
    DEFAULT_WATCH_SHEET_STATUSES,
    fetch_watch_symbols_from_drive_sheet,
    parse_watch_symbols_from_csv,
)


class TestWatchSheet(unittest.TestCase):
    def test_parse_filters_target_statuses_and_preserves_order(self):
        """発注予定・監視中のみを抽出し、保有中・その他を除外し、重複を順序保持で排除する"""
        csv_text = "\n".join(
            [
                "更新日,ステータス,銘柄名,証券コード,業種,最新判定,状況・メモ",
                "2026-12-18,保有中,サンプル保有A,2002,食料品,保有継続,メモ",
                "2026-12-18,発注予定,サンプル発注B,4768,情報・通信業,A,メモ",
                "2026-12-18,監視中,サンプル監視C,6758,電気機器,B,メモ",
                "2026-12-18,監視中,サンプル監視C重複,6758.T,電気機器,B,メモ",
                "2026-12-18,除外,サンプル除外D,9999,化学,D,メモ",
                "2026-12-18,発注予定,サンプル英字E,130a,精密機器,A,メモ",
            ]
        )
        result = parse_watch_symbols_from_csv(csv_text)
        self.assertEqual(DEFAULT_WATCH_SHEET_STATUSES, ("発注予定", "監視中"))
        self.assertEqual(result, ["4768.T", "6758.T", "130A.T"])

    def test_parse_supports_bom_aliases_reordered_cols_fullwidth_and_multiline_cells(self):
        """BOM・エイリアス列名・列順変更・CRLF・セル内カンマ/改行・全角コード・空行を処理する"""
        csv_text = (
            "\ufeff\r\n"
            "メモ, コード , status \r\n"
            "\r\n"
            '"コメント,\n改行あり", ４７６８ , 　発注予定　 \r\n'
            '"全角英字", １３０Ａ , 監視中 \r\n'
            '"保有行", ７２０３ , 保有中 \r\n'
            '"空欄", - , 監視中 \r\n'
            '"未設定", N/A , 発注予定 \r\n'
            '"空文字",   , 監視中 \r\n'
        )
        result = parse_watch_symbols_from_csv(csv_text)
        self.assertEqual(result, ["4768.T", "130A.T"])

    def test_parse_custom_statuses_and_invalid_code_warning(self):
        """カスタム対象ステータス指定・不正コード警告スキップ・空ターゲット指定を検証する"""
        csv_text = "\n".join(
            [
                "ステータス,証券コード",
                "保有中,7203",
                "監視中,INVALID_CODE!",
                "監視中,6758",
            ]
        )
        with self.assertLogs("src.data_collector.watch_sheet", level="WARNING") as cm:
            syms = parse_watch_symbols_from_csv(csv_text, target_statuses=["監視中"])
        self.assertEqual(syms, ["6758.T"])
        self.assertTrue(any("INVALID_CODE!" in msg for msg in cm.output))

        # 保有中のみ指定
        self.assertEqual(
            parse_watch_symbols_from_csv(csv_text, target_statuses=["保有中"]),
            ["7203.T"],
        )
        # 対象ステータスが空なら []
        self.assertEqual(parse_watch_symbols_from_csv(csv_text, target_statuses=[]), [])

    def test_parse_missing_required_columns_or_empty_csv_raises(self):
        """必須列欠如または空 CSV では ValueError を送出する"""
        with self.assertRaises(ValueError):
            parse_watch_symbols_from_csv("")
        with self.assertRaises(ValueError):
            parse_watch_symbols_from_csv("   \n\n  ")
        with self.assertRaises(ValueError):
            parse_watch_symbols_from_csv("更新日,銘柄名\n2026-12-18,テスト\n")
        with self.assertRaises(ValueError):
            parse_watch_symbols_from_csv("更新日,証券コード\n2026-12-18,7203\n")
        with self.assertRaises(ValueError):
            parse_watch_symbols_from_csv("更新日,ステータス\n2026-12-18,監視中\n")

    def test_fetch_watch_symbols_from_drive_sheet_calls_export_csv(self):
        """fetch_watch_symbols_from_drive_sheet が export_file_text を text/csv で呼び出す"""
        mock_delivery = MagicMock()
        mock_delivery.export_file_text.return_value = (
            "ステータス,証券コード\n保有中,2002\n発注予定,4768\n監視中,9697\n"
        )
        symbols = fetch_watch_symbols_from_drive_sheet(
            "  dummy_sheet_id_123  ",
            delivery=mock_delivery,
        )
        mock_delivery.export_file_text.assert_called_once_with(
            "dummy_sheet_id_123",
            mime_type="text/csv",
        )
        self.assertEqual(symbols, ["4768.T", "9697.T"])

        with self.assertRaises(ValueError):
            fetch_watch_symbols_from_drive_sheet("   ", delivery=mock_delivery)

    def test_parse_cr_only_line_endings(self):
        """単独 CR 改行 CSV でも newline='' により正常に解析できること"""
        csv_text = 'ステータス,証券コード,メモ\r発注予定,4768,"行1\r\n行2"\r監視中,6758,通常\r保有中,2002,除外\r'
        self.assertEqual(parse_watch_symbols_from_csv(csv_text), ["4768.T", "6758.T"])

    def test_fetch_watch_symbols_from_drive_sheet_uses_from_env_without_folder_id(self):
        """delivery=None 時は GoogleDriveBriefDelivery.from_env(require_folder_id=False) を用いる"""
        mock_client = MagicMock()
        mock_client.export_file_text.return_value = "ステータス,証券コード\n監視中,7203\n"
        with patch(
            "src.data_collector.watch_sheet.GoogleDriveBriefDelivery.from_env",
            return_value=mock_client,
        ) as mock_from_env:
            syms = fetch_watch_symbols_from_drive_sheet("dummy_sheet_env")
        mock_from_env.assert_called_once_with(require_folder_id=False)
        mock_client.export_file_text.assert_called_once_with(
            "dummy_sheet_env", mime_type="text/csv"
        )
        self.assertEqual(syms, ["7203.T"])


if __name__ == "__main__":
    unittest.main()
