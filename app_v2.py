import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st
import yfinance as yf

logger = logging.getLogger(__name__)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}
TWSE_HOST = "https://twse.com.tw"
TWSE_INFO_URL = f"{TWSE_HOST}/v1/opendata/t187ap03_L"
TWSE_PRICE_URL = f"{TWSE_HOST}/v1/exchangeReport/STOCK_DAY_ALL"

INDUSTRY_MAP = {
    "01": "水泥工業", "02": "食品工業", "03": "塑膠工業", "04": "紡織纖維",
    "05": "電機機械", "06": "電器電纜", "08": "玻璃陶瓷", "09": "造紙工業",
    "10": "鋼鐵工業", "11": "橡膠工業", "12": "汽車工業", "13": "電子工業",
    "14": "建材營造業", "15": "航運業", "16": "觀光餐旅", "17": "金融保險業",
    "18": "貿易百貨業", "19": "綜合", "20": "其他業", "21": "化學工業",
    "22": "生技醫療業", "23": "油電燃氣業", "24": "半導體業",
    "25": "電腦及週邊設備業", "26": "光電業", "27": "通信網路業",
    "28": "電子零組件業", "29": "電子通路業", "30": "資訊服務業",
    "31": "其他電子業", "32": "文化創意業", "33": "農業科技業",
    "34": "電子商務", "35": "綠能環保", "36": "數位雲端",
    "37": "運動休閒", "38": "居家生活", "91": "存託憑證",
}

REQUIRED_INFO = {"公司代號", "公司簡稱", "產業別", "實收資本額"}
REQUIRED_PRICE = {"Code", "ClosingPrice"}


def taipei_today():
    return datetime.now(ZoneInfo("Asia/Taipei")).date()


def fetch_json_dataframe(url, required_columns, label):
    response = requests.get(url, headers=HEADERS, timeout=25)
    response.raise_for_status()
    try:
        payload = response.json()
    except ValueError as exc:
        raise ValueError(f"{label} API 回傳不是有效 JSON") from exc

    if not isinstance(payload, list) or not payload:
        raise ValueError(f"{label} API 回傳空資料或格式不是清單")

    frame = pd.DataFrame(payload)
    missing = required_columns - set(frame.columns)
    if missing:
        raise ValueError(f"{label} API 缺少必要欄位：{', '.join(sorted(missing))}")
    return frame


@st.cache_data(ttl=6 * 60 * 60, show_spinner=False)
def get_top10_industries_top3_stocks():
    info_df = fetch_json_dataframe(TWSE_INFO_URL, REQUIRED_INFO, "上市公司基本資料")
    price_df = fetch_json_dataframe(TWSE_PRICE_URL, REQUIRED_PRICE, "上市每日行情")

    info_df = info_df[list(REQUIRED_INFO)].copy()
    price_df = price_df[list(REQUIRED_PRICE)].copy()

    info_df["公司代號"] = info_df["公司代號"].astype(str).str.strip()
    price_df["Code"] = price_df["Code"].astype(str).str.strip()

    info_df["產業別"] = info_df["產業別"].replace(r"^\s*$", pd.NA, regex=True)
    info_df["產業別"] = info_df["產業別"].astype("string").str.strip()
    info_df["產業別"] = info_df["產業別"].replace(INDUSTRY_MAP)

    info_df["實收資本額"] = pd.to_numeric(info_df["實收資本額"], errors="coerce")
    price_df["ClosingPrice"] = pd.to_numeric(
        price_df["ClosingPrice"].astype(str).str.replace(",", "", regex=False),
        errors="coerce",
    )

    merged = info_df.merge(
        price_df, left_on="公司代號", right_on="Code", how="inner", validate="one_to_one"
    )
    merged = merged.dropna(
        subset=["公司代號", "公司簡稱", "產業別", "實收資本額", "ClosingPrice"]
    )
    merged = merged[(merged["實收資本額"] > 0) & (merged["ClosingPrice"] > 0)]

    excluded = ["存託憑證", "其他", "其他業", "綜合"]
    merged = merged[~merged["產業別"].isin(excluded)].copy()
    if merged.empty:
        raise ValueError("上市公司資料與行情合併後沒有可用資料")

    merged["估算市值"] = (merged["實收資本額"] / 10.0) * merged["ClosingPrice"]
    merged = merged.dropna(subset=["估算市值"])

    industry_rank = (
        merged.groupby("產業別", dropna=True)["估算市值"]
        .sum()
        .sort_values(ascending=False)
        .head(10)
    )
    top10_industries = industry_rank.index.tolist()

    selected = merged[merged["產業別"].isin(top10_industries)].copy()
    industry_order = {ind: idx for idx, ind in enumerate(top10_industries)}
    selected["產業排序"] = selected["產業別"].map(industry_order)

    top3 = (
        selected.sort_values(["產業排序", "估算市值"], ascending=[True, False])
        .groupby("產業別", sort=False)
        .head(3)
        .reset_index(drop=True)
    )
    output = top3[["公司代號", "公司簡稱", "產業別", "估算市值"]].copy()
    output["估算市值(億元)"] = output["估算市值"] / 100_000_000
    return output.drop(columns=["估算市值"]), top10_industries


