"""
Project Atlas ローカル Web チャートビューアー FastAPI アプリケーション
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Any, Dict, List, Literal, Optional, Union

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from src.indicator_calculator.calculator import IndicatorCalculator
from viewer.backend.brief_locator import (
    BriefFileEntry,
    BriefSourceInfo,
    list_brief_files,
    resolve_brief_source,
)
from viewer.backend.brief_parser import ParsedBrief, parse_brief_file
from viewer.backend.price_service import (
    InvalidSymbolError,
    PriceFetchError,
    ViewerPriceService,
    validate_symbol,
)
from viewer.backend.technicals import (
    build_chart_payload,
    create_viewer_indicator_calculator,
)


def _frontend_dir() -> Path:
    return Path(__file__).resolve().parent.parent / "frontend"


def create_app(
    brief_dir: Optional[Union[str, Path]] = None,
    price_service: Optional[ViewerPriceService] = None,
    calculator: Optional[IndicatorCalculator] = None,
) -> FastAPI:
    """テストおよび本番起動向けの FastAPI アプリケーションファクトリ。"""
    app = FastAPI(title="Project Atlas Chart Viewer", version="1.0.0")

    resolved_price_service = price_service or ViewerPriceService()
    resolved_calculator = calculator or create_viewer_indicator_calculator()

    def _get_source() -> BriefSourceInfo:
        return resolve_brief_source(explicit_dir=brief_dir)

    def _get_entries() -> tuple[BriefSourceInfo, List[BriefFileEntry]]:
        source = _get_source()
        return source, list_brief_files(source.directory)

    @app.get("/api/health")
    def get_health() -> Dict[str, Any]:
        source, entries = _get_entries()
        return {
            "status": "ok",
            "brief_source_type": source.source_type,
            "brief_dir": source.display_path,
            "brief_count": len(entries),
            "cached_symbols_count": resolved_price_service.count_cached_symbols(),
        }

    @app.get("/api/briefs")
    def get_briefs() -> Dict[str, Any]:
        source, entries = _get_entries()
        items: List[Dict[str, Any]] = []
        for entry in entries:
            summary: Dict[str, Any] = {
                "brief_date": entry.brief_date,
                "filename": entry.filename,
                "is_latest": entry.is_latest,
                "generated_at": entry.generated_at,
                "as_of_date": None,
                "candidate_count": None,
                "watch_count": None,
                "regime": None,
                "breadth_pct": None,
            }
            try:
                parsed = parse_brief_file(entry.path)
                summary.update(
                    {
                        "as_of_date": parsed.as_of_date,
                        "generated_at": parsed.generated_at or entry.generated_at,
                        "candidate_count": parsed.candidate_count,
                        "watch_count": parsed.watch_count,
                        "regime": parsed.market.regime,
                        "breadth_pct": parsed.market.breadth_pct,
                    }
                )
            except Exception:
                pass
            items.append(summary)

        return {
            "source_type": source.source_type,
            "brief_dir": source.display_path,
            "count": len(items),
            "briefs": items,
        }

    @app.get("/api/briefs/{brief_date}")
    def get_brief_detail(brief_date: str) -> Dict[str, Any]:
        source, entries = _get_entries()
        if not entries:
            raise HTTPException(
                status_code=404,
                detail="利用可能な gemini_brief_*.md が見つかりません。",
            )

        target_entry: Optional[BriefFileEntry] = None
        if brief_date == "latest":
            target_entry = entries[0]
        else:
            for entry in entries:
                if entry.brief_date == brief_date:
                    target_entry = entry
                    break

        if target_entry is None:
            raise HTTPException(
                status_code=404,
                detail=f"指定された日付のブリーフが見つかりません: {brief_date}",
            )

        parsed: ParsedBrief = parse_brief_file(target_entry.path)
        as_of_str = parsed.as_of_date or (
            target_entry.brief_date if target_entry.brief_date != "latest" else None
        )

        payload = parsed.model_dump()
        for group_key in ("watch_stocks", "candidate_stocks"):
            for stock in payload.get(group_key, []):
                stock["cached_return_pct"] = resolved_price_service.get_cached_return_since(
                    stock.get("symbol", ""), as_of_str
                )

        payload["brief_date"] = target_entry.brief_date
        payload["is_latest"] = target_entry.is_latest
        payload["source_type"] = source.source_type
        payload["brief_dir"] = source.display_path
        return payload

    @app.get("/api/stocks/{symbol}/chart")
    def get_stock_chart(
        symbol: str,
        timeframe: Literal["daily", "weekly"] = Query("daily"),
        as_of_date: Optional[str] = Query(None),
        refresh: bool = Query(False),
    ) -> Dict[str, Any]:
        try:
            clean_symbol = validate_symbol(symbol)
        except InvalidSymbolError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

        parsed_as_of: Optional[date] = None
        if as_of_date is not None and as_of_date.strip():
            try:
                parsed_as_of = date.fromisoformat(as_of_date.strip())
            except ValueError as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"as_of_date は YYYY-MM-DD 形式で指定してください: {as_of_date}",
                ) from exc

        try:
            daily_bars, source, warning = resolved_price_service.get_price_history(
                clean_symbol,
                as_of_date=parsed_as_of,
                refresh=refresh,
            )
        except PriceFetchError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        if not daily_bars:
            raise HTTPException(
                status_code=404,
                detail=f"{clean_symbol} の株価データが見つかりません。",
            )

        return build_chart_payload(
            symbol=clean_symbol,
            daily_bars=daily_bars,
            timeframe=timeframe,
            as_of_date=parsed_as_of,
            source=source,
            warning=warning,
            calculator=resolved_calculator,
        )

    frontend_path = _frontend_dir()
    if frontend_path.is_dir():
        app.mount("/static", StaticFiles(directory=str(frontend_path)), name="static")

    @app.get("/")
    def get_index() -> FileResponse:
        index_path = _frontend_dir() / "index.html"
        if not index_path.is_file():
            raise HTTPException(status_code=404, detail="index.html が見つかりません。")
        return FileResponse(index_path)

    return app


app = create_app()
