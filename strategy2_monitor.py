import numpy as np
import pandas as pd
import streamlit as st
import yfinance as yf

STRATEGY2_SECTORS = {
    "parts": ["2308.TW", "2383.TW", "3037.TW", "3017.TW"],
    "cyclical": ["1303.TW", "6505.TW"],
    "finance": ["2881.TW", "2882.TW", "2891.TW"],
    "semi": ["2330.TW", "2454.TW", "3711.TW"],
    "server": ["2317.TW", "2382.TW", "6669.TW"],
}

# 對應前次 250 筆回測拆解基準（可改由 trades.csv 動態覆寫）
BACKTEST_BENCHMARKS = {
    "parts":    {"role": "主力引擎", "trades": 38, "wr": 47.37, "pf": 3.38, "ex_top1_pf": 2.45, "max_loss": -15848, "weight_hint": "核心 30–35%"},
    "cyclical": {"role": "低頻尾端", "trades": 10, "wr": 40.00, "pf": 11.03,"ex_top1_pf": 5.65, "max_loss": -8460,  "weight_hint": "衛星 ≤10%"},
    "finance":  {"role": "穩健底盤", "trades": 55, "wr": 58.18, "pf": 1.80, "ex_top1_pf": 1.60, "max_loss": -10146, "weight_hint": "底盤 20–25%"},
    "semi":     {"role": "高頻磨損", "trades": 98, "wr": 29.59, "pf": 1.53, "ex_top1_pf": 1.27, "max_loss": -24141, "weight_hint": "降權 15–20%"},
    "server":   {"role": "高痛點",   "trades": 49, "wr": 40.82, "pf": 1.51, "ex_top1_pf": 1.16, "max_loss": -27006, "weight_hint": "嚴控 ≤15%"},
}

@st.cache_data(ttl=900, show_spinner=False)
def fetch_ohlcv_panel(tickers: tuple[str, ...], period: str = "1y") -> dict[str, pd.DataFrame]:
    raw = yf.download(
        tickers=list(tickers),
        period=period,
        auto_adjust=True,
        group_by="ticker",
        threads=True,
        progress=False,
    )
    panel: dict[str, pd.DataFrame] = {}
    is_multi = isinstance(raw.columns, pd.MultiIndex)
    for t in tickers:
        try:
            df = raw[t].copy() if is_multi else raw.copy()
            df = df.dropna(subset=["Open", "High", "Low", "Close"])
            if len(df) >= 55:
                panel[t] = df
        except Exception:
            continue
    return panel

def compute_benchmarks_from_trades(trades_df: pd.DataFrame | None) -> dict[str, dict]:
    if trades_df is None or trades_df.empty or "sector" not in trades_df.columns:
        return BACKTEST_BENCHMARKS

    updated = {k: v.copy() for k, v in BACKTEST_BENCHMARKS.items()}
    for sec, g in trades_df.groupby("sector"):
        if sec not in updated or len(g) == 0:
            continue
        gp = g.loc[g["pnl"] > 0, "pnl"].sum()
        gl = g.loc[g["pnl"] < 0, "pnl"].abs().sum()
        pf = (gp / gl) if gl > 0 else np.inf
        g_ex1 = g.drop(index=g["pnl"].idxmax()) if len(g) > 1 else g
        gp1 = g_ex1.loc[g_ex1["pnl"] > 0, "pnl"].sum()
        gl1 = g_ex1.loc[g_ex1["pnl"] < 0, "pnl"].abs().sum()
        ex_pf = (gp1 / gl1) if gl1 > 0 else np.inf

        updated[sec].update({
            "trades": int(len(g)),
            "wr": round(float((g["pnl"] > 0).mean() * 100), 2),
            "pf": round(float(pf), 2) if np.isfinite(pf) else 99.9,
            "ex_top1_pf": round(float(ex_pf), 2) if np.isfinite(ex_pf) else 99.9,
            "max_loss": int(round(float(g["pnl"].min()))),
        })
    return updated