@st.cache_data(ttl=60 * 60, show_spinner=False)
def download_batch_closes(tickers):
    unique_tickers = sorted(set(tickers))
    if not unique_tickers:
        return {}

    downloaded = yf.download(
        unique_tickers, period="3y", interval="1d", auto_adjust=True, progress=False, threads=True
    )
    if downloaded is None or downloaded.empty:
        return {}

    close_map = {}
    if isinstance(downloaded.columns, pd.MultiIndex):
        if "Close" not in downloaded.columns.get_level_values(0):
            return {}
        close_df = downloaded["Close"]
        for ticker in unique_tickers:
            if ticker in close_df.columns:
                s = pd.to_numeric(close_df[ticker], errors="coerce").dropna()
                close_map[ticker] = s[~s.index.duplicated(keep="last")].sort_index()
    elif "Close" in downloaded.columns and len(unique_tickers) == 1:
        s = pd.to_numeric(downloaded["Close"], errors="coerce").dropna()
        close_map[unique_tickers[0]] = s[~s.index.duplicated(keep="last")].sort_index()
    return close_map


def analyze_close_series(
    ticker, close, max_bias_pct=10.0, tp_mode="fixed", fixed_tp_pct=15.0, dynamic_r_mult=2.0
):
    try:
        if close is None or len(close) < 220:
            count = 0 if close is None else len(close)
            raise ValueError(f"有效收盤資料不足 220 筆（目前 {count} 筆）")

        calc = pd.DataFrame({"close": close})
        calc["MA20"] = calc["close"].rolling(20, min_periods=20).mean()
        calc["MA50"] = calc["close"].rolling(50, min_periods=50).mean()
        calc["MA200"] = calc["close"].rolling(200, min_periods=200).mean()
        calc = calc.dropna(subset=["MA20", "MA50", "MA200"])
        if len(calc) < 5:
            raise ValueError("均線計算後有效資料不足")

        cond_entry = (
            (calc["close"] > calc["MA50"])
            & (calc["close"] > calc["MA200"])
            & (calc["MA50"] > calc["MA200"])
            & (calc["MA20"] > calc["MA20"].shift(1))
        )

        today, yesterday, day_before = calc.iloc[-1], calc.iloc[-2], calc.iloc[-3]
        close_val, ma20_val, ma50_val, ma200_val = (
            float(today["close"]), float(today["MA20"]), float(today["MA50"]), float(today["MA200"])
        )
        prev_close, prev_ma20, prev_ma50 = (
            float(yesterday["close"]), float(yesterday["MA20"]), float(yesterday["MA50"])
        )
        prev2_close, prev2_ma50 = float(day_before["close"]), float(day_before["MA50"])

        if min(ma20_val, ma50_val, ma200_val) <= 0:
            raise ValueError("均線出現非正值，無法計算")

        latest_date = pd.Timestamp(calc.index[-1]).date()
        data_age_days = (taipei_today() - latest_date).days
        data_is_stale = data_age_days > 4

        entry_today = bool(cond_entry.iloc[-1])
        entry_yesterday = bool(cond_entry.iloc[-2])
        recent_turn = entry_today and (not cond_entry.iloc[-4:-1].all())
        is_new_entry = entry_today and not entry_yesterday

        bias_ma50_pct = (close_val - ma50_val) / ma50_val * 100.0
        is_overextended = bias_ma50_pct > max_bias_pct
        init_risk_pct = max((close_val - ma50_val) / close_val * 100.0, 2.0)
        target_gain_pct = fixed_tp_pct if tp_mode == "fixed" else init_risk_pct * dynamic_r_mult
        half_tp_price = close_val * (1.0 + target_gain_pct / 100.0)

        exit_warn = close_val < ma50_val
        exit_conf = (close_val < ma50_val) and (prev_close < prev_ma50)
        exit_conf_yest = (prev_close < prev_ma50) and (prev2_close < prev2_ma50)
        is_new_exit = exit_conf and not exit_conf_yest

        if data_is_stale:
            status = "⚪ 資料可能過期"
        elif is_new_exit:
            status = "🚨 今日確認離場"
        elif exit_conf:
            status = "🔴 連續兩日跌破 MA50"
        elif exit_warn:
            status = "🟠 MA50 跌破警戒"
        elif entry_today and is_overextended:
            status = "⚠️ 乖離過大（勿追高）"
        elif is_new_entry:
            status = "🔥 今日新轉強"
        elif recent_turn:
            status = "🟢 剛轉強（可觀察切入）"
        elif entry_today:
            status = "🔵 多頭續抱區"
        else:
            status = "🟡 區間觀察"

        return {
            "日期": latest_date.strftime("%Y-%m-%d"),
            "資料距今天數": data_age_days,
            "資料過期": data_is_stale,
            "狀態總覽": status,
            "還原收盤": round(close_val, 2),
            "距離 MA50 (%)": round(bias_ma50_pct, 2),
            "初始風險 1R (%)": round(init_risk_pct, 2),
            "出一半目標價": round(half_tp_price, 2),
            "出一半漲幅 (%)": round(target_gain_pct, 1),
            "MA20": round(ma20_val, 2),
            "MA50": round(ma50_val, 2),
            "MA200": round(ma200_val, 2),
            "MA20趨勢": "上升 📈" if ma20_val > prev_ma20 else "下彎/持平 📉",
            "離場訊號": "🚨 新確認離場" if is_new_exit else ("🔴 連續兩日跌破" if exit_conf else ("🟠 單日跌破警戒" if exit_warn else "—")),
            "_is_entry": bool(entry_today),
            "_is_actionable": bool(entry_today and (not is_overextended) and (not data_is_stale)),
            "_is_overextended": bool(is_overextended),
            "_is_exit_warning": bool(exit_warn),
            "_is_exit_confirmed": bool(exit_conf),
        }
    except Exception as exc:
        logger.exception("股票 %s 分析失敗：%s", ticker, exc)
        return {"_error": f"{ticker}: {exc}"}
