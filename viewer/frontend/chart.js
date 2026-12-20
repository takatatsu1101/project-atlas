/**
 * TradingView Lightweight Charts (v4.2.3) チャート管理クラス
 * メインチャート（ローソク足・出来高・SMA・BB20・Atlas価格ライン・基準日縦線）と
 * サブペイン（RSI14 / MACD）の横軸同期・テーマ連動を担う。
 */

(function () {
  "use strict";

  const THEMES = {
    dark: {
      bg: "#0f141b",
      text: "#9aa6b2",
      grid: "rgba(48, 54, 61, 0.45)",
      border: "#2d3643",
      up: "#ef4444",
      down: "#3b82f6",
      volUp: "rgba(239, 68, 68, 0.40)",
      volDown: "rgba(59, 130, 246, 0.40)",
      crosshair: "#6e7781",
    },
    light: {
      bg: "#ffffff",
      text: "#57606a",
      grid: "rgba(208, 215, 222, 0.65)",
      border: "#d8dee6",
      up: "#dc2626",
      down: "#2563eb",
      volUp: "rgba(220, 38, 38, 0.30)",
      volDown: "rgba(37, 99, 235, 0.30)",
      crosshair: "#768390",
    },
  };

  const RIGHT_PADDING_BARS = 12;

  function buildBaseChartOptions(container, themeName, showTimeScale) {
    const t = THEMES[themeName] || THEMES.dark;
    const width = Math.max(container.clientWidth || 600, 200);
    const height = Math.max(container.clientHeight || 135, 100);
    return {
      width,
      height,
      layout: {
        background: { type: "solid", color: t.bg },
        textColor: t.text,
        fontSize: 11,
      },
      grid: {
        vertLines: { color: t.grid },
        horzLines: { color: t.grid },
      },
      crosshair: {
        mode: window.LightweightCharts.CrosshairMode.Normal,
        vertLine: { color: t.crosshair, width: 1, style: 2 },
        horzLine: { color: t.crosshair, width: 1, style: 2 },
      },
      rightPriceScale: {
        borderColor: t.border,
        minimumWidth: 68,
      },
      timeScale: {
        borderColor: t.border,
        visible: showTimeScale,
        timeVisible: false,
        rightOffset: RIGHT_PADDING_BARS,
      },
      localization: {
        dateFormat: "yyyy-MM-dd",
      },
    };
  }

  class AtlasChartManager {
    constructor(opts) {
      this.mainEl = opts.mainEl;
      this.rsiEl = opts.rsiEl;
      this.macdEl = opts.macdEl;
      this.rsiWrapEl = opts.rsiWrapEl;
      this.macdWrapEl = opts.macdWrapEl;
      this.mainLegendEl = opts.mainLegendEl;
      this.rsiLegendEl = opts.rsiLegendEl;
      this.macdLegendEl = opts.macdLegendEl;
      this.asOfLines = opts.asOfLines || {};

      this.theme = opts.theme || "dark";
      this.rangeKey = opts.rangeKey || "1Y";
      this.toggles = Object.assign(
        {
          sma: true,
          bb: true,
          atlasLines: true,
          asOfLine: true,
          volume: true,
          rsi: true,
          macd: true,
        },
        opts.toggles || {}
      );

      this.currentPayload = null;
      this.currentStockBrief = null;
      this.atlasPriceLines = [];
      this.isSyncingRange = false;
      this.isSyncingCrosshair = false;

      this.timeMaps = {
        close: new Map(),
        rsi: new Map(),
        macd: new Map(),
        bar: new Map(),
        sma5: new Map(),
        sma25: new Map(),
        sma75: new Map(),
        sma200: new Map(),
        bbMid: new Map(),
        bbU2: new Map(),
        bbL2: new Map(),
      };

      this._initCharts();
      this._initResizeObserver();
    }

    _initCharts() {
      const LWC = window.LightweightCharts;
      const LineStyle = LWC.LineStyle;

      // メインチャート
      this.mainChart = LWC.createChart(
        this.mainEl,
        buildBaseChartOptions(this.mainEl, this.theme, true)
      );
      this.mainChart.priceScale("right").applyOptions({
        scaleMargins: { top: 0.08, bottom: 0.22 },
      });

      const t = THEMES[this.theme] || THEMES.dark;
      this.candleSeries = this.mainChart.addCandlestickSeries({
        upColor: t.up,
        downColor: t.down,
        wickUpColor: t.up,
        wickDownColor: t.down,
        borderVisible: false,
      });

      this.volumeSeries = this.mainChart.addHistogramSeries({
        priceFormat: { type: "volume" },
        priceScaleId: "",
      });
      this.volumeSeries.priceScale().applyOptions({
        scaleMargins: { top: 0.82, bottom: 0 },
      });

      // SMA 系列（チャート右端のタイトルタグによる最新足被りを防ぐため title を設定しない）
      this.smaSeries = {
        sma5: this.mainChart.addLineSeries({
          color: "#f59e0b",
          lineWidth: 1,
          priceLineVisible: false,
          lastValueVisible: false,
        }),
        sma25: this.mainChart.addLineSeries({
          color: "#38bdf8",
          lineWidth: 1.5,
          priceLineVisible: false,
          lastValueVisible: false,
        }),
        sma75: this.mainChart.addLineSeries({
          color: "#a855f7",
          lineWidth: 1.5,
          priceLineVisible: false,
          lastValueVisible: false,
        }),
        sma200: this.mainChart.addLineSeries({
          color: "#ec4899",
          lineWidth: 2,
          priceLineVisible: false,
          lastValueVisible: false,
        }),
      };

      // BB20 系列（中心・±1σ・±2σ・±3σ）
      this.bbSeries = {
        upper3: this.mainChart.addLineSeries({
          color: "rgba(248, 113, 113, 0.72)",
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          priceLineVisible: false,
          lastValueVisible: false,
        }),
        upper2: this.mainChart.addLineSeries({
          color: "rgba(251, 146, 60, 0.9)",
          lineWidth: 1.5,
          lineStyle: LineStyle.Solid,
          priceLineVisible: false,
          lastValueVisible: false,
        }),
        upper1: this.mainChart.addLineSeries({
          color: "rgba(96, 165, 250, 0.65)",
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          priceLineVisible: false,
          lastValueVisible: false,
        }),
        middle: this.mainChart.addLineSeries({
          color: "rgba(148, 163, 184, 0.95)",
          lineWidth: 1.2,
          lineStyle: LineStyle.Dashed,
          priceLineVisible: false,
          lastValueVisible: false,
        }),
        lower1: this.mainChart.addLineSeries({
          color: "rgba(96, 165, 250, 0.65)",
          lineWidth: 1,
          lineStyle: LineStyle.Dashed,
          priceLineVisible: false,
          lastValueVisible: false,
        }),
        lower2: this.mainChart.addLineSeries({
          color: "rgba(52, 211, 153, 0.9)",
          lineWidth: 1.5,
          lineStyle: LineStyle.Solid,
          priceLineVisible: false,
          lastValueVisible: false,
        }),
        lower3: this.mainChart.addLineSeries({
          color: "rgba(45, 212, 191, 0.72)",
          lineWidth: 1,
          lineStyle: LineStyle.Dotted,
          priceLineVisible: false,
          lastValueVisible: false,
        }),
      };

      // RSI サブペイン
      this.rsiChart = LWC.createChart(
        this.rsiEl,
        buildBaseChartOptions(this.rsiEl, this.theme, true)
      );
      this.rsiSeries = this.rsiChart.addLineSeries({
        color: "#60a5fa",
        lineWidth: 1.5,
        priceLineVisible: false,
      });
      this.rsiSeries.createPriceLine({
        price: 70,
        color: "rgba(248, 81, 73, 0.55)",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: "",
      });
      this.rsiSeries.createPriceLine({
        price: 30,
        color: "rgba(46, 160, 67, 0.55)",
        lineWidth: 1,
        lineStyle: LineStyle.Dashed,
        axisLabelVisible: true,
        title: "",
      });

      // MACD サブペイン
      this.macdChart = LWC.createChart(
        this.macdEl,
        buildBaseChartOptions(this.macdEl, this.theme, true)
      );
      this.macdHistSeries = this.macdChart.addHistogramSeries({
        priceLineVisible: false,
        lastValueVisible: false,
      });
      this.macdLineSeries = this.macdChart.addLineSeries({
        color: "#38bdf8",
        lineWidth: 1.5,
        priceLineVisible: false,
      });
      this.macdSignalSeries = this.macdChart.addLineSeries({
        color: "#f59e0b",
        lineWidth: 1.5,
        priceLineVisible: false,
      });

      this._bindSyncEvents();
      this._applyVisibility();
    }

    _bindSyncEvents() {
      const pairs = [
        { name: "main", chart: this.mainChart },
        { name: "rsi", chart: this.rsiChart },
        { name: "macd", chart: this.macdChart },
      ];

      for (const src of pairs) {
        src.chart.timeScale().subscribeVisibleLogicalRangeChange((range) => {
          if (this.isSyncingRange || !range) {
            this.updateAsOfVerticalLines();
            return;
          }
          this.isSyncingRange = true;
          try {
            for (const dst of pairs) {
              if (dst.name !== src.name) {
                try {
                  dst.chart.timeScale().setVisibleLogicalRange(range);
                } catch (_err) {
                  // サブペイン非表示時やデータ空時は無視
                }
              }
            }
          } finally {
            this.isSyncingRange = false;
          }
          this.updateAsOfVerticalLines();
        });

        src.chart.subscribeCrosshairMove((param) => {
          if (this.isSyncingCrosshair) {
            return;
          }
          this.isSyncingCrosshair = true;
          try {
            const timeKey = typeof param.time === "string" ? param.time : null;
            this._updateLegends(timeKey);
            for (const dst of pairs) {
              if (dst.name === src.name) continue;
              if (!timeKey) {
                dst.chart.clearCrosshairPosition();
                continue;
              }
              let targetSeries = null;
              let targetVal = null;
              if (dst.name === "main" && this.timeMaps.close.has(timeKey)) {
                targetSeries = this.candleSeries;
                targetVal = this.timeMaps.close.get(timeKey);
              } else if (dst.name === "rsi" && this.timeMaps.rsi.has(timeKey)) {
                targetSeries = this.rsiSeries;
                targetVal = this.timeMaps.rsi.get(timeKey);
              } else if (dst.name === "macd" && this.timeMaps.macd.has(timeKey)) {
                targetSeries = this.macdLineSeries;
                targetVal = this.timeMaps.macd.get(timeKey);
              }
              if (targetSeries && targetVal !== null && targetVal !== undefined) {
                dst.chart.setCrosshairPosition(targetVal, timeKey, targetSeries);
              } else {
                dst.chart.clearCrosshairPosition();
              }
            }
          } finally {
            this.isSyncingCrosshair = false;
          }
        });
      }
    }

    _initResizeObserver() {
      const entries = [
        { el: this.mainEl, chart: this.mainChart },
        { el: this.rsiEl, chart: this.rsiChart },
        { el: this.macdEl, chart: this.macdChart },
      ];
      if (typeof ResizeObserver === "undefined") {
        window.addEventListener("resize", () => this.resizeAll());
        return;
      }
      this.resizeObserver = new ResizeObserver(() => {
        for (const item of entries) {
          if (item.el.clientWidth > 0 && item.el.clientHeight > 0) {
            item.chart.applyOptions({
              width: item.el.clientWidth,
              height: item.el.clientHeight,
            });
          }
        }
        this.updateAsOfVerticalLines();
      });
      for (const item of entries) {
        this.resizeObserver.observe(item.el);
      }
    }

    resizeAll() {
      const pairs = [
        [this.mainEl, this.mainChart],
        [this.rsiEl, this.rsiChart],
        [this.macdEl, this.macdChart],
      ];
      for (const [el, chart] of pairs) {
        if (el.clientWidth > 0 && el.clientHeight > 0) {
          chart.applyOptions({ width: el.clientWidth, height: el.clientHeight });
        }
      }
      this.updateAsOfVerticalLines();
    }

    applyTheme(themeName) {
      this.theme = themeName === "light" ? "light" : "dark";
      const t = THEMES[this.theme];
      for (const chart of [this.mainChart, this.rsiChart, this.macdChart]) {
        chart.applyOptions({
          layout: {
            background: { type: "solid", color: t.bg },
            textColor: t.text,
          },
          grid: {
            vertLines: { color: t.grid },
            horzLines: { color: t.grid },
          },
          crosshair: {
            vertLine: { color: t.crosshair },
            horzLine: { color: t.crosshair },
          },
          rightPriceScale: { borderColor: t.border },
          timeScale: { borderColor: t.border },
        });
      }
      this.candleSeries.applyOptions({
        upColor: t.up,
        downColor: t.down,
        wickUpColor: t.up,
        wickDownColor: t.down,
      });
      if (this.currentPayload) {
        this._updateVolumeColors(this.currentPayload.bars || []);
      }
    }

    _updateVolumeColors(bars) {
      const t = THEMES[this.theme] || THEMES.dark;
      this.volumeSeries.setData(
        bars.map((b) => ({
          time: b.time,
          value: b.volume,
          color: b.close >= b.open ? t.volUp : t.volDown,
        }))
      );
    }

    setToggles(nextToggles) {
      Object.assign(this.toggles, nextToggles);
      this._applyVisibility();
      this._syncAtlasPriceLines();
      this._syncAsOfMarkersAndLines();
      this.resizeAll();
      if (this.currentPayload) {
        const range = this.mainChart.timeScale().getVisibleLogicalRange();
        if (range) {
          this.isSyncingRange = true;
          try {
            if (this.toggles.rsi) this.rsiChart.timeScale().setVisibleLogicalRange(range);
            if (this.toggles.macd) this.macdChart.timeScale().setVisibleLogicalRange(range);
          } catch (_err) {
            // ignore
          } finally {
            this.isSyncingRange = false;
          }
        }
      }
      this.updateAsOfVerticalLines();
    }

    clear() {
      this.currentPayload = null;
      this.currentStockBrief = null;
      for (const map of Object.values(this.timeMaps)) {
        map.clear();
      }
      this._syncAtlasPriceLines();
      this.candleSeries.setMarkers([]);
      this.candleSeries.setData([]);
      this.volumeSeries.setData([]);
      for (const s of Object.values(this.smaSeries)) {
        s.setData([]);
      }
      for (const s of Object.values(this.bbSeries)) {
        s.setData([]);
      }
      this.rsiSeries.setData([]);
      this.macdHistSeries.setData([]);
      this.macdLineSeries.setData([]);
      this.macdSignalSeries.setData([]);
      this.updateAsOfVerticalLines();
      if (this.mainLegendEl) this.mainLegendEl.textContent = "OHLCV / SMA / BB20";
      if (this.rsiLegendEl) {
        this.rsiLegendEl.innerHTML = 'RSI (14) <span class="legend-note">70 / 30 ガイド</span>';
      }
      if (this.macdLegendEl) this.macdLegendEl.textContent = "MACD (12, 26, 9)";
    }

    _applyVisibility() {
      for (const s of Object.values(this.smaSeries)) {
        s.applyOptions({ visible: Boolean(this.toggles.sma) });
      }
      for (const s of Object.values(this.bbSeries)) {
        s.applyOptions({ visible: Boolean(this.toggles.bb) });
      }
      this.volumeSeries.applyOptions({ visible: Boolean(this.toggles.volume) });

      if (this.rsiWrapEl) {
        this.rsiWrapEl.classList.toggle("hidden", !this.toggles.rsi);
      }
      if (this.macdWrapEl) {
        this.macdWrapEl.classList.toggle("hidden", !this.toggles.macd);
      }
    }

    setData(payload, stockBrief) {
      this.currentPayload = payload;
      this.currentStockBrief = stockBrief || null;

      const bars = payload.bars || [];
      const inds = payload.indicators || {};

      this.timeMaps.close.clear();
      this.timeMaps.rsi.clear();
      this.timeMaps.macd.clear();
      this.timeMaps.bar.clear();
      this.timeMaps.sma5.clear();
      this.timeMaps.sma25.clear();
      this.timeMaps.sma75.clear();
      this.timeMaps.sma200.clear();
      this.timeMaps.bbMid.clear();
      this.timeMaps.bbU2.clear();
      this.timeMaps.bbL2.clear();

      for (const b of bars) {
        this.timeMaps.close.set(b.time, b.close);
        this.timeMaps.bar.set(b.time, b);
      }
      for (const pt of inds.sma5 || []) this.timeMaps.sma5.set(pt.time, pt.value);
      for (const pt of inds.sma25 || []) this.timeMaps.sma25.set(pt.time, pt.value);
      for (const pt of inds.sma75 || []) this.timeMaps.sma75.set(pt.time, pt.value);
      for (const pt of inds.sma200 || []) this.timeMaps.sma200.set(pt.time, pt.value);
      for (const pt of inds.rsi14 || []) {
        this.timeMaps.rsi.set(pt.time, pt.value);
      }
      for (const pt of (inds.macd && inds.macd.macd) || []) {
        this.timeMaps.macd.set(pt.time, pt.value);
      }
      const bb = inds.bb20 || {};
      for (const pt of bb.middle || []) this.timeMaps.bbMid.set(pt.time, pt.value);
      for (const pt of bb.upper2 || []) this.timeMaps.bbU2.set(pt.time, pt.value);
      for (const pt of bb.lower2 || []) this.timeMaps.bbL2.set(pt.time, pt.value);

      this.candleSeries.setData(
        bars.map((b) => ({
          time: b.time,
          open: b.open,
          high: b.high,
          low: b.low,
          close: b.close,
        }))
      );
      this._updateVolumeColors(bars);

      this.smaSeries.sma5.setData(inds.sma5 || []);
      this.smaSeries.sma25.setData(inds.sma25 || []);
      this.smaSeries.sma75.setData(inds.sma75 || []);
      this.smaSeries.sma200.setData(inds.sma200 || []);

      for (const key of Object.keys(this.bbSeries)) {
        this.bbSeries[key].setData(bb[key] || []);
      }

      this.rsiSeries.setData(inds.rsi14 || []);

      const macdObj = inds.macd || {};
      const tTheme = THEMES[this.theme] || THEMES.dark;
      this.macdHistSeries.setData(
        (macdObj.histogram || []).map((pt) => ({
          time: pt.time,
          value: pt.value,
          color: pt.value >= 0 ? tTheme.volUp : tTheme.volDown,
        }))
      );
      this.macdLineSeries.setData(macdObj.macd || []);
      this.macdSignalSeries.setData(macdObj.signal || []);

      this._applyVisibility();
      this._syncAtlasPriceLines();
      this._syncAsOfMarkersAndLines();
      this.setVisibleRangeKey(this.rangeKey);
      this._updateLegends(bars.length ? bars[bars.length - 1].time : null);
    }

    _syncAtlasPriceLines() {
      for (const line of this.atlasPriceLines) {
        try {
          this.candleSeries.removePriceLine(line);
        } catch (_err) {
          // ignore
        }
      }
      this.atlasPriceLines = [];

      if (!this.toggles.atlasLines || !this.currentStockBrief) {
        return;
      }

      const LineStyle = window.LightweightCharts.LineStyle;
      const specs = [
        {
          price: this.currentStockBrief.poc_60d,
          color: "#a78bfa",
          style: LineStyle.Dashed,
          title: "60日POC",
        },
        {
          price: this.currentStockBrief.swing_high,
          color: "#f87171",
          style: LineStyle.Dotted,
          title: "戻り高値",
        },
        {
          price: this.currentStockBrief.swing_low,
          color: "#34d399",
          style: LineStyle.Dotted,
          title: "押し安値",
        },
        {
          price: this.currentStockBrief.gap_up_limit_price,
          color: "#fbbf24",
          style: LineStyle.LargeDashed,
          title: "+3%上限",
        },
      ];

      for (const spec of specs) {
        if (typeof spec.price === "number" && Number.isFinite(spec.price) && spec.price > 0) {
          this.atlasPriceLines.push(
            this.candleSeries.createPriceLine({
              price: spec.price,
              color: spec.color,
              lineWidth: 1,
              lineStyle: spec.style,
              axisLabelVisible: true,
              title: spec.title,
            })
          );
        }
      }
    }

    _syncAsOfMarkersAndLines() {
      const markerTime =
        this.currentPayload && this.toggles.asOfLine
          ? this.currentPayload.as_of_marker_time
          : null;

      if (markerTime) {
        this.candleSeries.setMarkers([
          {
            time: markerTime,
            position: "aboveBar",
            color: "#fbbf24",
            shape: "arrowDown",
            text: "基準日",
          },
        ]);
      } else {
        this.candleSeries.setMarkers([]);
      }
      this.updateAsOfVerticalLines();
    }

    updateAsOfVerticalLines() {
      const markerTime =
        this.currentPayload && this.toggles.asOfLine
          ? this.currentPayload.as_of_marker_time
          : null;

      const paneEntries = [
        { lineEl: this.asOfLines.main, containerEl: this.mainEl, chart: this.mainChart },
        { lineEl: this.asOfLines.rsi, containerEl: this.rsiEl, chart: this.rsiChart },
        { lineEl: this.asOfLines.macd, containerEl: this.macdEl, chart: this.macdChart },
      ];

      if (!markerTime) {
        for (const entry of paneEntries) {
          if (entry.lineEl) entry.lineEl.classList.add("hidden");
        }
        return;
      }

      for (const entry of paneEntries) {
        const { lineEl, containerEl, chart } = entry;
        if (!lineEl || !containerEl || !chart) continue;
        if (containerEl.clientWidth <= 0) {
          lineEl.classList.add("hidden");
          continue;
        }
        const x = chart.timeScale().timeToCoordinate(markerTime);
        const rightScale = chart.priceScale("right");
        const rightWidth =
          rightScale && typeof rightScale.width === "function" ? rightScale.width() : 68;
        const plotWidth = Math.max(0, containerEl.clientWidth - rightWidth);
        if (x === null || !Number.isFinite(x) || x < 0 || x > plotWidth) {
          lineEl.classList.add("hidden");
        } else {
          lineEl.classList.remove("hidden");
          lineEl.style.left = `${Math.round(x)}px`;
        }
      }
    }

    setVisibleRangeKey(rangeKey) {
      this.rangeKey = rangeKey || "1Y";
      const bars = (this.currentPayload && this.currentPayload.bars) || [];
      if (!bars.length) return;

      const lastIdx = bars.length - 1;
      let logicalFrom = 0;

      if (this.rangeKey === "ALL") {
        logicalFrom = -2;
      } else {
        const monthsMap = { "3M": 3, "6M": 6, "1Y": 12, "2Y": 24 };
        const months = monthsMap[this.rangeKey] || 12;

        const lastTime = bars[lastIdx].time;
        const toDate = new Date(`${lastTime}T00:00:00Z`);
        const fromDate = new Date(toDate);
        fromDate.setUTCMonth(fromDate.getUTCMonth() - months);
        const fromStr = fromDate.toISOString().slice(0, 10);

        let foundIdx = bars.findIndex((b) => b.time >= fromStr);
        if (foundIdx < 0) foundIdx = 0;
        logicalFrom = Math.max(0, foundIdx);
      }

      const targetRange = {
        from: logicalFrom,
        to: lastIdx + RIGHT_PADDING_BARS,
      };

      this.isSyncingRange = true;
      try {
        this.mainChart.timeScale().setVisibleLogicalRange(targetRange);
        if (this.toggles.rsi) {
          this.rsiChart.timeScale().setVisibleLogicalRange(targetRange);
        }
        if (this.toggles.macd) {
          this.macdChart.timeScale().setVisibleLogicalRange(targetRange);
        }
      } catch (_err) {
        this.mainChart.timeScale().fitContent();
      } finally {
        this.isSyncingRange = false;
      }
      requestAnimationFrame(() => this.updateAsOfVerticalLines());
    }

    _updateLegends(timeKey) {
      const bars = (this.currentPayload && this.currentPayload.bars) || [];
      const key = timeKey || (bars.length ? bars[bars.length - 1].time : null);
      if (!key) {
        if (this.mainLegendEl) this.mainLegendEl.textContent = "OHLCV / SMA / BB20";
        return;
      }

      const b = this.timeMaps.bar.get(key);
      if (b && this.mainLegendEl) {
        const fmtOpt = (val) =>
          typeof val === "number" && Number.isFinite(val)
            ? Math.round(val).toLocaleString()
            : "-";
        const s5 = fmtOpt(this.timeMaps.sma5.get(key));
        const s25 = fmtOpt(this.timeMaps.sma25.get(key));
        const s75 = fmtOpt(this.timeMaps.sma75.get(key));
        const s200 = fmtOpt(this.timeMaps.sma200.get(key));
        const mid = fmtOpt(this.timeMaps.bbMid.get(key));
        const u2 = fmtOpt(this.timeMaps.bbU2.get(key));
        const l2 = fmtOpt(this.timeMaps.bbL2.get(key));

        this.mainLegendEl.innerHTML =
          `<div class="legend-row">${b.time}  始:${Math.round(b.open).toLocaleString()}  高:${Math.round(b.high).toLocaleString()}  安:${Math.round(b.low).toLocaleString()}  終:${Math.round(b.close).toLocaleString()}  出来高:${Number(b.volume).toLocaleString()}</div>` +
          `<div class="legend-row legend-series">` +
          `<span class="legend-item" style="color:#f59e0b">SMA5:${s5}</span>` +
          `<span class="legend-item" style="color:#38bdf8">SMA25:${s25}</span>` +
          `<span class="legend-item" style="color:#a855f7">SMA75:${s75}</span>` +
          `<span class="legend-item" style="color:#ec4899">SMA200:${s200}</span>` +
          `<span class="legend-item" style="color:#94a3b8">BB中心:${mid}</span>` +
          `<span class="legend-item" style="color:#fb923c">+2σ:${u2}</span>` +
          `<span class="legend-item" style="color:#34d399">-2σ:${l2}</span>` +
          `</div>`;
      }

      if (this.rsiLegendEl) {
        const rv = this.timeMaps.rsi.get(key);
        const rvText = rv !== undefined ? rv.toFixed(2) : "-";
        this.rsiLegendEl.innerHTML = `RSI (14): <strong>${rvText}</strong> <span class="legend-note">70 / 30 ガイド</span>`;
      }

      if (this.macdLegendEl) {
        const mv = this.timeMaps.macd.get(key);
        const mvText = mv !== undefined ? mv.toFixed(2) : "-";
        this.macdLegendEl.innerHTML = `MACD (12, 26, 9): <strong>${mvText}</strong>`;
      }
    }
  }

  window.AtlasChartManager = AtlasChartManager;
})();
