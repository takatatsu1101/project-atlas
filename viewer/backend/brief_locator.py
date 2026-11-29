"""
ブリーフディレクトリ探索・ファイル一覧化モジュール

優先順位:
1. 環境変数 ATLAS_BRIEF_DIR（または明示引数）
2. macOS Google ドライブ同期フォルダ自動検出（個人アカウント名は秘匿マスク）
3. リポジトリ配下 output/ フォールバック
"""

from __future__ import annotations

import os
import re
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Literal, Mapping, Optional, Union

from pydantic import BaseModel

_DATE_BRIEF_PATTERN = re.compile(r"^gemini_brief_(\d{4}-\d{2}-\d{2})\.md$")
_AS_OF_LINE_PATTERN = re.compile(
    r"(?:基準日\s*\(`?as_of_date`?\)\*\*:\s*|Project Atlas Gemini 連携ブリーフ\s*\()(\d{4}-\d{2}-\d{2})"
)
_GENERATED_AT_PATTERN = re.compile(r"\*\*生成日時\*\*:\s*([0-9:\-\s]+)")
_GOOGLE_DRIVE_SEGMENT_PATTERN = re.compile(r"(GoogleDrive-)([^/\\]+)")


class BriefSourceInfo(BaseModel):
    """解決されたブリーフ格納ディレクトリ情報"""

    directory: Path
    source_type: Literal["env", "google_drive", "local_output"]
    display_path: str


class BriefFileEntry(BaseModel):
    """一覧表示・重複統合後のブリーフファイル情報"""

    brief_date: str
    path: Path
    filename: str
    is_latest: bool = False
    generated_at: Optional[str] = None
    mtime: float = 0.0


def mask_sensitive_path(path: Union[str, Path]) -> str:
    """GoogleDrive-<email> 等に含まれる個人アカウント名を '***' へマスクする。"""
    raw = str(path)
    return _GOOGLE_DRIVE_SEGMENT_PATTERN.sub(r"\1***", raw)


def _has_brief_files(directory: Path) -> bool:
    if not directory.is_dir():
        return False
    return any(directory.glob("gemini_brief_*.md"))


def _latest_brief_mtime(directory: Path) -> float:
    mtimes: List[float] = []
    for p in directory.glob("gemini_brief_*.md"):
        if p.is_file():
            try:
                mtimes.append(p.stat().st_mtime)
            except OSError:
                continue
    return max(mtimes) if mtimes else -1.0


def _default_repo_root() -> Path:
    return Path(__file__).resolve().parent.parent.parent


def resolve_brief_source(
    explicit_dir: Optional[Union[str, Path]] = None,
    env: Optional[Mapping[str, str]] = None,
    cloud_storage_root: Optional[Path] = None,
    fallback_output_dir: Optional[Path] = None,
) -> BriefSourceInfo:
    """
    gemini_brief_*.md の参照先ディレクトリを優先順位に従って解決する。
    """
    environ = env if env is not None else os.environ

    # 1. 明示引数または環境変数 ATLAS_BRIEF_DIR
    env_raw = (
        str(explicit_dir).strip()
        if explicit_dir is not None and str(explicit_dir).strip()
        else str(environ.get("ATLAS_BRIEF_DIR", "") or "").strip()
    )
    if env_raw:
        env_path = Path(env_raw).expanduser().resolve()
        if env_path.is_dir():
            return BriefSourceInfo(
                directory=env_path,
                source_type="env",
                display_path=mask_sensitive_path(env_path),
            )

    # 2. macOS Google ドライブ同期フォルダ自動検出
    cs_root = (
        cloud_storage_root
        if cloud_storage_root is not None
        else Path.home() / "Library" / "CloudStorage"
    )
    if cs_root.is_dir():
        candidates: List[tuple[float, Path]] = []
        for drive_dir in sorted(cs_root.glob("GoogleDrive-*")):
            if not drive_dir.is_dir():
                continue
            for my_drive_name in ("マイドライブ", "My Drive"):
                atlas_dir = drive_dir / my_drive_name / "ProjectAtlas"
                if _has_brief_files(atlas_dir):
                    candidates.append((_latest_brief_mtime(atlas_dir), atlas_dir))

        if candidates:
            candidates.sort(key=lambda item: item[0], reverse=True)
            best_dir = candidates[0][1].resolve()
            return BriefSourceInfo(
                directory=best_dir,
                source_type="google_drive",
                display_path=mask_sensitive_path(best_dir),
            )

    # 3. ローカル出力 output/ へフォールバック
    out_dir = (
        fallback_output_dir
        if fallback_output_dir is not None
        else _default_repo_root() / "output"
    )
    resolved_out = out_dir.expanduser().resolve()
    return BriefSourceInfo(
        directory=resolved_out,
        source_type="local_output",
        display_path=mask_sensitive_path(resolved_out),
    )