import logging
import pandas as pd
import streamlit as st

from strategy_core import (
    analyze_close_series,
    download_batch_closes,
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
    edited = st.data_editor(
        st.session_state["holdings_df"],
        num_rows="dynamic",
        use_container_width=True,
        column_config={
            "代號": st.column_config.TextColumn("股票代號", required=True),
            "名稱": st.column_config.TextColumn("股票名稱"),
            "進場價": st.column_config.NumberColumn("平均進場價", min_value=0.1, step=0.5, format="%.2f"),
            "已賣出一半": st.column_config.CheckboxColumn("已執行出 1/2？", default=False),
        },
        key="holdings_editor",
    )
    st.session_state["holdings_df"] = edited

    if not edited.empty:
        m_rows = list()
        for _, h_row in edited.iterrows():
            code = str(h_row.get("代號", "")).strip()
            if not code or code == "None":
                continue
            entry_p = float(h_row.get("進場價") or 0)
            sold_half = bool(h_row.get("已賣出一半", False))
            ticker = f"{code}.TW"
            series = batch_closes.get(ticker) or download_batch_closes([ticker]).get(ticker)
            ana = analyze_close_series(ticker, series, max_bias_pct, tp_mode, fixed_tp_pct, dynamic_r_mult)

            if "_error" in ana or entry_p <= 0:
                m_rows.append({"代號": code, "名稱": h_row.get("名稱", ""), "進場價": entry_p, "現價": None, "目前報酬 (%)": None, "出一半目標價": None, "防守 MA50": None, "操作建議燈號": "⚪ 請確認代號或進場價"})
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

            m_rows.append({"代號": code, "名稱": h_row.get("名稱", ""), "進場價": round(entry_p, 2), "現價": curr_p, "目前報酬 (%)": round(pnl_pct, 2), "出一半目標價": round(t_price, 2), "防守 MA50": ma50_v, "操作建議燈號": sig})

        if m_rows:
            st.dataframe(pd.DataFrame(m_rows), use_container_width=True, hide_index=True)
            st.download_button("💾 下載持倉清單備份 (CSV)", edited.to_csv(index=False).encode("utf-8-sig"), f"my_holdings_{taipei_today()}.csv", "text/csv")

with tab3:
    st.info("此分頁預留給未來的第二套策略。")