def build_strategy2_tables(
    name_map: dict[str, str],
    max_bias_pct: float,
    total_capital: float,
    per_slot_budget: float,
    trades_override: pd.DataFrame | None = None,
):
    benchmarks = compute_benchmarks_from_trades(trades_override)
    all_tickers = tuple([t for ts in STRATEGY2_SECTORS.values() for t in ts] + ["^TWII"])
    panel = fetch_ohlcv_panel(all_tickers, period="1y")

    # 大盤 50MA 濾網
    mkt_status = "無資料"
    mkt_allow = False
    if "^TWII" in panel:
        mdf = panel["^TWII"]
        m_close = float(mdf["Close"].iloc[-1])
        m_ma50 = float(mdf["Close"].rolling(50).mean().iloc[-1])
        mkt_allow = m_close > m_ma50
        mkt_status = f"{'🟢 放行' if mkt_allow else '🟠 警戒'}（加權 {m_close:,.0f} vs MA50 {m_ma50:,.0f}）"

    stock_rows = []
    for sec, tickers in STRATEGY2_SECTORS.items():
        for tk in tickers:
            df = panel.get(tk)
            if df is None:
                continue
            c = df["Close"]
            ma5 = float(c.rolling(5).mean().iloc[-1])
            ma20 = float(c.rolling(20).mean().iloc[-1])
            ma50 = float(c.rolling(50).mean().iloc[-1])
            last_c = float(c.iloc[-1])
            prev_c = c.shift(1)
            tr = pd.concat([
                (df["High"] - df["Low"]),
                (df["High"] - prev_c).abs(),
                (df["Low"] - prev_c).abs(),
            ], axis=1).max(axis=1)
            atr14 = float(tr.rolling(14).mean().iloc[-1])
            atr_pct = (atr14 / last_c) * 100 if last_c > 0 else 0.0
            bias20 = ((last_c / ma20) - 1) * 100 if ma20 > 0 else 0.0

            if last_c > ma50 and ma20 > ma50 and ma5 > ma20:
                regime = "多頭排列"
            elif last_c < ma50 and ma20 < ma50:
                regime = "空頭結構"
            else:
                regime = "交錯／轉折"

            # 依產業痛點產出告警
            alerts = []
            if sec == "server" and atr_pct >= 4.0:
                alerts.append("ATR跳空警戒")
            if sec == "semi" and (regime == "交錯／轉折" or bias20 > max_bias_pct):
                alerts.append("高頻雜訊/乖離")
            if sec == "parts" and bias20 > 14.0:
                alerts.append("乖離過熱考慮減碼")
            if sec == "finance" and bias20 <= -3.0 and last_c >= ma5:
                alerts.append("負乖離低接視窗")
            if sec == "cyclical":
                alerts.append("低樣本事件倉")

            code = tk.replace(".TW", "")
            # 以 1% 風險預算 + ATR 估算參考倉位（再受半凱利單檔上限約束）
            risk_budget = total_capital * 0.01
            atr_cap = (risk_budget / max(2.0 * atr14, 1e-6)) * last_c
            ref_budget = min(per_slot_budget, atr_cap) if atr14 > 0 else per_slot_budget

            stock_rows.append({
                "產業": sec,
                "代號": code,
                "名稱": name_map.get(code, code),
                "最新日期": str(df.index[-1].date()),
                "收盤": round(last_c, 2),
                "MA5": round(ma5, 2),
                "MA20": round(ma20, 2),
                "MA50": round(ma50, 2),
                "Bias20(%)": round(bias20, 2),
                "ATR14(%)": round(atr_pct, 2),
                "均線狀態": regime,
                "參考配置(元)": int(ref_budget),
                "風控提示": "、".join(alerts) if alerts else "正常",
            })

    stocks_df = pd.DataFrame(stock_rows)

    sector_rows = []
    for sec, bm in benchmarks.items():
        sub = stocks_df[stocks_df["產業"] == sec] if not stocks_df.empty else pd.DataFrame()
        total_cnt = len(STRATEGY2_SECTORS[sec])
        bull_cnt = int((sub["均線狀態"] == "多頭排列").sum()) if not sub.empty else 0
        avg_bias = round(float(sub["Bias20(%)"].mean()), 2) if not sub.empty else np.nan
        max_atr = round(float(sub["ATR14(%)"].max()), 2) if not sub.empty else np.nan

        if bm["ex_top1_pf"] < 1.25 or bm["max_loss"] <= -24000:
            health = "🔴 嚴控風險"
        elif bm["trades"] < 15:
            health = "🟡 低樣本留意"
        else:
            health = "🟢 可正常配置"

        sector_rows.append({
            "產業": sec,
            "定位": bm["role"],
            "健康度": health,
            "多排比例": f"{bull_cnt}/{total_cnt}",
            "均Bias20(%)": avg_bias,
            "最高ATR(%)": max_atr,
            "回測筆數": bm["trades"],
            "勝率(%)": bm["wr"],
            "PF": bm["pf"],
            "剔除Top1 PF": bm["ex_top1_pf"],
            "最大單筆虧損": bm["max_loss"],
            "建議權重": bm["weight_hint"],
        })

    return mkt_status, mkt_allow, pd.DataFrame(sector_rows), stocks_df

