import logging
from datetime import datetime, date
from zoneinfo import ZoneInfo

import pandas as pd
import requests
import streamlit as st
import yfinance as yf

# ============================================================
# 台股多策略自動追蹤儀表板 v2
# 本版重點：
# 1. API 錯誤不再靜默使用寫死的備援名單
# 2. 檢查 API 狀態碼、JSON 格式與必要欄位
# 3. 修正產業別空值處理
# 4. 修正進場與離場訊號可能同時成立的問題
# 5. 區分 MA50 跌破警戒與連續兩日確認離場
# 6. 0050 大盤濾網真正連動「可新增部位」清單
# 7. 顯示行情日期、資料新鮮度與個股分析失敗原因
# 8. 加入可調整的資金保留與新增部位參考配置
#
# 注意：
# - 市值仍以實收資本額 / 10 * 收盤價估算，假設每股面額 10 元。
# - 本版產業排名來源仍為 TWSE 上市公司，未納入 TPEx 上櫃公司。
# - yfinance auto_adjust=True 的 Close 為調整後價格；歷史回測成交價
#   不可直接視為可成交的當日收盤價。
# ============================================================

st.set_page_config(page_title="台股多策略自動追蹤儀表板 v2", layout="wide")

logging.basicConfig(
    filename="app_errors.log",
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
)
logger = logging.getLogger(__name__)

st.markdown(
    """
    <style>
    [data-testid="stMetricValue"] { font-size: 1.65rem !important; }
    </style>
    """,
    unsafe_allow_html=True,
)

st.title("📈 台股多策略自動追蹤儀表板")
st.caption("v2｜資料品質檢查、訊號一致性、大盤濾網與資金配置參考")

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/120.0.0.0 Safari/537.36"
    )
}
TWSE_HOST = "https://openapi.twse.com.tw"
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
    """下載並驗證 TWSE JSON API。錯誤直接拋出，避免產生假資料。"""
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

    # 先保留真正缺值，再轉字串，避免 NaN 變成字面上的 "nan"
    info_df["產業別"] = info_df["產業別"].replace(r"^\s*$", pd.NA, regex=True)
    info_df["產業別"] = info_df["產業別"].astype("string").str.strip()
    info_df["產業別"] = info_df["產業別"].replace(INDUSTRY_MAP)

    info_df["實收資本額"] = pd.to_numeric(info_df["實收資本額"], errors="coerce")
    price_df["ClosingPrice"] = pd.to_numeric(
        price_df["ClosingPrice"].astype(str).str.replace(",", "", regex=False),
        errors="coerce",
    )

    merged = info_df.merge(
        price_df,
        left_on="公司代號",
        right_on="Code",
        how="inner",
        validate="one_to_one",
    )

    merged = merged.dropna(
        subset=["公司代號", "公司簡稱", "產業別", "實收資本額", "ClosingPrice"]
    )
    merged = merged[(merged["實收資本額"] > 0) & (merged["ClosingPrice"] > 0)]

    excluded = ["存託憑證", "其他", "其他業", "綜合"]
    merged = merged[~merged["產業別"].isin(excluded)].copy()

    if merged.empty:
        raise ValueError("上市公司資料與行情合併後沒有可用資料")

    # 估算市值：實收資本額（元）/ 每股面額 10 元 * 股價。
    # 若公司面額非 10 元，估算會有偏差；本欄位不等同交易所官方市值。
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
    industry_order = {industry: idx for idx, industry in enumerate(top10_industries)}
    selected["產業排序"] = selected["產業別"].map(industry_order)

    top3 = (
        selected.sort_values(
            ["產業排序", "估算市值"],
            ascending=[True, False],
        )
        .groupby("產業別", sort=False)
        .head(3)
        .reset_index(drop=True)
    )

    output = top3[["公司代號", "公司簡稱", "產業別", "估算市值"]].copy()
    output["估算市值(億元)"] = output["估算市值"] / 100_000_000
    return output.drop(columns=["估算市值"]), top10_industries


