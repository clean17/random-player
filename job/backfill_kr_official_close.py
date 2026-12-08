# -*- coding: utf-8 -*-
"""국장 pkl의 '등락률'을 공식값으로, 정규장 종가·고가·저가·거래량을 비율 칸으로 채워 넣는 스크립트 (2026-11-29).

■ 왜 필요한가
  KRX 애프터마켓(2026-09-14~, 16:00~20:00) 이후 일봉 '종가'는 20:00 마지막 체결가다.
  그런데 다음 날 등락률의 기준(기준가)은 **전날 정규장 종가**다(애프터마켓 가격이 아님).
  2026-11-29 실측(키움 ka10081, 5종목): 9/1~9/12는 '종가(D) == 기준가(D+1)'가 40건 중 39건,
  9/15 이후는 245건 중 228건이 달랐다. ka10081에서 구한 11/27 기준가는 ka10095 공식 기준가와 5/5 일치.

  그래서 값마다 정확도가 다르다(036710 11/10 예: 정규장 종가 3,890 / 20:00 종가 3,815 / 기준가 3,580).
    pykrx '등락률' = 20:00 종가(D) / 20:00 종가(D-1) - 1         → 틀림 (11/10 +13.88% = 3,815/3,350 — 기준도 분자도 다름,
                                                                   2026-11-29 pykrx 재조회로 확인. 지금도 이 값을 준다)
    11/17 수정본  = 20:00 종가(D) / 기준가(D) - 1               → 분자가 틀림 (11/10 +6.56%. 키움 ka10081 '전일대비'와 같은 방식)
    공식(이 스크립트) = 정규장 종가(D) / 기준가(D) - 1           → 맞음 (11/10 +8.66%)
  pkl은 AutoSales `utils.preserve_change_rate()`(2026-11-29~)가 재수집 때도 이 두 칸을 지킨다.

■ 계산 (키움 ka10081 일봉, 수정주가 미적용 upd_stkpc_tp=0)
  기준가(D)        = 종가(D) - 전일대비(D)
  정규장 종가(D)    = 기준가(D+1). 단, D+1이 권리락·분할 등(upd_rt != 0)이면 알 수 없음.
                    (upd_stkpc_tp=4 배당락은 upd_rt 0.00 = 기준가 조정 없음 → 그대로 씀)
  공식 등락률(D)    = 정규장 종가(D) / 기준가(D) - 1
  정규장종가비율(D) = 정규장 종가(D) / 종가(D)   ← 단위 없는 값이라 나중에 분할로 pkl 가격 기준이 바뀌어도 유효
  정규장 종가를 모르는 날(가장 최근 날, D+1 권리락)은 등락률 = 종가/기준가 - 1(11/17 방식)로 두고
  정규장종가비율은 비운다. 다음 실행 때 D+1 데이터가 생기면 채워진다.
  2026-09-14 이전은 종가 == 정규장 종가라 건드리지 않는다.

  ■ (일봉 방식 보조) 당일 정규장 종가 바로 잡기 (src='regular_live', 자동 실행에서는 안 씀 — 분봉 방식이 대신함)
    정규장 마감(15:30) 뒤 애프터마켓 시작(16:00) 전에 조회하면 그날 일봉의 종가가 곧 정규장 종가다
    (15:40~16:00 시간외 종가매매는 종가 그대로 체결). 이 창에서 받은 당일 행은 다음 날을 기다리지 않고
    정규장 종가 = 그 종가로 확정한다. 비율은 아직 모른다(20:00 종가 전) → --apply 때 그날 pkl 종가(20:00)로 계산.
    조회 시각이 16:00을 넘긴 종목은 예전처럼 fallback_last로 남고, 다음 날 실행 때 'official'로 채워진다.

■ 백테스트에서 쓰는 법
  정규장 종가 = pkl['종가'] * pkl['정규장종가비율'].fillna(1.0)
  (9/14 이전과 아직 모르는 최근 날은 비율이 비어 있다 → 종가 그대로)

■ 실행 (random-player venv, 모의 서버 토큰 사용 — 시세 조회만 한다)
  PYTHONIOENCODING=utf-8 venv/Scripts/python.exe job/backfill_kr_official_close.py --fetch         # 조회 → 캐시 CSV
  PYTHONIOENCODING=utf-8 venv/Scripts/python.exe job/backfill_kr_official_close.py --apply --dry-run
  PYTHONIOENCODING=utf-8 venv/Scripts/python.exe job/backfill_kr_official_close.py --apply         # pkl에 반영
  옵션: --codes 005930,036710  --since 2026-09-14
  - --fetch 는 종목당 1회(약 2,700회, 7건/초 → 10분 안팎). 장중엔 실매매·모의와 같은 호출 예산을 나눠 쓰므로 장 마감 후·주말에 돌린다.
  - --apply 는 AutoSales와 같은 pickle 쓰기 락(data/pickle_write.lock)을 종목마다 잡고 읽기-수정-교체한다.
    AutoSales 배치(2_finding 등)가 도는 평일 장중엔 피할 것. 바뀌는 칸 외의 값은 손대지 않는다.

■ 두 가지 방식
  - 일봉 방식(--fetch/--apply, 위 설명): 9/14~11/27 등락률·정규장종가비율을 처음 복구할 때 썼다. 가장 최근 날과
    권리락 다음 날은 공식값을 못 구한다.
  - 분봉 방식(--minute-fetch/--minute-apply, 아래 "분봉 방식" 블록): 정규장 종가·고가·저가·거래량과 공식 등락률을 그날
    하나로 구한다. 자동 실행은 이것만 쓴다. 과거 복구:
      venv/Scripts/python.exe job/backfill_kr_official_close.py --minute-fetch --since 2026-09-14 --until 2026-11-27
      venv/Scripts/python.exe job/backfill_kr_official_close.py --minute-apply --since 2026-09-14 [--dry-run]
    (30분봉, 종목당 1~2회 → 약 6,000회, 1시간 안팎. 끊겨도 다시 돌리면 캐시에 있는 종목은 건너뛴다.)

■ 자동 실행 (2026-11-29~, job/batch_runner.py → batch_process.update_kr_regular_session)
  - 평일 20:40 --minute-fetch --today --minute-apply --since <오늘> : 전 종목 오늘 30분봉(약 2,900회, 10~20분) → pkl 반영.
    20:40인 이유: 애프터마켓(~20:00) 봉이 다 나오고, 2_finding(마지막 20:15 시작, 20:25쯤 끝)이 그날 행의
    등락률을 '20:00가/기준가'로 다시 쓴 뒤여야 한다(2_finding_advanced는 2026-11-29 스케줄에서 제거).
    모의 서버 호출 예산을 쓴다(429는 _call이 재시도).
"""
import argparse
import csv
import datetime
import glob
import msvcrt
import os
import sys
import time
from typing import Dict, List, Optional

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import pandas as pd