def render_strategy2_tab(
    name_map: dict[str, str],
    max_bias_pct: float,
    total_capital: float,
    per_slot_budget: float,
):
    st.subheader("🧭 策略二：五大產業 5/20/50MA 監測儀表板")
    st.caption("整合前次 250 筆回測的 PF、剔除 Top 1 PF 與最大單筆虧損基準，監控各產業動能與尾部風險。")

    c_top1, c_top2 = st.columns([2, 1.5])
    with c_top1:
        up_trades = st.file_uploader("可選：上傳回測交易明細 CSV 動態更新基準（需含 sector, pnl）", type=["csv"], key="s2_trades_csv")
    with c_top2:
        st.write("")
        st.write("")
        if st.button("🔄 刷新策略二行情快取", key="refresh_s2"):
            fetch_ohlcv_panel.clear()
            st.rerun()

    trades_override = None
    if up_trades is not None:
        try:
            trades_override = pd.read_csv(up_trades)
        except Exception as exc:
            st.warning(f"交易 CSV 讀取失敗，改用內建回測基準：{exc}")

    mkt_status, mkt_allow, sec_df, stocks_df = build_strategy2_tables(
        name_map=name_map,
        max_bias_pct=max_bias_pct,
        total_capital=total_capital,
        per_slot_budget=per_slot_budget,
        trades_override=trades_override,
    )
    st.write(f"**策略二大盤濾網：** {mkt_status}")

    if not sec_df.empty:
        cols = st.columns(len(sec_df))
        for col, (_, r) in zip(cols, sec_df.iterrows()):
            with col:
                st.metric(
                    label=f"{r['產業']}｜{r['定位']}",
                    value=f"多排 {r['多排比例']}",
                    delta=f"exTop1 PF {r['剔除Top1 PF']}",
                    delta_color="off",
                )

        st.markdown("##### 1️⃣ 產業健康度與回測風控基準")
        st.dataframe(sec_df, use_container_width=True, hide_index=True)

    if not stocks_df.empty:
        st.markdown("##### 2️⃣ 成分股 5/20/50MA 狀態與告警")
        sec_filter = st.multiselect(
            "篩選產業",
            options=list(STRATEGY2_SECTORS.keys()),
            default=list(STRATEGY2_SECTORS.keys()),
            key="s2_sec_filter",
        )
        only_alerts = st.checkbox("僅顯示有風控提示的標的", value=False, key="s2_only_alerts")
        view_df = stocks_df[stocks_df["產業"].isin(sec_filter)].copy()
        if only_alerts:
            view_df = view_df[view_df["風控提示"] != "正常"]
        if not mkt_allow:
            st.info("大盤目前未站穩 MA50，建議將「參考配置(元)」視為觀察上限，暫緩高 Beta 產業加碼。")
        st.dataframe(view_df, use_container_width=True, hide_index=True)