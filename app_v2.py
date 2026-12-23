import logging
import math
import pandas as pd
import streamlit as st

from strategy2_monitor import render_strategy2_tab
from strategy_core import (
    analyze_close_series,
    download_batch_closes,
    get_stock_name_map,
    get_top10_industries_top3_stocks,
    taipei_today,
)

st.set_page_config(page_title="台股多策略自動追蹤儀表板 v3.2", layout="wide")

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
st.caption("v3.2｜保守半凱利部位試算、四種實戰模式切換、高速掃描與持倉監控")

if "holdings_df" not in st.session_state:
    st.session_state["holdings_df"] = pd.DataFrame(
        [{"代號": "2330", "名稱": "台積電(範例)", "進場價": 1000.0, "已賣出一半": False}]
    )

with st.sidebar:
    st.header("🎯 策略實戰模式")
    preset_mode = st.radio(
        "選擇執行模式",
        options=[
            "1. 主力推薦：純抱波段（有大盤濾網）",
            "2. 穩健分批：+15%出一半（有大盤濾網）",
            "3. 積極進取：純抱波段（關閉大盤濾網）",
            "4. 自訂模式：手動微調濾網與停利",
        ],
        index=0,
    )

    st.divider()
    st.subheader("💰 半凱利部位試算器（保守基準）")
    total_capital = st.number_input(
        "總操作資金（新台幣元）",
        min_value=10000,
        max_value=1000000000,
        value=1000000,
        step=50000,
    )
    est_win_rate = st.slider(
        "保守估計勝率 (%)",
        min_value=20.0,
        max_value=50.0,
        value=33.0,
        step=0.5,
        help="回測為 35.7%，扣除生存者偏差後保守預設 33.0%",
    )
    est_payoff = st.slider(
        "保守估計盈虧比",
        min_value=1.5,
        max_value=8.0,
        value=4.5,
        step=0.1,
        help="回測為 7.79，保守打折預設 4.5",
    )

    p_win = est_win_rate / 100.0
    q_loss = 1.0 - p_win
    full_kelly_pct = max((est_payoff * p_win - q_loss) / est_payoff, 0.0) * 100.0
    half_kelly_pct = full_kelly_pct * 0.5
    per_slot_budget = total_capital * (half_kelly_pct / 100.0)

    st.metric(
        "半凱利單檔建議上限",
        f"{half_kelly_pct:.2f}%",
        f"單檔約 {per_slot_budget:,.0f} 元",
        delta_color="off",
    )

    st.divider()
    st.subheader("🛡️ 防追高乖離率濾網")
    max_bias_pct = st.slider("最大允許距離 MA50 (%)", 3.0, 25.0, 10.0, 0.5)

    if preset_mode.startswith("1."):
        market_filter_enabled = True
        tp_mode, fixed_tp_pct, dynamic_r_mult = "none", 9999.0, 2.0
    elif preset_mode.startswith("2."):
        market_filter_enabled = True
        tp_mode, fixed_tp_pct, dynamic_r_mult = "fixed", 15.0, 2.0
    elif preset_mode.startswith("3."):
        market_filter_enabled = False
        tp_mode, fixed_tp_pct, dynamic_r_mult = "none", 9999.0, 2.0
    else:
        market_filter_enabled = st.checkbox("啟用 0050 大盤進場濾網", value=True)
        tp_choice = st.radio("出場方式", ["純抱波段（抱到破線）", "固定漲幅出一半", "動態 R 倍數出一半"])
        if tp_choice == "純抱波段（抱到破線）":
            tp_mode, fixed_tp_pct, dynamic_r_mult = "none", 9999.0, 2.0
        elif tp_choice == "固定漲幅出一半":
            tp_mode, fixed_tp_pct, dynamic_r_mult = "fixed", st.slider("獲利達幾 % 先出一半", 8.0, 40.0, 15.0, 1.0), 2.0
        else:
            tp_mode, fixed_tp_pct, dynamic_r_mult = "dynamic", 15.0, st.slider("獲利達幾倍風險 (R)", 1.5, 4.0, 2.0, 0.5)

