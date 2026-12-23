import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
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
TWSE_HOST = "https://" + "openapi." + "twse.com.tw"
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


def _download_single_close(ticker, period="3y"):
    df = yf.download(
        ticker,
        period=period,
        interval="1d",
        auto_adjust=True,
        progress=False,
        threads=False,
    )
    if df is None or df.empty or "Close" not in df:
        return pd.Series(dtype="float64")
    close_col = df["Close"]
    if isinstance(close_col, pd.DataFrame):
        close_col = close_col.iloc[:, 0]
    s = pd.to_numeric(close_col, errors="coerce").dropna()
    return s[~s.index.duplicated(keep="last")].sort_index()


@st.cache_data(ttl=15 * 60, show_spinner=False)
def download_batch_closes(tickers):
    unique_tickers = sorted(set(tickers))
    if not unique_tickers:
        return {}

    close_map = {}
    try:
        downloaded = yf.download(
            unique_tickers,
            period="3y",
            interval="1d",
            auto_adjust=True,
            progress=False,
            threads=False,
        )
        if downloaded is not None and not downloaded.empty:
            if (
                isinstance(downloaded.columns, pd.MultiIndex)
                and "Close" in downloaded.columns.get_level_values(0)
            ):
                close_df = downloaded["Close"]
                for ticker in unique_tickers:
                    if ticker in close_df.columns:
                        s = pd.to_numeric(close_df[ticker], errors="coerce").dropna()
                        close_map[ticker] = s[~s.index.duplicated(keep="last")].sort_index()
            elif "Close" in downloaded.columns and len(unique_tickers) == 1:
                s = pd.to_numeric(downloaded["Close"], errors="coerce").dropna()
                close_map[unique_tickers[0]] = s[~s.index.duplicated(keep="last")].sort_index()
    except Exception as exc:
        logger.warning("批次 yf.download 失敗，改走逐檔補抓：%s", exc)

    # 對缺漏或明顯落後的關鍵標的（特別是 0050.TW）做單檔重試
    max_seen = max((s.index[-1] for s in close_map.values() if len(s) > 0), default=None)
    for ticker in unique_tickers:
        s = close_map.get(ticker)
        need_retry = s is None or len(s) < 220
        if not need_retry and max_seen is not None and (max_seen - s.index[-1]).days >= 2:
            need_retry = ticker == "0050.TW"
        if need_retry:
            try:
                retry_s = _download_single_close(ticker, period="3y")
                if len(retry_s) > (0 if s is None else len(s)):
                    close_map[ticker] = retry_s
            except Exception as exc:
                logger.warning("單檔補抓 %s 失敗：%s", ticker, exc)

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
            float(today["close"]),
            float(today["MA20"]),
            float(today["MA50"]),
            float(today["MA200"]),
        )
        prev_close, prev_ma20, prev_ma50 = (
            float(yesterday["close"]),
            float(yesterday["MA20"]),
            float(yesterday["MA50"]),
        )
        prev2_close, prev2_ma50 = float(day_before["close"]), float(day_before["MA50"])

        if min(ma20_val, ma50_val, ma200_val) <= 0:
            raise ValueError("均線出現非正值，無法計算")

        latest_date = pd.Timestamp(calc.index[-1]).date()
        today_date = taipei_today()
        data_age_days = (today_date - latest_date).days
        bus_days_lag = (
            int(np.busday_count(latest_date.isoformat(), today_date.isoformat()))
            if latest_date < today_date
            else 0
        )
        data_is_stale = bus_days_lag > 2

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
            "工作日落後": bus_days_lag,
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
            "離場訊號": (
                "🚨 新確認離場"
                if is_new_exit
                else ("🔴 連續兩日跌破" if exit_conf else ("🟠 單日跌破警戒" if exit_warn else "—"))
            ),
            "_is_entry": bool(entry_today),
            "_is_actionable": bool(entry_today and (not is_overextended) and (not data_is_stale)),
            "_is_overextended": bool(is_overextended),
            "_is_exit_warning": bool(exit_warn),
            "_is_exit_confirmed": bool(exit_conf),
        }
    except Exception as exc:
        logger.exception("股票 %s 分析失敗：%s", ticker, exc)
        return {"_error": f"{ticker}: {exc}"}


@st.cache_data(ttl=6 * 60 * 60, show_spinner=False)
def get_stock_name_map():
    """取得全體 TWSE 上市公司 {代號: 公司簡稱} 對照字典。"""
    try:
        info_df = fetch_json_dataframe(TWSE_INFO_URL, REQUIRED_INFO, "上市公司基本資料")
        codes = info_df["公司代號"].astype(str).str.strip()
        names = info_df["公司簡稱"].astype(str).str.strip()
        return dict(zip(codes, names))
    except Exception as exc:
        logger.exception("取得股票名稱對照表失敗：%s", exc)
        return {}
