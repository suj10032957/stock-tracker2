import logging
import pandas as pd
import streamlit as st

from strategy_core import (
    analyze_close_series,
    download_batch_closes,
    get_stock_name_map,
    get_top10_industries_top3_stocks,
    taipei_today,
)

st.set_page_config(page_title="台股多策略自動追蹤儀表板 v3", layout="wide")

logging.basicConfig(
    filename="app_errors.log",
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)

st.markdown(
    "<style>[data-testid='stMetricValue'] { font-size: 1.6rem !important; }</style>",
    unsafe_allow_html=True,
)

st.title("📈 台股多策略自動追蹤儀表板")
st.caption("v3｜高速批次掃描、防追高乖離濾網、做法 B 分批停利與持倉監控")

if "holdings_df" not in st.session_state:
    st.session_state["holdings_df"] = pd.DataFrame(
        [{"代號": "2330", "名稱": "台積電(範例)", "進場價": 1000.0, "已賣出一半": False}]
    )

with st.sidebar:
    st.header("⚙️ 策略與風控設定")
    market_filter_enabled = st.checkbox("啟用 0050 大盤進場濾網", value=True)

    st.subheader("🛡️ 防追高乖離率濾網")
    max_bias_pct = st.slider("最大允許距離 MA50 (%)", 3.0, 25.0, 10.0, 0.5)

    st.subheader("💰 做法 B：先出一半停利設定")
    tp_mode_label = st.radio(
        "第一階段（賣出 1/2）觸發條件", options=["固定漲幅達標", "動態盈虧比（R 倍數）"], index=0
    )
    if tp_mode_label == "固定漲幅達標":
        tp_mode, fixed_tp_pct, dynamic_r_mult = "fixed", st.slider("獲利達幾 % 先出一半", 8.0, 30.0, 15.0, 1.0), 2.0
    else:
        tp_mode, fixed_tp_pct, dynamic_r_mult = "dynamic", 15.0, st.slider("獲利達幾倍初始風險 (R)", 1.5, 4.0, 2.0, 0.5)

tab1, tab2, tab3 = st.tabs(
    [
        "📊 策略一：日線長均線順勢（前 10 大產業龍頭）",
        "💼 我的持倉監控（做法 B 執行面板）",
        "➕ 策略二：新策略預留分頁",
    ]
)

top3_list, top10_industries, scan_error, batch_closes = pd.DataFrame(), list(), None, {}

try:
    with st.spinner("正在高速掃描上市公司產業龍頭與批次歷史行情..."):
        top3_list, top10_industries = get_top10_industries_top3_stocks()
        all_tickers = ["0050.TW"] + [f"{c}.TW" for c in top3_list["公司代號"]]
        h_codes = st.session_state["holdings_df"]["代號"].dropna().astype(str).str.strip().tolist()
        all_tickers += [f"{c}.TW" for c in h_codes if c]
        batch_closes = download_batch_closes(all_tickers)
except Exception as exc:
    logger.exception("批次掃描失敗：%s", exc)
    scan_error = str(exc)