def extract_close_series(downloaded, ticker):
    """相容 yfinance 單層與 MultiIndex 欄位。"""
    if downloaded is None or downloaded.empty:
        raise ValueError("行情資料為空")
    if "Close" not in downloaded.columns.get_level_values(0):
        raise ValueError("行情資料缺少 Close 欄位")

    close_data = downloaded["Close"]
    if isinstance(close_data, pd.DataFrame):
        if ticker in close_data.columns:
            close = close_data[ticker]
        elif len(close_data.columns) == 1:
            close = close_data.iloc[:, 0]
        else:
            raise ValueError(f"無法從 Close 欄位辨識 {ticker}")
    else:
        close = close_data

    close = pd.to_numeric(close, errors="coerce").dropna()
    close = close[~close.index.duplicated(keep="last")].sort_index()
    return close


@st.cache_data(ttl=60 * 60, show_spinner=False)
def analyze_stock_yf(stock_id, market_suffix="TW"):
    ticker = f"{stock_id}.{market_suffix}"
    try:
        downloaded = yf.download(
            ticker,
            period="3y",
            interval="1d",
            auto_adjust=True,
            progress=False,
            threads=False,
        )
        close = extract_close_series(downloaded, ticker)

        if len(close) < 220:
            raise ValueError(f"有效收盤資料不足 220 筆（目前 {len(close)} 筆）")

        calc = pd.DataFrame({"close": close})
        calc["MA20"] = calc["close"].rolling(20, min_periods=20).mean()
        calc["MA50"] = calc["close"].rolling(50, min_periods=50).mean()
        calc["MA200"] = calc["close"].rolling(200, min_periods=200).mean()
        calc = calc.dropna(subset=["MA20", "MA50", "MA200"])

        if len(calc) < 3:
            raise ValueError("均線計算後有效資料不足")

        today = calc.iloc[-1]
        yesterday = calc.iloc[-2]
        day_before = calc.iloc[-3]

        close_val = float(today["close"])
        ma20_val = float(today["MA20"])
        ma50_val = float(today["MA50"])
        ma200_val = float(today["MA200"])
        prev_close = float(yesterday["close"])
        prev_ma20 = float(yesterday["MA20"])
        prev_ma50 = float(yesterday["MA50"])
        prev_ma200 = float(yesterday["MA200"])
        prev2_close = float(day_before["close"])
        prev2_ma50 = float(day_before["MA50"])

        if min(ma20_val, ma50_val, ma200_val) <= 0:
            raise ValueError("均線出現非正值，無法計算")

        latest_timestamp = pd.Timestamp(calc.index[-1])
        latest_date = latest_timestamp.date()
        data_age_days = (taipei_today() - latest_date).days
        data_is_stale = data_age_days > 4

        # 進場要求收盤同時站上 MA50、MA200，且 MA50 > MA200、MA20 上升。
        # 此設計避免同日同時出現進場與「收盤跌破 MA50」的矛盾訊號。
        entry_today = (
            close_val > ma50_val
            and close_val > ma200_val
            and ma50_val > ma200_val
            and ma20_val > prev_ma20
        )
        entry_yesterday = (
            prev_close > prev_ma50
            and prev_close > prev_ma200
            and prev_ma50 > prev_ma200
            and prev_ma20 > float(day_before["MA20"])
        )

        # 單日跌破是警戒；連續兩個交易日收盤低於 MA50 才確認離場。
        exit_warning_today = close_val < ma50_val
        exit_confirmed_today = (
            close_val < ma50_val and prev_close < prev_ma50
        )
        exit_confirmed_yesterday = (
            prev_close < prev_ma50 and prev2_close < prev2_ma50
        )

        is_new_entry = entry_today and not entry_yesterday
        is_new_exit = exit_confirmed_today and not exit_confirmed_yesterday

        if data_is_stale:
            overall_status = "⚪ 資料可能過期"
        elif is_new_exit:
            overall_status = "🚨 今日確認離場"
        elif exit_confirmed_today:
            overall_status = "🔴 連續兩日跌破 MA50"
        elif exit_warning_today:
            overall_status = "🟠 MA50 跌破警戒"
        elif is_new_entry:
            overall_status = "🔥 今日新轉強"
        elif entry_today:
            overall_status = "🟢 多頭架構符合"
        else:
            overall_status = "🟡 區間觀察"

        return {
            "日期": latest_date.strftime("%Y-%m-%d"),
            "資料距今天數": data_age_days,
            "資料過期": data_is_stale,
            "狀態總覽": overall_status,
            "還原收盤": round(close_val, 2),
            "距離 MA50 (%)": round((close_val - ma50_val) / ma50_val * 100, 2),
            "MA20": round(ma20_val, 2),
            "MA50": round(ma50_val, 2),
            "MA200": round(ma200_val, 2),
            "MA20趨勢": "上升 📈" if ma20_val > prev_ma20 else "下彎/持平 📉",
            "進場訊號": "🔥 新轉強" if is_new_entry else ("✅ 符合" if entry_today else "—"),
            "離場訊號": (
                "🚨 新確認離場" if is_new_exit
                else ("🔴 連續兩日跌破" if exit_confirmed_today
                      else ("🟠 單日跌破警戒" if exit_warning_today else "—"))
            ),
            "_is_entry": bool(entry_today),
            "_is_exit_warning": bool(exit_warning_today),
            "_is_exit_confirmed": bool(exit_confirmed_today),
            "_is_new_entry": bool(is_new_entry),
            "_is_new_exit": bool(is_new_exit),
            "_is_alert": bool(is_new_entry or is_new_exit),
        }
    except Exception as exc:
        logger.exception("股票 %s 分析失敗：%s", ticker, exc)
        return {"_error": f"{ticker}: {exc}"}