def _extract_brief_header_meta(path: Path) -> tuple[Optional[str], Optional[str]]:
    """ブリーフファイル先頭行から as_of_date と生成日時を軽量抽出する。"""
    as_of_date: Optional[str] = None
    generated_at: Optional[str] = None
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fp:
            for _ in range(25):
                line = fp.readline()
                if not line:
                    break
                if as_of_date is None:
                    m_date = _AS_OF_LINE_PATTERN.search(line)
                    if m_date:
                        as_of_date = m_date.group(1)
                if generated_at is None:
                    m_gen = _GENERATED_AT_PATTERN.search(line)
                    if m_gen:
                        generated_at = m_gen.group(1).strip()
                if as_of_date is not None and generated_at is not None:
                    break
    except OSError:
        return None, None
    return as_of_date, generated_at


def _parse_generated_dt(generated_at: Optional[str]) -> Optional[datetime]:
    if not generated_at:
        return None
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.strptime(generated_at.strip(), fmt)
        except ValueError:
            continue
    return None


def _is_latest_newer(latest_entry: BriefFileEntry, dated_entry: BriefFileEntry) -> bool:
    """gemini_brief_latest.md が日付付きファイルより明確に新しいかを判定する。"""
    latest_dt = _parse_generated_dt(latest_entry.generated_at)
    dated_dt = _parse_generated_dt(dated_entry.generated_at)
    if latest_dt is not None and dated_dt is not None:
        return latest_dt > dated_dt
    return latest_entry.mtime > dated_entry.mtime + 1.0


def list_brief_files(brief_dir: Path) -> List[BriefFileEntry]:
    """
    指定ディレクトリから gemini_brief_*.md を一覧化し、同一基準日の重複を統合する。
    返却リストは基準日降順（先頭が最新）。
    """
    if not brief_dir.is_dir():
        return []

    dated_entries: Dict[str, BriefFileEntry] = {}
    latest_entry: Optional[BriefFileEntry] = None

    for path in sorted(brief_dir.glob("gemini_brief_*.md")):
        if not path.is_file():
            continue
        try:
            mtime = path.stat().st_mtime
        except OSError:
            mtime = 0.0

        name = path.name
        if name == "gemini_brief_latest.md":
            parsed_date, gen_at = _extract_brief_header_meta(path)
            latest_entry = BriefFileEntry(
                brief_date=parsed_date or "latest",
                path=path,
                filename=name,
                is_latest=True,
                generated_at=gen_at,
                mtime=mtime,
            )
            continue

        m_name = _DATE_BRIEF_PATTERN.match(name)
        if not m_name:
            continue

        header_date, gen_at = _extract_brief_header_meta(path)
        brief_date = header_date or m_name.group(1)
        dated_entries[brief_date] = BriefFileEntry(
            brief_date=brief_date,
            path=path,
            filename=name,
            is_latest=False,
            generated_at=gen_at,
            mtime=mtime,
        )

    if latest_entry is not None:
        key = latest_entry.brief_date
        if key in dated_entries:
            existing = dated_entries[key]
            if _is_latest_newer(latest_entry, existing):
                dated_entries[key] = latest_entry
        else:
            dated_entries[key] = latest_entry

    entries = list(dated_entries.values())
    entries.sort(
        key=lambda e: (1 if e.brief_date == "latest" else 0, e.brief_date, e.mtime),
        reverse=True,
    )

    # 先頭を最新として統一マークする
    for idx, entry in enumerate(entries):
        entry.is_latest = idx == 0

    return entries
