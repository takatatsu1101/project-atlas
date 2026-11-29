/**
 * Project Atlas Chart Viewer フロントエンド制御ロジック
 */

(function () {
  "use strict";

  const THEME_STORAGE_KEY = "atlasViewerTheme";

  const state = {
    briefs: [],
    currentBriefDate: null,
    currentBrief: null,
    selectedSymbol: null,
    timeframe: "daily",
    rangeKey: "1Y",
    theme: "dark",
    chartPayloads: new Map(), // key: `${symbol}|${timeframe}|${asOfDate}`
    chartRequestSeq: 0,
  };

  const els = {
    briefSelect: document.getElementById("brief-date-select"),
    marketSummaryBar: document.getElementById("market-summary-bar"),
    briefSourceBadge: document.getElementById("brief-source-badge"),
    btnReloadBrief: document.getElementById("btn-reload-brief"),
    btnRefreshPrice: document.getElementById("btn-refresh-price"),
    btnThemeToggle: document.getElementById("btn-theme-toggle"),
    sidebarEmpty: document.getElementById("sidebar-empty"),
    candidateSection: document.getElementById("candidate-section"),
    watchSection: document.getElementById("watch-section"),
    candidateCountBadge: document.getElementById("candidate-count-badge"),
    watchCountBadge: document.getElementById("watch-count-badge"),
    candidateList: document.getElementById("candidate-list"),
    watchList: document.getElementById("watch-list"),
    globalErrorBanner: document.getElementById("global-error-banner"),
    chartWarningBanner: document.getElementById("chart-warning-banner"),
    selectedStockHeader: document.getElementById("selected-stock-header"),
    postRecBar: document.getElementById("post-rec-bar"),
    chartLoading: document.getElementById("chart-loading"),
    cardStrategy: document.getElementById("card-strategy"),
    cardLevelsBb: document.getElementById("card-levels-bb"),
    cardFundamentals: document.getElementById("card-fundamentals"),
    cardRecentOhlcv: document.getElementById("card-recent-ohlcv"),
    cardSectorRotation: document.getElementById("card-sector-rotation"),
    chkSma: document.getElementById("chk-sma"),
    chkBb: document.getElementById("chk-bb"),
    chkAtlasLines: document.getElementById("chk-atlas-lines"),
    chkAsOfLine: document.getElementById("chk-asof-line"),
    chkVolume: document.getElementById("chk-volume"),
    chkRsi: document.getElementById("chk-rsi"),
    chkMacd: document.getElementById("chk-macd"),
  };

  function escapeHtml(raw) {
    return String(raw ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function isFiniteNum(v) {
    return typeof v === "number" && Number.isFinite(v);
  }

  function fmtYen(v) {
    return isFiniteNum(v) ? `${Math.round(v).toLocaleString()}円` : "N/A";
  }

  function fmtNum(v, digits = 1, suffix = "") {
    return isFiniteNum(v)
      ? `${v.toLocaleString(undefined, {
          minimumFractionDigits: digits,
          maximumFractionDigits: digits,
        })}${suffix}`
      : "N/A";
  }

  function fmtSignedPct(v, digits = 2) {
    if (!isFiniteNum(v)) return "N/A";
    const sign = v >= 0 ? "+" : "";
    return `${sign}${v.toFixed(digits)}%`;
  }

  function fmtSignedNum(v, digits = 2, suffix = "") {
    if (!isFiniteNum(v)) return "N/A";
    const sign = v >= 0 ? "+" : "";
    return `${sign}${v.toFixed(digits)}${suffix}`;
  }

  async function fetchJson(url) {
    const resp = await fetch(url, { cache: "no-store" });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const body = await resp.json();
        if (body && body.detail) detail = body.detail;
      } catch (_err) {
        // ignore
      }
      throw new Error(detail);
    }
    return resp.json();
  }

  function setGlobalError(msg) {
    if (!msg) {
      els.globalErrorBanner.classList.add("hidden");
      els.globalErrorBanner.textContent = "";
    } else {
      els.globalErrorBanner.classList.remove("hidden");
      els.globalErrorBanner.textContent = msg;
    }
  }

  function setChartWarning(msg) {
    if (!msg) {
      els.chartWarningBanner.classList.add("hidden");
      els.chartWarningBanner.textContent = "";
    } else {
      els.chartWarningBanner.classList.remove("hidden");
      els.chartWarningBanner.textContent = msg;
    }
  }

  function applyTheme(themeName) {
    const resolved = themeName === "light" ? "light" : "dark";
    state.theme = resolved;
    document.documentElement.setAttribute("data-theme", resolved);
    try {
      localStorage.setItem(THEME_STORAGE_KEY, resolved);
    } catch (_err) {
      // ignore
    }
    els.btnThemeToggle.textContent = resolved === "dark" ? "ライト切替" : "ダーク切替";
    if (window.chartManager) {
      window.chartManager.applyTheme(resolved);
    }
  }

  function loadInitialTheme() {
    let saved = "dark";
    try {
      const v = localStorage.getItem(THEME_STORAGE_KEY);
      if (v === "light" || v === "dark") saved = v;
    } catch (_err) {
      // ignore
    }
    applyTheme(saved);
  }

  function getSelectedStock() {
    if (!state.currentBrief || !state.selectedSymbol) return null;
    const all = [
      ...(state.currentBrief.candidate_stocks || []),
      ...(state.currentBrief.watch_stocks || []),
    ];
    return all.find((s) => s.symbol === state.selectedSymbol) || null;
  }

  function getBriefAsOfDate() {
    if (!state.currentBrief) return null;
    if (state.currentBrief.as_of_date) return state.currentBrief.as_of_date;
    if (state.currentBriefDate && state.currentBriefDate !== "latest") {
      return state.currentBriefDate;
    }
    return null;
  }

  function regimeBadgeClass(regime) {
    if (regime === "bullish") return "badge badge-bull";
    if (regime === "bearish") return "badge badge-bear";
    return "badge badge-neutral";
  }

  function strategyBadgeHtml(strategy) {
    if (strategy === "pullback") return '<span class="badge badge-accent">pullback</span>';
    if (strategy === "breakout") return '<span class="badge badge-bull">breakout</span>';
    return `<span class="badge badge-neutral">${escapeHtml(strategy || "watch")}</span>`;
  }

  function renderMarketHeader(brief) {
    const m = (brief && brief.market) || {};
    if (!m.is_active) {
      els.marketSummaryBar.innerHTML = `<span class="badge badge-neutral">市場コンテキスト無効</span><span>${escapeHtml(m.inactive_reason || "")}</span>`;
      return;
    }
    const regime = m.regime || "neutral";
    const breadth = isFiniteNum(m.breadth_pct) ? `${m.breadth_pct.toFixed(1)}%` : "N/A";
    const bm = m.benchmark;
    const bmHtml = bm
      ? `<span>${escapeHtml(bm.symbol)}: ${fmtYen(bm.close)} (20d ${fmtSignedPct(bm.return_20d)})</span>`
      : "";
    els.marketSummaryBar.innerHTML = `
      <span class="${regimeBadgeClass(regime)}">${escapeHtml(regime)}</span>
      <span>Breadth: <strong>${breadth}</strong></span>
      ${bmHtml}
    `;
  }

  function renderSidebar() {
    const brief = state.currentBrief;
    if (!brief) {
      els.candidateList.innerHTML = "";
      els.watchList.innerHTML = "";
      els.sidebarEmpty.classList.remove("hidden");
      return;
    }

    const candidates = brief.candidate_stocks || [];
    const watches = brief.watch_stocks || [];
    els.candidateCountBadge.textContent = String(candidates.length);
    els.watchCountBadge.textContent = String(watches.length);
    els.sidebarEmpty.classList.toggle("hidden", candidates.length + watches.length > 0);
    els.candidateSection.classList.toggle("hidden", candidates.length === 0);
    els.watchSection.classList.toggle("hidden", watches.length === 0);

    const buildCard = (stock) => {
      const isActive = stock.symbol === state.selectedSymbol;
      const prefix = stock.is_watch_symbol
        ? '<span class="badge badge-warn">監視</span>'
        : `<span class="badge badge-accent">#${escapeHtml(stock.rank ?? "-")}</span>`;
      const retPct = stock.cached_return_pct;
      let retHtml = "";
      if (isFiniteNum(retPct)) {
        const cls = retPct >= 0 ? "ret-pos" : "ret-neg";
        retHtml = `<span class="${cls}">${fmtSignedPct(retPct)}</span>`;
      }
      return `
        <button type="button" class="stock-card ${isActive ? "active" : ""}" data-symbol="${escapeHtml(stock.symbol)}">
          <div class="stock-card-top">
            <div>${prefix} <span class="stock-card-code">${escapeHtml(stock.symbol)}</span></div>
            ${strategyBadgeHtml(stock.strategy_type)}
          </div>
          <div class="stock-card-name" title="${escapeHtml(stock.company_name)}">${escapeHtml(stock.company_name)}</div>
          <div class="stock-card-meta">
            <span>スコア ${fmtNum(stock.total_score, 1)}</span>
            <span>${fmtYen(stock.close)}</span>
            ${retHtml}
          </div>
        </button>
      `;
    };

    els.candidateList.innerHTML = candidates.map(buildCard).join("");
    els.watchList.innerHTML = watches.map(buildCard).join("");

    document.querySelectorAll(".stock-card").forEach((card) => {
      card.addEventListener("click", () => {
        const sym = card.getAttribute("data-symbol");
        if (sym) selectStock(sym);
      });
    });
  }

  function renderSelectedHeaderAndPostRec(stock, chartPayload) {
    if (!stock) {
      els.selectedStockHeader.innerHTML =
        '<div class="placeholder-text">左のサイドバーから銘柄を選択してください</div>';
      els.postRecBar.classList.add("hidden");
      return;
    }

    const sourceTag = chartPayload
      ? `<span class="badge badge-neutral">株価ソース: ${escapeHtml(chartPayload.source)} (${escapeHtml(chartPayload.last_bar_date || "-")})</span>`
      : "";
    els.selectedStockHeader.innerHTML = `
      <div class="stock-title-line">
        <span class="stock-title-symbol">${escapeHtml(stock.symbol)}</span>
        <span class="stock-title-name">${escapeHtml(stock.company_name)}</span>
        <span class="stock-title-sub">${escapeHtml(stock.sector || "-")} / ${escapeHtml(stock.market || "-")}</span>
        ${strategyBadgeHtml(stock.strategy_type)}
      </div>
      <div>${sourceTag}</div>
    `;

    const post = chartPayload && chartPayload.post_recommendation;
    if (!post) {
      els.postRecBar.classList.add("hidden");
      els.postRecBar.innerHTML = "";
      return;
    }

    const retCls = post.return_pct >= 0 ? "ret-pos" : "ret-neg";
    const unitLabel = post.elapsed_unit === "weeks" ? "週" : "営業日";
    els.postRecBar.classList.remove("hidden");
    els.postRecBar.innerHTML = `
      <div class="post-rec-item">
        <span class="post-rec-label">基準日終値 (${escapeHtml(post.base_date)}):</span>
        <span class="post-rec-value">${fmtYen(post.base_close)} → ${fmtYen(post.latest_close)} (${escapeHtml(post.latest_date)})</span>
      </div>
      <div class="post-rec-item">
        <span class="post-rec-label">騰落率:</span>
        <span class="post-rec-value ${retCls}">${fmtSignedPct(post.return_pct)}</span>
      </div>
      <div class="post-rec-item">
        <span class="post-rec-label">最大上昇 (MFE):</span>
        <span class="post-rec-value ret-pos">${fmtSignedPct(post.mfe_pct)}</span>
      </div>
      <div class="post-rec-item">
        <span class="post-rec-label">最大下落 (MAE):</span>
        <span class="post-rec-value ret-neg">${fmtSignedPct(post.mae_pct)}</span>
      </div>
      <div class="post-rec-item">
        <span class="post-rec-label">経過:</span>
        <span class="post-rec-value">${escapeHtml(post.elapsed_bars)} ${unitLabel}</span>
      </div>
    `;
  }

  function renderDetailPanels(stock, chartPayload) {
    if (!stock) {
      els.cardStrategy.innerHTML = '<h3>スコア＆戦略サマリー</h3><div class="placeholder-text">銘柄未選択</div>';
      els.cardLevelsBb.innerHTML = '<h3>多層サポレジ＆MA傾き・ボリンジャーバンド (20日)</h3><div class="placeholder-text">銘柄未選択</div>';
      els.cardFundamentals.innerHTML = '<h3>資金・流動性・リスク・財務サマリー</h3><div class="placeholder-text">銘柄未選択</div>';
      els.cardRecentOhlcv.innerHTML = "";
      renderSectorRotation(state.currentBrief);
      return;
    }

    if (stock.data_missing) {
      els.cardStrategy.innerHTML = `<h3>スコア＆戦略サマリー</h3><div class="placeholder-text">OHLCV データ欠損のためブリーフ詳細指標がありません。</div>`;
      els.cardLevelsBb.innerHTML = `<h3>多層サポレジ＆MA傾き・ボリンジャーバンド (20日)</h3><div class="placeholder-text">データ欠損</div>`;
      els.cardFundamentals.innerHTML = `<h3>資金・流動性・リスク・財務サマリー</h3><div class="placeholder-text">データ欠損</div>`;
      els.cardRecentOhlcv.innerHTML = "<h3>直近15営業日 OHLCV</h3><div class='placeholder-text'>データなし</div>";
      renderSectorRotation(state.currentBrief);
      return;
    }

    // 1. スコア＆戦略サマリー
    const reasonsHtml = (stock.reasons || []).length
      ? `<ul class="reasons-list">${stock.reasons.map((r) => `<li>${escapeHtml(r)}</li>`).join("")}</ul>`
      : '<div class="placeholder-text">判定根拠なし</div>';
    els.cardStrategy.innerHTML = `
      <h3>スコア＆戦略サマリー</h3>
      <div class="kv-grid">
        <div class="kv-item"><span class="kv-label">総合スコア</span><span class="kv-value">${fmtNum(stock.total_score, 1)}</span></div>
        <div class="kv-item"><span class="kv-label">推奨戦略</span><span class="kv-value">${escapeHtml(stock.strategy_type || "-")}</span></div>
        <div class="kv-item"><span class="kv-label">押し目スコア</span><span class="kv-value">${fmtNum(stock.pullback_score, 1)}</span></div>
        <div class="kv-item"><span class="kv-label">ブレイクスコア</span><span class="kv-value">${fmtNum(stock.breakout_score, 1)}</span></div>
        <div class="kv-item"><span class="kv-label">トレンド環境</span><span class="kv-value">${fmtNum(stock.trend_env_score, 1)}</span></div>
        <div class="kv-item"><span class="kv-label">基準日終値</span><span class="kv-value">${fmtYen(stock.close)}</span></div>
      </div>
      <h4>判定根拠</h4>
      ${reasonsHtml}
    `;

    // 2. 多層サポレジ＆MA傾き・ボリンジャーバンド
    const maRowsHtml = (stock.ma_metrics || [])
      .map(
        (m) => `
        <tr>
          <td>SMA${escapeHtml(m.period)}</td>
          <td>${fmtYen(m.value)}</td>
          <td>${fmtSignedPct(m.deviation_pct)}</td>
          <td>${fmtSignedPct(m.slope_5d_pct)}</td>
          <td>${escapeHtml(m.slope_label)}</td>
        </tr>`
      )
      .join("");

    // md に BB20 があれば優先表示、旧 md で未記載時はチャート API の as_of_bb20 を補完表示
    const mdBb = stock.bb20;
    const calcBb = chartPayload && chartPayload.as_of_bb20;
    const bb = mdBb || calcBb;
    const bbBadge = mdBb
      ? '<span class="badge badge-accent">md記載</span>'
      : calcBb
      ? '<span class="badge badge-warn">算出値（md未記載）</span>'
      : '<span class="badge badge-neutral">N/A</span>';

    const bbHtml = bb
      ? `
      <div class="kv-grid">
        <div class="kv-item"><span class="kv-label">中心 (SMA20)</span><span class="kv-value">${fmtYen(bb.middle)}</span></div>
        <div class="kv-item"><span class="kv-label">現在位置</span><span class="kv-value">${fmtSignedNum(bb.sigma_pos, 2, "σ")}</span></div>
        <div class="kv-item"><span class="kv-label">±1σ</span><span class="kv-value">${fmtYen(bb.lower1)} 〜 ${fmtYen(bb.upper1)}</span></div>
        <div class="kv-item"><span class="kv-label">バンド幅 (±2σ)</span><span class="kv-value">${fmtNum(bb.bandwidth_pct, 2, "%")}</span></div>
        <div class="kv-item"><span class="kv-label">±2σ</span><span class="kv-value">${fmtYen(bb.lower2)} 〜 ${fmtYen(bb.upper2)}</span></div>
        <div class="kv-item"><span class="kv-label">±3σ</span><span class="kv-value">${fmtYen(bb.lower3)} 〜 ${fmtYen(bb.upper3)}</span></div>
      </div>`
      : '<div class="placeholder-text">ボリンジャーバンド情報なし（株価取得後に自動補完）</div>';

    els.cardLevelsBb.innerHTML = `
      <h3>多層サポレジ＆MA傾き・ボリンジャーバンド (20日)</h3>
      <table class="data-table">
        <thead><tr><th>指標</th><th>価格</th><th>乖離率</th><th>5日傾き</th><th>向き</th></tr></thead>
        <tbody>${maRowsHtml}</tbody>
      </table>
      <h4>期間高安・構造節目</h4>
      <div class="kv-grid">
        <div class="kv-item"><span class="kv-label">20日高安</span><span class="kv-value">${fmtYen(stock.low_20d)} 〜 ${fmtYen(stock.high_20d)}</span></div>
        <div class="kv-item"><span class="kv-label">60日高安</span><span class="kv-value">${fmtYen(stock.low_60d)} 〜 ${fmtYen(stock.high_60d)}</span></div>
        <div class="kv-item"><span class="kv-label">250日高安</span><span class="kv-value">${fmtYen(stock.low_250d)} 〜 ${fmtYen(stock.high_250d)}</span></div>
        <div class="kv-item"><span class="kv-label">直近60日POC</span><span class="kv-value">${fmtYen(stock.poc_60d)}</span></div>
        <div class="kv-item"><span class="kv-label">戻り高値 (${escapeHtml(stock.swing_high_date || "N/A")})</span><span class="kv-value">${fmtYen(stock.swing_high)}</span></div>
        <div class="kv-item"><span class="kv-label">押し安値 (${escapeHtml(stock.swing_low_date || "N/A")})</span><span class="kv-value">${fmtYen(stock.swing_low)}</span></div>
      </div>
      <h4>ボリンジャーバンド (20日) ${bbBadge}</h4>
      ${bbHtml}
    `;

    // 3. 資金・流動性・リスク・財務サマリー
    els.cardFundamentals.innerHTML = `
      <h3>資金・流動性・リスク・財務サマリー</h3>
      <div class="kv-grid">
        <div class="kv-item"><span class="kv-label">1単元必要資金</span><span class="kv-value">${fmtYen(stock.unit_capital)}</span></div>
        <div class="kv-item"><span class="kv-label">20日売買代金</span><span class="kv-value">${fmtNum(stock.avg_trading_value_20d_oku, 1, "億円")}</span></div>
        <div class="kv-item"><span class="kv-label">+3%見送り上限</span><span class="kv-value">${fmtYen(stock.gap_up_limit_price)}</span></div>
        <div class="kv-item"><span class="kv-label">ATR14</span><span class="kv-value">${fmtYen(stock.atr14)} (${fmtNum(stock.atr14_pct, 2, "%")})</span></div>
        <div class="kv-item"><span class="kv-label">出来高倍率</span><span class="kv-value">${fmtNum(stock.volume_ratio, 2, "x")}</span></div>
        <div class="kv-item"><span class="kv-label">対TOPIX RS順位</span><span class="kv-value">${fmtNum(stock.rs_percentile, 1)}</span></div>
        <div class="kv-item"><span class="kv-label">業種モメンタム</span><span class="kv-value">${fmtNum(stock.sector_momentum_score, 1)}</span></div>
        <div class="kv-item"><span class="kv-label">業種相対Z</span><span class="kv-value">${fmtSignedNum(stock.relative_valuation_z, 2)}</span></div>
        <div class="kv-item"><span class="kv-label">PER / PBR</span><span class="kv-value">${fmtNum(stock.per, 1, "倍")} / ${fmtNum(stock.pbr, 2, "倍")}</span></div>
        <div class="kv-item"><span class="kv-label">ROE</span><span class="kv-value">${fmtNum(stock.roe, 1, "%")}</span></div>
        <div class="kv-item"><span class="kv-label">売上 / 純利成長</span><span class="kv-value">${fmtSignedPct(stock.revenue_growth, 1)} / ${fmtSignedPct(stock.net_profit_growth, 1)}</span></div>
        <div class="kv-item"><span class="kv-label">FCF / 営業CFマージン</span><span class="kv-value">${fmtSignedNum(stock.fcf_oku, 1, "億")} / ${fmtNum(stock.operating_cf_margin, 1, "%")}</span></div>
        <div class="kv-item"><span class="kv-label">総還元性向</span><span class="kv-value">${fmtNum(stock.total_payout_ratio, 1, "%")}</span></div>
        <div class="kv-item"><span class="kv-label">連続増配</span><span class="kv-value">${stock.consecutive_dividend_increase_years != null ? `${escapeHtml(stock.consecutive_dividend_increase_years)}年` : "N/A"}</span></div>
      </div>
    `;

    // 4. 直近15営業日 OHLCV
    const ohlcvRows = (stock.recent_ohlcv || [])
      .map(
        (r) => `
        <tr>
          <td>${escapeHtml(r.date)}</td>
          <td>${fmtNum(r.open, 0)}</td>
          <td>${fmtNum(r.high, 0)}</td>
          <td>${fmtNum(r.low, 0)}</td>
          <td>${fmtNum(r.close, 0)}</td>
          <td>${fmtSignedPct(r.change_pct)}</td>
          <td>${fmtNum(r.volume_ratio, 2, "x")}</td>
        </tr>`
      )
      .join("");
    els.cardRecentOhlcv.innerHTML = `
      <h3>直近15営業日 OHLCV（ブリーフ時点）</h3>
      <table class="data-table">
        <thead><tr><th>日付</th><th>始値</th><th>高値</th><th>安値</th><th>終値</th><th>前日比</th><th>出来高倍率</th></tr></thead>
        <tbody>${ohlcvRows || '<tr><td colspan="7">なし</td></tr>'}</tbody>
      </table>
    `;
    renderSectorRotation(state.currentBrief);
  }

  function renderSectorRotation(brief) {
    const m = (brief && brief.market) || {};
    const topRows = (m.top_sectors || [])
      .map(
        (s) => `<tr><td>${escapeHtml(s.rank)}</td><td>${escapeHtml(s.sector)}</td><td>${fmtSignedPct(s.avg_return_20d)}</td><td>${fmtNum(s.above_sma25_ratio_pct, 1, "%")}</td><td>${fmtNum(s.momentum_score, 1)}</td></tr>`
      )
      .join("");
    const botRows = (m.bottom_sectors || [])
      .map(
        (s) => `<tr><td>${escapeHtml(s.rank)}</td><td>${escapeHtml(s.sector)}</td><td>${fmtSignedPct(s.avg_return_20d)}</td><td>${fmtNum(s.above_sma25_ratio_pct, 1, "%")}</td><td>${fmtNum(s.momentum_score, 1)}</td></tr>`
      )
      .join("");
    els.cardSectorRotation.innerHTML = `
      <h3>33業種ローテーション</h3>
      <h4>資金流入 上位</h4>
      <table class="data-table">
        <thead><tr><th>順位</th><th>業種</th><th>20日平均</th><th>SMA25上</th><th>スコア</th></tr></thead>
        <tbody>${topRows || '<tr><td colspan="5">データなし</td></tr>'}</tbody>
      </table>
      <h4>資金流出 下位</h4>
      <table class="data-table">
        <thead><tr><th>順位</th><th>業種</th><th>20日平均</th><th>SMA25上</th><th>スコア</th></tr></thead>
        <tbody>${botRows || '<tr><td colspan="5">データなし</td></tr>'}</tbody>
      </table>
    `;
  }

  async function loadChartForSelected(forceRefresh = false) {
    const stock = getSelectedStock();
    if (!stock) return;

    const asOfDate = getBriefAsOfDate();
    const cacheKey = `${stock.symbol}|${state.timeframe}|${asOfDate || ""}`;

    if (!forceRefresh && state.chartPayloads.has(cacheKey)) {
      const cachedPayload = state.chartPayloads.get(cacheKey);
      setChartWarning(cachedPayload.warning || "");
      window.chartManager.setData(cachedPayload, stock);
      renderSelectedHeaderAndPostRec(stock, cachedPayload);
      renderDetailPanels(stock, cachedPayload);
      return;
    }

    const reqSeq = ++state.chartRequestSeq;
    els.chartLoading.classList.remove("hidden");
    els.btnRefreshPrice.disabled = true;
    setGlobalError("");

    try {
      const params = new URLSearchParams({
        timeframe: state.timeframe,
        refresh: forceRefresh ? "true" : "false",
      });
      if (asOfDate) params.set("as_of_date", asOfDate);

      const url = `/api/stocks/${encodeURIComponent(stock.symbol)}/chart?${params.toString()}`;
      const payload = await fetchJson(url);
      if (reqSeq !== state.chartRequestSeq) return;

      // forceRefresh時は同銘柄の別timeframeキャッシュも破棄
      if (forceRefresh) {
        for (const k of Array.from(state.chartPayloads.keys())) {
          if (k.startsWith(`${stock.symbol}|`)) {
            state.chartPayloads.delete(k);
          }
        }
      }
      state.chartPayloads.set(cacheKey, payload);

      // サイドバーカードの騰落率バッジも最新結果で更新
      if (payload.post_recommendation && isFiniteNum(payload.post_recommendation.return_pct)) {
        stock.cached_return_pct = payload.post_recommendation.return_pct;
        renderSidebar();
      }

      setChartWarning(payload.warning || "");
      window.chartManager.setData(payload, stock);
      renderSelectedHeaderAndPostRec(stock, payload);
      renderDetailPanels(stock, payload);
    } catch (err) {
      if (reqSeq !== state.chartRequestSeq) return;
      setGlobalError(`チャート取得エラー (${stock.symbol}): ${err.message}`);
    } finally {
      if (reqSeq === state.chartRequestSeq) {
        els.chartLoading.classList.add("hidden");
        els.btnRefreshPrice.disabled = false;
      }
    }
  }

  function selectStock(symbol) {
    state.selectedSymbol = symbol;
    const stock = getSelectedStock();
    renderSidebar();
    renderSelectedHeaderAndPostRec(stock, null);
    renderDetailPanels(stock, null);
    loadChartForSelected(false);
  }

  async function loadBriefDetail(briefDate) {
    setGlobalError("");
    setChartWarning("");
    try {
      const brief = await fetchJson(`/api/briefs/${encodeURIComponent(briefDate)}`);
      state.currentBriefDate = briefDate;
      state.currentBrief = brief;
      renderMarketHeader(brief);

      const all = [
        ...(brief.candidate_stocks || []),
        ...(brief.watch_stocks || []),
      ];
      const keepExisting = all.some((s) => s.symbol === state.selectedSymbol);
      if (!keepExisting) {
        state.selectedSymbol = all.length ? all[0].symbol : null;
      }

      renderSidebar();
      const stock = getSelectedStock();
      renderSelectedHeaderAndPostRec(stock, null);
      renderDetailPanels(stock, null);
      if (stock) {
        await loadChartForSelected(false);
      } else {
        state.chartRequestSeq += 1;
        els.chartLoading.classList.add("hidden");
        els.btnRefreshPrice.disabled = false;
        if (window.chartManager) {
          window.chartManager.clear();
        }
      }
    } catch (err) {
      setGlobalError(`ブリーフ読込エラー (${briefDate}): ${err.message}`);
    }
  }

  async function loadBriefListAndInit(preferredDate = null) {
    setGlobalError("");
    try {
      const [health, briefsData] = await Promise.all([
        fetchJson("/api/health"),
        fetchJson("/api/briefs"),
      ]);

      els.briefSourceBadge.textContent = `${health.brief_source_type}: ${health.brief_dir}`;
      els.briefSourceBadge.title = health.brief_dir;

      state.briefs = briefsData.briefs || [];
      els.briefSelect.innerHTML = "";

      if (!state.briefs.length) {
        state.chartRequestSeq += 1;
        els.chartLoading.classList.add("hidden");
        els.btnRefreshPrice.disabled = false;
        els.briefSelect.innerHTML = '<option value="">ブリーフなし</option>';
        state.currentBrief = null;
        state.selectedSymbol = null;
        if (window.chartManager) {
          window.chartManager.clear();
        }
        renderMarketHeader(null);
        renderSidebar();
        renderSelectedHeaderAndPostRec(null, null);
        renderDetailPanels(null, null);
        setGlobalError("参照ディレクトリに gemini_brief_*.md が見つかりません。");
        return;
      }

      for (const b of state.briefs) {
        const opt = document.createElement("option");
        opt.value = b.brief_date;
        const latestLabel = b.is_latest ? " [最新]" : "";
        const regLabel = b.regime ? ` (${b.regime})` : "";
        opt.textContent = `${b.brief_date}${latestLabel}${regLabel} [候補${b.candidate_count ?? "-"} / 監視${b.watch_count ?? "-"}]`;
        els.briefSelect.appendChild(opt);
      }

      const targetDate =
        preferredDate && state.briefs.some((b) => b.brief_date === preferredDate)
          ? preferredDate
          : state.briefs[0].brief_date;
      els.briefSelect.value = targetDate;
      await loadBriefDetail(targetDate);
    } catch (err) {
      setGlobalError(`初期読込エラー: ${err.message}`);
    }
  }

  function bindEvents() {
    els.briefSelect.addEventListener("change", () => {
      const val = els.briefSelect.value;
      if (val) loadBriefDetail(val);
    });

    els.btnReloadBrief.addEventListener("click", () => {
      loadBriefListAndInit(state.currentBriefDate);
    });

    els.btnRefreshPrice.addEventListener("click", () => {
      loadChartForSelected(true);
    });

    els.btnThemeToggle.addEventListener("click", () => {
      applyTheme(state.theme === "dark" ? "light" : "dark");
    });

    document.querySelectorAll(".seg-btn[data-timeframe]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tf = btn.getAttribute("data-timeframe");
        if (!tf || tf === state.timeframe) return;
        state.timeframe = tf;
        document.querySelectorAll(".seg-btn[data-timeframe]").forEach((b) => {
          b.classList.toggle("active", b.getAttribute("data-timeframe") === tf);
        });
        loadChartForSelected(false);
      });
    });

    document.querySelectorAll(".range-btn[data-range]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const rk = btn.getAttribute("data-range");
        if (!rk) return;
        state.rangeKey = rk;
        document.querySelectorAll(".range-btn[data-range]").forEach((b) => {
          b.classList.toggle("active", b.getAttribute("data-range") === rk);
        });
        if (window.chartManager) {
          window.chartManager.setVisibleRangeKey(rk);
        }
      });
    });

    const toggleBindings = [
      [els.chkSma, "sma"],
      [els.chkBb, "bb"],
      [els.chkAtlasLines, "atlasLines"],
      [els.chkAsOfLine, "asOfLine"],
      [els.chkVolume, "volume"],
      [els.chkRsi, "rsi"],
      [els.chkMacd, "macd"],
    ];
    for (const [el, key] of toggleBindings) {
      if (!el) continue;
      el.addEventListener("change", () => {
        if (window.chartManager) {
          window.chartManager.setToggles({ [key]: el.checked });
        }
      });
    }
  }

  function init() {
    loadInitialTheme();
    window.chartManager = new window.AtlasChartManager({
      mainEl: document.getElementById("main-chart-container"),
      rsiEl: document.getElementById("rsi-chart-container"),
      macdEl: document.getElementById("macd-chart-container"),
      rsiWrapEl: document.getElementById("rsi-pane-wrap"),
      macdWrapEl: document.getElementById("macd-pane-wrap"),
      mainLegendEl: document.getElementById("main-legend"),
      rsiLegendEl: document.getElementById("rsi-legend"),
      macdLegendEl: document.getElementById("macd-legend"),
      asOfLines: {
        main: document.getElementById("main-asof-line"),
        rsi: document.getElementById("rsi-asof-line"),
        macd: document.getElementById("macd-asof-line"),
      },
      theme: state.theme,
      rangeKey: state.rangeKey,
    });
    bindEvents();
    loadBriefListAndInit();
  }

  document.addEventListener("DOMContentLoaded", init);
})();