# ----------------------- 側邊欄：交易紀錄登載 -----------------------
if "trade_records" not in st.session_state:
    st.session_state.trade_records = pd.DataFrame(
        columns=["日期", "買入/賣出", "股票代號", "股票名稱", "成交價格", "成交股數", "成交金額"]
    )

with st.sidebar:
    st.header("交易紀錄登載")
    st.caption("輸入實際成交資訊；送出後會記錄在「策略二：交易紀錄」。")

    with st.form("trade_entry_form", clear_on_submit=True):
        trade_date = st.date_input("成交日期", value=taipei_today())
        trade_action = st.selectbox("交易類型", ["買入", "賣出"])
        trade_symbol = st.text_input("股票代號", placeholder="例如：2330")
        trade_name = st.text_input("股票名稱（選填）", placeholder="例如：台積電")
        trade_price = st.number_input("成交價格（元）", min_value=0.0, value=0.0, step=0.5)
        trade_shares = st.number_input("成交股數", min_value=1, value=1, step=1)
        submit_trade = st.form_submit_button("新增交易紀錄", use_container_width=True)

    if submit_trade:
        symbol = trade_symbol.strip().upper()
        if not symbol:
            st.error("請輸入股票代號。")
        elif trade_price <= 0:
            st.error("成交價格必須大於 0。")
        else:
            new_record = {
                "日期": pd.Timestamp(trade_date).strftime("%Y-%m-%d"),
                "買入/賣出": trade_action,
                "股票代號": symbol,
                "股票名稱": trade_name.strip(),
                "成交價格": float(trade_price),
                "成交股數": int(trade_shares),
                "成交金額": round(float(trade_price) * int(trade_shares), 2),
            }
            st.session_state.trade_records = pd.concat(
                [st.session_state.trade_records, pd.DataFrame([new_record])],
                ignore_index=True,
            )
            st.success(f"已新增 {symbol} {trade_action}紀錄。")

    market_filter_enabled = st.checkbox("啟用 0050 大盤進場濾網", value=True)


strategy_tab1, strategy_tab2 = st.tabs(
    ["📊 策略一：日線長均線順勢（前 10 大產業龍頭）", "➕ 策略二：新策略預留分頁"]
)