with tab1:
    st.caption(f"進場：多頭排列且距離 MA50 ≤ {max_bias_pct}% ｜ 出場：先出 1/2，剩餘連兩日破 MA50 全出")
    if st.button("🔄 清除快取並重新掃描最新數據", key="refresh_s1"):
        st.cache_data.clear()
        st.rerun()

    st.subheader("1️⃣ 大盤多空濾網：元大台灣 50（0050）")
    mkt = analyze_close_series("0050.TW", batch_closes.get("0050.TW"), max_bias_pct, tp_mode, fixed_tp_pct, dynamic_r_mult)
    market_allow_entry, market_status = False, "無法判斷"

    if mkt and "_error" not in mkt:
        c1, c2, c3, c4, c5, c6 = st.columns(6)
        c1.metric("最新行情日期", mkt["日期"])
        c2.metric("0050 還原收盤", f'{mkt["還原收盤"]:.2f}')
        c3.metric("距離 MA50", f'{mkt["距離 MA50 (%)"]:+.2f}%')
        c4.metric("MA20", f'{mkt["MA20"]:.2f}', mkt["MA20趨勢"], delta_color="off")
        c5.metric("MA50", f'{mkt["MA50"]:.2f}')
        c6.metric("MA200", f'{mkt["MA200"]:.2f}')

        market_allow_entry = (
            mkt["還原收盤"] > mkt["MA50"] > mkt["MA200"] and not mkt["資料過期"]
        )
        if mkt["資料過期"]:
            market_status = "資料過期，暫停新增部位"
            st.error(f'0050 資料過期（{mkt["日期"]}），大盤濾網暫停放行。')
        elif market_allow_entry:
            market_status = "允許新增部位"
            st.success("🟢 0050 位於 MA50、MA200 之上且均線多頭排列：大盤濾網放行。")
        else:
            market_status = "大盤警戒，暫停新增部位"
            st.warning("🟠 0050 未符合大盤多頭濾網：僅供觀察，不列入可新增部位清單。")
    else:
        st.error(f"0050 分析失敗：{mkt.get('_error', '未知錯誤')}。大盤濾網不放行。")

    st.divider()
    st.subheader("2️⃣ 台股前 10 大產業 × 各產業權值前 3 大")

    if scan_error:
        st.error(f"掃描失敗：{scan_error}")
    elif not top3_list.empty:
        st.info(f"📊 **上市公司總市值估算前 10 大產業：**{'、'.join(top10_industries)}")
        results, failures = list(), list()

        for _, row in top3_list.iterrows():
            ticker = f'{row["公司代號"]}.TW'
            data = analyze_close_series(ticker, batch_closes.get(ticker), max_bias_pct, tp_mode, fixed_tp_pct, dynamic_r_mult)
            if data and "_error" not in data:
                results.append({"產業別": row["產業別"], "代號": row["公司代號"], "名稱": row["公司簡稱"], "估算市值(億元)": round(row["估算市值(億元)"], 1), **data})
            else:
                failures.append(data.get("_error", f'{row["公司代號"]}: 無資料'))

        result_df = pd.DataFrame(results)
        if failures:
            with st.expander(f"查看分析失敗標的（{len(failures)} 檔）"):
                for f in failures:
                    st.write(f"- {f}")

        if not result_df.empty:
            over_df = result_df[result_df["_is_entry"] & result_df["_is_overextended"] & ~result_df["資料過期"]].copy()
            valid_df = result_df[result_df["_is_actionable"]].copy()
            action_df = valid_df.iloc[0:0].copy() if (market_filter_enabled and not market_allow_entry) else valid_df.copy()
            warn_df = result_df[result_df["_is_exit_warning"]].copy()
            exit_df = result_df[result_df["_is_exit_confirmed"]].copy()

            st.subheader("3️⃣ 今日策略總覽與做法 B 價位")
            k1, k2, k3, k4, k5 = st.columns(5)
            k1.metric("成功分析", f"{len(result_df)} / {len(top3_list)}")
            k2.metric("🟢 可新增部位", len(action_df))
            k3.metric("⚠️ 乖離過大", len(over_df))
            k4.metric("🟠 單日跌破警戒", len(warn_df))
            k5.metric("🚨 確認離場", len(exit_df))
            st.write(f"**大盤濾網狀態：{market_status if market_filter_enabled else '已手動關閉'}**")

            t_act, t_over, t_warn, t_exit, t_all = st.tabs(
                ["🟢 可新增部位", "⚠️ 乖離過大（勿追高）", "🟠 MA50 跌破警戒", "🚨 確認離場", "📋 全部 30 檔總表"]
            )
            cols = ["產業別", "代號", "名稱", "狀態總覽", "還原收盤", "MA50", "距離 MA50 (%)", "初始風險 1R (%)", "出一半目標價", "出一半漲幅 (%)", "日期"]

            with t_act:
                st.dataframe(action_df[cols], use_container_width=True, hide_index=True)
            with t_over:
                st.dataframe(over_df[cols], use_container_width=True, hide_index=True)
            with t_warn:
                st.dataframe(warn_df[["產業別", "代號", "名稱", "狀態總覽", "還原收盤", "MA50", "日期"]], use_container_width=True, hide_index=True)
            with t_exit:
                st.dataframe(exit_df[["產業別", "代號", "名稱", "離場訊號", "還原收盤", "MA50", "日期"]], use_container_width=True, hide_index=True)
            with t_all:
                all_c = ["產業別", "代號", "名稱", "估算市值(億元)", "狀態總覽", "還原收盤", "距離 MA50 (%)", "出一半目標價", "MA20", "MA50", "MA200", "MA20趨勢", "日期"]
                st.dataframe(result_df[all_c].sort_values(["產業別", "估算市值(億元)"], ascending=[True, False]), use_container_width=True, hide_index=True)

