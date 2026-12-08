import os
import re
import json
import threading
import pandas as pd
from datetime import datetime

from flask import Blueprint, current_app, render_template, jsonify, request, send_file, send_from_directory, session, url_for, redirect, Response, stream_with_context
from flask_login import login_required, current_user
from app.repository.stocks.StockDTO import StockDTO
from app.repository.stocks.stocks import merge_daily_interest_stocks, get_interest_stocks, get_interest_stocks_info, \
    update_stock_list, get_stock_list, delete_delisted_stock, delist_stock, update_interest_stock_graph, \
    update_interest_stock_graph_bulk, \
    update_interest_stock_list_close, upsert_favorite_stocks, get_favorite_stocks, get_favorite_stocks_info_api, \
    get_favorite_stocks_latest, \
    update_low_stock_graph, update_interest_stock_close_correctly_list, find_stocks_by_name_prefix, \
    upsert_reserved_stocks, get_reserved_stocks, clear_reserved_stocks, \
    mark_stock_viewed, get_viewed_stocks, get_logo_urls_by_codes, get_interest_stock_dates
from app.repository.users.users import find_user_by_username
import time
from utils.toss_openapi import get_quotes
from utils.request_toss_api import request_stock_overview_with_toss_api, request_stock_info_with_toss_api, \
    request_stock_volume_and_amount, request_stock_category, get_trading_amounts
from job.batch_runner import predict_stock_graph
from config.config import settings
from auto_trading.kiwoom_api import get_holdings_and_summary, get_holdings, get_account_credentials, \
    get_current_price_and_name, get_current_prices, get_nxt_quotes, is_nxt_premarket, get_deposit, get_unfilled_orders, cancel_order, env_path, KIWOOM_ENV, VALID_ENVS, \
    get_stock_audit_info_map, get_market_index_rates, get_usd_krw_rate, is_autobuy_enabled, set_autobuy_enabled
from auto_trading.kiwoom_trailing_stop import get_trade_history, get_pnl_summary, get_asset_based_pnl, manual_buy, manual_sell, manual_cancel_order, \
    manual_cancel_all_orders, order_accepted, _held_business_days as _legacy_business_days
from auto_trading import kiwoom_trailing_stop as legacy_exit
from auto_trading import kiwoom_v8_strategy as v8_strategy
from auto_trading import kiwoom_v8_exit
from auto_trading.kiwoom_v8_exit import _business_days as _v8_business_days

stock = Blueprint('stocks', __name__)


def _is_guest():
    return hasattr(current_user, 'username') and current_user.username == settings['GUEST_USERNAME']




@stock.route("/predict-stocks/<stock>", methods=['POST'], endpoint='predict-kospi')
@login_required
def predict_stocks(stock):
    predict_stock_graph(stock)
    if stock == 'kospi':
        stock_name = '코스피'
    if stock == 'nasdaq':
        stock_name = '나스닥'
    return {"status": "success", "message": stock_name+" 예측 시작!!"}

kospi_progress = {
    "percent": 0.0,
    "count": 0,
    "total_count": 0,
    "ticker": "",
    "stock_name": "",
    "done": False
}
nasdaq_progress = {
    "percent": 0.0,
    "count": 0,
    "total_count": 0,
    "ticker": "",
    "stock_name": "",
    "done": False
}

@stock.route("/progress/<stock>")
@login_required
def get_progress(stock):
    if stock == 'kospi':
        return jsonify(kospi_progress)
    if stock == 'nasdaq':
        return jsonify(nasdaq_progress)


@stock.route("/progress-update/<stock>", methods=["POST"])
def update_progress(stock):
    data = request.json
    if stock == 'kospi':
        kospi_progress["percent"] = data.get("percent", 0)
        kospi_progress["count"] = data.get("count", 0)
        kospi_progress["total_count"] = data.get("total_count", 0)
        kospi_progress["ticker"] = data.get("ticker", "")
        kospi_progress["stock_name"] = data.get("stock_name", "")
        kospi_progress["done"] = data.get("done", False)
        return jsonify(kospi_progress)
    if stock == 'nasdaq':
        nasdaq_progress["percent"] = data["percent"]
        nasdaq_progress["done"] = data.get("done", False)
        nasdaq_progress["count"] = data.get("count", 0)
        nasdaq_progress["total_count"] = data.get("total_count", 0)
        nasdaq_progress["ticker"] = data.get("ticker", "")
        nasdaq_progress["stock_name"] = data.get("stock_name", "")
        return jsonify(nasdaq_progress)

@stock.route("/interest/insert", methods=["POST"])
def upsert_interesting_stocks():
    s = StockDTO.from_json(request.json)
    if not s.target:
        s.target = 'interest'

    update_interest_stock_list_close([(s.current_price, None, s.logo_image_url, s.stock_code)])
    result = merge_daily_interest_stocks(s)
    return {"status": "success", "result": result}, 200


@stock.route("/interest/correct/list", methods=["POST"])
def update_interest_stock_close_correct_list():
    data = request.json or {}
    items = data.get("items") or []

    if not isinstance(items, list):
        return {"status": "fail", "message": "items must be list"}, 400

    stocks = [
        StockDTO.from_json(item)
        for item in items
        if item.get("stock_code") and item.get("last_close") and item.get("created_at")
    ]

    result = update_interest_stock_close_correctly_list(stocks)
    return {
        "status": "success",
        "request_count": len(items),
        "update_target_count": len(stocks),
        "result": result
    }, 200


@stock.route("/interest/graph", methods=["POST"])
def update_interesting_stocks_graph():
    result = update_interest_stock_graph(StockDTO.from_json(request.json))
    return {"status": "success", "result": result}, 200

# 2026-09-01: job/5_generate_interest_stocks_graph.py가 종목마다 이 엔드포인트를 개별로
# 호출해(10분 스케줄 x 종목 수, 실측 3분간 304회) waitress 큐 깊이가 33까지 치솟았다.
# 한 번에 여러 건을 받아 트랜잭션 하나로 처리하는 벌크 버전 — 호출부도 같이 고쳤다.
@stock.route("/interest/graph/bulk", methods=["POST"])
def update_interesting_stocks_graph_bulk():
    items = (request.json or {}).get("items") or []
    updated = update_interest_stock_graph_bulk(items)
    return {"status": "success", "updated": updated}, 200

@stock.route("/low/graph", methods=["POST"])
def update_low_stocks_graph():
    result = update_low_stock_graph(StockDTO.from_json(request.json))
    return {"status": "success", "result": result}, 200

# 1_periodically_update_today_interest_stocks.py 에서 호출하여 가격을 주기적으로 갱신하기 위함
@stock.route("/interest/data/today", methods=["POST"])
def get_interesting_stocks():
    data = request.json
    date = data.get("date")
    target = data.get("target") or 'interest'
    try:
        stocks = get_interest_stocks(date, date, "normal", target_value=target)
    except ValueError as e:
        # 2026-12-02: 지원하지 않는 target(예: 'interestv2' 오타)은 서버 오류가 아니라 잘못된 요청이다 — 500 대신 400
        return {"status": "error", "message": str(e)}, 400
    return stocks

@stock.route("/interest/data/fire", methods=["POST"])
def get_interesting_stocks_info():
    data = request.json
    date = data.get("date")
    endDate = data.get("endDate", datetime.today())
    target_value = data.get("target") or 'interest'
    try:
        stocks = get_interest_stocks_info(date, endDate, target_value=target_value)
    except ValueError as e:   # 지원하지 않는 target — 서버 오류가 아니라 잘못된 요청(400)
        return {"status": "error", "message": str(e)}, 400
    return _attach_live_change_rate(stocks)

@stock.route("/interest/data/dates", methods=["GET"])
@login_required
def get_interest_data_dates():
    """실시간(kind=today)·저점매수(kind=low, rule) 탭에 데이터가 있는 날짜(YYYYMMDD) 목록, 오름차순 —
    달력 옆 ◀ ▶ 버튼이 데이터 있는 이전/다음 날짜로 건너뛰는 데 쓴다(2026-11-29)."""
    kind = request.args.get('kind') or 'today'
    if kind == 'low':
        return jsonify(get_interest_stock_dates("low", rule=request.args.get('rule') or None))
    if kind == 'today':
        return jsonify(get_interest_stock_dates("normal", target_value='interest'))
    return jsonify({"error": f"지원하지 않는 kind: {kind}"}), 400

@stock.route("/interest/data/low", methods=["POST"])
def get_low_stocks():
    data = request.json
    date = data.get("date")
    endDate = data.get("endDate") or date
    rule = data.get("rule") or None
    stocks = get_interest_stocks(date, endDate, "low", rule=rule)
    return stocks


# 예측종목(LightGBM, job/multi_kor_stocks_lgbm.py·multi_us_stocks_lgbm.py 결과) — DB가 아니라
# app/image.py의 LGBM_DIR_MAP(F:\lgbm_stocks, F:\lgbm_stocks_us)에 쌓인 파일명에서 직접 파싱한다.
_LGBM_FILENAME_RE = re.compile(r'^(\d{8}) \[\s*([-+]?\d+\.\d+)%\s*\]\s*(.+?)\s*\[([^\[\]]+)\]\.\w+$')


def _parse_lgbm_filename(filename):
    m = _LGBM_FILENAME_RE.match(filename)
    if not m:
        return None
    date_str, proba_str, stock_name, ticker = m.groups()
    return {
        "date": f"{date_str[0:4]}-{date_str[4:6]}-{date_str[6:8]}",
        "date_raw": date_str,
        "stock_name": stock_name,
        "stock_code": ticker,
        "proba": float(proba_str),
        "graph_file": filename,
    }