with strategy_tab1:
    st.caption(
        "進場：收盤 > MA50、收盤 > MA200、MA50 > MA200、MA20 上升｜"
        "單日跌破 MA50：警戒｜連續兩日跌破 MA50：確認離場"
    )

    st.subheader("1️⃣ 大盤多空濾網：元大台灣 50（0050）")
    market_result = analyze_stock_yf("0050", "TW")
    market_allow_entry = False
    market_status = "無法判斷"

    if market_result and "_error" not in market_result:
        m1, m2, m3 = st.columns(3)
        m1.metric("最新行情日期", market_result["日期"])
        m2.metric("0050 調整後收盤", f'{market_result["還原收盤"]:.2f}')
        m3.metric("距離 MA50", f'{market_result["距離 MA50 (%)"]:+.2f}%')

        m4, m5, m6 = st.columns(3)
        m4.metric("MA20", f'{market_result["MA20"]:.2f}', market_result["MA20趨勢"], delta_color="off")
        m5.metric("MA50", f'{market_result["MA50"]:.2f}')
        m6.metric("MA200", f'{market_result["MA200"]:.2f}')

        market_allow_entry = (
            market_result["_is_entry"]
            or (
                market_result["還原收盤"] > market_result["MA50"]
                and market_result["還原收盤"] > market_result["MA200"]
                and market_result["MA50"] > market_result["MA200"]
            )
        ) and not market_result["資料過期"]

        if market_result["資料過期"]:
            market_status = "資料過期，暫停新增部位"
            st.error(f'0050 資料日期為 {market_result["日期"]}，距今天 {market_result["資料距今天數"]} 天；大盤濾網暫停放行。')
        elif market_allow_entry:
            market_status = "允許新增部位"
            st.success("🟢 0050 位於 MA50、MA200 之上，且 MA50 高於 MA200：大盤濾網放行。")
        else:
            market_status = "大盤警戒，暫停新增部位"
            st.warning("🟠 0050 未符合大盤濾網：個股技術訊號仍會列出，但不列入可新增部位清單。")
    else:
        error = market_result.get("_error", "未知錯誤") if market_result else "無回傳資料"
        st.error(f"0050 資料取得或分析失敗：{error}。大盤濾網不放行。")

    st.divider()
    st.subheader("2️⃣ 台股前 10 大產業 × 各產業權值前 3 大")

    if st.button("🔄 立即重新掃描最新數據", key="refresh_s1"):
        st.cache_data.clear()
        st.rerun()

    try:
        with st.spinner("正在取得上市公司資料與行情，並計算均線..."):
            top3_list, top10_industries = get_top10_industries_top3_stocks()

        st.info(f"📊 **上市公司總市值估算前 10 大產業：**{'、'.join(top10_industries)}")
        st.caption(
            "注意：產業市值使用實收資本額推估，假設每股面額 10 元；"
            "目前只涵蓋 TWSE 上市公司，未納入 TPEx 上櫃公司。"
        )

        results = []
        failures = []
        progress = st.progress(0.0)
        total = len(top3_list)

        for index, row in top3_list.reset_index(drop=True).iterrows():
            data = analyze_stock_yf(row["公司代號"], "TW")
            if data and "_error" not in data:
                results.append({
                    "產業別": row["產業別"],
                    "代號": row["公司代號"],
                    "名稱": row["公司簡稱"],
                    "估算市值(億元)": row["估算市值(億元)"],
                    **data,
                })
            else:
                failures.append(
                    data.get("_error", f'{row["公司代號"]} {row["公司簡稱"]}: 無資料')
                    if data else f'{row["公司代號"]} {row["公司簡稱"]}: 無資料'
                )
            progress.progress((index + 1) / max(total, 1))
        progress.empty()

        result_df = pd.DataFrame(results)

        if failures:
            with st.expander(f"查看分析失敗標的（{len(failures)} 檔）"):
                for failure in failures:
                    st.write(f"- {failure}")

        if result_df.empty:
            st.error("目前沒有成功取得可分析的個股資料，請檢查網路、Yahoo Finance 或 API 狀態。")
        else:
            stale_count = int(result_df["資料過期"].sum())
            if stale_count:
                st.warning(f"有 {stale_count} 檔個股行情可能過期；過期資料不應作為當日交易依據。")

            technical_entries = result_df[result_df["_is_entry"] & ~result_df["資料過期"]].copy()
            if market_filter_enabled and not market_allow_entry:
                actionable_entries = technical_entries.iloc[0:0].copy()
            else:
                actionable_entries = technical_entries.copy()

            exit_warning_df = result_df[result_df["_is_exit_warning"]].copy()
            exit_confirmed_df = result_df[result_df["_is_exit_confirmed"]].copy()
            alert_df = result_df[result_df["_is_alert"] & ~result_df["資料過期"]].copy()

            st.subheader("3️⃣ 今日策略結果")
            k1, k2, k3, k4 = st.columns(4)
            k1.metric("成功分析", f'{len(result_df)} / {len(top3_list)}')
            k2.metric("個股技術進場訊號", len(technical_entries))
            k3.metric("可新增部位標的", len(actionable_entries))
            k4.metric("確認離場標的", len(exit_confirmed_df))

            if market_filter_enabled:
                st.write(f"**大盤濾網：{market_status}**")
            else:
                st.write("**大盤濾網：已由使用者關閉；個股訊號不受 0050 限制。**")

            tab_entry, tab_action, tab_warning, tab_exit, tab_alert, tab_all = st.tabs(
                [
                    "📈 個股技術進場",
                    "🟢 大盤濾網後可新增",
                    "🟠 MA50 跌破警戒",
                    "🚨 確認離場",
                    "✨ 新訊號異動",
                    "📋 全部標的",
                ]
            )

            entry_cols = [
                "產業別", "代號", "名稱", "進場訊號", "還原收盤",
                "距離 MA50 (%)", "MA20", "MA50", "MA200", "日期",
            ]
            with tab_entry:
                st.write(f"符合個股技術條件：**{len(technical_entries)} 檔**")
                st.dataframe(
                    technical_entries[entry_cols],
                    use_container_width=True,
                    hide_index=True,
                )

            with tab_action:
                st.write(f"通過大盤濾網且符合個股條件：**{len(actionable_entries)} 檔**")
                if actionable_entries.empty:
                    st.info("目前沒有可新增部位標的。")
                else:
                    display = actionable_entries[entry_cols].copy()
                    st.dataframe(display, use_container_width=True, hide_index=True)

            with tab_warning:
                st.write(f"單日收盤跌破 MA50，列為警戒：**{len(exit_warning_df)} 檔**")
                st.dataframe(
                    exit_warning_df[
                        ["產業別", "代號", "名稱", "狀態總覽", "還原收盤", "MA50", "日期"]
                    ],
                    use_container_width=True,
                    hide_index=True,
                )

            with tab_exit:
                st.write(f"連續兩個交易日收盤低於 MA50：**{len(exit_confirmed_df)} 檔**")
                st.dataframe(
                    exit_confirmed_df[
                        ["產業別", "代號", "名稱", "離場訊號", "還原收盤", "MA50", "日期"]
                    ],
                    use_container_width=True,
                    hide_index=True,
                )

            with tab_alert:
                st.write("新轉強或新確認離場訊號（非過期資料）：")
                st.dataframe(
                    alert_df[
                        ["產業別", "代號", "名稱", "狀態總覽", "還原收盤", "距離 MA50 (%)", "日期"]
                    ],
                    use_container_width=True,
                    hide_index=True,
                )

            with tab_all:
                all_cols = [
                    "產業別", "代號", "名稱", "估算市值(億元)", "狀態總覽",
                    "還原收盤", "距離 MA50 (%)", "MA20", "MA50", "MA200",
                    "MA20趨勢", "日期", "資料距今天數",
                ]
                st.dataframe(
                    result_df[all_cols].sort_values(["產業別", "估算市值(億元)"], ascending=[True, False]),
                    use_container_width=True,
                    hide_index=True,
                )

    except Exception as exc:
        logger.exception("產業與個股掃描失敗：%s", exc)
        st.error(f"掃描失敗：{exc}")
        st.warning("本版不會在 API 失敗時自動套用寫死的舊名單，以免把過期名單誤認為即時選股結果。")