tab1, tab2, tab3 = st.tabs(
    [
        "📊 策略一：日線長均線順勢（前 10 大產業龍頭）",
        "💼 我的持倉監控（執行面板）",
        "📊 策略二：五大產業短均線監測",
    ]
)

top3_list, top10_industries, scan_error, batch_closes = pd.DataFrame(), list(), None, {}
name_map = {}

try:
    with st.spinner("正在高速掃描上市公司產業龍頭與批次歷史行情..."):
        name_map = get_stock_name_map()
        top3_list, top10_industries = get_top10_industries_top3_stocks()
        all_tickers = ["0050.TW"] + [f"{c}.TW" for c in top3_list["公司代號"]]
        h_codes = st.session_state["holdings_df"]["代號"].dropna().astype(str).str.strip().tolist()
        all_tickers += [f"{c}.TW" for c in h_codes if c]
        batch_closes = download_batch_closes(all_tickers)
except Exception as exc:
    logger.exception("批次掃描失敗：%s", exc)
    scan_error = str(exc)

with tab1:
    exit_desc = "先出 1/2，剩餘連兩日破 MA50 全出" if tp_mode != "none" else "純抱波段，直到連兩日破 MA50 全出"
    st.caption(f"進場：多頭排列且距離 MA50 ≤ {max_bias_pct}% ｜ 出場：{exit_desc}")

    if st.button("🔄 清除快取並重新掃描最新數據", key="refresh_s1"):
        st.cache_data.clear()
        st.rerun()

    st.subheader("1️⃣ 大盤多空濾網：元大台灣 50（0050）")
    core_tp_mode = "fixed" if tp_mode == "none" else tp_mode
    mkt = analyze_close_series("0050.TW", batch_closes.get("0050.TW"), max_bias_pct, core_tp_mode, fixed_tp_pct, dynamic_r_mult)
    market_allow_entry, market_status = False, "無法判斷"

    if mkt and "_error" not in mkt:
        c1, c2, c3, c4, c5, c6 = st.columns(6)
        c1.metric("最新行情日期", mkt["日期"])
        c2.metric("0050 還原收盤", f'{mkt["還原收盤"]:.2f}')
        c3.metric("距離 MA50", f'{mkt["距離 MA50 (%)"]:+.2f}%')
        c4.metric("MA20", f'{mkt["MA20"]:.2f}', mkt["MA20趨勢"], delta_color="off")
        c5.metric("MA50", f'{mkt["MA50"]:.2f}')
        c6.metric("MA200", f'{mkt["MA200"]:.2f}')

        market_allow_entry = mkt["還原收盤"] > mkt["MA50"] > mkt["MA200"] and not mkt["資料過期"]
        if mkt["資料過期"]:
            market_status = "資料過期，暫停新增部位"
            age_d = mkt.get("資料距今天數", "?")
            st.error(
                f'0050 資料過期（最新：{mkt["日期"]}，已落後 {age_d} 天），大盤濾網暫停放行。'
                '請先確認上游行情是否已更新，或至 strategy_core.py 檢查抓取/門檻。'
            )
        elif market_allow_entry:
            market_status = "允許新增部位"
            st.success("🟢 0050 位於 MA50、MA200 之上且均線多頭排列：大盤濾網放行。")
        else:
            market_status = "大盤警戒，暫停新增部位"
            st.warning("🟠 0050 未符合大盤多頭濾網：僅供觀察，不列入可新增部位清單。")
    else:
        err_msg = mkt.get("_error", "未知錯誤") if isinstance(mkt, dict) else "未知錯誤"
        st.error(f"0050 分析失敗：{err_msg}。大盤濾網不放行。")

    st.divider()
    st.subheader("2️⃣ 台股前 10 大產業 × 各產業權值前 3 大")

    if scan_error:
        st.error(f"掃描失敗：{scan_error}")
    elif not top3_list.empty:
        st.info(f"📊 **上市公司總市值估算前 10 大產業：**{'、'.join(top10_industries)}")
        results, failures = list(), list()

        for _, row in top3_list.iterrows():
            ticker = f'{row["公司代號"]}.TW'
            data = analyze_close_series(ticker, batch_closes.get(ticker), max_bias_pct, core_tp_mode, fixed_tp_pct, dynamic_r_mult)
            if data and "_error" not in data:
                if tp_mode == "none":
                    data["出一半目標價"] = "— (純抱波段)"
                cp_val = data["還原收盤"]
                sug_shares = math.floor(per_slot_budget / cp_val) if cp_val > 0 else 0
                sug_lots = sug_shares // 1000
                sug_odd = sug_shares % 1000
                data["建議買進股數"] = f"{sug_lots}張 + {sug_odd}股" if sug_lots > 0 else f"{sug_odd}股 (零股)"
                data["預估投入(元)"] = int(sug_shares * cp_val)
                results.append({"產業別": row["產業別"], "代號": row["公司代號"], "名稱": row["公司簡稱"], "估算市值(億元)": round(row["估算市值(億元)"], 1), **data})
            else:
                err_msg = data.get("_error", f'{row["公司代號"]}: 無資料') if isinstance(data, dict) else f'{row["公司代號"]}: 無資料'
                failures.append(err_msg)

        result_df = pd.DataFrame(results)
        if not result_df.empty:
            over_df = result_df[result_df["_is_entry"] & result_df["_is_overextended"] & ~result_df["資料過期"]].copy()
            valid_df = result_df[result_df["_is_actionable"]].copy()
            action_df = valid_df.iloc[0:0].copy() if (market_filter_enabled and not market_allow_entry) else valid_df.copy()
            warn_df = result_df[result_df["_is_exit_warning"]].copy()
            exit_df = result_df[result_df["_is_exit_confirmed"]].copy()

            st.subheader("3️⃣ 今日策略總覽與半凱利部位試算")
            k1, k2, k3, k4, k5 = st.columns(5)
            k1.metric("成功分析", f"{len(result_df)} / {len(top3_list)}")
            k2.metric("🟢 可新增部位", len(action_df))
            k3.metric("⚠️ 乖離過大", len(over_df))
            k4.metric("🟠 單日跌破警戒", len(warn_df))
            k5.metric("🚨 確認離場", len(exit_df))
            st.write(f"**大盤濾網：{market_status if market_filter_enabled else '已關閉'} ｜ 單檔半凱利上限：{per_slot_budget:,.0f} 元（{half_kelly_pct:.2f}%）**")

            t_act, t_over, t_warn, t_exit, t_all = st.tabs(
                ["🟢 可新增部位（含建議股數）", "⚠️ 乖離過大（勿追高）", "🟠 MA50 跌破警戒", "🚨 確認離場", "📋 全部 30 檔總表"]
            )
            act_cols = ["產業別", "代號", "名稱", "狀態總覽", "還原收盤", "建議買進股數", "預估投入(元)", "MA50", "距離 MA50 (%)", "出一半目標價", "日期"]
            over_cols = ["產業別", "代號", "名稱", "狀態總覽", "還原收盤", "MA50", "距離 MA50 (%)", "出一半目標價", "日期"]
            with t_act:
                st.dataframe(action_df[act_cols], use_container_width=True, hide_index=True)
            with t_over:
                st.dataframe(over_df[over_cols], use_container_width=True, hide_index=True)
            with t_warn:
                st.dataframe(warn_df[["產業別", "代號", "名稱", "狀態總覽", "還原收盤", "MA50", "日期"]], use_container_width=True, hide_index=True)
            with t_exit:
                st.dataframe(exit_df[["產業別", "代號", "名稱", "離場訊號", "還原收盤", "MA50", "日期"]], use_container_width=True, hide_index=True)
            with t_all:
                all_c = ["產業別", "代號", "名稱", "估算市值(億元)", "狀態總覽", "還原收盤", "距離 MA50 (%)", "MA20", "MA50", "MA200", "MA20趨勢", "日期"]
                st.dataframe(result_df[all_c].sort_values(["產業別", "估算市值(億元)"], ascending=[True, False]), use_container_width=True, hide_index=True)