try:
    sys.stdout.reconfigure(encoding='utf-8')
except Exception:
    pass

AUTOSALES_DATA = r'C:\my-project\AutoSales.py\data'
PICKLE_DIR = os.path.join(AUTOSALES_DATA, 'pickle')
LOCK_PATH = os.path.join(AUTOSALES_DATA, 'pickle_write.lock')     # AutoSales utils.PICKLE_LOCK_PATH와 같은 파일
CACHE_CSV = os.path.join(AUTOSALES_DATA, 'kr_official_close.csv')
AFTERMARKET_START = '2026-09-14'
MAX_AFTER_GAP = 0.31     # |정규장 종가 / 20:00 종가 - 1|가 이보다 크면 데이터 이상으로 보고 버린다(가격제한폭 30%)
COLS = ['code', 'date', 'close', 'pred_pre', 'base', 'reg_close', 'official_rate', 'reg_ratio', 'src']


def _num(x) -> float:
    s = str(x).strip().replace(',', '')
    return float(s) if s not in ('', '+', '-') else 0.0


def _in_regular_close_window() -> bool:
    """정규장 마감 후 ~ 애프터마켓 시작 전(영업일 15:30~16:00)인가. 이때 당일 일봉 종가 = 정규장 종가."""
    from auto_trading.kiwoom_api import is_krx_business_day
    now = datetime.datetime.now()
    return is_krx_business_day(now.date()) and datetime.time(15, 30) <= now.time() < datetime.time(16, 0)