with strategy_tab2:
    st.subheader("交易紀錄與持倉追蹤")
    st.caption("此處彙整左側登載的買入／賣出紀錄，供後續比對策略訊號與實際交易。")

    records = st.session_state.trade_records.copy()
    if records.empty:
        st.info("目前尚無交易紀錄。請從左側輸入成交日期、交易類型、股票代號、價格與股數後新增。")
    else:
        records["日期"] = pd.to_datetime(records["日期"], errors="coerce")
        records = records.sort_values(["日期", "股票代號"], ascending=[False, True]).reset_index(drop=True)

        buy_records = records[records["買入/賣出"] == "買入"]
        sell_records = records[records["買入/賣出"] == "賣出"]
        total_buy = float(buy_records["成交金額"].sum())
        total_sell = float(sell_records["成交金額"].sum())

        metric1, metric2, metric3 = st.columns(3)
        metric1.metric("交易筆數", f"{len(records)} 筆")
        metric2.metric("累計買入金額", f"{total_buy:,.0f} 元")
        metric3.metric("累計賣出金額", f"{total_sell:,.0f} 元")

        st.markdown("**個股交易彙總**")
        summary_rows = []
        for symbol, group in records.groupby("股票代號", sort=True):
            buys = group[group["買入/賣出"] == "買入"]
            sells = group[group["買入/賣出"] == "賣出"]
            bought_shares = int(buys["成交股數"].sum())
            sold_shares = int(sells["成交股數"].sum())
            buy_amount = float(buys["成交金額"].sum())
            sell_amount = float(sells["成交金額"].sum())
            summary_rows.append({
                "股票代號": symbol,
                "股票名稱": next((x for x in group["股票名稱"].dropna().astype(str) if x), ""),
                "累計買入股數": bought_shares,
                "累計賣出股數": sold_shares,
                "買入-賣出股數": bought_shares - sold_shares,
                "買入均價": round(buy_amount / bought_shares, 2) if bought_shares else None,
                "賣出均價": round(sell_amount / sold_shares, 2) if sold_shares else None,
                "累計買入金額": round(buy_amount, 2),
                "累計賣出金額": round(sell_amount, 2),
            })
        st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)

        st.markdown("**逐筆成交紀錄**")
        display_records = records.copy()
        display_records["日期"] = display_records["日期"].dt.strftime("%Y-%m-%d")
        st.dataframe(display_records, use_container_width=True, hide_index=True)

        csv_data = display_records.to_csv(index=False).encode("utf-8-sig")
        st.download_button(
            "下載交易紀錄 CSV 備份",
            data=csv_data,
            file_name="trade_records.csv",
            mime="text/csv",
        )

        st.markdown("**刪除錯誤紀錄**")
        delete_options = [
            f"{idx + 1}. {row['日期']}｜{row['股票代號']}｜{row['買入/賣出']}｜{row['成交價格']}"
            for idx, row in display_records.iterrows()
        ]
        selected_delete = st.selectbox("選擇要刪除的紀錄", ["不刪除"] + delete_options)
        if st.button("刪除選取紀錄", disabled=(selected_delete == "不刪除")):
            delete_index = int(selected_delete.split(".", 1)[0]) - 1
            # display_records 已按日期排序；以原始資料的日期、代號、類型、價格及股數定位。
            target = display_records.iloc[delete_index]
            original = st.session_state.trade_records
            match = (
                (original["日期"] == target["日期"])
                & (original["股票代號"] == target["股票代號"])
                & (original["買入/賣出"] == target["買入/賣出"])
                & (pd.to_numeric(original["成交價格"], errors="coerce") == float(target["成交價格"]))
                & (pd.to_numeric(original["成交股數"], errors="coerce") == int(target["成交股數"]))
            )
            matched_indices = original.index[match].tolist()
            if matched_indices:
                st.session_state.trade_records = original.drop(index=matched_indices[0]).reset_index(drop=True)
                st.rerun()

    st.caption(
        "注意：目前紀錄保存在 Streamlit 工作階段記憶體中，重新啟動或重新部署後可能清空；"
        "請定期下載 CSV 備份。個股彙總僅統計買賣股數與均價，未計入手續費、證交稅，"
        "也不等同已實現損益或正式庫存帳。"
    )

st.divider()
st.caption(
    "風險提示：本工具僅提供研究與訊號整理，不會自動下單，也不保證資料即時或策略獲利。"
    "實際交易前請核對交易所公告、行情日期、成交價格與交易成本。"
)