with tab2:
    st.subheader("💼 持倉監控與執行面板")
    if scan_error:
        st.warning(f"批次掃描曾發生異常（{scan_error}），目前持倉表將改採單檔補抓，請留意資料日期是否為最新。")

    if not name_map:
        name_map = get_stock_name_map()

    st.markdown("##### 1️⃣ 新增或更新持倉")
    c_in1, c_in2, c_in3, c_in4 = st.columns([1.2, 1.5, 1.2, 1.3])
    with c_in1:
        in_code = st.text_input("股票代號", placeholder="例如：2330", key="in_code").strip()
    with c_in2:
        st.text_input("股票名稱（自動帶入）", value=name_map.get(in_code, "查無此上市代號" if in_code else "等待輸入..."), disabled=True)
    with c_in3:
        in_price = st.number_input("平均進場價", min_value=0.0, value=0.0, step=0.5, format="%.2f", key="in_price")
    with c_in4:
        st.write("")
        st.write("")
        in_sold = st.checkbox("已賣出一半？", value=False, key="in_sold")

    if st.button("➕ 加入 / 更新持倉", type="primary"):
        if in_code in name_map and in_price > 0:
            df_c = st.session_state["holdings_df"].copy()
            df_c["代號"] = df_c["代號"].astype(str).str.strip()
            new_r = {"代號": in_code, "名稱": name_map[in_code], "進場價": float(in_price), "已賣出一半": bool(in_sold)}
            if in_code in df_c["代號"].values:
                idx = df_c[df_c["代號"] == in_code].index[0]
                for k, v in new_r.items():
                    df_c.at[idx, k] = v
            else:
                df_c = pd.concat([df_c, pd.DataFrame([new_r])], ignore_index=True)
            st.session_state["holdings_df"] = df_c
            st.rerun()
        else:
            st.warning("⚠️ 請確認已輸入正確的 4 碼上市股票代號與大於 0 的進場價。")

    st.divider()
    st.markdown("##### 2️⃣ 即時持倉行動指令表")
    h_df = st.session_state["holdings_df"].copy()
    if not h_df.empty:
        m_rows = list()
        for _, r in h_df.iterrows():
            code = str(r.get("代號", "")).strip()
            if not code or code == "None":
                continue
            ep = float(r.get("進場價") or 0)
            sold = bool(r.get("已賣出一半", False))
            tk = f"{code}.TW"
            s = batch_closes[tk] if tk in batch_closes else download_batch_closes([tk]).get(tk)
            ana = analyze_close_series(tk, s, max_bias_pct, core_tp_mode, fixed_tp_pct, dynamic_r_mult)
            if not ana or "_error" in ana or ep <= 0:
                continue
            cp, ma50_v = ana["還原收盤"], ana["MA50"]
            pnl = (cp - ep) / ep * 100.0

            if tp_mode == "none":
                t_str, t_price = "— (純抱波段)", 9999999.0
            else:
                t_pct = fixed_tp_pct if tp_mode == "fixed" else max((ep - ma50_v) / ep * 100.0, 2.0) * dynamic_r_mult
                t_price = ep * (1.0 + t_pct / 100.0)
                t_str = f"{t_price:.2f}"

            stale_prefix = "⚠️ 舊資料｜" if ana.get("資料過期") else ""
            if ana["_is_exit_confirmed"]:
                sig = (
                    f"{stale_prefix}🚨 連兩日破 MA50：全數出清"
                    if not ana.get("資料過期")
                    else f"{stale_prefix}待確認連兩日破 MA50"
                )
            elif ana["_is_exit_warning"]:
                sig = f"{stale_prefix}🟠 單日跌破 MA50：明日未站回準備全出"
            elif tp_mode != "none" and (not sold) and cp >= t_price:
                sig = f"{stale_prefix}💰 獲利達標：先賣出 1/2 鎖利！"
            elif sold:
                sig = f"{stale_prefix}🛡️ 已出 1/2：剩餘部位沿 MA50 續抱"
            else:
                sig = f"{stale_prefix}🟢 趨勢維持中：沿 MA50 抱牢波段"

            m_rows.append(
                {
                    "代號": code,
                    "名稱": name_map.get(code, r.get("名稱", "")),
                    "資料日期": ana.get("日期", ""),
                    "進場價": round(ep, 2),
                    "已出一半": "✅" if sold else "❌",
                    "現價": cp,
                    "報酬(%)": round(pnl, 2),
                    "出一半目標價": t_str,
                    "防守 MA50": ma50_v,
                    "操作建議燈號": sig,
                }
            )

        if m_rows:
            st.dataframe(pd.DataFrame(m_rows), use_container_width=True, hide_index=True)

        st.markdown("##### 3️⃣ 快速管理與備份")
        g1, g2, g3 = st.columns([1.8, 1.8, 1.4])
        opts = [f"{r['代號']} {name_map.get(str(r['代號']).strip(), r['名稱'])}" for _, r in h_df.iterrows()]
        with g1:
            sel = st.selectbox("選擇操作標的", options=opts, key="sel_manage")
            sel_c = sel.split(" ")[0] if sel else ""
        with g2:
            st.write("")
            st.write("")
            if st.button("🔄 切換「已賣出一半」", use_container_width=True):
                idx = h_df[h_df["代號"].astype(str).str.strip() == sel_c].index[0]
                h_df.at[idx, "已賣出一半"] = not bool(h_df.at[idx, "已賣出一半"])
                st.session_state["holdings_df"] = h_df
                st.rerun()
        with g3:
            st.write("")
            st.write("")
            if st.button("🗑️ 刪除此標的", use_container_width=True):
                st.session_state["holdings_df"] = h_df[h_df["代號"].astype(str).str.strip() != sel_c].reset_index(drop=True)
                st.rerun()

    io1, io2 = st.columns([1, 1.5])
    with io1:
        st.download_button("💾 下載持倉備份 (CSV)", st.session_state["holdings_df"].to_csv(index=False).encode("utf-8-sig"), f"my_holdings_{taipei_today()}.csv", "text/csv")
    with io2:
        up_csv = st.file_uploader("📂 上傳還原持倉備份 (CSV)", type=["csv"], key="up_csv")
        if up_csv is not None and st.button("📥 確認匯入覆蓋"):
            imp = pd.read_csv(up_csv, dtype={"代號": str})
            if {"代號", "進場價", "已賣出一半"}.issubset(set(imp.columns)):
                imp["代號"] = imp["代號"].astype(str).str.strip()
                imp["名稱"] = imp["代號"].map(lambda c: name_map.get(c, ""))
                imp["進場價"] = pd.to_numeric(imp["進場價"], errors="coerce").fillna(0.0)
                imp["已賣出一半"] = imp["已賣出一半"].astype(str).str.lower().isin(["true", "1", "yes", "是"])
                st.session_state["holdings_df"] = imp[["代號", "名稱", "進場價", "已賣出一半"]]
                st.rerun()

with tab3:
    if not name_map:
        name_map = get_stock_name_map()
    render_strategy2_tab(
        name_map=name_map,
        max_bias_pct=max_bias_pct,
        total_capital=total_capital,
        per_slot_budget=per_slot_budget,
    )
