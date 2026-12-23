import numpy as np
import pandas as pd
import streamlit as st
import yfinance as yf

# 內部鍵值維持中文，方便全表、篩選器與 CSV 對應一致
SECTOR_ORDER = ["電子零組件", "景氣循環", "金融保險", "半導體", "AI伺服器"]

STRATEGY2_SECTORS = {
    "電子零組件": ["2308.TW", "2383.TW", "3037.TW", "3017.TW"],
    "景氣循環": ["1303.TW", "6505.TW"],
    "金融保險": ["2881.TW", "2882.TW", "2891.TW"],
    "半導體": ["2330.TW", "2454.TW", "3711.TW"],
    "AI伺服器": ["2317.TW", "2382.TW", "6669.TW"],
}

# 允許上傳的 CSV 用英文或中文產業名稱對照
SECTOR_ALIAS = {
    "parts": "電子零組件",
    "cyclical": "景氣循環",
    "finance": "金融保險",
    "semi": "半導體",
    "server": "AI伺服器",
    "電子零組件": "電子零組件",
    "景氣循環": "景氣循環",
    "金融保險": "金融保險",
    "半導體": "半導體",
    "AI伺服器": "AI伺服器",
}

BACKTEST_BENCHMARKS = {
    "電子零組件": {"定位": "主力引擎", "筆數": 38, "勝率": 47.37, "獲利因子": 3.38, "去單筆極端PF": 2.45, "最大單筆虧損": -15848, "建議權重": "核心 30–35%"},
    "景氣循環":   {"定位": "低頻尾端", "筆數": 10, "勝率": 40.00, "獲利因子": 11.03,"去單筆極端PF": 5.65, "最大單筆虧損": -8460,  "建議權重": "衛星 ≤10%"},
    "金融保險":   {"定位": "穩健底盤", "筆數": 55, "勝率": 58.18, "獲利因子": 1.80, "去單筆極端PF": 1.60, "最大單筆虧損": -10146, "建議權重": "底盤 20–25%"},
    "半導體":     {"定位": "高頻磨損", "筆數": 98, "勝率": 29.59, "獲利因子": 1.53, "去單筆極端PF": 1.27, "最大單筆虧損": -24141, "建議權重": "降權 15–20%"},
    "AI伺服器":   {"定位": "高痛點",   "筆數": 49, "勝率": 40.82, "獲利因子": 1.51, "去單筆極端PF": 1.16, "最大單筆虧損": -27006, "建議權重": "嚴控 ≤15%"},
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

def _pf(s: pd.Series) -> float:
    gp = s[s > 0].sum()
    gl = s[s < 0].abs().sum()
    if gl == 0:
        return 99.9 if gp > 0 else 0.0
    return float(gp / gl)

def compute_benchmarks_from_trades(trades_df: pd.DataFrame | None) -> dict[str, dict]:
    if trades_df is None or trades_df.empty or "pnl" not in trades_df.columns:
        return BACKTEST_BENCHMARKS

    sec_col = "產業" if "產業" in trades_df.columns else ("sector" if "sector" in trades_df.columns else None)
    if not sec_col:
        return BACKTEST_BENCHMARKS

    df = trades_df.copy()
    df["_sec"] = df[sec_col].astype(str).str.strip().map(lambda x: SECTOR_ALIAS.get(x, x))

    updated = {k: v.copy() for k, v in BACKTEST_BENCHMARKS.items()}
    for sec, g in df.groupby("_sec"):
        if sec not in updated or len(g) == 0:
            continue
        g_ex1 = g.drop(index=g["pnl"].idxmax()) if len(g) > 1 else g
        updated[sec].update({
            "筆數": int(len(g)),
            "勝率": round(float((g["pnl"] > 0).mean() * 100), 2),
            "獲利因子": round(_pf(g["pnl"]), 2),
            "去單筆極端PF": round(_pf(g_ex1["pnl"]), 2),
            "最大單筆虧損": int(round(float(g["pnl"].min()))),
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

    mkt_status = "無大盤資料"
    mkt_allow = False
    mkt_anomaly = False
    if "^TWII" in panel:
        mdf = panel["^TWII"]
        m_close = float(mdf["Close"].iloc[-1])
        m_ma50 = float(mdf["Close"].rolling(50).mean().iloc[-1])
        mkt_allow = m_close > m_ma50
        mkt_anomaly = (m_close / m_ma50) < 0.85
        mkt_status = f"{'🟢 放行' if mkt_allow else '🟠 警戒'}（加權 {m_close:,.0f} vs 50日線 {m_ma50:,.0f}）"

    stock_rows = []
    for sec in SECTOR_ORDER:
        for tk in STRATEGY2_SECTORS[sec]:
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
                regime = "交錯轉折"

            alerts = []
            if sec == "AI伺服器" and atr_pct >= 4.0:
                alerts.append("跳空波動警戒")
            if sec == "半導體" and (regime == "交錯轉折" or bias20 > max_bias_pct):
                alerts.append("高頻雜訊／乖離")
            if sec == "電子零組件" and bias20 > 14.0:
                alerts.append("乖離過熱留意減碼")
            if sec == "金融保險" and bias20 <= -3.0 and last_c >= ma5:
                alerts.append("負乖離低接視窗")
            if sec == "景氣循環":
                alerts.append("低樣本事件倉")

            code = tk.replace(".TW", "")
            risk_budget = total_capital * 0.01
            atr_cap = (risk_budget / max(2.0 * atr14, 1e-6)) * last_c
            ref_budget = min(per_slot_budget, atr_cap) if atr14 > 0 else per_slot_budget

            stock_rows.append({
                "產業": sec,
                "代號": code,
                "名稱": name_map.get(code, code),
                "最新日期": str(df.index[-1].date()),
                "收盤": round(last_c, 2),
                "5日線": round(ma5, 2),
                "20日線": round(ma20, 2),
                "50日線": round(ma50, 2),
                "20日乖離(%)": round(bias20, 2),
                "14日波動(%)": round(atr_pct, 2),
                "均線型態": regime,
                "參考配置(元)": int(ref_budget),
                "風控提示": "、".join(alerts) if alerts else "正常",
            })

    stocks_df = pd.DataFrame(stock_rows)

    sector_rows = []
    for sec in SECTOR_ORDER:
        bm = benchmarks[sec]
        sub = stocks_df[stocks_df["產業"] == sec] if not stocks_df.empty else pd.DataFrame()
        total_cnt = len(STRATEGY2_SECTORS[sec])
        bull_cnt = int((sub["均線型態"] == "多頭排列").sum()) if not sub.empty else 0
        avg_bias = round(float(sub["20日乖離(%)"].mean()), 2) if not sub.empty else np.nan
        max_atr = round(float(sub["14日波動(%)"].max()), 2) if not sub.empty else np.nan

        # 1. 策略體質（純看回測基準）
        if bm["去單筆極端PF"] < 1.25 or bm["最大單筆虧損"] <= -24000:
            quality = "🔴 需控管"
        elif bm["筆數"] < 15:
            quality = "🟡 樣本少"
        else:
            quality = "🟢 體質佳"

        # 2. 當下狀態（結合大盤 50 日線濾網與多排家數）
        if not mkt_allow:
            action_state = "⏸ 大盤未站穩，觀望"
        elif bull_cnt == 0:
            action_state = "⏸ 無多排，暫停追多"
        elif quality == "🟢 體質佳":
            action_state = "🟢 可正常配置"
        elif quality == "🟡 樣本少":
            action_state = "🟡 小部位參與"
        else:
            action_state = "🟠 嚴控部位試單"

        sector_rows.append({
            "產業": sec,
            "定位": bm["定位"],
            "策略體質": quality,
            "當下狀態": action_state,
            "多排家數": f"{bull_cnt}/{total_cnt}",
            "平均乖離(%)": avg_bias,
            "最高波動(%)": max_atr,
            "回測筆數": bm["筆數"],
            "勝率(%)": bm["勝率"],
            "獲利因子": bm["獲利因子"],
            "去極端PF": bm["去單筆極端PF"],
            "最大虧損": bm["最大單筆虧損"],
            "建議權重": bm["建議權重"],
        })

    return mkt_status, mkt_allow, mkt_anomaly, pd.DataFrame(sector_rows), stocks_df

def render_strategy2_tab(
    name_map: dict[str, str],
    max_bias_pct: float,
    total_capital: float,
    per_slot_budget: float,
):
    st.subheader("五大產業短均線監測儀表板（5 / 20 / 50 日線）")

    with st.expander("⚙️ 回測基準匯入與快取設定", expanded=False):
        c1, c2 = st.columns([3, 1])
        with c1:
            up_trades = st.file_uploader(
                "上傳回測交易明細 CSV（支援 產業/sector 與 pnl）",
                type=["csv"],
                key="s2_trades_csv",
            )
        with c2:
            st.write("")
            st.write("")
            if st.button("🔄 刷新行情快取", key="refresh_s2", use_container_width=True):
                fetch_ohlcv_panel.clear()
                st.rerun()

    trades_override = None
    if up_trades is not None:
        try:
            trades_override = pd.read_csv(up_trades)
        except Exception as exc:
            st.warning(f"交易 CSV 讀取失敗，改用內建基準：{exc}")

    mkt_status, mkt_allow, mkt_anomaly, sec_df, stocks_df = build_strategy2_tables(
        name_map=name_map,
        max_bias_pct=max_bias_pct,
        total_capital=total_capital,
        per_slot_budget=per_slot_budget,
        trades_override=trades_override,
    )

    st.caption(f"大盤濾網：{mkt_status}")
    if mkt_anomaly:
        st.warning("偵測到加權指數與 50 日線差距異常偏大，請確認上游行情資料是否正確。")

    if not sec_df.empty:
        cols = st.columns(len(sec_df))
        for col, (_, r) in zip(cols, sec_df.iterrows()):
            with col:
                st.metric(
                    label=f"{r['產業']} · {r['定位']}",
                    value=f"多排 {r['多排家數']}",
                    help=f"策略體質：{r['策略體質']}｜當下狀態：{r['當下狀態']}｜去極端PF：{r['去極端PF']}｜建議權重：{r['建議權重']}",
                )

        st.markdown("#### 產業健康度與回測基準")
        st.dataframe(sec_df, use_container_width=True, hide_index=True)

    if not stocks_df.empty:
        st.markdown("#### 成分股監測明細")
        f1, f2 = st.columns([3, 1.2])
        with f1:
            sec_filter = st.multiselect(
                "篩選產業",
                options=SECTOR_ORDER,
                default=SECTOR_ORDER,
                key="s2_sec_filter",
            )
        with f2:
            st.write("")
            st.write("")
            only_alerts = st.checkbox("只看風控提示", value=False, key="s2_only_alerts")

        view_df = stocks_df[stocks_df["產業"].isin(sec_filter)].copy()
        if only_alerts:
            view_df = view_df[view_df["風控提示"] != "正常"]

        if not mkt_allow:
            st.caption("提示：大盤未站穩 50 日線，參考配置僅供觀察，暫緩高波動產業加碼。")

        st.dataframe(view_df, use_container_width=True, hide_index=True)