with tab2:
    st.subheader("💼 做法 B 持倉分批停利與移動停損監控")
    st.caption("輸入「股票代號」與「平均進場價」，系統會自動帶入股票名稱並計算做法 B 停利與防守點。")

    name_map = get_stock_name_map()

    edited = st.data_editor(
        st.session_state["holdings_df"],
        num_rows="dynamic",
        use_container_width=True,
        disabled=["名稱"],
        column_config={
            "代號": st.column_config.TextColumn("股票代號", help="輸入 4 碼代號，例如：2330", required=True),
            "名稱": st.column_config.TextColumn("股票名稱（自動帶入）"),
            "進場價": st.column_config.NumberColumn("平均進場價", min_value=0.1, step=0.5, format="%.2f"),
            "已賣出一半": st.column_config.CheckboxColumn("已執行出 1/2？", default=False),
        },
        key="holdings_editor",
    )

    if not edited.empty:
        # 根據輸入的代號自動對應股票名稱
        cleaned_codes = edited["代號"].fillna("").astype(str).str.strip()
        edited["名稱"] = cleaned_codes.map(lambda c: name_map.get(c, "查無此上市代號" if c else ""))

    st.session_state["holdings_df"] = edited

    if not edited.empty:
        m_rows = list()
        for _, h_row in edited.iterrows():
            code = str(h_row.get("代號", "")).strip()
            if not code or code == "None":
                continue

            stock_name = h_row.get("名稱", "")
            entry_p = float(h_row.get("進場價") or 0)
            sold_half = bool(h_row.get("已賣出一半", False))
            ticker = f"{code}.TW"
            series = batch_closes[ticker] if ticker in batch_closes else download_batch_closes([ticker]).get(ticker)
            ana = analyze_close_series(ticker, series, max_bias_pct, tp_mode, fixed_tp_pct, dynamic_r_mult)

            if "_error" in ana or entry_p <= 0:
                m_rows.append({"代號": code, "名稱": stock_name, "進場價": entry_p, "現價": None, "目前報酬 (%)": None, "出一半目標價": None, "防守 MA50": None, "操作建議燈號": "⚪ 請確認代號或進場價"})
                continue

            curr_p, ma50_v = ana["還原收盤"], ana["MA50"]
            pnl_pct = (curr_p - entry_p) / entry_p * 100.0
            t_pct = fixed_tp_pct if tp_mode == "fixed" else max((entry_p - ma50_v) / entry_p * 100.0, 2.0) * dynamic_r_mult
            t_price = entry_p * (1.0 + t_pct / 100.0)

            if ana["_is_exit_confirmed"]:
                sig = "🚨 連兩日破 MA50：剩餘部位全數出清"
            elif ana["_is_exit_warning"]:
                sig = "🟠 單日跌破 MA50：明日若未站回準備全出"
            elif (not sold_half) and (curr_p >= t_price):
                sig = f"💰 獲利達標（≥{t_pct:.1f}%）：先賣出 1/2 鎖利！"
            elif sold_half:
                sig = "🛡️ 已出 1/2 鎖利：剩餘部位沿 MA50 續抱"
            else:
                sig = "🟢 趨勢維持中：抱牢等待目標價"

            m_rows.append({"代號": code, "名稱": stock_name, "進場價": round(entry_p, 2), "現價": curr_p, "目前報酬 (%)": round(pnl_pct, 2), "出一半目標價": round(t_price, 2), "防守 MA50": ma50_v, "操作建議燈號": sig})

        if m_rows:
            st.dataframe(pd.DataFrame(m_rows), use_container_width=True, hide_index=True)
            st.download_button("💾 下載持倉清單備份 (CSV)", edited.to_csv(index=False).encode("utf-8-sig"), f"my_holdings_{taipei_today()}.csv", "text/csv")


with tab3:
    st.info("此分頁預留給未來的第二套策略。")