def fetch_one(code: str, today: str) -> List[Dict]:
    from auto_trading.kiwoom_api import _call
    data = _call('ka10081', '/api/dostk/chart', {'stk_cd': code, 'base_dt': today, 'upd_stkpc_tp': '0'}, env='mock')
    if data.get('return_code') not in (0, None):
        raise RuntimeError(data.get('return_msg'))
    live_regular = _in_regular_close_window()      # 응답을 받은 뒤 시각으로 판단(16:00 경계에서 보수적)
    today_iso = '%s-%s-%s' % (today[:4], today[4:6], today[6:])
    rows = sorted(data.get('stk_dt_pole_chart_qry') or [], key=lambda r: r['dt'])
    out = []
    for i, r in enumerate(rows):
        d = '%s-%s-%s' % (r['dt'][:4], r['dt'][4:6], r['dt'][6:])
        if d < AFTERMARKET_START:
            continue
        close = abs(_num(r['cur_prc']))
        pred = _num(r['pred_pre'])
        base = close - pred
        if close <= 0 or base <= 0:
            continue
        reg, src = None, 'fallback_last'          # 가장 최근 날: 다음 날 기준가가 아직 없음
        live_reg = None                           # 당일 15:30~16:00 조회분: 정규장 종가 확정, 비율은 --apply 때
        if i + 1 == len(rows) and d == today_iso and live_regular:
            live_reg, src = close, 'regular_live'
        if i + 1 < len(rows):
            nx = rows[i + 1]
            corp = str(nx.get('upd_stkpc_tp') or '').strip() not in ('', '4') or abs(_num(nx.get('upd_rt') or 0)) > 1e-9
            if corp:
                src = 'fallback_corp_action'
            else:
                nb = abs(_num(nx['cur_prc'])) - _num(nx['pred_pre'])
                if nb > 0 and abs(nb / close - 1) <= MAX_AFTER_GAP:
                    reg, src = nb, 'official'
                else:
                    src = 'fallback_suspicious'
        rate = ((reg if reg else close) / base - 1) * 100
        out.append({'code': code, 'date': d, 'close': close, 'pred_pre': pred, 'base': base,
                    'reg_close': reg if reg else (live_reg if live_reg else ''), 'official_rate': round(rate, 6),
                    'reg_ratio': round(reg / close, 8) if reg else '', 'src': src})
    return out


def do_fetch(codes: List[str], partial: bool):
    """partial=True(--codes 지정)면 기존 캐시에서 그 종목만 바꿔 끼운다. 아니면 캐시 전체를 새로 쓴다."""
    today = datetime.date.today().strftime('%Y%m%d')
    tmp = CACHE_CSV + '.tmp'
    n_ok = n_err = 0
    with open(tmp, 'w', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=COLS)
        w.writeheader()
        if partial and os.path.exists(CACHE_CSV):
            with open(CACHE_CSV, newline='', encoding='utf-8') as old:
                for row in csv.DictReader(old):
                    if row['code'].zfill(6) not in codes:
                        w.writerow(row)
        for k, code in enumerate(codes, 1):
            try:
                for row in fetch_one(code, today):
                    w.writerow(row)
                n_ok += 1
            except Exception as e:
                n_err += 1
                print(f'[ERR] {code}: {e}')
            if k % 200 == 0:
                print(f'  {k}/{len(codes)} 조회 (실패 {n_err})')
    os.replace(tmp, CACHE_CSV)
    print(f'조회 완료: 성공 {n_ok} / 실패 {n_err} → {CACHE_CSV}')