# 신호 당일 가격/목표가(10%+ 목표) 등은 파일명에 안 넣고 같은 이름의 .json 사이드카로 둔다
# (job/multi_kor_stocks_lgbm.py 등 참고). 사이드카가 없는(예전에 만들어진) 파일은 그냥 빠진다.
def _read_lgbm_sidecar(directory, filename):
    json_path = os.path.join(directory, os.path.splitext(filename)[0] + ".json")
    if not os.path.isfile(json_path):
        return {}
    try:
        with open(json_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


# "현재가"는 신호 당일 가격(사이드카, 고정값)과 달리 조회 시점마다 바뀌어야 하므로 사이드카에
# 저장해두지 않고, AutoSales.py가 매일 갱신하는 종목별 pickle(OHLCV 히스토리)의 마지막 종가를
# 그때그때 읽는다.
_LGBM_PICKLE_DIR_MAP = {
    "kr": r"C:\my-project\AutoSales.py\data\pickle",
    "us": r"C:\my-project\AutoSales.py\data\pickle_us",
    # [2026-09-21] 트랙 B(관찰 목록)도 종목은 국장이라 같은 pkl을 쓴다.
    # 없으면 현재가/신호일 거래대금이 비어 보인다(app/image.py의 LGBM_DIR_MAP 주석 참고).
    "kr_watch": r"C:\my-project\AutoSales.py\data\pickle",
}


def _get_latest_close_price(market, ticker):
    pickle_dir = _LGBM_PICKLE_DIR_MAP.get(market)
    if not pickle_dir:
        return None
    path = os.path.join(pickle_dir, f"{ticker}.pkl")
    if not os.path.isfile(path):
        return None
    try:
        df = pd.read_pickle(path)
        if df.empty:
            return None
        col_c = "종가" if "종가" in df.columns else ("Close" if "Close" in df.columns else None)
        if col_c is None:
            return None
        # 최신 행이 데이터 수집 실패로 시가/고가/저가/종가만 전부 0으로 남는 경우가 있다
        # (2026-08-31 확인: pickle_us 전 종목의 2026-08-28 행이 거래량은 있는데 OHLC가 전부 0 —
        # AutoSales.py 쪽 수집 이슈로 보이나 원인 조사는 별개 — 여기서는 마지막으로 종가가
        # 0도 NaN도 아닌 유효한 행을 뒤에서부터 찾아 "0.00" 오표시를 막는다).
        closes = pd.to_numeric(df[col_c], errors="coerce")
        valid = closes[(closes.notna()) & (closes != 0)]
        if valid.empty:
            return None
        return float(valid.iloc[-1])
    except Exception as e:
        print(f"[stock] pkl 현재가 조회 실패 ({market}/{ticker}): {e}")
        return None


# 신호 당일 거래대금(종가 × 거래량)은 신호 시점엔 알 수 없어서(그날 장중엔 아직 미확정) 예측
# 잡이 사이드카에 저장해두지 않는다 — 그래서 현재가와 마찬가지로 pkl에서 그때그때 계산한다.
# 현재가와 달리 "그날"이 고정값이라 매번 신호일(date_raw)의 그 행을 찾아야 한다.
def _get_signal_day_trading_value(market, ticker, date_raw):
    pickle_dir = _LGBM_PICKLE_DIR_MAP.get(market)
    if not pickle_dir or not date_raw:
        return None
    path = os.path.join(pickle_dir, f"{ticker}.pkl")
    if not os.path.isfile(path):
        return None
    try:
        df = pd.read_pickle(path)
        if df.empty:
            return None
        col_c = "종가" if "종가" in df.columns else ("Close" if "Close" in df.columns else None)
        col_v = "거래량" if "거래량" in df.columns else ("Volume" if "Volume" in df.columns else None)
        if col_c is None or col_v is None:
            return None
        ts = pd.Timestamp(date_raw)
        if ts not in df.index:
            return None
        close = pd.to_numeric(df.loc[ts, col_c], errors="coerce")
        volume = pd.to_numeric(df.loc[ts, col_v], errors="coerce")
        if pd.isna(close) or pd.isna(volume):
            return None
        return float(close) * float(volume)
    except Exception as e:
        print(f"[stock] pkl 신호일 거래대금 조회 실패 ({market}/{ticker}/{date_raw}): {e}")
        return None


@stock.route("/interest/data/predict", methods=["POST"])
def get_predict_stocks_data():
    from app.image import LGBM_DIR_MAP  # 순환 import 방지를 위해 함수 안에서 지연 import

    data = request.json or {}
    market = (data.get("market") or "kr").lower()
    directory = LGBM_DIR_MAP.get(market)
    if directory is None or not os.path.isdir(directory):
        return jsonify([])

    rows = []
    for filename in os.listdir(directory):
        if filename.lower().endswith(".json"):
            continue  # 사이드카 자체는 목록에서 제외
        if not os.path.isfile(os.path.join(directory, filename)):
            continue
        parsed = _parse_lgbm_filename(filename)
        if not parsed:
            continue
        parsed["market"] = market
        sidecar = _read_lgbm_sidecar(directory, filename)
        parsed["signal_price"] = sidecar.get("current_price")   # 신호 당일(예측일) 종가 — 고정값
        parsed["target_price"] = sidecar.get("target_price")    # 신호가 * (1+threshold_pct/100)
        parsed["threshold_pct"] = sidecar.get("threshold_pct")
        # [2026-09-21] "alert"(매수신호) / "watch"(관찰목록 — 매매신호 아님). 사이드카가 없거나
        # 이 필드가 생기기 전에 만들어진 파일은 None이며, 화면은 alert로 취급한다.
        parsed["track"] = sidecar.get("track")
        parsed["latest_price"] = _get_latest_close_price(market, parsed["stock_code"])  # 오늘 실제 종가
        parsed["signal_trading_value"] = _get_signal_day_trading_value(market, parsed["stock_code"], parsed["date_raw"])
        rows.append(parsed)

    # 날짜 내림차순(최신 먼저), 같은 날짜 안에서는 확률 내림차순
    rows.sort(key=lambda r: (r["date_raw"], r["proba"]), reverse=True)
    return jsonify(rows)


# 2026-12-02: 추천종목 탭 'AI 추천 종목' 표 — 국장 LGBM 매수 신호(트랙 A, F:\lgbm_stocks) 중 기준일에
# 아직 보유 기간(신호일 다음 거래일부터 horizon=10거래일) 안에 있는 종목. 관찰 목록(트랙 B)은 매수 신호가
# 아니라서 넣지 않는다. 가격은 정규장 종가 — 9/14 이후 pkl 종가는 20:00 애프터마켓 마지막 체결가라서
# (AutoSales.py utils.PRESERVE_COLS 주석). 1순위 kr_regular_session.csv의 reg_close, 2순위 종가 × 정규장종가비율,
# 둘 다 없는 날(오늘 장중 등)은 pkl 종가 그대로.
# 목표 도달은 모델 라벨과 같이 '종가가 신호가 × (1+목표%) 이상인 날이 있었나'로 본다(고가 아님).
_KR_REG_SESSION_CSV = r"C:\my-project\AutoSales.py\data\kr_regular_session.csv"
_kr_reg_close_cache = {"mtime": None, "map": {}}


def _kr_reg_close_map():
    """(종목코드, 날짜) → 정규장 종가. job/backfill_kr_official_close.py가 키움 분봉으로 채우는 캐시.
    pkl의 정규장종가비율은 백필 뒤에 pkl 종가가 다시 수집되면 어긋난다(078350 2026-12-01: 정규장 21,500,
    백필 때 종가 22,100 → 비율 0.9729, 이후 종가 22,000으로 재수집 → 22,000 × 0.9729 = 21,403).
    그래서 이 캐시 값을 먼저 쓰고, 없는 날만 비율로 계산한다. 파일이 바뀔 때만 다시 읽는다."""
    try:
        mtime = os.path.getmtime(_KR_REG_SESSION_CSV)
    except OSError:
        return {}
    if _kr_reg_close_cache["mtime"] != mtime:
        try:
            df = pd.read_csv(_KR_REG_SESSION_CSV, usecols=["code", "date", "reg_close"], dtype={"code": str})
            df = df[pd.to_numeric(df["reg_close"], errors="coerce") > 0]
            _kr_reg_close_cache["map"] = {(c, pd.Timestamp(d)): float(v)
                                          for c, d, v in zip(df["code"], df["date"], df["reg_close"])}
            _kr_reg_close_cache["mtime"] = mtime
        except Exception as e:
            print(f"[stock] 정규장 종가 캐시 읽기 실패: {e}")
            return _kr_reg_close_cache["map"]
    return _kr_reg_close_cache["map"]


def _lgbm_active_signal_row(directory, filename, parsed, ref_ts, pkl_cache, reg_map):
    side = _read_lgbm_sidecar(directory, filename)
    horizon = int(side.get("horizon") or 10)
    target_pct = side.get("threshold_pct")
    code = parsed["stock_code"]
    if code not in pkl_cache:
        path = os.path.join(_LGBM_PICKLE_DIR_MAP["kr"], f"{code}.pkl")
        try:
            pkl_cache[code] = pd.read_pickle(path) if os.path.isfile(path) else None
        except Exception as e:
            print(f"[stock] AI 추천 종목 pkl 읽기 실패 ({code}): {e}")
            pkl_cache[code] = None
    df = pkl_cache[code]
    if df is None or df.empty or "종가" not in df.columns:
        return None
    close = pd.to_numeric(df["종가"], errors="coerce")
    close = close[~close.index.duplicated(keep="last")]
    if "정규장종가비율" in df.columns and not df.index.has_duplicates:
        # 비율이 부동소수라 원 단위가 어긋난다(19450.0 × 0.99… = 19449.99…) — 반올림
        close = (close * pd.to_numeric(df["정규장종가비율"], errors="coerce").fillna(1.0)).round(0)
    reg = pd.Series({ts: reg_map.get((code, ts)) for ts in close.index}, dtype=float)
    close = reg.where(reg.notna(), close)   # 캐시 값 우선(위 _kr_reg_close_map 주석)
    close = close[(close.notna()) & (close > 0)]
    sig_ts = pd.Timestamp(parsed["date_raw"])
    after = close[(close.index > sig_ts) & (close.index <= ref_ts)]
    elapsed = len(after)
    if elapsed > horizon:
        return None   # 보유 기간이 끝난 신호
    signal_price = float(close.loc[sig_ts]) if sig_ts in close.index else side.get("current_price")
    upto = close[close.index <= ref_ts]
    current_price = float(upto.iloc[-1]) if len(upto) else None
    row = dict(parsed)
    row.update({
        "signal_price": signal_price,
        "current_price": current_price,
        "current_date": upto.index[-1].strftime("%Y-%m-%d") if len(upto) else None,
        "target_pct": target_pct,
        "target_price": signal_price * (1 + target_pct / 100) if signal_price and target_pct is not None else None,
        "elapsed": elapsed,
        "horizon": horizon,
        "ret_pct": (current_price / signal_price - 1) * 100 if signal_price and current_price else None,
        "max_ret_pct": (float(after.max()) / signal_price - 1) * 100 if signal_price and elapsed else None,
        "hit_date": None,
    })
    if signal_price and target_pct is not None and elapsed:
        hit = after[after >= signal_price * (1 + target_pct / 100)]
        if len(hit):
            row["hit_date"] = hit.index[0].strftime("%Y-%m-%d")
    return row


# 2026-12-02: 추천종목 탭 지수 바 — 과거 날짜를 보고 있을 때 그날의 코스피/코스닥/원달러 종가·등락률.
# 키움엔 일별 지수/환율 조회 쓰임이 없어 네이버 모바일 증권 일별 시세 API를 쓴다(구 finance.naver.com 일별 페이지는 410로 종료됨).
# 한 번 받은 날짜는 변하지 않으므로(장 마감 후) 과거 날짜는 길게 캐시한다. 오늘은 이 엔드포인트를 쓰지 않는다.
_MKT_HIST_URLS = {
    'kospi': 'https://m.stock.naver.com/api/index/KOSPI/price?pageSize=60&page={page}',
    'kosdaq': 'https://m.stock.naver.com/api/index/KOSDAQ/price?pageSize=60&page={page}',
    'usdkrw': 'https://api.stock.naver.com/marketindex/exchange/FX_USDKRW/prices?pageSize=60&page={page}',
}
_MKT_HIST_CACHE = {}          # (key, 'YYYY-MM-DD') -> {'price','rate'}  — 못 찾은 날짜(휴장)는 None
_MKT_HIST_LOCK = threading.Lock()


def _mkt_hist_lookup(key, date_iso):
    """key 시리즈에서 date_iso 이하 가장 가까운 거래일의 종가/등락률(비율). 페이지는 최신순이라 필요한 만큼만 넘긴다."""
    import requests as _rq
    ck = (key, date_iso)
    with _MKT_HIST_LOCK:
        if ck in _MKT_HIST_CACHE:
            return _MKT_HIST_CACHE[ck]
    num = lambda s: float(str(s).replace(',', ''))
    found = None
    for page in range(1, 9):   # 60개 x 8 = 약 2년치까지
        rows = _rq.get(_MKT_HIST_URLS[key].format(page=page), headers={'User-Agent': 'Mozilla/5.0'}, timeout=6).json()
        if not rows:
            break
        for r in rows:   # 최신순
            if r.get('localTradedAt') and r['localTradedAt'] <= date_iso:
                found = {'date': r['localTradedAt'], 'price': num(r['closePrice']),
                         'rate': num(r['fluctuationsRatio']) / 100.0}
                break
        if found:
            break
    with _MKT_HIST_LOCK:
        _MKT_HIST_CACHE[ck] = found
    return found


@stock.route("/interest/data/market-index-history", methods=["GET"])
@login_required
def get_market_index_history():
    """date(YYYYMMDD) 기준 코스피/코스닥/원달러 종가·등락률. 휴장일이면 그 이전 마지막 거래일 값(응답의 date로 알 수 있음)."""
    d = (request.args.get('date') or '').strip()
    if not re.fullmatch(r'\d{8}', d):
        return {"status": "error", "message": "date(YYYYMMDD) 필요"}, 400
    date_iso = f"{d[:4]}-{d[4:6]}-{d[6:]}"
    out = {}
    for key in ('kospi', 'kosdaq', 'usdkrw'):
        try:
            out[key] = _mkt_hist_lookup(key, date_iso)
        except Exception as e:   # 표시용 부가 정보 — 한 종류가 실패해도 나머지는 준다
            print(f"[stock] 지수 이력 조회 실패 ({key}, {date_iso}): {e}")
            out[key] = None
    return jsonify({"date": date_iso, **out})


@stock.route("/interest/data/predict/active", methods=["GET"])
@login_required
def get_predict_active_kr():
    """date(YYYYMMDD, 비우면 오늘) 기준 보유 기간 안의 국장 AI 매수 신호. 신호일 최신순 → 확률순."""
    from app.image import LGBM_DIR_MAP  # 순환 import 방지를 위해 함수 안에서 지연 import
    date_str = (request.args.get("date") or datetime.now().strftime("%Y%m%d")).replace("-", "")
    ref_ts = pd.Timestamp(date_str)
    directory = LGBM_DIR_MAP.get("kr")
    if not directory or not os.path.isdir(directory):
        return jsonify({"date": date_str, "rows": []})
    # 보유 10거래일 + 연휴 여유. 이보다 오래된 파일은 pkl을 읽기 전에 거른다.
    oldest = (ref_ts - pd.Timedelta(days=30)).strftime("%Y%m%d")
    rows, pkl_cache, reg_map = [], {}, _kr_reg_close_map()
    for filename in os.listdir(directory):
        if filename.lower().endswith(".json"):
            continue
        parsed = _parse_lgbm_filename(filename)
        if not parsed or not (oldest <= parsed["date_raw"] <= date_str):
            continue
        row = _lgbm_active_signal_row(directory, filename, parsed, ref_ts, pkl_cache, reg_map)
        if row:
            rows.append(row)
    rows.sort(key=lambda r: (r["date_raw"], r["proba"]), reverse=True)
    return jsonify({"date": date_str, "rows": rows})


@stock.route("/interest/data/picks", methods=["GET", "POST"])
@login_required
def get_interest_stock_picks_data():
    """관심종목 추천(규칙기반 점수/라벨, 점수 임계값 통과 시 최대 10개 가변). 평일 09:30~20:30
    5분마다 job/interest_stock_picks.py가 생성해둔 결과를 그대로 읽어서 반환 — 이 요청에서
    직접 계산하지 않는다(비용 있는 조회라 스케줄 잡에서만 생성).

    date(YYYYMMDD 또는 YYYY-MM-DD, GET 쿼리스트링 또는 POST JSON body): 비우면 지금까지의
    최신 결과(latest.json), 넘기면 그 날짜에 생성된 것 중 마지막 결과를 반환한다
    (2026-09-21 날짜 검색 추가 — load_picks_for_date 참고)."""
    # 2026-11-29: 그날 15:20 이후엔 15:20 회차를 확정 목록으로, 이후 변경분은 after_close로(load_display_picks).
    from job.interest_stock_picks import load_latest_picks, load_display_picks  # 순환 import 방지를 위해 함수 안에서 지연 import
    date_str = request.args.get('date')
    if not date_str and request.method == 'POST':
        date_str = (request.get_json(silent=True) or {}).get('date')
    if not date_str:
        today = datetime.now().strftime('%Y%m%d')
        today_result = load_display_picks(today)
        if today_result is not None:
            return jsonify(today_result)
    if date_str:
        date_str = date_str.replace('-', '')
        result = load_display_picks(date_str)
        if result is None:
            return jsonify({"generated_at": None, "picks": [], "disclaimer": None, "date": date_str})
        return jsonify(result)
    result = load_latest_picks()
    if result is None:
        return jsonify({"generated_at": None, "picks": [], "disclaimer": None})
    return jsonify(result)

@stock.route("/interest/data/picks/dates", methods=["GET"])
@login_required
def get_interest_stock_picks_dates():
    """추천 결과 파일이 있는 날짜(YYYYMMDD) 목록, 오름차순 — 달력 옆 ◀ ▶ 버튼이 데이터 있는
    이전/다음 영업일로 건너뛰는 데 쓴다(2026-11-29)."""
    from job.interest_stock_picks import list_picks_dates  # 순환 import 방지를 위해 함수 안에서 지연 import
    return jsonify(list_picks_dates())


_LOGO_HOST = "static.toss.im"
_LOGO_PX = 28        # 엑셀 셀에 들어갈 로고 한 변(px)
_LOGO_ROW_PT = 36    # 로고가 들어가는 행 높이(pt) — 2줄짜리 종목명 칸도 이 높이에 맞는다


def _fetch_logo_png(url):
    """토스 로고를 받아 _LOGO_PX 정사각 PNG 바이트로 만든다. 실패하거나 허용 호스트가 아니면 None."""
    import io
    from urllib.parse import urlparse
    import requests
    from PIL import Image as PILImage

    try:
        u = urlparse(url)
        if u.scheme != "https" or u.hostname != _LOGO_HOST:
            return None
        res = requests.get(url, timeout=4, allow_redirects=False)
        if res.status_code != 200 or len(res.content) > 300_000:
            return None
        img = PILImage.open(io.BytesIO(res.content)).convert("RGBA").resize((_LOGO_PX, _LOGO_PX))
        out = io.BytesIO()
        img.save(out, format="PNG")
        return out.getvalue()
    except Exception:
        return None


def _embed_logo_images(ws, icons):
    import io
    from concurrent.futures import ThreadPoolExecutor
    from openpyxl.drawing.image import Image as XlImage
    from openpyxl.drawing.spreadsheet_drawing import OneCellAnchor, AnchorMarker
    from openpyxl.drawing.xdr import XDRPositiveSize2D
    from openpyxl.utils.units import pixels_to_EMU

    urls = [u for u in dict.fromkeys(i for i in icons if isinstance(i, str) and i)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        fetched = dict(zip(urls, pool.map(_fetch_logo_png, urls)))

    off = pixels_to_EMU(int((_LOGO_ROW_PT * 96 / 72 - _LOGO_PX) / 2))   # 행 안에서 세로 가운데
    for i, url in enumerate(icons):
        png = fetched.get(url) if isinstance(url, str) else None
        if not png:
            continue
        img = XlImage(io.BytesIO(png))
        img.anchor = OneCellAnchor(
            _from=AnchorMarker(col=0, row=i + 1, colOff=pixels_to_EMU(6), rowOff=off),
            ext=XDRPositiveSize2D(pixels_to_EMU(_LOGO_PX), pixels_to_EMU(_LOGO_PX)))
        ws.add_image(img)
        ws.row_dimensions[i + 2].height = _LOGO_ROW_PT


@stock.route("/interest/picks/export", methods=["POST"])
@login_required
def export_interest_picks_excel():
    """추천종목 표를 화면에 보이는 그대로 .xlsx로 내려준다. 화면(정렬·실시간 현재가 포함)이 곧
    원본이라 서버가 다시 계산하지 않고, 클라이언트가 보낸 headers/rows 텍스트를 시트로 옮긴다."""
    import io
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    body = request.get_json(silent=True) or {}
    headers = body.get("headers")
    rows = body.get("rows")
    if not isinstance(headers, list) or not isinstance(rows, list) or not headers or len(rows) > 500:
        return {"status": "error", "message": "invalid table data"}, 400

    def clean(v):
        return "" if v is None else str(v)[:2000]

    wb = Workbook()
    ws = wb.active
    ws.title = "추천종목"
    ws.append([clean(h) for h in headers])
    for r in rows:
        if not isinstance(r, list):
            return {"status": "error", "message": "invalid row"}, 400
        ws.append([clean(c) for c in r[:len(headers)]])

    for row in ws.iter_rows():
        for cell in row:
            cell.data_type = "s"   # '='로 시작하는 텍스트가 수식으로 해석되지 않게 문자열로 고정

    # tones[i][j] = 'pos'(상승, 빨강) / 'neg'(하락, 파랑) — 웹 표(.ms-positive/.ms-negative)와 같은 색.
    tone_colors = {"pos": "D32F2F", "neg": "1565C0"}
    tones = body.get("tones")
    if isinstance(tones, list):
        for i, trow in enumerate(tones[:len(rows)]):
            for j, tone in enumerate(trow[:len(headers)] if isinstance(trow, list) else []):
                if tone in tone_colors:
                    ws.cell(row=i + 2, column=j + 1).font = Font(color=tone_colors[tone])

    # links[i][j] = i번째 행 j번째 칸에 걸 URL(없으면 빈 문자열). http(s)만 허용한다.
    links = body.get("links")
    if isinstance(links, list):
        for i, urls in enumerate(links[:len(rows)]):
            for j, url in enumerate(urls[:len(headers)] if isinstance(urls, list) else []):
                if isinstance(url, str) and url.startswith(("http://", "https://")) and len(url) <= 2000:
                    cell = ws.cell(row=i + 2, column=j + 1)
                    cell.hyperlink = url
                    cell.font = Font(color="0563C1", underline="single")

    head_fill = PatternFill("solid", fgColor="F2F2F2")
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = head_fill
        cell.alignment = Alignment(horizontal="center", vertical="center")
    for row in ws.iter_rows(min_row=2):
        for cell in row:
            cell.alignment = Alignment(vertical="top", wrap_text=True)
    for i in range(1, len(headers) + 1):
        longest = max((max((len(line) for line in str(c.value or "").split("\n")), default=0)
                       for c in ws[get_column_letter(i)]), default=8)
        ws.column_dimensions[get_column_letter(i)].width = min(max(longest * 1.6, 10), 70)
    ws.freeze_panes = "A2"

    # 첫 컬럼('마크')에 종목 로고 이미지를 심는다. icons[i] = i번째 행 로고 URL.
    # 서버가 외부 URL을 받아오므로 토스 로고 서버(https://static.toss.im)만 허용한다(SSRF 방지).
    icons = body.get("icons")
    if isinstance(icons, list) and headers[0] == "마크":
        _embed_logo_images(ws, icons[:len(rows)])
        ws.column_dimensions["A"].width = 7

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    name = re.sub(r'[\\/:*?"<>|]', "_", str(body.get("filename") or "추천종목"))[:80]
    return send_file(buf, as_attachment=True, download_name=f"{name}.xlsx",
                     mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@stock.route("/interest/view", methods=["GET"])
@login_required
def get_view_of_interesting_stocks():
    # 2026-11-29: 달력 기본값을 '마지막 정규장 날짜'로 — 화면이 공휴일을 건너뛸 수 있게 KRX 휴장일을 넘긴다
    from auto_trading.kiwoom_api import KRX_HOLIDAYS
    krx_holidays = sorted(d.strftime('%Y%m%d') for d in KRX_HOLIDAYS)
    return render_template("interesting_stocks.html", version=int(time.time()), krx_holidays=krx_holidays)


@stock.route("/scheduler/info", methods=["GET"])
@login_required
def get_scheduler_info():
    """관심종목 화면 '스케줄러' 탭(2026-11-29): 주식 관련 잡의 실행 시각·하는 일·영향 파일, pkl 구조.
    서버 내부 경로가 들어 있어 게스트에겐 막는다. 내용은 job/scheduler_catalog.py 참고.
    2026-12-03 '하루 흐름' 시각화 추가하며 공통 응답(app/response.py)으로 이전: data.item = 카탈로그 전체."""
    from app.response import item, fail
    if _is_guest():
        return fail("권한 없음", 403)
    try:
        from job.scheduler_catalog import build_scheduler_info
        return item(build_scheduler_info())
    except Exception as e:
        print(f'[scheduler/info] {e}')
        return fail(str(e), 500)


@stock.route("/update", methods=["POST"])
def update_stocks():
    stocks = [StockDTO.from_json(d) for d in request.json]
    try:
        update_stock_list(stocks)
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500
    return {"status": "success", "result": "200"}, 200

# 주식 종목 리스트 갱신 후 상장폐지된 종목 flag 수정
@stock.route("/delisted-stock", methods=["POST"])
def delete_delisted_stock_stocks():
    try:
        delete_delisted_stock()
    except Exception as e:
        # 오류 발생시 JSON 반환
        return {
            "status": "error",
            "message": str(e)
        }, 500

    return {"status": "success", "result": "200"}, 200


# 2026-12-02: 0_periodically_fetch_stock_data가 '정상 거래 중이던 종목의 시세가 2거래일 이상 끊김'을 상장폐지로 간주해 호출한다.
# /delisted-stock과 같은 방식(로그인 없이 배치에서 호출)이라 국장(kor) 6자리 종목코드만 받는다.
@stock.route("/delist-stock", methods=["POST"])
def delist_stock_route():
    code = str((request.get_json(silent=True) or {}).get("stock_code") or "").strip()
    if not re.fullmatch(r"\d{6}", code):
        return {"status": "error", "message": "stock_code(6자리) 필요"}, 400
    try:
        n = delist_stock(code)
    except Exception as e:
        return {"status": "error", "message": str(e)}, 500
    print(f"[stock] 상장폐지 간주 제거: {code} ({n}행)")
    return {"status": "success", "updated": n}, 200


@stock.route("/<nation>", methods=["GET"])
def get_stocks(nation):
    return get_stock_list(nation)

# 관심종목 화면 폴링용 시세 (2026-10-30, 공식 Open API) — {codes:[...]} -> {code: {name, price, amount}}
# 비공식 /info·/amount(productCode 기반)를 대체한다. 한 번에 최대 200종목.
@stock.route("/quotes", methods=["POST"])
def get_stock_quotes():
    codes = (request.json or {}).get('codes') or []
    codes = [c for c in dict.fromkeys(str(c) for c in codes) if re.fullmatch(r"[0-9A-Za-z.\-]{1,10}", c)][:200]
    if not codes:
        return jsonify({})
    try:
        return jsonify(get_quotes(codes))
    except Exception as e:
        current_app.logger.error(f"[TOSS OPENAPI] quotes 실패: {e}")
        return jsonify({"error": "TOSS_OPENAPI_ERROR"}), 502


# 종목명 검색 > productCode (비공식 API — 2026-10-30부터 막혀 있음, 프런트는 /quotes를 쓴다)
@stock.route("/info", methods=["POST"])
def get_realtime_price():
    data = request.json
    stock_name = data.get('stock_name') or ""

    result = request_stock_info_with_toss_api(stock_name)

    # 에러 형식이면 status code 같이 내려주기
    if isinstance(result, dict) and not result.get("success", True):
        return jsonify(result), 502  # Bad Gateway or 503 등

    return jsonify(result)

# 요약 정보
@stock.route("/overview", methods=["POST"])
def get_stock_overview():
    data = request.json
    product_code = data.get('product_code') or ""
    result = request_stock_overview_with_toss_api(product_code)

    if not result.get("success", False):
        return jsonify(result), 502

    return jsonify(result["data"])

# 시총 가져오기
@stock.route("/amount", methods=["POST"])
def get_stock_amount():
    data = request.json
    product_code = data.get('product_code') or ""
    return request_stock_volume_and_amount(product_code)

# 회사 정보 가져오기
@stock.route("/company", methods=["POST"])
def get_stock_company_info():
    data = request.json
    company_code = data.get('company_code') or ""
    return request_stock_category(company_code)


@stock.route("/favorite", methods=["POST"])
@login_required
def upsert_favorite_stock():
    s = StockDTO.from_json(request.json)
    s.user_id = find_user_by_username(session["_user_id"]).id
    row_id, flag = upsert_favorite_stocks(s)
    # flag는 토글이 반영된 뒤의 서버 실제 값 — 클라이언트는 자기가 추측한 상태 대신 이 값으로 그린다.
    return {"status": "success", "result": row_id, "flag": bool(flag)}, 200


@stock.route("/favorite", methods=["GET"])
@login_required
def fetch_favorite_stocks():
    fetch_user = find_user_by_username(session["_user_id"])
    stocks = get_favorite_stocks(fetch_user.id)
    return jsonify(stocks)

@stock.route("/interest/data/favorite", methods=["POST"])
@login_required
def get_favorite_stocks_data():
    # 즐겨찾기는 기간 집계가 아니라 종목별 최신 스냅샷 1건만 보여준다 (실시간 탭과 동일한 형태).
    fetch_user = find_user_by_username(session["_user_id"])
    user_id = fetch_user.id if fetch_user is not None else None

    stocks = get_favorite_stocks_latest(user_id)
    return _attach_live_change_rate(stocks)

@stock.route("/interest/data/favorite/heart", methods=["POST"])
@login_required
def get_favorite_heart_stocks_data():
    data = request.json
    date = data.get("date")
    endDate = data.get("endDate")

    fetch_user = find_user_by_username(session["_user_id"])
    if fetch_user is not None:
        user_id = fetch_user.id
    else:
        user_id = None

    stocks = get_interest_stocks_info(date, endDate, user_id)
    return _attach_live_change_rate(stocks)

@stock.route("/reserved", methods=["POST"])
@login_required
def upsert_reserved_stock():
    """자동매수 대상 토글 (favorite와 동일하게 flag를 뒤집는 upsert)."""
    s = StockDTO.from_json(request.json)
    s.user_id = find_user_by_username(session["_user_id"]).id
    row_id, flag = upsert_reserved_stocks(s)
    return {"status": "success", "result": row_id, "flag": bool(flag)}, 200


@stock.route("/reserved", methods=["GET"])
@login_required
def fetch_reserved_stocks():
    fetch_user = find_user_by_username(session["_user_id"])
    stocks = get_reserved_stocks(fetch_user.id)
    return jsonify(stocks)


@stock.route("/reserved/clear-all", methods=["POST"])
@login_required
def clear_all_reserved_stocks():
    """자동매수 대상 전체를 flag=false로 일괄 해제."""
    fetch_user = find_user_by_username(session["_user_id"])
    count = clear_reserved_stocks(fetch_user.id)
    return {"status": "success", "cleared": count}, 200


@stock.route("/viewed", methods=["POST"])
@login_required
def upsert_viewed_stock():
    """카드를 한 번이라도 확인(클릭)했음을 기록. 토글이 아니라 항상 True로 upsert."""
    s = StockDTO.from_json(request.json)
    s.user_id = find_user_by_username(session["_user_id"]).id
    row_id = mark_stock_viewed(s)
    return {"status": "success", "result": row_id}, 200


@stock.route("/viewed", methods=["GET"])
@login_required
def fetch_viewed_stocks():
    fetch_user = find_user_by_username(session["_user_id"])
    stocks = get_viewed_stocks(fetch_user.id)
    return jsonify(stocks)


@stock.route("/interest/data/reserved", methods=["POST"])
@login_required
def get_reserved_stocks_data():
    data = request.json
    date = data.get("date")
    endDate = data.get("endDate")

    fetch_user = find_user_by_username(session["_user_id"])
    user_id = fetch_user.id if fetch_user is not None else None

    stocks = get_interest_stocks_info(date, endDate, user_id, source='reserved')
    return _attach_live_change_rate(stocks)


@stock.route("/interest/data/favorite/schedule", methods=["POST"])
def get_favorite_stocks_data_schedule():
    data = request.json
    # date = data.get("date")

    stocks = get_favorite_stocks_info_api(None)
    return stocks


# ── 키움 대시보드 (내 계좌 탭) ────────────────────────────────────────────────
# 2026-08-20: 모의/실전을 화면에서 골라 볼 수 있게 env 파라미터를 받는다.
# 스케줄러(자동매매)는 여전히 .env의 KIWOOM_ENV 하나만 쓴다 — 여기서 바꾸는 건 조회/수동주문 대상뿐이다.


def _req_env(from_json: bool = False):
    """요청에서 kiwoom 환경을 읽어 검증. 값이 없으면 None(=프로세스 기본값)을 반환한다.

    ⚠️ 매수/매도에도 이 값이 쓰인다. 화면에 모의 계좌를 띄운 채 실전으로 주문이 나가면 안 되므로
       프런트는 조회와 주문에 **같은 env**를 보내야 한다.
    """
    raw = ((request.get_json(silent=True) or {}).get("env") if from_json
           else request.args.get("env"))
    raw = (raw or "").strip().lower()
    if not raw:
        return None
    if raw not in VALID_ENVS:
        raise ValueError(f"env는 {'/'.join(VALID_ENVS)} 중 하나여야 합니다: {raw!r}")
    return raw


# ── 대시보드 조회 공유 캐시 (2026-10-09) ─────────────────────────────────────
# '내 계좌' 화면은 브라우저마다 3초(장외 60초)마다 holdings/orders를 부르고, 그때마다 캐시 없는
# 키움 호출(kt00018·ka10075·kt00001·ka10075)이 4건씩 나간다. 브라우저 수에 비례해 늘어나는데,
# kiwoom_api의 레이트리밋은 실전/모의 구분 없는 프로세스 전역 예산이라 모의 화면을 여러 개 띄워도
# 실전 v8_exit/트레일링 청산 호출이 그 대기열 뒤로 밀린다. 같은 env 결과를 TTL 동안 공유하고
# 만료 시엔 한 스레드만 조회하게 해서(나머지는 그 결과를 기다려 씀) 브라우저 수와 무관하게
# 호출량을 브라우저 1개 수준으로 고정한다. TTL을 새로고침 주기(3초)보다 짧게 둬서 화면이 1개면
# 지금과 똑같이 매번 새로 받는다. 주문/취소 직후엔 _dash_cache_invalidate()로 바로 비운다.
# ⚠️ 대시보드 전용이다 — 매매 로직(kiwoom_api 함수 직접 호출)에는 캐시가 끼지 않는다.
_DASH_CACHE_TTL = 2.0
_DASH_CACHE = {}           # (name, env) -> (ts, value)
_DASH_CACHE_LOCKS = {}     # (name, env) -> Lock (조회 single-flight)
_DASH_CACHE_GUARD = threading.Lock()


def _dash_key(name, env):
    return (name, env or KIWOOM_ENV)


def _dash_cached(name, env, fetch):
    key = _dash_key(name, env)
    with _DASH_CACHE_GUARD:
        hit = _DASH_CACHE.get(key)
        if hit and time.time() - hit[0] < _DASH_CACHE_TTL:
            return hit[1]
        lock = _DASH_CACHE_LOCKS.setdefault(key, threading.Lock())
    with lock:
        with _DASH_CACHE_GUARD:   # 기다리는 동안 다른 스레드가 받아왔으면 그걸 쓴다
            hit = _DASH_CACHE.get(key)
            if hit and time.time() - hit[0] < _DASH_CACHE_TTL:
                return hit[1]
        value = fetch()           # 예외는 캐시하지 않고 그대로 올린다
        with _DASH_CACHE_GUARD:
            _DASH_CACHE[key] = (time.time(), value)
        return value


def _dash_cache_invalidate(env):
    env_key = env or KIWOOM_ENV
    with _DASH_CACHE_GUARD:
        for key in [k for k in _DASH_CACHE if k[1] == env_key]:
            del _DASH_CACHE[key]


@stock.route("/kiwoom/envs", methods=["GET"])
@login_required
def get_kiwoom_envs():
    """선택 가능한 계좌 환경과, 스케줄러가 실제로 돌고 있는 기본 환경."""
    return jsonify({
        "envs": list(VALID_ENVS),
        "default": KIWOOM_ENV,          # .env의 KIWOOM_ENV — 자동매매가 붙어 있는 계좌
        "labels": {"real": "실전", "mock": "모의"},
    })


@stock.route("/kiwoom/lookup-code", methods=["GET"])
@login_required
def get_kiwoom_lookup_code():
    name = (request.args.get("name") or "").strip()
    if not name:
        return jsonify({"matches": []})
    try:
        matches = find_stocks_by_name_prefix(name)
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500
    return jsonify({"matches": matches})


@stock.route("/kiwoom/price", methods=["GET"])
@login_required
def get_kiwoom_price():
    stk_cd = (request.args.get("stk_cd") or "").strip()
    if not stk_cd:
        return {"status": "error", "message": "stk_cd is required"}, 400
    try:
        env = _req_env()
        price, stk_nm = get_current_price_and_name(stk_cd, env=env)
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500
    return jsonify({"stk_cd": stk_cd, "stk_nm": stk_nm, "price": price})


@stock.route("/kiwoom/prices", methods=["GET"])
@login_required
def get_kiwoom_prices():
    """여러 종목 현재가를 키움 ka10095 한 번으로 조회(최대 200개 — 100개씩 묶어 호출). stk_cd=a,b,c"""
    codes = [c.strip() for c in (request.args.get("stk_cd") or "").split(",") if c.strip()]
    if not codes:
        return {"status": "error", "message": "stk_cd is required"}, 400
    if len(codes) > 200:
        return {"status": "error", "message": "too many codes (max 200)"}, 400
    try:
        prices = get_current_prices(codes, env=_req_env())
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500
    return jsonify({"prices": prices})


def _load_v8_positions(env):
    """kiwoom_v8_exit.py 의 포지션 상태(entry/atr/peak/trail_armed/tp_done)를 읽는다.

    kiwoom_v8_exit.STATE_PATH 는 그 모듈이 import될 때의 프로세스 KIWOOM_ENV로 고정돼 있어
    (v8_strategy._load_state_for_env() 와 같은 이유, kiwoom_v8_strategy.py:736-742 주석 참고)
    대시보드(Flask)에서 env 파라미터로 실전/모의를 오갈 때 그대로 쓰면 계좌가 섞인다.
    경로를 env_path()로 매번 다시 계산해서 우회한다. 조회 전용 — 실매매 로직은 안 건드림.
    """
    path = env_path(os.path.join(os.path.dirname(kiwoom_v8_exit.__file__),
                                  'kiwoom_v8_positions.json'), env)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f'v8 포지션 상태 로드 실패: {e}')
        return {}


def _v8_holding_state(pos, cur_price):
    """보유종목 카드에 붙일 v8 청산상태 요약. pos 는 kiwoom_v8_positions.json 의 종목별 값.

    2026-08-28: 손절/익절까지 남은 폭은 뺐다 — ATR 손절은 이 종목군(급등 후 진입) 특성상
    3×ATR이 고점에서 30%+ 떨어진 곳에 걸려 실측상 한 번도 발동한 적이 없고(로그 0건 확인),
    익절까지는 대부분 음수로만 나와 오히려 헷갈렸다. 지금 실제로 값이 바뀌는 트레일링
    무장상태와 익절 '완료' 여부만 남긴다.
    """
    entry = float(pos.get('entry') or 0)
    peak = float(pos.get('peak') or 0)
    cur = float(cur_price or 0)
    if entry <= 0 or peak <= 0 or cur <= 0:
        return None
    return {
        'type': 'v8',
        'hold_days': _v8_business_days(pos.get('entry_date', '')),
        'max_hold_days': kiwoom_v8_exit.MAX_HOLD_DAYS,
        'peak': peak,                                      # 고점 가격(원) — 2026-09-10 UI에 값 노출 요청
        'pullback_from_peak': cur / peak - 1.0,           # 현재가가 고점 대비 몇 % 아래인지(음수)
        'trail_pct': kiwoom_v8_exit.TRAIL_PCT,             # 트레일링 트리거 폭(예: 0.05 = -5%)
        'trail_armed': bool(pos.get('trail_armed', True)),
        'tp_done': bool(pos.get('tp_done', False)),
    }


def _load_legacy_positions(env):
    """kiwoom_trailing_stop.py 의 레거시 청산 상태(kiwoom_trailing_state.json) — 모의(fire)
    전량, 실전은 v8이 안 산 잔존 종목만 여기 해당한다. v8과 같은 이유로 env별 경로 재계산."""
    path = env_path(os.path.join(os.path.dirname(legacy_exit.__file__),
                                  'kiwoom_trailing_state.json'), env)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f'레거시 청산 상태 로드 실패: {e}')
        return {}


def _live_gap_empty_reason():
    """실시간gap 후보가 비어있는 이유. kiwoom_v8_strategy.run_v8_screen()이 15:55 스크리닝
    직후 오늘자 후보 캐시(state['day'])를 지우므로(다음 장 시작 때 다시 채움), 장 마감~다음
    개장 사이엔 항상 비어있다 — '표시할 데이터가 없어요' 같은 무의미한 문구 대신 정확한
    이유를 보여주기 위해 실제 장 시간 기준으로 판단한다(2026-09-07)."""
    now = datetime.now()
    if now.weekday() >= 5:
        return '주말이라 휴장이에요. 다음 거래일 09:00 이후 갱신됩니다.'
    if now.time() < v8_strategy.KRX_OPEN:
        return '아직 장 시작 전이에요. 09:00 이후 갱신됩니다.'
    if not v8_strategy.is_market_open():
        return '오늘 장이 마감됐어요. 다음 거래일 09:00 이후 갱신됩니다.'
    return '오늘자 후보가 없어요.'


def _live_gap_cache_path(env):
    """실시간gap 순위 서버 캐시 경로. 조회가 8~9초(종목당 API 1회)라 한 기기에서 새로고침한
    결과를 다른 기기도 볼 수 있게 서버에 저장한다(2026-09-07, 예전엔 sessionStorage라
    브라우저별로 갇혀 있었음)."""
    return env_path(os.path.join(os.path.dirname(kiwoom_v8_exit.__file__),
                                  'kiwoom_v8_live_gap_cache.json'), env)


def _save_live_gap_cache(env, ranking):
    try:
        with open(_live_gap_cache_path(env), 'w', encoding='utf-8') as f:
            json.dump({'ranking': ranking, 'ts': datetime.now().isoformat()}, f, ensure_ascii=False)
    except Exception as e:
        print(f'실시간gap 캐시 저장 실패: {e}')


def _load_live_gap_cache(env):
    path = _live_gap_cache_path(env)
    if not os.path.exists(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception as e:
        print(f'실시간gap 캐시 로드 실패: {e}')
        return None


def _legacy_holding_state(pos, avg_price, cur_price, env=None):
    """보유종목 카드에 붙일 레거시(fire/구 트레일링) 청산상태 요약. 2026-08-28 추가 —
    모의투자는 v8이 아니라 이 엔진을 쓰므로 v8 배지가 못 뜨던 걸 보완한다.
    TRAILING_ENABLED=False라 트레일링/목표가는 표시할 게 없다(둘 다 비활성) — 실제로
    동작 중인 손절(-6%, 60/90초 재확인)과 보유상한만 보여준다.

    max_hold_days는 legacy_exit.MAX_HOLD_DAYS(이 Flask 프로세스의 KIWOOM_ENV 기준 고정값)가
    아니라 max_hold_days_for(env)로 다시 계산한다 — 안 그러면 실전 프로세스에서 모의 계좌를
    조회할 때도 실전 값(15)이 떠서 실제 청산 기준(모의는 5)과 배지가 어긋난다."""
    avg = float(avg_price or 0)
    cur = float(cur_price or 0)
    if avg <= 0 or cur <= 0 or pos.get('exited'):
        return None
    rate = cur / avg - 1.0
    peak_rate = pos.get('peak_rate')
    was_armed = peak_rate is not None and peak_rate >= legacy_exit.TRAIL_ACTIVATE_RATE
    # 2026-11-14: 손절선도 env별(모의 -20% / 실전 -6%) — max_hold_days_for와 같은 이유로 env 기준 재계산
    stop_level = legacy_exit.ARMED_GIVEBACK_STOP if was_armed else legacy_exit.stop_loss_rate_for(env)
    stop_px = avg * (1.0 + stop_level)
    return {
        'type': 'legacy',
        'hold_days': _legacy_business_days(pos.get('entry_date')),
        'max_hold_days': legacy_exit.max_hold_days_for(env),
        'stop_margin': (cur / stop_px - 1.0) if stop_px > 0 else None,  # 0 이하면 손절권
        'stop_level': stop_level,
        'watching': pos.get('stop_watch_since') is not None,  # 손절선 재확인 대기 중
    }


def _audit_badge(stk_cd, audit_map):
    """투자경고/관리종목 등 배지 표시용 — '정상'이거나 없으면 None(=배지 안 보임).
    2026-09-02, get_stock_audit_info_map() 참고."""
    audit = audit_map.get(stk_cd)
    return audit if audit and audit != '정상' else None


def _day_change_rate_from_pkl(stk_cd):
    """당일 등락률 = pkl 마지막 두 종가의 비율 - 1. kt00018의 pred_close_pric은 실측상
    cur_prc와 항상 같은 값이 와서(키움 쪽 결함으로 보임, 2026-08-28 확인) 못 쓴다.

    "오늘 날짜" 기준으로 전일종가를 찾는 대신(prev_close_of), pkl의 **마지막 두 행을
    그대로** 쓴다 — 이러면 장중엔 자동으로 '오늘(진행중) vs 어제'가 되고, 장마감 후부터
    다음 거래일 pkl이 갱신되기 전까지는 자동으로 '방금 마감된 세션 vs 그 전날'이 유지된다
    (다른 증권사 앱들이 마감 후에도 그날 등락률을 계속 보여주는 것과 같은 동작 — 시간으로
    구분선을 긋지 않고 '데이터가 실제로 갱신됐는가'로 자연히 구분된다).

    2026-11-29: 분모를 '직전 행 종가'에서 '기준가'(직전 행의 정규장 종가)로 바꿨다. KRX 애프터마켓
    (2026-09-14~) 이후 pkl 종가는 20:00 마지막 체결가라, 마지막 두 종가를 그대로 나누면 20:00 가격끼리
    비교가 된다(241710 11/27: 122,400 / 134,000 = -8.66%). 기준가 = 종가 × 정규장종가비율
    (AutoSales 2_finding이 그날 행을 쓰고 random-player 20:40 job이 비율을 채운다) → 122,400 / 128,000 = -4.38%.
    비율이 없는 행(9/14 이전 등)은 종가 = 정규장 종가라 1.0으로 본다."""
    try:
        if not stk_cd:
            return None
        path = os.path.join(v8_strategy.PKL_DIR, stk_cd + '.pkl')
        if not os.path.exists(path):
            return None
        df = pd.read_pickle(path)
        if not isinstance(df, pd.DataFrame) or len(df) < 2 or '종가' not in df.columns:
            return None
        df = df[~df.index.duplicated(keep='last')].sort_index()
        close = pd.to_numeric(df['종가'], errors='coerce')
        ratio = (pd.to_numeric(df['정규장종가비율'], errors='coerce').fillna(1.0)
                 if '정규장종가비율' in df.columns else pd.Series(1.0, index=df.index))
        cur = float(close.iloc[-1])
        base = float(close.iloc[-2]) * float(ratio.iloc[-2])
        return cur / base - 1.0 if base > 0 and cur > 0 else None
    except Exception:
        return None


def _attach_live_change_rate(rows):
    """관심종목류 카드의 '(금일 등락률)' 표시용. today_price_change_pct는 그 종목의 마지막
    신호 시점 값이라(신호가 며칠 전이면 며칠 전 값), 항상 실시간인 current_close와 나란히
    보여주면 '오늘도 그만큼 올랐다'는 착각을 준다(2026-09-03, 457190에서 실제로 발견 —
    8/31 마지막 신호 +5.9%가 9/2 -9.2%인 날에도 그대로 표시됨). _day_change_rate_from_pkl과
    동일한 방식(pkl 마지막 두 종가)으로 진짜 '오늘' 등락률을 별도 필드로 얹는다."""
    for r in rows or []:
        try:
            r['today_change_rate_live'] = _day_change_rate_from_pkl(r.get('stock_code'))
        except Exception:
            r['today_change_rate_live'] = None
    return rows


@stock.route("/kiwoom/holdings", methods=["GET"])
@login_required
def get_kiwoom_holdings():
    try:
        env = _req_env()
    except ValueError as e:
        return {"status": "error", "message": str(e)}, 400
    acnt_no, acnt_pwd = get_account_credentials(env)
    if not (acnt_no and acnt_pwd):
        return {"status": "error",
                "message": f"계좌 정보가 설정되지 않음 (env={env or KIWOOM_ENV})"}, 500
    try:
        payload = _dash_cached('holdings', env, lambda: _build_holdings_payload(env, acnt_no, acnt_pwd))
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500
    return jsonify(payload)


def _build_holdings_payload(env, acnt_no, acnt_pwd):
    """/kiwoom/holdings 응답 본문. 예외는 그대로 올린다(라우트가 500으로 변환, 캐시 안 됨)."""
    holdings, summary = get_holdings_and_summary(acnt_no, acnt_pwd, env)
    # 2026-11-27: 08:00~09:00 은 kt00018(KRX)이 전일종가에 고정돼 NXT 프리마켓 가격과 어긋난다
    # (241710: 화면 128,000 / 실제 131,000). 이 시간대엔 NXT 시세(_NX)로 현재가·손익·등락률을 덮어쓴다 —
    # 표시 전용(청산 로직은 별도 경로). 요약(총평가·총자산)은 KRX 기준 그대로라 행 합계와 다를 수 있다.
    # 조회 실패 시 KRX 값을 그대로 둔다.
    if holdings and is_nxt_premarket():
        try:
            nxt = _dash_cached('nxt_quotes', env,
                               lambda: get_nxt_quotes([h['stk_cd'] for h in holdings if h.get('stk_cd')], env=env))
        except Exception as e:
            print(f'[WARN] NXT 시세 조회 실패 — KRX 값 유지: {e}')
            nxt = {}
        for h in holdings:
            q = nxt.get(h.get('stk_cd'))
            if not q:
                continue
            h['cur_price_krx'] = h['cur_price']
            h['cur_price'] = q['cur']
            h['profit_rate'] = q['cur'] / h['avg_price'] - 1.0 if h['avg_price'] > 0 else h['profit_rate']
            h['pnl'] = (q['cur'] - h['avg_price']) * h['qty']   # 수수료·세금 미반영(추정)
            h['day_change_rate'] = q['rate']
            h['price_src'] = 'NXT'
    # 청산상태(보유일/트리거까지 남은 정도) — v8이 산 종목은 v8 규칙, 그 외(모의 fire 전량 +
    # 실전에서 v8이 안 산 잔존 종목)는 레거시 트레일링 엔진 규칙을 쓴다(2026-08-28, 모의투자엔
    # 이게 전부라 이걸 안 붙이면 청산상태 칸이 항상 비어 있었다). 둘 다 상태 파일에 없으면 None.
    v8pos = _load_v8_positions(env)
    legacy_pos = _load_legacy_positions(env)
    # 종목 아이콘용 로고 — stocks 테이블에 있으면 그걸 쓰고, 없으면 프론트에서
    # 토스 증권 아이콘(https://static.toss.im/png-icons/securities/icn-sec-fill-{code}.png)으로
    # 폴백한다(2026-08-28). DB 조회 1건으로 일괄 처리.
    logo_urls = get_logo_urls_by_codes([h.get('stk_cd') for h in holdings if h.get('stk_cd')])
    # 투자경고/관리종목/거래정지 등 배지 표시용 (2026-09-02, ka10099 실측 — 실계좌
    # 011090/057540 관리종목, 모의계좌 417840 투자주의로 확인됨). '정상'이면 표시 안 함.
    audit_map = get_stock_audit_info_map(env)
    # 오늘 거래대금 (2026-09-07) — kt00018엔 없는 값이라 토스 캔들 API에서 따로 받아온다.
    # 60초 캐시라 실패해도(get()이 빈 dict 반환) 화면은 그대로 '-'로 표시될 뿐 안 죽는다.
    trde_amt_map = get_trading_amounts(
        [h.get('stk_cd') for h in holdings if h.get('stk_cd')])
    for h in holdings:
        code = h.get('stk_cd')
        v8p = v8pos.get(code)
        exit_state = _v8_holding_state(v8p, h.get('cur_price')) if v8p else None
        if exit_state is None:
            lp = legacy_pos.get(code)
            if lp:
                exit_state = _legacy_holding_state(lp, h.get('avg_price'), h.get('cur_price'), env)
        h['v8'] = exit_state
        h['logo_url'] = logo_urls.get(code)
        h['audit_info'] = _audit_badge(code, audit_map)
        h['trde_amt'] = trde_amt_map.get(code)
        # 2026-08-28: kt00018의 pred_close_pric(전일종가)이 cur_prc와 항상 똑같이 와서
        # (실측 확인 — 키움 API 쪽 결함으로 보임) day_change_rate가 매번 0%로 나왔다.
        # 2026-09-02 재확인: 지금은 pred_close_pric이 실제 전일종가와 정확히 일치하고
        # cur_prc와도 정상적으로 다르다 — 그 결함이 지금은 재현 안 됨(개장 직후 특정
        # 종목의 "전일종가 고착" 현상과 관련됐을 가능성). API 값을 쓰면 3초 새로고침마다
        # 실시간으로 갱신되는 장점이 있으니, pred_close가 cur_prc와 실제로 다를 때만
        # (=결함이 없을 때만) API 값을 쓰고, 혹시 둘이 같아지면(결함 재발 의심) pkl
        # 기반 계산으로 자동 폴백한다.
        # 2026-09-23 추가: 192650 실사고 — pred_close_pric이 cur_prc와 "완전히 같지는
        # 않지만"(8530 vs 8540) 실제 전일종가(8140)와도 다른, 그냥 틀린 값을 준 사례가
        # 나왔다. 위 동일 비교로는 못 잡는 변종 결함이라, 아예 장이 열려있지 않을 때는
        # (가격이 안 움직이니 API 실시간성의 이점도 없다) pred_close_pric을 안 믿고
        # 무조건 pkl 기준으로 계산한다. 장중에는 기존 로직(완전 일치일 때만 폴백) 유지 —
        # 그때는 3초 새로고침 실시간성이 더 중요하고, 이 변종이 장중에도 나타나는지는
        # 아직 확인된 바 없다.
        pred_close = h.get('pred_close')
        cur_price = h.get('cur_price')
        if h.get('price_src') == 'NXT':
            pass   # 위에서 NXT 기준가 대비 등락률을 이미 계산했다(pkl 마지막 두 행은 이 시간대에 의미 없음)
        elif not v8_strategy.is_market_open() or not (pred_close and cur_price and pred_close != cur_price):
            h['day_change_rate'] = _day_change_rate_from_pkl(h.get('stk_cd'))
    asset_pnl = get_asset_based_pnl(summary['total_asset'], env)
    # 2026-08-28: 원래 "1회 투입금(ALLOC=8%) 참고값"으로 넣었었는데, 사용자가 원한 건
    # 그게 아니라 "지금 실제 미체결 매수 주문에 얼마가 걸려있는지"였다 — 그 돈은 평가금(체결
    # 전이라 안 잡힘)에도 보유현금(ord_alow_amt는 이미 이만큼 빼고 남은 값)에도 안 보여서
    # 따로 보여줘야 한다. 매수 주문만 카운트(매도 미체결은 종목을 묶지 현금을 안 묶는다).
    try:
        unfilled = _dash_cached('unfilled', env, lambda: get_unfilled_orders(acnt_no, acnt_pwd, env=env))
        summary['pending_order_amount'] = sum(
            float(o.get('ord_pric_num') or 0) * int(o.get('oso_qty_num') or 0)
            for o in unfilled if '매수' in str(o.get('io_tp_nm') or '')
        )
    except Exception as e:
        print(f'미체결 매수주문 금액 계산 실패: {e}')
        summary['pending_order_amount'] = None
    # 예수금은 kt00018 에 없어서 별도 조회(kt00001). 없으면 화면이 죽지 않게 None 으로 넘긴다.
    # 2026-08-27: 실패 시 1회 재시도 — 순간적인 레이트리밋/타임아웃이면 이걸로 대부분
    # 넘어간다. 재시도까지 실패하면 프론트가 '총자산-평가금액' 근사식으로 대체 표시하던
    # 시절이 있었는데, 그 근사식은 계좌가 거의 풀 투자 상태일 때 부호가 뒤집혀 없던
    # 미수금처럼(오늘 모의계좌 -50만원 오표시) 보이는 게 이미 확인된 결함이라 지금은
    # 프론트에서 그 폴백을 쓰지 않는다(interesting_stocks.html renderMyStocksSummary 참고).
    try:
        summary['deposit'] = get_deposit(acnt_no, acnt_pwd, env)
    except Exception as de:
        print(f'예수금 조회 실패, 재시도: {de}')
        try:
            summary['deposit'] = get_deposit(acnt_no, acnt_pwd, env)
        except Exception as de2:
            print(f'예수금 조회 재시도도 실패: {de2}')
            summary['deposit'] = None
    return {"holdings": holdings, "summary": summary, "asset_pnl": asset_pnl,
            "env": env or KIWOOM_ENV}


@stock.route("/kiwoom/history", methods=["GET"])
@login_required
def get_kiwoom_history():
    limit = request.args.get("limit", 200, type=int)
    try:
        env = _req_env()
        history = get_trade_history(limit, env)
        pnl_summary = get_pnl_summary(env)
    except ValueError as e:
        return {"status": "error", "message": str(e)}, 400
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500
    # 투자경고/관리종목 등 배지 표시용 (2026-09-02, /kiwoom/holdings와 동일한 패턴)
    audit_map = get_stock_audit_info_map(env)
    for ev in history:
        ev['audit_info'] = _audit_badge(ev.get('stk_cd'), audit_map)
    return jsonify({"history": history, "pnl_summary": pnl_summary,
                    "env": env or KIWOOM_ENV})


@stock.route("/kiwoom/market-index", methods=["GET"])
@login_required
def get_kiwoom_market_index():
    try:
        env = _req_env()
        rates = get_market_index_rates(env)
    except ValueError as e:
        return {"status": "error", "message": str(e)}, 400
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500
    # 원달러 환율은 계좌/env와 무관한 공통 정보라 실패해도 지수 조회 자체를 막지 않는다
    # (표시용 부가 정보, 2026-09-22 추가).
    usd_krw = get_usd_krw_rate()
    return jsonify({"index": rates, "usd_krw": usd_krw})


@stock.route("/kiwoom/orders", methods=["GET"])
@login_required
def get_kiwoom_orders():
    try:
        env = _req_env()
    except ValueError as e:
        return {"status": "error", "message": str(e)}, 400
    acnt_no, acnt_pwd = get_account_credentials(env)
    if not (acnt_no and acnt_pwd):
        return {"status": "error",
                "message": f"계좌 정보가 설정되지 않음 (env={env or KIWOOM_ENV})"}, 500
    try:
        # holdings와 같은 미체결 조회(ka10075)를 공유한다 — _DASH_CACHE 주석 참고
        raw = _dash_cached('unfilled', env, lambda: get_unfilled_orders(acnt_no, acnt_pwd, env=env))
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500

    # gap/score는 v8 후보 캐시(당일자)에만 있다. v8이 아닌 주문(레거시 fire/manual)은 None.
    cands = v8_strategy.get_today_candidates_by_code(env)
    owned = v8_strategy.get_owned_codes_for_env(env)
    # 투자경고/관리종목 등 배지 표시용 (2026-09-02, /kiwoom/holdings와 동일한 패턴)
    audit_map = get_stock_audit_info_map(env)

    orders = []
    for r in raw:
        code = str(r.get('stk_cd') or '')
        io = str(r.get('io_tp_nm') or '')
        side = 'buy' if '매수' in io else ('sell' if '매도' in io else io)
        tm = str(r.get('tm') or '')
        ord_tm = f'{tm[0:2]}:{tm[2:4]}:{tm[4:6]}' if len(tm) == 6 else tm
        cand = cands.get(code)
        orders.append({
            'ord_no': r.get('ord_no'),
            'stk_cd': code,
            'stk_nm': r.get('stk_nm'),
            'side': side,
            'ord_qty': r.get('ord_qty_num'),
            'ord_pric': r.get('ord_pric_num'),
            'oso_qty': r.get('oso_qty_num'),
            'cur_prc': r.get('cur_prc_num'),
            'ord_tm': ord_tm,
            'gap': cand.get('gap') if cand else None,
            'score': cand.get('score') if cand else None,
            'v8_owned': code in owned,
            'audit_info': _audit_badge(code, audit_map),
        })
    orders.sort(key=lambda o: o.get('ord_tm') or '', reverse=True)
    return jsonify({"orders": orders, "env": env or KIWOOM_ENV})


@stock.route("/kiwoom/owned_codes", methods=["GET"])
@login_required
def get_kiwoom_owned_codes():
    """실전/모의 계좌에 지금 보유 중인 종목코드 (2026-09-14, 카드뷰·추천종목 '보유중' 배지용).

    화면에 선택된 env(msEnv)와 무관하게 **항상 둘 다** 반환한다 — 관심종목/추천종목
    카드에는 계좌 선택 개념이 없고, "실전이든 모의든 이미 들고 있다"만 알면 되기 때문.
    계좌 정보가 없는 환경은 kiwoom_api.get_owned_codes()가 빈 집합으로 폴백한다.
    """
    from auto_trading.kiwoom_api import get_owned_codes
    return jsonify({env: sorted(get_owned_codes(env)) for env in VALID_ENVS})


@stock.route("/kiwoom/live_gap_ranking", methods=["GET"])
@login_required
def get_kiwoom_live_gap_ranking():
    """v8 후보 상위 N개의 실시간(현재가 기준) gap 순위. 종목당 현재가 조회 1회씩 필요해
    N=60이면 ~8~9초 걸린다 — 프론트에서 수동 새로고침으로만 호출해야 한다(자동 폴링 금지)."""
    try:
        env = _req_env()
    except ValueError as e:
        return {"status": "error", "message": str(e)}, 400
    top_n = request.args.get("top", 60, type=int)
    try:
        ranking = v8_strategy.get_live_gap_ranking(env, top_n)
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500

    # 지금 실제로 보유 중인 종목인지 + 보유금액(평가금액) — 후보 목록만 봐도 바로 알 수 있게
    # (2026-08-28). evltv_prft가 아니라 cur_price*qty로 계산 — 이 화면 목적상 kt00018의
    # 원단위 반올림 오차는 무시할 만하고, 보유종목 탭과 같은 계산식을 쓰는 게 더 중요하다.
    held_value = {}
    try:
        acnt_no, acnt_pwd = get_account_credentials(env)
        if acnt_no and acnt_pwd:
            held_value = {h.get('stk_cd'): float(h.get('cur_price') or 0) * float(h.get('qty') or 0)
                          for h in get_holdings(acnt_no, acnt_pwd, env)}
    except Exception as e:
        print(f'live_gap_ranking 보유종목 조회 실패: {e}')

    # 투자경고/관리종목 등 배지 표시용 (2026-09-02, /kiwoom/holdings와 동일한 패턴)
    audit_map = get_stock_audit_info_map(env)

    # 매수 자체가 안 되는 종목은 실시간gap 목록에서도 제외한다(2026-09-11) — 어차피 안 살
    # 종목이 목록에 남아있으면 혼란만 준다. kiwoom_v8_strategy.run_v8_buy_cycle()의
    # _audit_blocked()와 동일한 규칙: 투자주의환기종목/거래정지는 무조건, 관리종목은
    # 1000원 미만일 때만 제외.
    _AUDIT_BLOCK_HARD = {'투자주의환기종목', '거래정지'}
    _ADMIN_ISSUE = '관리종목'
    _ADMIN_ISSUE_PRICE_CEILING = 1000

    def _livegap_audit_blocked(c):
        audit = audit_map.get(c.get('code'))
        if audit in _AUDIT_BLOCK_HARD:
            return True
        if audit == _ADMIN_ISSUE and float(c.get('prev_close') or 0) < _ADMIN_ISSUE_PRICE_CEILING:
            return True
        return False

    ranking = [c for c in ranking if not _livegap_audit_blocked(c)]

    out = [{
        'rank': i + 1,
        'stk_cd': c.get('code'),
        'stk_nm': c.get('name'),
        'ord_px': c.get('ord_px'),
        'cur_px': c.get('cur_px'),
        'gap': c.get('gap'),
        'live_gap': c.get('live_gap'),
        'score': c.get('score'),
        'owned': c.get('code') in held_value,
        'holding_value': held_value.get(c.get('code')),
        'audit_info': _audit_badge(c.get('code'), audit_map),
    } for i, c in enumerate(ranking)]
    _save_live_gap_cache(env, out)
    empty_reason = _live_gap_empty_reason() if not out else None
    return jsonify({"ranking": out, "env": env or KIWOOM_ENV, "empty_reason": empty_reason})


@stock.route("/kiwoom/live_gap_ranking/cached", methods=["GET"])
@login_required
def get_kiwoom_live_gap_ranking_cached():
    """서버에 저장된 마지막 실시간gap 조회 결과를 그대로 반환(키움 API 호출 없음, 즉시 응답).
    다른 기기/새 세션에서 패널을 열었을 때 8~9초 재조회 없이 바로 마지막 결과를 보여주는 용도."""
    try:
        env = _req_env()
    except ValueError as e:
        return {"status": "error", "message": str(e)}, 400
    cached = _load_live_gap_cache(env)
    if not cached:
        return jsonify({"ranking": None, "ts": None, "env": env or KIWOOM_ENV,
                         "empty_reason": _live_gap_empty_reason()})
    cached_ranking = cached.get('ranking')
    empty_reason = _live_gap_empty_reason() if not cached_ranking else None
    return jsonify({"ranking": cached_ranking, "ts": cached.get('ts'), "env": env or KIWOOM_ENV,
                     "empty_reason": empty_reason})


def _order_reject_message(result) -> str:
    """키움 거부 응답의 return_msg에서 사람이 읽을 실제 사유만 뽑아낸다.

    2026-09-21: manual_buy/manual_sell은 주문이 거부돼도(RC코드 있는 return_code!=0) 그 결과를
    그대로 반환하는데, 라우트가 order_accepted()로 성공 여부를 확인하지 않고 무조건
    {"status":"success"}로 감싸버려서 화면엔 거부된 주문도 '매수 요청 완료'로만 보였다
    (실사고: 드림텍 530주 요청 → '매수증거금이 부족합니다. 420주 매수가능'으로 거부됐는데
    화면엔 안 보이고 로그에만 남음). return_msg 원본은 "[2000](855056:매수증거금이
    부족합니다. 420주 매수가능)" 형태라, 코드 앞부분을 걷어내고 실제 사유만 보여준다."""
    msg = (result or {}).get('return_msg') if isinstance(result, dict) else None
    if not msg:
        return '주문이 거부되었습니다'
    m = re.search(r'\((?:[^()]*:)?([^()]+)\)\s*$', msg)
    return m.group(1) if m else msg


@stock.route("/kiwoom/buy", methods=["POST"])
@login_required
def post_kiwoom_buy():
    if _is_guest():
        return {"status": "error", "message": "게스트는 매수할 수 없습니다"}, 403

    data = request.get_json() or {}
    stk_cd = data.get("stk_cd")
    qty = data.get("qty")
    if not stk_cd:
        return {"status": "error", "message": "stk_cd is required"}, 400

    try:
        env = _req_env(from_json=True)
        result = manual_buy(stk_cd, int(qty) if qty else None, env=env)
        _dash_cache_invalidate(env)   # 주문 직후 새로고침이 2초 묵은 보유/미체결을 받지 않게
    except ValueError as e:
        return {"status": "error", "message": str(e)}, 400
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500
    if not order_accepted(result):
        return jsonify({"status": "error", "message": _order_reject_message(result), "result": result}), 400
    return jsonify({"status": "success", "result": result})


@stock.route("/kiwoom/sell", methods=["POST"])
@login_required
def post_kiwoom_sell():
    if _is_guest():
        return {"status": "error", "message": "게스트는 매도할 수 없습니다"}, 403

    data = request.get_json() or {}
    stk_cd = data.get("stk_cd")
    qty = data.get("qty")
    if not stk_cd or not qty:
        return {"status": "error", "message": "stk_cd, qty is required"}, 400

    try:
        env = _req_env(from_json=True)
        result = manual_sell(stk_cd, int(qty), env=env)
        _dash_cache_invalidate(env)
    except ValueError as e:
        return {"status": "error", "message": str(e)}, 400
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500
    if not order_accepted(result):
        return jsonify({"status": "error", "message": _order_reject_message(result), "result": result}), 400
    return jsonify({"status": "success", "result": result})


@stock.route("/kiwoom/cancel_order", methods=["POST"])
@login_required
def post_kiwoom_cancel_order():
    if _is_guest():
        return {"status": "error", "message": "게스트는 주문을 취소할 수 없습니다"}, 403

    data = request.get_json() or {}
    stk_cd = data.get("stk_cd")
    ord_no = data.get("ord_no")
    side = data.get("side")
    qty = data.get("qty") or 0
    if not stk_cd or not ord_no or side not in ("buy", "sell"):
        return {"status": "error", "message": "stk_cd, ord_no, side(buy/sell)는 필수입니다"}, 400

    try:
        env = _req_env(from_json=True)
        result = manual_cancel_order(stk_cd, ord_no, side, int(qty), env=env)
        _dash_cache_invalidate(env)
    except ValueError as e:
        return {"status": "error", "message": str(e)}, 400
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500
    return jsonify({"status": "success", "result": result})


@stock.route("/kiwoom/cancel_all_orders", methods=["POST"])
@login_required
def post_kiwoom_cancel_all_orders():
    """미체결 주문 일괄 취소 (2026-09-14).

    ⚠️ 자동 재주문(/kiwoom/autobuy)이 켜져 있으면 v8 이 다음 60초 주기에 같은 후보에
       다시 주문을 건다. 화면에서 먼저 경고하지만, 여기서도 현재 스위치 상태를 응답에
       실어 보내 "껐는데 또 생겼다"는 오해를 줄인다.
    """
    if _is_guest():
        return {"status": "error", "message": "게스트는 주문을 취소할 수 없습니다"}, 403

    data = request.get_json() or {}
    side = data.get("side")            # None=전체 / 'buy' / 'sell'
    if side not in (None, "", "buy", "sell"):
        return {"status": "error", "message": "side는 buy/sell 또는 생략입니다"}, 400

    try:
        env = _req_env(from_json=True)
        result = manual_cancel_all_orders(env=env, side=side or None)
        _dash_cache_invalidate(env)
    except ValueError as e:
        return {"status": "error", "message": str(e)}, 400
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500
    return jsonify({"status": "success", "result": result,
                    "autobuy": is_autobuy_enabled(env), "env": env or KIWOOM_ENV})


@stock.route("/kiwoom/autobuy", methods=["GET", "POST"])
@login_required
def kiwoom_autobuy():
    """자동 재주문(자동매수) 스위치 조회/변경 (2026-09-14).

    OFF 로 두면 v8(실전 지정가 매수)과 fire(모의 매수예약)가 신규 주문을 내지 않는다 —
    전체 취소해 둔 주문이 자동으로 되살아나지 않게 하는 용도. 청산과 수동 주문은 그대로다.
    상태는 auto_trading/kiwoom_autobuy_{real,mock}.json 에 저장되어 **서버를 재시작해도
    유지된다** (모의 자동매매가 별도 프로세스라서 메모리 플래그로는 전달이 안 된다).
    """
    try:
        env = _req_env(from_json=(request.method == "POST"))
    except ValueError as e:
        return {"status": "error", "message": str(e)}, 400

    if request.method == "GET":
        return jsonify({"enabled": is_autobuy_enabled(env), "env": env or KIWOOM_ENV})

    if _is_guest():
        return {"status": "error", "message": "게스트는 설정을 바꿀 수 없습니다"}, 403
    data = request.get_json() or {}
    if "enabled" not in data:
        return {"status": "error", "message": "enabled(true/false)는 필수입니다"}, 400
    try:
        state = set_autobuy_enabled(bool(data.get("enabled")), env=env,
                                    who=str(current_user.get_id() or 'dashboard'))
    except Exception as e:
        print(e)
        return {"status": "error", "message": str(e)}, 500
    legacy_exit._log.info(
        f'[자동재주문:{env or KIWOOM_ENV}] {"ON" if state["enabled"] else "OFF"} '
        f'(by {state["who"]})')
    return jsonify({"status": "success", "enabled": state["enabled"],
                    "env": env or KIWOOM_ENV})