class _Lock:
    """AutoSales utils.pickle_write_lock과 같은 파일·같은 방식(msvcrt 1바이트 잠금)."""

    def __init__(self, timeout=90):
        self.timeout = timeout
        self.fp = None

    def __enter__(self):
        self.fp = open(LOCK_PATH, 'a+')
        self.fp.seek(0)
        deadline = time.time() + self.timeout
        while True:
            try:
                msvcrt.locking(self.fp.fileno(), msvcrt.LK_NBLCK, 1)
                return self
            except OSError:
                if time.time() >= deadline:
                    self.fp.close()
                    raise TimeoutError('pickle 쓰기 락 획득 실패(다른 배치 실행 중)')
                time.sleep(0.5)

    def __exit__(self, *a):
        try:
            self.fp.seek(0)
            msvcrt.locking(self.fp.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
        self.fp.close()
        return False


def do_apply(codes: Optional[List[str]], since: str, dry: bool):
    cache = pd.read_csv(CACHE_CSV, dtype={'code': str})
    cache['code'] = cache['code'].str.zfill(6)
    cache = cache[cache['date'] >= since]
    if codes:
        cache = cache[cache['code'].isin(codes)]
    print('캐시 행 %d, 종목 %d, 출처별 %s' % (len(cache), cache['code'].nunique(), cache['src'].value_counts().to_dict()))
    stat = {'files': 0, 'rows': 0, 'rate_changed': 0, 'ratio_set': 0, 'close_mismatch': 0, 'missing_file': 0, 'fail': 0}
    big = []
    for code, g in cache.groupby('code'):
        path = os.path.join(PICKLE_DIR, f'{code}.pkl')
        if not os.path.exists(path):
            stat['missing_file'] += 1
            continue
        g = g.set_index('date')
        try:
            with _Lock():
                df = pd.read_pickle(path)
                keys = pd.Index([str(x)[:10] for x in df.index])
                hit = keys.isin(g.index)
                if not hit.any():
                    continue
                if '정규장종가비율' not in df.columns:
                    df['정규장종가비율'] = float('nan')
                old_rate = pd.to_numeric(df.loc[hit, '등락률'], errors='coerce').values
                new_rate = g.loc[keys[hit], 'official_rate'].astype(float).values
                ratio = pd.to_numeric(g.loc[keys[hit], 'reg_ratio'], errors='coerce').values
                # pkl 종가(20:00)와 ka10081 종가가 같은 날 같은 값인지(분할 소급 조정분은 비율로만 비교)
                pk_close = pd.to_numeric(df.loc[hit, '종가'], errors='coerce').values
                # 당일 15:30~16:00에 잡은 정규장 종가(regular_live): 비율 = 정규장 종가 / 그날 pkl 종가(20:00).
                # 같은 날 값끼리라 분할 기준 문제가 없다. 그래서 --apply는 2_finding이 그날 20:00 종가를 다 쓴 뒤(20:40)에 돈다.
                # 다음 날 실행에서 이 행은 'official'(다음 날 기준가 방식)로 다시 계산돼 덮인다(같은 값이어야 정상).
                src_hit = g.loc[keys[hit], 'src'].astype(str).values
                live_reg = pd.to_numeric(g.loc[keys[hit], 'reg_close'], errors='coerce').values
                for j in range(len(ratio)):
                    if src_hit[j] == 'regular_live' and pk_close[j] > 0 and live_reg[j] > 0:
                        r = live_reg[j] / pk_close[j]
                        if abs(r - 1) <= MAX_AFTER_GAP:
                            ratio[j] = round(r, 8)
                kc = g.loc[keys[hit], 'close'].astype(float).values
                rel = pk_close / kc
                # 중앙값 기준(마지막 행 기준이면 pkl 최신 행이 20:15 장중 갱신값이라 어긋날 때 전 행이 불일치로 잡힌다)
                mism = int(((abs(rel - pd.Series(rel).median()) > 0.005)).sum())
                stat['close_mismatch'] += mism
                diff = abs(old_rate - new_rate) > 0.005
                stat['rows'] += int(hit.sum())
                stat['rate_changed'] += int(diff.sum())
                stat['ratio_set'] += int(pd.notna(ratio).sum())
                for d, o, n in zip(keys[hit][diff], old_rate[diff], new_rate[diff]):
                    if abs(o - n) >= 3:
                        big.append((code, d, round(o, 2), round(n, 2)))
                if dry:
                    stat['files'] += 1
                    continue
                df.loc[hit, '등락률'] = new_rate
                df.loc[hit, '정규장종가비율'] = ratio
                tmp = f'{path}.{os.getpid()}.tmp'
                df.to_pickle(tmp)
                for attempt in range(1, 9):
                    try:
                        os.replace(tmp, path)
                        break
                    except PermissionError:
                        time.sleep(0.5 * attempt)
                else:
                    os.remove(tmp)
                    raise PermissionError('os.replace 8회 실패')
                stat['files'] += 1
        except Exception as e:
            stat['fail'] += 1
            print(f'[ERR] {code}: {e}')
    print(('[DRY-RUN] ' if dry else '') + '반영: %s' % stat)
    print('3%%p 이상 바뀐 행 %d건, 예: %s' % (len(big), big[:8]))


# ─────────────────────────────────────────────────────────────────────────────
# 분봉 방식 (2026-11-29~, 자동 실행은 이것만 쓴다)
#   키움 ka10080 분봉(수정주가 미적용)은 봉마다 시각(cntr_tm, **봉 시작 시각**)과 전일대비(pred_pre, 기준가 대비)가
#   붙어 있다. 30분봉을 쓴다 — 하루 ~22봉이라 한 번(900봉)에 약 40거래일이 와서 종목당 1~2회면 된다
#   (1분봉은 종목×날짜마다 1회 → 9/14~11/27 전 종목 14만 회, 실측 429 폭주로 초당 1.5건 = 27시간이라 버림).
#   30분봉 경계가 정규장/애프터마켓 경계(16:00)와 맞아서 정규장 값이 그대로 나온다 — '15:30 봉' = 15:30~16:00
#   (종가 단일가 + 15:35 시간외 종가매매, 둘 다 정규장 종가로 체결)이라 고가·저가를 바꾸지 않는다.
#     기준가          = 마지막 정규장 봉 종가 - 그 봉의 전일대비
#     정규장 OHLCV    = 09:00~15:59 시작 봉 집계 (16:00~ = 애프터마켓 → 제외)
#                       장 시간이 다른 날(수능일 10:00~16:30, 애프터 17:00~)은 SESSION_OVERRIDES에 넣는다 — 안 넣으면
#                       do_minute_apply의 '정규장 종가 = 다음 날 기준가' 점검에서 그날 전 종목 불일치로 드러난다.
#     하루 전체 OHLCV = 전체 봉 집계 (= pkl/pykrx/네이버/키움 일봉과 같은 정의)
#   일봉 방식처럼 다음 날 기준가를 기다리거나 권리락 다음 날을 못 채우는 문제가 없다.
#   2026-11-29 검증(1분봉, 10종목×51일): 정규장 종가 = 다음 날 기준가 500/500. 036710 11/09 일봉 고가 4,140은 애프터마켓,
#   정규장 고가 3,695. 30분봉도 같은 값(11/09 고 3,695·종 3,580, 11/10 종 3,890, 11/19 수능 종 5,920).
#   pkl에는 단위 없는 비율로 쓴다(액면분할로 pkl 가격 기준이 바뀌어도 유효 — 분자·분모 모두 같은 날 키움 원주가):
#     정규장종가비율 = 정규장 종가 / 하루 종가      정규장고가비율 = 정규장 고가 / 하루 고가
#     정규장저가비율 = 정규장 저가 / 하루 저가      정규장거래량비율 = 정규장 거래량 / 하루 거래량(분봉 합계)
#   백테스트: 정규장 X = pkl[X] * pkl['정규장X비율'].fillna(1.0). 시가는 하루 시가와 같아서 칸이 없다.
#   (분봉 거래량 합계는 일봉 거래량보다 조금 작을 수 있다 — 036710 11/10 1,448,260 vs 1,454,397. 비율은 분봉끼리 계산)
#   NXT(넥스트레이드) 프리장·NXT 체결은 KRX 코드 분봉/일봉에 없다(_NX 코드로 따로 와야 함) — 공식 기준가·등락률은 KRX 기준.
# ─────────────────────────────────────────────────────────────────────────────
MINUTE_CACHE_CSV = os.path.join(AUTOSALES_DATA, 'kr_regular_session.csv')
MCOLS = ['code', 'date', 'base', 'reg_open', 'reg_high', 'reg_low', 'reg_close', 'reg_vol',
         'day_open', 'day_high', 'day_low', 'day_close', 'day_vol', 'official_rate', 'nbar_reg', 'nbar_day']
TIC_SCOPE = '30'
MAX_PAGES = 12
SESSION_DEFAULT = ('0900', '1559')                 # (첫 봉, 마지막 봉) 시작 시각 포함 범위. 애프터마켓 시작(16:00) 직전까지
SESSION_OVERRIDES = {'20261119': ('1000', '1659')}  # 2026 수능일(정규장 10:00~16:30, 애프터 17:00~). 다음 수능일도 추가할 것
RATIO_COLS = {'정규장종가비율': ('reg_close', 'day_close'), '정규장고가비율': ('reg_high', 'day_high'),
              '정규장저가비율': ('reg_low', 'day_low'), '정규장거래량비율': ('reg_vol', 'day_vol')}


def _day_row(code: str, day: str, bars: List[Dict]) -> Optional[Dict]:
    """day='YYYYMMDD', bars=그날 봉(시각순). 정규장 봉이 없으면 None."""
    s_lo, s_hi = SESSION_OVERRIDES.get(day, SESSION_DEFAULT)
    reg = [b for b in bars if s_lo <= b['cntr_tm'][8:12] <= s_hi]
    if not reg:
        return None

    def agg(bs):
        return (abs(_num(bs[0]['open_pric'])), max(abs(_num(b['high_pric'])) for b in bs),
                min(abs(_num(b['low_pric'])) for b in bs), abs(_num(bs[-1]['cur_prc'])), sum(abs(_num(b['trde_qty'])) for b in bs))
    ro, rh, rl, rc, rv = agg(reg)
    do_, dh, dl, dc, dv = agg(bars)
    base = rc - _num(reg[-1]['pred_pre'])
    if rc <= 0 or base <= 0:
        return None
    return {'code': code, 'date': '%s-%s-%s' % (day[:4], day[4:6], day[6:]), 'base': base,
            'reg_open': ro, 'reg_high': rh, 'reg_low': rl, 'reg_close': rc, 'reg_vol': rv,
            'day_open': do_, 'day_high': dh, 'day_low': dl, 'day_close': dc, 'day_vol': dv,
            'official_rate': round((rc / base - 1) * 100, 6), 'nbar_reg': len(reg), 'nbar_day': len(bars)}


def fetch_minute_range(code: str, since: str, until: str) -> List[Dict]:
    """since/until='YYYY-MM-DD'. until 날짜부터 과거로 다음 페이지를 따라가며 since까지 받아 날짜별 행을 만든다."""
    from auto_trading.kiwoom_api import _call_raw
    s, u = since.replace('-', ''), until.replace('-', '')
    cont, nk = 'N', ''
    bars = []
    for _ in range(MAX_PAGES):
        data, hdr = _call_raw('ka10080', '/api/dostk/chart',
                              {'stk_cd': code, 'tic_scope': TIC_SCOPE, 'upd_stkpc_tp': '0', 'base_dt': u},
                              cont, nk, 3, 'mock')
        if data.get('return_code') not in (0, None):
            raise RuntimeError(data.get('return_msg'))
        page = data.get('stk_min_pole_chart_qry') or []
        bars.extend(page)
        if not page or min(str(b.get('cntr_tm', '')) for b in page)[:8] < s:
            break
        if (hdr or {}).get('cont-yn') != 'Y' or not (hdr or {}).get('next-key'):
            break
        cont, nk = 'Y', hdr['next-key']
    by_day = {}
    for b in bars:
        t = str(b.get('cntr_tm', ''))
        if len(t) >= 12 and s <= t[:8] <= u:
            by_day.setdefault(t[:8], {})[t] = b          # 페이지 경계 중복 제거
    out = []
    for day in sorted(by_day):
        row = _day_row(code, day, [by_day[day][t] for t in sorted(by_day[day])])
        if row:
            out.append(row)
    return out


def do_minute_fetch(codes: List[str], since: str, until: str):
    """종목별로 [since, until] 분봉을 받아 캐시에 덧붙인다. 그 범위 행이 이미 캐시에 있는 종목은 건너뛴다
    (중간에 끊겨도 다시 돌리면 이어서). 같은 (종목, 날짜)가 여러 번 들어가면 --minute-apply가 마지막 것을 쓴다."""
    done = set()
    if os.path.exists(MINUTE_CACHE_CSV):
        with open(MINUTE_CACHE_CSV, newline='', encoding='utf-8') as f:
            done = {r['code'].zfill(6) for r in csv.DictReader(f) if since <= r['date'] <= until}
    todo = [c for c in codes if c not in done]
    # 2026-12-01: 429 재시도 경고를 줄마다 찍지 않고 개수로만 센다(20:40 잡 로그가 수백 줄로 뒤덮였음) — 진행·완료 줄에 합쳐 출력
    from auto_trading import kiwoom_api as _ka
    _ka.QUIET_429, _ka.RATE_429_COUNT = True, 0
    print(f'분봉({TIC_SCOPE}분) 조회 {since}~{until}: 대상 {len(todo)}종목 (이미 캐시에 있음 {len(codes) - len(todo)})', flush=True)
    new_file = not os.path.exists(MINUTE_CACHE_CSV)
    n_ok = n_none = n_err = n_rows = 0
    t0 = time.time()
    with open(MINUTE_CACHE_CSV, 'a', newline='', encoding='utf-8') as f:
        w = csv.DictWriter(f, fieldnames=MCOLS)
        if new_file:
            w.writeheader()
        for k, code in enumerate(todo, 1):
            try:
                rows = fetch_minute_range(code, since, until)
                for row in rows:
                    w.writerow(row)
                f.flush()
                n_rows += len(rows)
                if rows:
                    n_ok += 1
                else:
                    n_none += 1
            except Exception as e:
                n_err += 1
                print(f'[ERR] {code}: {e}')
            if k % 200 == 0:
                el = time.time() - t0
                print(f'  {k}/{len(todo)} (성공 {n_ok}, 봉없음 {n_none}, 실패 {n_err}, 행 {n_rows}) 경과 {el / 60:.0f}분, '
                      f'남은 예상 {el / k * (len(todo) - k) / 60:.0f}분, 429 재시도 {_ka.RATE_429_COUNT}회', flush=True)
    print(f'분봉 조회 완료: 성공 {n_ok} / 봉없음 {n_none} / 실패 {n_err}, 행 {n_rows}, 429 재시도 {_ka.RATE_429_COUNT}회, '
          f'{(time.time() - t0) / 60:.0f}분 → {MINUTE_CACHE_CSV}')


def do_minute_apply(codes: Optional[List[str]], since: str, dry: bool):
    cache = pd.read_csv(MINUTE_CACHE_CSV, dtype={'code': str})
    cache['code'] = cache['code'].str.zfill(6)
    cache = cache[cache['date'] >= since].drop_duplicates(['code', 'date'], keep='last')
    if codes:
        cache = cache[cache['code'].isin(codes)]
    print('분봉 캐시 행 %d, 종목 %d' % (len(cache), cache['code'].nunique()))
    # 점검: 정규장 종가(D) == 기준가(다음 거래일). 권리락·분할 다음 날은 원래 다르다(종목 몇 개). 한 날짜에 다수 종목이
    # 어긋나면 그날 장 시간이 달랐다는 뜻(SESSION_OVERRIDES 누락) — 그 날짜를 출력한다.
    cs = cache.sort_values(['code', 'date'])
    nb = cs.groupby('code')['base'].shift(-1)
    chk = cs[nb.notna()].assign(next_base=nb[nb.notna()])
    mis = chk[abs(chk['reg_close'] - chk['next_base']) >= 0.5]
    if len(chk):
        byd = mis.groupby('date').size() / chk.groupby('date').size()
        print('점검 정규장종가==다음날기준가: %d/%d 일치. 불일치율 높은 날짜 %s'
              % (len(chk) - len(mis), len(chk), byd.dropna().sort_values(ascending=False).head(5).round(3).to_dict()))
    stat = {'files': 0, 'rows': 0, 'rate_changed': 0, 'bad_ratio': 0, 'day_close_mismatch': 0, 'missing_file': 0, 'fail': 0}
    big = []
    for code, g in cache.groupby('code'):
        path = os.path.join(PICKLE_DIR, f'{code}.pkl')
        if not os.path.exists(path):
            stat['missing_file'] += 1
            continue
        g = g.set_index('date')
        try:
            with _Lock():
                df = pd.read_pickle(path)
                keys = pd.Index([str(x)[:10] for x in df.index])
                hit = keys.isin(g.index)
                if not hit.any():
                    continue
                gg = g.loc[keys[hit]]
                old_rate = pd.to_numeric(df.loc[hit, '등락률'], errors='coerce').values
                new_rate = gg['official_rate'].astype(float).values
                ratios = {}
                for col, (num, den) in RATIO_COLS.items():
                    r = gg[num].astype(float).values / gg[den].astype(float).values
                    # 정규장 고가 ≤ 하루 고가, 정규장 저가 ≥ 하루 저가, 거래량 ≤ 하루 — 어기면 데이터 이상 → 비움
                    if col == '정규장종가비율':
                        bad = abs(r - 1) > MAX_AFTER_GAP
                    elif col == '정규장저가비율':
                        bad = (r < 1 - 1e-9) | (r > 1 + MAX_AFTER_GAP)
                    else:
                        bad = (r > 1 + 1e-9) | (r <= 0)
                    stat['bad_ratio'] += int(bad.sum())
                    r[bad] = float('nan')
                    ratios[col] = r.round(8)
                # pkl 종가(일봉, 수정주가일 수 있음)와 분봉 하루 종가가 같은 비례인지(분할 소급분은 비율로만 비교)
                rel = pd.to_numeric(df.loc[hit, '종가'], errors='coerce').values / gg['day_close'].astype(float).values
                stat['day_close_mismatch'] += int((abs(rel - pd.Series(rel).median()) > 0.005).sum())
                diff = abs(old_rate - new_rate) > 0.005
                stat['rows'] += int(hit.sum())
                stat['rate_changed'] += int(diff.sum())
                for d, o, n in zip(keys[hit][diff], old_rate[diff], new_rate[diff]):
                    if abs(o - n) >= 3:
                        big.append((code, d, round(o, 2), round(n, 2)))
                if dry:
                    stat['files'] += 1
                    continue
                df.loc[hit, '등락률'] = new_rate
                for col, r in ratios.items():
                    if col not in df.columns:
                        df[col] = float('nan')
                    df.loc[hit, col] = r
                tmp = f'{path}.{os.getpid()}.tmp'
                df.to_pickle(tmp)
                for attempt in range(1, 9):
                    try:
                        os.replace(tmp, path)
                        break
                    except PermissionError:
                        time.sleep(0.5 * attempt)
                else:
                    os.remove(tmp)
                    raise PermissionError('os.replace 8회 실패')
                stat['files'] += 1
        except Exception as e:
            stat['fail'] += 1
            print(f'[ERR] {code}: {e}')
    print(('[DRY-RUN] ' if dry else '') + '분봉 반영: %s' % stat)
    print('3%%p 이상 바뀐 행 %d건, 예: %s' % (len(big), big[:8]))


def _all_pkl_codes() -> List[str]:
    return sorted(os.path.basename(p)[:6] for p in glob.glob(os.path.join(PICKLE_DIR, '*.pkl')))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--fetch', action='store_true', help='(일봉 방식) 조회 → kr_official_close.csv')
    ap.add_argument('--apply', action='store_true', help='(일봉 방식) pkl 반영')
    ap.add_argument('--minute-fetch', action='store_true', help='(분봉 방식) 조회 → kr_regular_session.csv')
    ap.add_argument('--minute-apply', action='store_true', help='(분봉 방식) pkl 반영')
    ap.add_argument('--today', action='store_true', help='--minute-fetch 범위를 오늘 하루로(--since/--until 무시)')
    ap.add_argument('--until', default='', help='--minute-fetch 끝 날짜(기본 오늘)')
    ap.add_argument('--dry-run', action='store_true')
    ap.add_argument('--codes', default='')
    ap.add_argument('--since', default=AFTERMARKET_START)
    a = ap.parse_args()
    codes = [c.strip().zfill(6) for c in a.codes.split(',') if c.strip()]
    if a.fetch or a.minute_fetch:
        from dotenv import load_dotenv
        load_dotenv(os.path.join(ROOT, '.env'))
    if a.fetch:
        do_fetch(codes or _all_pkl_codes(), partial=bool(codes))
    if a.apply:
        do_apply(codes or None, a.since, a.dry_run)
    if a.minute_fetch:
        today = datetime.date.today().isoformat()
        since, until = (today, today) if a.today else (a.since, a.until or today)
        do_minute_fetch(codes or _all_pkl_codes(), since, until)
    if a.minute_apply:
        do_minute_apply(codes or None, a.since, a.dry_run)
    if not (a.fetch or a.apply or a.minute_fetch or a.minute_apply):
        ap.print_help()


if __name__ == '__main__':
    main()
