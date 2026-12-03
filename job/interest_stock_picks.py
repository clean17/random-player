# -*- coding: utf-8 -*-
"""관심종목 추천 top N — 2026-09-08 추가, 2026-11-14 전면 재설계(v2).

■ v2 (2026-11-14) — "천천히 움직이기 시작한 종목"을 전 종목에서 찾는다
  흐름:
    1) 전 종목 피처 스냅샷(AutoSales.py/data/universe_snapshot.json)을 읽는다. 이 파일은
       AutoSales.py의 2_finding_stocks_with_increased_volume.py가 20분마다 전 종목 오늘 캔들을
       pkl에 반영하면서 같이 쓴다(universe_snapshot.py). 이 잡이 pkl을 직접 열지 않는 건
       safe_replace_pickle과의 파일 잠금 충돌(WinError 5) 때문이다.
    2) 유동성 유니버스(종가 1,000원↑, 20일 평균 거래대금 30억↑, 이력 150일↑; 하루 약 450~950종목, 2년 평균 약 620) 안에서
       피처마다 그날 백분위를 매기고, 아래 CONDITIONS의 '적정 구간'에 들면 조건당 0.5점씩(0~5점, 2026-12-02 10점→5점 만점).
    3) 게이트: 오늘 등락 4~12%(2026-11-14 8→10→12) + 오늘/최근 10일 고저폭이 직전 ATR의 4배 미만(폭발 제외).
    4) 점수순(동점은 60일 고가 근접순) 상위 MAX_N, MIN_POINTS점 이상만.
    5) 그 종목들만 외국인/기관 순매수(ka10059)와 뉴스를 조회해 표시하고, 등급을 매긴다.
       (2026-11-29까지는 외국인·기관이 둘 다 순매도면 '관심'으로 내렸으나 폐지 — 장중 수급은 잠정치, _label 참고.)
    6) JSON 저장(logs/interest_stock_picks/<YYMM>/<DD>/picks_<YYYYMMDD_HHMM>.json + 바로 아래 latest.json,
       2026-11-14부터 월/일 폴더). 후보 상위
       CANDIDATE_LOG_N개의 피처·점수도 남긴다(사후 검증용).

  왜 바꿨나 — 9/8~11/13 15:20 추천 526건 사후 측정 + 2년 전 종목 재현(2024-09~2026-11):
    * 구 방식(등락률·거래대금 증가율 가점)은 2년 내내 졌다. 다음날 시가 진입 10일 기준 시장
      평균 대비 -3.2 / -3.1 / -2.5%p(24.9~25.8 / 25.9~26.8 / 26.9~), 하락(-7%↓) 확률이 기준의
      1.6~1.9배. 많이 오른 종목·거래대금이 폭증한 종목은 상승도 하락도 커지는 복권형이었다.
    * 후보 필터(조용하던 종목)는 처음 등록될 때만 적용되고 이후 종일 갱신돼, 라이브 후보의 82%가
      장 마감 기준으로는 필터를 통과하지 못했다(=사실상 '크게 튄 종목'을 고르고 있었다).
    * 1차 선별(등락률 60%)이 결과와 역상관(IC -0.13)이라, 그 뒤에 붙이는 수급 점수가 소용없었다.
      v2는 1차 선별과 최종 점수가 같은 점수다.
  v2 백테스트(같은 2년, 매일 상위 10, 다음날 시가 진입 10일, 비용 0.25% 차감 전 초과는 시장평균 대비):
                          상승(+7%↑)확률  하락(-7%↓)확률  초과수익
      24.9~25.8 (학습)      1.16배         0.98배       +0.76%p
      25.9~26.8 (검증)      1.23배         1.01배       +0.48%p
      26.9~11월 (검증)      1.16배         0.87배       +0.54%p
    구간 경계를 ±10%p 흔들어도 상승확률>1, 하락확률<1이 유지됐다(최근 구간 초과수익은 변형에 따라
    ±0.9%p로 흔들림). 점수별로 8~9점이 가장 좋고(초과 +1.0~+1.4%p) 4점 이하는 음수였다.
    수급(네이버, 7/9~11/12): 이 상위 10 안에서 기관 순매수 종목 초과 -0.37%p vs 순매도 -0.80%p,
    외국인·기관 둘 다 순매도 47건은 -3.11%p(상승확률 0.63배) — 그래서 점수엔 넣지 않고
    '둘 다 순매도' 강등만 했다(2026-11-29 폐지: 근거는 확정 수급인데 장중엔 잠정치뿐, _label 참고).

  진입 시점 재검증(2026-11-17, 현행 설정 = 등락 4~12% + 폭발 제외 + 5점↑ 상위 10, 비용 0.25%):
    모의 fire는 15:21 동시호가(=당일 종가)로 사므로 '당일 종가 진입'으로 다시 계산했다.
                          다음날 시가 진입            당일 종가 진입
      P1 24.9~25.8   초과10일 +0.88%p 순 +0.65%   초과10일 +1.04%p 순 +0.95%
      P2 25.9~26.8   초과10일 +0.75%p 순 +0.38%   초과10일 +0.81%p 순 +0.75%
      P3 26.9~(368건) 초과10일 +0.22%p 순 -3.35%  초과10일 +0.06%p 순 -3.74%
      전체 4,937건   초과10일 +0.77%p 순 +0.23%   초과10일 +0.86%p 순 +0.50% (상승 1.21배/하락 1.00배)
    추천 종목의 다음날 시가 갭은 평균 +0.28%(전 종목 +0.23%)로 밤사이 우위가 없어, 종가에 사도 손해가 없다.
    한계: 패널은 '최종 종가'로 신호를 계산했다 — 실제 15:20 신호는 마감 직전 값이라 약간 다를 수 있다.
    화면 문구(disclaimer)는 이 '당일 종가 진입' 수치를 쓴다.
    2026-11-29 최소 점수 5 → 6 이후 같은 방식 재계산(9/14 이후는 공식 등락률·정규장 종가):
    초과10일 +1.16 / +0.87 / -0.36%p, 전체 +0.90%p (같은 패널의 5점↑는 +1.01/+0.79/-0.31, 전체 +0.79%p).
    최근 구간(26.9~)은 정확한 값으로 보면 우위가 없다. 화면 문구는 이 값으로 바꿨다.
    2026-11-29 같은 날 정규장 값(분봉 복구)·거래정지 제외로 패널을 다시 만들어 재계산: 6점↑ 상위10 +1.18/+0.82/+0.09%p
    (전체 +0.92, 10일 비겹침 블록 t 3.02). 26.9~는 독립 10일 구간이 5개뿐이라(무작위 10종목도 +0.8%p) 판단 불가.
    상위 8로 줄여 +1.39/+1.05/+0.15%p(전체 +1.12, t 3.39) — 화면 문구는 이 값(MAX_N 주석 참고).

  ⚠️ 한계
    * 검증은 '종가 신호 -> 다음날 시가 매수'로 했다(위 진입 시점 재검증으로 당일 종가 매수도 확인). 장중(09:30~15:20) 결과는 그날 일부 데이터
      기준이라 검증되지 않은 근사다 — candidates 로그가 쌓이면 장중 vs 종가 신호를 비교할 것.
    * 2026-09 이후는 시장 자체가 크게 빠져서(10월 종목 중앙값 -15%) 절대수익은 음수였다.
      이 점수는 '시장보다 나은 종목'을 고르는 것이지 하락장을 피하는 장치가 아니다.
    * 피처 정의는 universe_snapshot.py와 백테스트가 같아야 한다. 구간을 바꾸면 재검증할 것.

⚠️ "얼마나 오를지" 확정 수치는 만들지 않는다 — 등급/상승여력은 점수 구간의 정성적 라벨이다.
"""
import os
import re
import json
import time
import threading
import datetime
from typing import Dict, List, Optional, Tuple

import pandas as pd

from auto_trading.kiwoom_api import get_investor_trend, get_trading_logger, is_krx_business_day
from utils.request_toss_api import get_stock_news
# app.repository.stocks.stocks는 함수 안에서 지연 import한다(순환 import 방지) —
# job.batch_runner가 이 모듈을 최상단에서 import하는데, job.batch_runner는
# utils.common(run.py가 제일 먼저 import함)에서도 최상단에 import된다. 여기서
# app 패키지를 최상단에 import하면 app/__init__.py -> ... -> utils.common으로
# 다시 돌아오는 순환이 생겨 시작 자체가 깨진다(2026-09-08 실측: 서버가 아예 안 떴음).

_log = get_trading_logger('interest_stock_picks')

_OUT_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        'logs', 'interest_stock_picks')
SNAPSHOT_PATH = r'C:\my-project\AutoSales.py\data\universe_snapshot.json'
SNAPSHOT_MAX_AGE_MIN = 60   # 스냅샷이 이보다 오래되면(2_ 스크립트가 멈춤) 새 추천을 만들지 않는다

# ── 3일간 등락률 (2026-12-02, 화면 참고 표시용 — 점수/게이트엔 넣지 않는다) ─────────────
# = 추천 시점 가격 ÷ 3거래일 전 정규장 종가 - 1 (오늘 포함 3일). 사용자 사례: 빛샘전자 12/01 외국인 급증 표에서 매수 →
#   12/02 -2.9%(정규장). 3일간 +23.3%(15:20 가격 12,160 ÷ 11/26 정규장 종가 9,860) 오른 뒤였다.
# 근거(2년 패널 재현, 현행 추천 상위 8, 당일 종가 진입 10일, 시장 대비): 3일간 +20%↑ 제외 시 +1.19 → +1.28%p,
#   제외된 69건 평균 -2.33%p·10일 -10%↓ 39%(전체 20%). 15%↑ 제외 +1.11, 10%↑ 제외 +0.89%p로 오히려 나빠짐.
#   오늘 제외 직전 3일 기준은 20%↑ 제외 +1.24%p(28건)로 빛샘전자(19.7%)를 못 거른다 → 오늘 포함 기준을 쓴다.
# 정규장 종가는 kr_regular_session.csv(평일 20:40 갱신)에서 읽는다 — pkl 종가는 9/14부터 20:00 애프터마켓 가격이라
#   쓰면 안 된다(빛샘전자 11/25 애프터마켓 9,370 vs 정규장 9,750 → 직전 3일이 29%로 부풀었다).
KR_REG_SESSION_CSV = r'C:\my-project\AutoSales.py\data\kr_regular_session.csv'
RUN3_DAYS = 3
RUN3_WARN_PCT = 20.0          # 화면 강조 기준(백테스트 근거 위 주석)
# 2026-12-02 사용자 결정: 추천 상위 MAX_N을 고를 때 3일간 이 값 이상은 빼고 다음 순위로 채운다(모의 fire 매수 대상도 같이 빠짐).
#   시장 대비 기준과도 비교했다(같은 2년 패널): 시장 평균 대비 +15%p↑ 제외 +1.26, +20%p↑ +1.22, +10%p↑ +1.02%p로 절대 20%(+1.28%p)보다
#   못했다. 시장 강세일(시장 3일 평균 +5%↑, 36일)에도 3일간 20%↑ 추천 34건은 -3.08%p — 시장과 같이 오른 경우도 약했다.
#   12/01은 시장 3일 평균 +11.8%(2년 최대 +18.7%)라 시장 대비 기준이면 빛샘전자(+11.5%p)가 안 걸린다.
RUN3_EXCLUDE_PCT = 20.0
REGULAR_CLOSE_HHMM = '1530'   # 이 시각 이후 회차는 그날 정규장 종가가 있으면 그것을 '추천 시점 가격'으로 쓴다
_REG_CACHE: Dict = {'mtime': None, 'close': {}, 'dates': []}

# 생성 스케줄(평일, 5분마다) — job/batch_runner.py가 이 목록 그대로 CronTrigger 잡을 등록하고
# log_config()도 이걸 찍는다(스케줄과 시작 로그가 따로 놀지 않게 한 곳에만 둔다).
# (job id 접미사, hour, minute). CronTrigger의 minute은 hour 전체에 공통이라 시간대별로 쪼갠다.
# 2026-11-16 사용자 요청: 마지막 실행 20:55 -> 20:30. 스냅샷(2_finding)의 마지막 회차가 20:15 시작
# (~20:27 기록)이라 20:35~20:55 5회는 같은 스냅샷으로 결과가 안 바뀌면서 ka10059만 회당 최대
# 10번 더 불렀다(2026-11-16 20:45 429 경고).
SCHEDULE_CRONS = [
    ('early', '9', '30-55/5'),   # 09:30~09:55
    ('', '10-19', '*/5'),        # 10:00~19:55
    ('late', '20', '0-30/5'),    # 20:00~20:30 (마지막)
]
SCHEDULE_DESC = '평일 09:30~20:30, 5분마다'

# 유니버스(백테스트와 동일)
UNIVERSE_MIN_CLOSE = 1000
UNIVERSE_MIN_AMT20 = 3_000_000_000

# 게이트
CHG_MIN, CHG_MAX = 4.0, 12.0  # 오늘 등락률 4% 이상 12% 미만.
# 2026-11-14 8 → 10 → 12 (사용자 요청). 근거(2년, 점수 상위10, 다음날 시가 기준 10일 시장 대비, 기간 P1/P2/P3):
#   8~10% 구간 단독 +1.26/+1.43/+0.13%p(상승확률 1.28~1.32배) / 10~12% +0.33/+0.05/+0.89%p(하락확률 1.16~1.39배)
#   슬롯 시뮬(10종목 10일, 종가 매수, 비용 0.25%) 월평균: 상한 8% +2.7% → 10% +3.4% → 12% +3.5% (손절 없음),
#   손절 -20%면 +2.0 → +2.4 → +2.8%(기간별 10%: +2.7/+4.0/-8.7, 12%: +2.5/+4.5/-6.2).
#   모의 손절 -20%와 짝으로 12% 채택. ⚠️ 10% 대비 우위는 대부분 최근(26.9~) 한 구간에서 나왔고,
#   10~12% 구간 단독은 하락확률 1.16~1.39배로 위험이 크다 — 모의 실측으로 10%와 다시 비교할 것.
#   12% 이상은 '이미 에너지를 쓴 종목(복권형)' 비중이 커진다.
EXPLODE_X = 4.0               # 오늘/최근 10일 고저폭이 직전 ATR14의 이 배수 이상이면 제외

# 적정 구간 조건 — (피처, 백분위 하한, 상한, 화면 설명). 구간은 24.9~25.8 데이터로만 정했다.
CONDITIONS: List[Tuple[str, float, float, str]] = [
    ('atr_n',    0.40, 0.80, '변동성 중간'),
    ('vr5_20',   0.50, 0.85, '단기 변동성 완만 확대'),
    ('vr20_60',  0.00, 0.60, '중기 변동성 아직 낮음'),
    ('tv5_20',   0.30, 0.85, '거래대금 완만 증가'),
    ('tvr',      0.40, 0.85, '오늘 거래대금 적당'),
    ('max_rx10', 0.00, 0.70, '최근 폭발 없음'),
    ('hi60',     0.60, 1.00, '60일 고가 근접'),
    ('upwick',   0.00, 0.60, '위꼬리 짧음'),
    ('spk20',    0.00, 0.70, '급등일 과다 아님'),
    ('ma60_gap', 0.00, 0.80, '60일선 과열 아님'),
]

# 점수는 5점 만점(2026-12-02 사용자 요청 — 예전엔 내부 0~10점을 화면에서만 ÷2로 보여줬다). 조건 하나 = 0.5점.
# 예전(10점 만점) 값과의 환산: 새 점수 = 예전 점수 / 2. 예전 파일은 _normalize_points가 읽을 때 환산한다.
POINT_PER_CONDITION = 0.5
POINTS_MAX = 5.0      # 파일에 'points_max'로 남긴다 — 없으면 예전(10점 만점) 파일
MIN_POINTS = 3.0      # 이 점수 미만은 노출하지 않는다(예전 6점, ★3.0 이상).
# 2026-11-29 5 → 6(사용자 결정). 2년 재현(24.9~26.11, 당일 종가 진입, 10일, 시장 대비 P1/P2/P3)에서
#   (9/14 이후는 공식 등락률·정규장 종가로 다시 계산 — job/backfill_kr_official_close.py, 2026-11-29)
#   5점 종목: -2.18 / -0.93 / +0.27%p (232건). P1·P2는 뚜렷한 음수, P3는 표본이 작고 0 근처.
#   상위10 전체: 5점↑ +1.01/+0.79/-0.31%p(전체 +0.79) → 6점↑ +1.16/+0.87/-0.36%p(전체 +0.90), 하루 평균 9.4 → 9.1종목.
#   (처음엔 20:00 종가 기준 pkl로 계산해 P3 5점 -1.11%p로 '세 기간 모두 음수'라 적었는데, 정확한 값으로는 아니었다.)
#   (수급 강등도 2026-11-29 폐지돼 이제 '관심' 등급은 나오지 않는다 — 3~3.5점 매수, 4점↑ 적극매수.)
MAX_N = 8             # 최종 노출 상한
# 2026-11-29 10 → 8(사용자 결정). 2년 재현(24.9~26.11, 정규장 값·공식 등락률, 당일 종가 진입 10일, 유동성 유니버스 평균 대비,
#   scratchpad rs/panel.py·topn_sector.py): 상위10 +1.18/+0.82/+0.09%p(전체 +0.92, t 3.02) → 상위8 +1.39/+1.05/+0.15%p
#   (전체 +1.12, t 3.39), 세 기간 모두 8개가 낫다. 순위별로 9~10위가 +0.09%p로 가장 약했다(1~3위 +1.00, 4~8위 +0.9~1.3).
#   하루 평균 9.1 → 7.4종목. 모의 fire도 상위 전체를 사므로 매수 종목 수가 같이 준다(현금 소진 완화).

# 2026-11-29 '15:20 목록 고정'(사용자 결정): 추천은 20:30까지 5분마다 계속 만들지만(사후 검증용 후보 로그),
# 15:30 이후 회차는 동시호가·애프터마켓 가격이 반영돼 15:21에 실제로 산 목록과 달라진다(예: 183300은 11/19 16:35부터
# 9점으로 들어왔는데 15:20엔 후보도 아니었다). 백테스트 가정(15:20 신호 → 당일 종가 매수)과 맞는 건 15:20 목록이라,
# 화면은 그날 15:20 이후엔 이 회차 결과를 '확정 목록'으로 보여주고 이후 변경분은 '정규장 마감 후 참고'로 따로 보여준다
# (load_display_picks). fire(15:21)는 원래 15:20 파일을 사므로 동작 변화 없음.
FREEZE_HHMM = '1520'
# 2026-12-02 '정규장 마감 후 참고' 표는 16:00 회차부터 보여준다(사용자 요청). 15:25~15:55 회차는 동시호가·애프터마켓 가격이
# 막 섞이는 구간이라 값이 흔들려서, 16:00 이전엔 확정 목록만 보이고 after_close는 붙이지 않는다(과거 날짜는 파일이 20:30까지 있어 그대로 보인다).
AFTER_CLOSE_SHOW_HHMM = '1600'
CANDIDATE_LOG_N = 60  # 사후 검증용으로 남길 후보 수(게이트 통과자 점수순)
STRONG_POINTS = 4.0   # 적극매수 경계(예전 8~9점 = 새 4~4.5점, 초과 +1.0~+1.4%p, 하락확률 0.88~0.91배)
BUY_POINTS = 3.0      # 매수 경계(예전 6점)

# 2026-10-05: ka10059의 기관 순매수는 장중엔 일부 종목만 잠정치가 나오고 나머지는 0으로 온다.
# 추천 이력 실측(9/23~10/2) 기관=0 비율: 10시대 33~37%, 13시대 18~28%, 15시대 6~16%, 16시 이후 1%.
# 장 마감 후 값은 네이버 수급과 상관 1.0으로 일치 — 즉 장중 0은 '0원'이 아니라 '미집계'다.
# 이 시각 전의 기관 0은 None(미집계)으로 바꿔 '집계 전'으로 표시하고, 오늘 앞 사이클의 정상값이
# 있으면 그걸로 메운다(_carry_forward_flow).
INST_FINAL_HOUR = 16

# 2026-09-22: 외국인/기관 순매수 직전 정상값 캐시(종목코드 -> {'date','foreign','institution'}).
# ka10059가 간헐적으로(그 사이클에 조회된 종목 전부 동시에) 빈 값을 줄 때가 있는데
# (get_investor_trend() docstring의 실측 사례 참고), 그럴 때 0으로 표시하면 "갑자기 수급이
# 빠졌다"는 착각을 준다. 이번 사이클에 못 받은 필드만 직전 정상값으로 메운다.
# ⚠️ 프로세스 재시작하면 비워진다 — 의도적이다. 순매수는 그날 누적치라 날짜가 바뀌면
# 무의미해지므로, 캐시된 날짜가 오늘이 아니면 쓰지 않는다(아래 _carry_forward_flow).
_LAST_FLOW: Dict[str, Dict] = {}

# ── 외국인 지분율 급증 (2026-11-14, 화면 참고 표시용 — 점수/등급엔 넣지 않는다) ─────────
# 근거(세션 분석, 네이버 수급 2026-07-09~10-30, 유동성 유니버스 40,193건, 10일 시장 대비):
#   5일간 외국인 지분율 +1%p↑ 1,991건 +1.06%p 승률 44% / +2%p↑ 489건 +2.80%p 승률 51% (전체 승률 39%)
#   표본이 4개월뿐이고 평균을 일부 대박 종목이 끌어올린 모양이라 아직 점수에 넣지 않는다 — 2027 초 재검증.
#   예: 삼성E&A 10/22~29 지분율 37.7→41.8%(+4%p), 외국인 약 4,800억 순매수 뒤 계단식 상승.
# 데이터: AutoSales.py 12_collect_investor_flow.py가 평일 18:40 쓰는 investor_flow.pkl(원자적 os.replace).
#   장중에는 '전 거래일까지' 값이다. 파일 mtime이 바뀔 때만 다시 읽는다(하루 1회 수준 — 가격 pkl과 달리
#   쓰는 쪽이 하루 한 번이라 잠금 충돌 여지가 작고, 실패해도 표시만 빠진다).
INVESTOR_FLOW_PATH = r'C:\my-project\AutoSales.py\data\investor_flow.pkl'
FOREIGN_SURGE_DAYS = 5        # 지분율 변화를 보는 거래일 수
FOREIGN_SURGE_PP = 2.0        # 이 %p 이상이면 '급증'
FOREIGN_SURGE_LIST_N = 20     # 화면 목록 최대 개수
FOREIGN_SURGE_SHOW_MIN_POINTS = 2.0   # 화면이 이 점수(5점 만점) 미만 행을 숨긴다(interesting_stocks.html MS_SUB_MIN_SCORE5와 같게)
# 2026-12-03 현재 보유 비중 최소 기준 — 미만이면 화면에서 회색 배경(행은 남긴다. interesting_stocks.html MS_FOREIGN_SURGE_MIN_HOLD와 같게).
# 근거(키움 ka10008 외국인 지분율 2024-09~2026-11, 2,012종목, 유동성 유니버스, 지분율 2거래일 지연 반영, 10일 시장 대비):
#   5일 +2%p 급증 전체 4,963건 +0.61%p / 보유 3~5% -0.87, 5~7% -1.45, 7~10% +0.86, 10~15% +2.62, 20%↑ +2.40%p
#   보유 10%↑만 1,773건 +2.38%p(기간별 24.9~25.8 +1.07 / 25.9~26.8 +2.65 / 26.9~ +3.08), 10일 내 -10%↓ 29%→25%.
#   15·20%로 올려도 나아지지 않음. 5일 전 비중 0~2% 바닥에서 튄 급증은 -1.52%p(승률 36%) — 빛샘전자(11/23 1.95→11/27 4.90%) 사례.
#   점수 2↑ 안에서도 전체 +0.66 → 보유 10%↑ +2.33%p. 1거래일 지연으로 해도 결론 같음.
FOREIGN_SURGE_MIN_HOLD = 10.0
_FOREIGN_CACHE: Dict = {'mtime': None, 'table': None}


def _foreign_hold_table() -> Optional[pd.DataFrame]:
    """종목코드 index, 컬럼 date/hold/chg5/net5_eok(5일 외국인 순매수 억원). 실패하면 None."""
    try:
        mtime = os.path.getmtime(INVESTOR_FLOW_PATH)
    except OSError:
        return None
    if _FOREIGN_CACHE['mtime'] == mtime:
        return _FOREIGN_CACHE['table']
    try:
        f = pd.read_pickle(INVESTOR_FLOW_PATH)
    except Exception as e:
        _log.error('외국인 지분율 데이터 읽기 실패: %s', e)
        return _FOREIGN_CACHE['table']
    f = f.sort_values(['ticker', 'date'])
    g = f.groupby('ticker')
    k = FOREIGN_SURGE_DAYS
    f['chg5'] = f['foreign_hold_ratio'] - g['foreign_hold_ratio'].shift(k)
    f['net_amt'] = f['foreign_net_qty'] * f['close']
    f['net5_eok'] = g['net_amt'].transform(lambda s: s.rolling(k).sum()) / 1e8
    last = g.tail(1).set_index('ticker')
    table = pd.DataFrame({'date': last['date'].astype(str).str[:10], 'hold': last['foreign_hold_ratio'],
                          'chg5': last['chg5'], 'net5_eok': last['net5_eok']})
    table.index = table.index.astype(str).str.zfill(6)
    _FOREIGN_CACHE.update(mtime=mtime, table=table)
    return table


# ── 조용하던 종목의 첫 급등 (2026-11-14, 화면 참고 표시용 — 매수 대상 아님) ──────────────
# 오늘 크게 오른 종목 중 '처음 터진' 것. 근거(2년 유동성 유니버스, 오늘 +8~15%, 10일 시장 대비 P1/P2/P3):
#   +8~15% 전체 12,733건                        -1.04/+0.00/-1.33%p (이미 달린 종목의 급등은 확실히 나쁨)
#   직전 20거래일 +8%↑ 없음                      +0.45/-0.11/-0.38   ← 20일로는 부족
#   직전 60거래일 +8%↑ 없음                      +0.63/+0.28/+0.49   ← 세 기간 모두 플러스(n=624)
#   직전 120거래일 +8%↑ 없음                     -0.74/+1.10/+8.20   (n=174, 표본 부족·불안정)
#   60일 없음 + 60일선 이격 하위60% + 종가위치 0.7↑  +0.79/+0.62/+2.33 (n=241, 10일 평균 +1.3%, 승률 50%)
#   그 안에서 등락 8~10% +0.90/+1.12/+4.81, 10~12% +0.68/-2.29/-4.21 — 10% 넘는 첫 급등은 아직 불안정.
#   하루 평균 0.6종목 정도로 드물다. 표본이 작아 점수/매수엔 넣지 않는다.
# 데이터: universe_snapshot.py의 clv / big8_60(오늘 제외 직전 60거래일 +8%↑ 날 수).
FIRST_JUMP_CHG_MIN, FIRST_JUMP_CHG_MAX = 8.0, 15.0
FIRST_JUMP_QUIET_DAYS = 60       # big8_60 정의와 맞출 것(스냅샷 쪽 rolling 60)
FIRST_JUMP_MA60_PCT = 0.60       # 60일선 이격 백분위 상한(유동성 유니버스 안에서)
FIRST_JUMP_CLV_MIN = 0.7         # 종가위치 하한(고가 근처 마감)


def _first_jump_list(uni: pd.DataFrame, pick_codes: List[str], fhold: Optional[pd.DataFrame]) -> Optional[List[Dict]]:
    """조건을 만족하는 종목 목록(등락률 높은순). 스냅샷에 clv/big8_60이 없으면(구버전) None."""
    if 'big8_60' not in uni.columns or 'clv' not in uni.columns:
        return None
    ma_pct = uni['ma60_gap'].rank(pct=True)
    m = ((uni['chg'] >= FIRST_JUMP_CHG_MIN) & (uni['chg'] < FIRST_JUMP_CHG_MAX)
         & (uni['big8_60'] == 0) & (ma_pct <= FIRST_JUMP_MA60_PCT) & (uni['clv'] >= FIRST_JUMP_CLV_MIN))
    out = []
    for r in uni[m].sort_values('chg', ascending=False).itertuples():
        out.append({
            'stock_code': r.code, 'stock_name': r.name,
            'current_price': _num(r.close), 'today_price_change_pct': _num(r.chg, 2),
            'trading_value_change_pct': round(_num(r.tvr) * 100, 0) if _num(r.tvr) is not None else None,
            'current_trading_value': _num(r.today_tv),   # 2026-11-29 화면 거래대금 칸용. 이전 파일엔 없음
            'clv': _num(r.clv, 2), 'ma60_gap': _num(r.ma60_gap, 1),
            'points': _pts(r.points), 'in_picks': r.code in pick_codes,
            **_foreign_info(fhold, r.code),
        })
    return out


def _foreign_info(table: Optional[pd.DataFrame], code: str) -> Dict:
    if table is None or code not in table.index:
        return {'foreign_hold_ratio': None, 'foreign_hold_chg5': None, 'foreign_net5_eok': None, 'foreign_flow_date': None}
    r = table.loc[code]
    return {'foreign_hold_ratio': _num(r['hold'], 2), 'foreign_hold_chg5': _num(r['chg5'], 2),
            'foreign_net5_eok': _num(r['net5_eok'], 0), 'foreign_flow_date': r['date']}


def _carry_forward_flow(stk_cd: str, flow: Optional[Dict]) -> Optional[Dict]:
    """flow의 foreign/institution이 None(이번 사이클에 못 받음)이면 오늘자 직전 정상값으로
    채운다. 정상적으로 받은 필드는 캐시를 그 값으로 갱신한다."""
    if flow is None:
        return None
    today = datetime.date.today().isoformat()
    cached = _LAST_FLOW.get(stk_cd)
    cached = cached if (cached and cached.get('date') == today) else {'date': today}
    for key in ('foreign', 'institution'):
        if flow.get(key) is None:
            flow[key] = cached.get(key)   # 캐시에도 없으면(오늘 첫 조회) None 그대로 — '-' 표시
        else:
            cached[key] = flow[key]
    cached['date'] = today
    _LAST_FLOW[stk_cd] = cached
    return flow


def _load_snapshot() -> Optional[Dict]:
    """스냅샷 JSON을 읽는다. 쓰는 쪽(os.replace)과 겹치면 PermissionError가 날 수 있어 짧게 재시도."""
    for attempt in range(3):
        try:
            with open(SNAPSHOT_PATH, 'r', encoding='utf-8') as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except (PermissionError, json.JSONDecodeError):
            time.sleep(0.5 * (attempt + 1))
    return None


def score_universe(rows: List[Dict], today_iso: str) -> pd.DataFrame:
    """스냅샷 행 -> 오늘자 유동성 유니버스 + 백분위/점수/게이트 컬럼이 붙은 DataFrame."""
    df = pd.DataFrame(rows)
    if df.empty:
        return df
    df = df[(df['date'] == today_iso)
            & (df['close'] >= UNIVERSE_MIN_CLOSE)
            & (df['amt20'] >= UNIVERSE_MIN_AMT20)].copy()
    if df.empty:
        return df
    df['points'] = 0.0
    met = []
    for feat, lo, hi, _desc in CONDITIONS:
        pct = df[feat].rank(pct=True)
        ok = (pct >= lo) & (pct <= hi)
        df['points'] += ok.astype(float) * POINT_PER_CONDITION
        met.append(ok.rename(feat))
    df['met'] = pd.concat(met, axis=1).apply(lambda r: [f for f, v in r.items() if v], axis=1)
    df['hi60_pct'] = df['hi60'].rank(pct=True)
    df['gate'] = ((df['chg'] >= CHG_MIN) & (df['chg'] < CHG_MAX)
                  & (df['rng_x'] < EXPLODE_X) & (df['max_rx10'] < EXPLODE_X))
    df['rank_key'] = df['points'] + df['hi60_pct'] * 0.01   # 동점은 60일 고가 근접순(백테스트와 동일)
    return df


def _label(points: float, both_selling: bool) -> Tuple[str, Optional[str]]:
    """(등급, 화면 툴팁용 메모). 등급은 점수로만 정한다.

    2026-11-29 '외국인·기관 둘 다 순매도면 관심으로 강등' 폐지(사용자 결정). 근거였던 -3.11%p(47건)는 장 마감 후
    확정 수급으로 잰 값인데, 추천을 만드는 장중(15:20 포함) 수급은 잠정치다 — 기관은 15시대에도 25%가 '집계 전'이고,
    값은 애프터마켓 거래까지 쌓여 20:00이 지나야 확정된다(11/16~27 추천 로그: 19:30에도 94%가 최종값과 달랐다).
    실례: 003350 11/18 15:20 외국인 -0.55억·기관 -1.88억으로 '관심' 강등 → 16:40 +4.85억·+0.80억으로 '적극매수'.
    수급 숫자는 화면에 참고로 계속 보여주고, 둘 다 순매도면 메모만 붙인다. 키움 ka10059 2년 확정 수급으로 다시 검증 예정."""
    base = '적극매수' if points >= STRONG_POINTS else ('매수' if points >= BUY_POINTS else '관심')
    if both_selling:
        return base, '외국인·기관 모두 순매도(장중 잠정치, 등급에는 반영하지 않음)'
    return base, None


def _pts(v) -> float:
    """점수 저장용 — 0.5 단위라 float 오차 없이 그대로 두고 소수 1자리로 정리한다."""
    return round(float(v), 1)


def _normalize_points(data: Optional[Dict]) -> Optional[Dict]:
    """2026-12-02 이전 파일(10점 만점, 'points_max' 없음)을 5점 만점으로 환산한다(points ÷ 2).
    picks / candidates / foreign_surge / first_jump 의 points가 대상. 이미 5점 만점이면 그대로."""
    if not data or data.get('points_max') is not None:
        return data
    for key in ('picks', 'candidates', 'foreign_surge', 'first_jump'):
        for row in data.get(key) or []:
            if isinstance(row, dict) and row.get('points') is not None:
                row['points'] = round(float(row['points']) / 2, 1)
    data['points_max'] = POINTS_MAX
    return data


def _upside_tier(label: str) -> str:
    # 등급과 어긋나지 않게 등급에서 파생한다
    if label == '적극매수':
        return '상승여력 높음'
    if label == '매수':
        return '상승여력 보통'
    return '상승여력 낮음'


_DESC = {feat: desc for feat, _lo, _hi, desc in CONDITIONS}


def _num(v, nd: Optional[int] = None):
    """NaN/inf/None -> None (json.dump가 NaN을 그대로 써서 브라우저 JSON 파싱이 깨지는 것 방지)."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x != x or x in (float('inf'), float('-inf')):
        return None
    return round(x, nd) if nd is not None else x


def generate_picks(max_n: int = MAX_N) -> Optional[Dict]:
    from app.repository.stocks.stocks import get_logo_urls_by_codes  # 지연 import(위 주석 참고)

    started = time.perf_counter()
    snap = _load_snapshot()
    if not snap:
        _log.error('관심종목 추천: 전 종목 스냅샷 없음(%s) — 2_finding 스크립트가 아직 안 돌았거나 실패', SNAPSHOT_PATH)
        return None
    snap_at = datetime.datetime.fromisoformat(snap['generated_at'])
    age_min = (datetime.datetime.now() - snap_at).total_seconds() / 60
    if age_min > SNAPSHOT_MAX_AGE_MIN:
        _log.error('관심종목 추천: 스냅샷이 %.0f분 묵음(생성 %s) — 새 추천을 만들지 않는다', age_min, snap['generated_at'])
        return None

    today_iso = datetime.date.today().isoformat()
    uni = score_universe(snap.get('rows') or [], today_iso)
    if uni.empty:
        _log.error('관심종목 추천: 오늘자(%s) 유니버스가 비었음 — 스냅샷 %d행', today_iso, snap.get('count', 0))
        return None

    gated = uni[uni['gate']].sort_values('rank_key', ascending=False)
    qualified = gated[gated['points'] >= MIN_POINTS]
    # 2026-12-02 3일간 +RUN3_EXCLUDE_PCT% 이상 제외(RUN3_EXCLUDE_PCT 주석). 빈자리는 다음 순위로 채운다.
    # 기준일 정규장 종가를 못 찾으면(None) 제외하지 않는다.
    run_hhmm = datetime.datetime.now().strftime('%H%M')
    q_run3 = {c: _run3_pct(c, today_iso, run_hhmm, px) for c, px in zip(qualified['code'], qualified['close'])}
    over = [c for c, v in q_run3.items() if v is not None and v >= RUN3_EXCLUDE_PCT]
    run3_excluded = [{'stock_code': c, 'stock_name': n, 'run3_pct': q_run3[c], 'points': _pts(pt)}
                     for c, n, pt in zip(qualified['code'], qualified['name'], qualified['points']) if c in over]
    top = qualified[~qualified['code'].isin(over)].head(max_n)
    if run3_excluded:
        _log.info('관심종목 추천: 3일간 +%.0f%%↑ 제외 %d건 %s', RUN3_EXCLUDE_PCT, len(run3_excluded),
                  ', '.join('%s(%+.1f%%)' % (x['stock_name'], x['run3_pct']) for x in run3_excluded[:10]))

    inst_pending_window = datetime.datetime.now().hour < INST_FINAL_HOUR
    codes = top['code'].tolist()
    logos = get_logo_urls_by_codes(codes) if codes else {}

    fhold = _foreign_hold_table()
    picks = []
    flows_today: Dict[str, Optional[float]] = {}   # 종목코드 -> 외국인 순매수(금일, 원) — 외국인 급증 표에도 재사용
    for r in top.itertuples():
        flow = get_investor_trend(r.code, env='real')
        if flow is not None and inst_pending_window and flow.get('institution') == 0:
            flow['institution'] = None   # 장중 0 = 미집계 (INST_FINAL_HOUR 주석 참고)
        flow = _carry_forward_flow(r.code, flow)
        f_net = flow.get('foreign') if flow else None
        flows_today[r.code] = f_net
        i_net = flow.get('institution') if flow else None
        both_selling = f_net is not None and i_net is not None and f_net < 0 and i_net < 0
        label, note = _label(float(r.points), both_selling)
        today_tv = _num(r.today_tv)
        flow_ratio = None
        if flow and today_tv and today_tv > 0:
            flow_ratio = _num(((f_net or 0) + (i_net or 0)) / today_tv, 4)
        tvr = _num(r.tvr)
        picks.append({
            'stock_code': r.code,
            'stock_name': r.name,
            'logo_url': logos.get(r.code),
            'today_price_change_pct': _num(r.chg, 2),
            'trading_value_change_pct': round(tvr * 100, 2) if tvr is not None else None,
            'current_trading_value': today_tv,
            'current_price': _num(r.close),
            'run3_pct': _run3_pct(r.code, today_iso, run_hhmm, r.close),   # 3일간 등락률(RUN3_DAYS 주석)
            'foreign_net': f_net,
            'institution_net': i_net,
            # 장중 기관 미집계(화면에 '집계 전'). 조회 실패(flow None)와 구분한다
            'institution_pending': bool(flow and i_net is None and inst_pending_window),
            'flow_ratio': flow_ratio,
            'points': _pts(r.points),
            'score': round(float(r.points) / POINTS_MAX, 2),
            'score_detail': '충족: ' + ', '.join(_DESC[f] for f in r.met) + ' / 미충족: '
                            + ', '.join(desc for f, desc in _DESC.items() if f not in r.met),
            'label': label,
            'label_note': note,
            'upside_tier': _upside_tier(label),
            'news': get_stock_news(r.name, limit=3),
            **_foreign_info(fhold, r.code),
        })

    # 외국인 지분율 급증 목록 — 유동성 유니버스 전체에서(게이트/점수 무관), 참고 표시용
    first_jump = _first_jump_list(uni, codes, fhold)

    foreign_surge = []
    if fhold is not None:
        u = uni.set_index('code')
        cand = fhold[(fhold['chg5'] >= FOREIGN_SURGE_PP) & fhold.index.isin(u.index)]
        for code, fr in cand.sort_values('chg5', ascending=False).head(FOREIGN_SURGE_LIST_N).iterrows():
            ur = u.loc[code]
            tvr_s = _num(ur['tvr'])
            # 2026-12-02: 외국인 순매수(금일, 원) 칸. 추천 종목은 위에서 이미 조회한 값을 쓰고, 나머지는 화면에 실제로 보이는
            # 행(점수 FOREIGN_SURGE_SHOW_MIN_POINTS↑)만 ka10059로 조회한다(추가 호출 최대 약 12건/회). 실패하면 None('-').
            if code in flows_today:
                f_today = flows_today[code]
            elif float(ur['points']) >= FOREIGN_SURGE_SHOW_MIN_POINTS:
                fl = _carry_forward_flow(code, get_investor_trend(code, env='real'))
                f_today = fl.get('foreign') if fl else None
                flows_today[code] = f_today
            else:
                f_today = None
            foreign_surge.append({
                'stock_code': code, 'stock_name': ur['name'],
                'current_price': _num(ur['close']), 'today_price_change_pct': _num(ur['chg'], 2),
                # 2026-11-29: 화면 표에 거래대금·거래대금 증가율 칸 추가(추천 표와 같은 정의). 이전 파일엔 없음
                'current_trading_value': _num(ur['today_tv']),
                'trading_value_change_pct': round(tvr_s * 100, 0) if tvr_s is not None else None,
                'points': _pts(ur['points']), 'in_picks': code in codes,
                # 2026-12-02: 3일간 등락률(오늘 포함, 정규장 종가 기준 — RUN3_DAYS 주석). 같은 날 앞서 넣은 '직전 3일 등락률'
                # (prev3_chg_pct, 스냅샷 ret3_prev = 애프터마켓 종가·오늘 제외)을 대체한다.
                'run3_pct': _run3_pct(code, today_iso, run_hhmm, ur['close']),
                'foreign_net': f_today,   # 금일 외국인 순매수(원, 장중 잠정치). 2026-12-02 추가 — 이전 파일엔 없음
                'foreign_hold_ratio': _num(fr['hold'], 2), 'foreign_hold_chg5': _num(fr['chg5'], 2),
                'foreign_net5_eok': _num(fr['net5_eok'], 0), 'foreign_flow_date': fr['date'],
            })

    picked = set(codes)
    feat_cols = ['chg', 'tvr', 'tv5_20', 'atr_n', 'rng_x', 'vr5_20', 'vr20_60', 'max_rx10', 'hi60', 'upwick', 'spk20', 'ma60_gap']
    candidates_log = []
    for r in gated.head(CANDIDATE_LOG_N).itertuples():
        item = {'stock_code': r.code, 'stock_name': r.name, 'current_price': _num(r.close),
                'points': _pts(r.points), 'picked': r.code in picked}
        for c in feat_cols:
            item[c] = _num(getattr(r, c), 4)
        candidates_log.append(item)

    now = datetime.datetime.now()
    fixed_flow = _fixed_list_flow(now, picks) if not inst_pending_window else None
    result = {
        'generated_at': now.isoformat(timespec='seconds'),
        'scheme': 'v2',
        'points_max': POINTS_MAX,                  # 5점 만점(없으면 예전 10점 만점 파일 — _normalize_points)
        'snapshot_at': snap['generated_at'],
        'candidate_count': int(len(uni)),          # 오늘 유동성 유니버스 크기
        'prescreened_count': int(len(gated)),      # 게이트(등락 4~12%, 폭발 제외) 통과 수
        'run3_excluded': run3_excluded,            # 2026-12-02 3일간 +20%↑로 추천에서 뺀 후보(점수 기준 통과분)
        'picks': picks,
        'candidates': candidates_log,              # 사후 검증용(화면 미사용)
        'foreign_surge': foreign_surge,            # 외국인 지분율 5일 +2%p↑ (참고 표시용)
        # 2026-12-02: 16시 이후 회차만 — 그날 15:20 확정 목록 종목의 최신 수급(load_display_picks가 덮어씀)
        'fixed_flow': fixed_flow,
        'foreign_surge_rule': '외국인 지분율 %d거래일 +%.0f%%p 이상, 현재 보유 %.0f%% 미만은 회색' % (
            FOREIGN_SURGE_DAYS, FOREIGN_SURGE_PP, FOREIGN_SURGE_MIN_HOLD),
        'first_jump': first_jump,                  # 조용하던 종목의 첫 급등 (참고 표시용)
        'first_jump_rule': '오늘 +%.0f~%.0f%%, 직전 %d거래일 +8%%↑ 없음, 60일선 이격 하위 %.0f%%, 종가위치 %.1f↑' % (
            FIRST_JUMP_CHG_MIN, FIRST_JUMP_CHG_MAX, FIRST_JUMP_QUIET_DAYS, FIRST_JUMP_MA60_PCT * 100, FIRST_JUMP_CLV_MIN),
        # 2026-11-17 문구 수정(사용자 지적): 예전 문구 '조용하던 종목이 완만하게 움직이기 시작한'은 아래
        # '조용하던 종목의 첫 급등' 표와 헷갈리고 실제 기준(오늘 +4~12% 게이트 + 10개 조건 점수)을 말하지 않았다.
        'disclaimer': ('오늘 +%.0f~%.0f%% 오른 종목 중 변동성·거래대금이 과열되지 않고 60일 고가에 가까운지 등 '
                       '%d개 조건으로 채점해(★ 5점 = %d개 모두 충족) %.1f점 이상 상위 %d개를 보여주는 참고용 순위입니다. '
                       '최근 3거래일 동안 +%.0f%% 이상 오른 종목은 뺍니다. '
                       # 2026-12-02 3일간 제외 반영 수치(2024-09~2026-11 재현 패널, 현행 +1.19 → +1.28%p, 기간별 +1.19~+1.37%p)
                       '2년 백테스트(장 마감 신호 → 당일 종가 매수, 10일 보유) 기준 시장 평균 대비 +1.3%%p(기간별 +1.2~+1.4%%p)였고, '
                       '장중 결과는 그날 일부 데이터 기준이라 검증되지 않았습니다. 실제 매수 여부와 손익 책임은 본인에게 있습니다.') % (
            CHG_MIN, CHG_MAX, len(CONDITIONS), len(CONDITIONS), MIN_POINTS, MAX_N, RUN3_EXCLUDE_PCT),
    }

    day_dir = picks_day_dir(now.strftime('%Y%m%d'))
    os.makedirs(day_dir, exist_ok=True)
    ts = now.strftime('%Y%m%d_%H%M')
    with open(os.path.join(day_dir, f'picks_{ts}.json'), 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    with open(os.path.join(_OUT_DIR, 'latest.json'), 'w', encoding='utf-8') as f:
        json.dump(result, f, ensure_ascii=False, indent=2)

    _log.info('관심종목 추천(v2) 생성: 유니버스 %d -> 게이트 %d -> %g점↑ %d -> 최종 %d건 '
              '(스냅샷 %s, %.0f분 전, 소요 %.1f초)',
              len(uni), len(gated), MIN_POINTS, len(qualified), len(picks),
              snap['generated_at'], age_min, time.perf_counter() - started)

    # 2026-12-03: 화면 그래프 버튼용 — 추천 + 외국인 급증·첫 급등(화면에 보이는 행) 종목 중 오늘 그래프가 없는 것만 만든다.
    # 정규장 마감 후 참고 표의 종목은 이 회차들의 picks라 위에 포함된다. JSON은 이미 썼으므로 생성이 늦어져도 추천은 안 막힌다.
    try:
        graph_targets = {p['stock_code']: p['stock_name'] for p in picks}
        for fs in foreign_surge:
            if fs.get('points') is not None and float(fs['points']) >= FOREIGN_SURGE_SHOW_MIN_POINTS:
                graph_targets.setdefault(fs['stock_code'], fs['stock_name'])
        # 2026-12-03: '조용하던 종목의 첫 급등' 표(화면에 보이는 ★2.0↑ 행)에도 그래프 버튼이 생겨 대상에 추가
        for fj in (first_jump or []):
            if fj.get('points') is None or float(fj['points']) >= FOREIGN_SURGE_SHOW_MIN_POINTS:
                graph_targets.setdefault(fj['stock_code'], fj['stock_name'])
        ensure_pick_graphs(graph_targets, now.strftime('%Y%m%d'))
    except Exception as e:
        _log.error('추천종목 그래프 생성 요청 실패: %s', e)
    return result


# ── 추천종목 화면 그래프 (2026-12-03) ──────────────────────────────────────────────────────
# 추천 / 정규장 마감 후 참고 / 외국인 지분율 급증 표의 '추천 점수' 칸 그래프 버튼이 여는 이미지. 실시간 탭과 같은 이미지
# (F:\interest_stocks\{년}\{월}\{일}\{날짜} {종목명} [{코드}].webp, /image/stock-graphs/interest/)이고, 없을 때만
# AutoSales job/5-1_generate_picks_graph.py(실시간 탭과 같은 차트 코드)로 만든다. 화면은 같은 규칙으로 파일명을 조립한다
# (interesting_stocks.html msPickGraphUrl — 파일명 규칙을 바꾸면 양쪽을 같이 고칠 것).
GRAPH_DIR_ROOT = r'F:\interest_stocks'
GRAPH_SCRIPT = r'C:\my-project\AutoSales.py\job\5-1_generate_picks_graph.py'
GRAPH_PYTHON = r'C:\my-project\AutoSales.py\venv\Scripts\python.exe'
GRAPH_MAX_TRIES = 3          # 같은 날 같은 종목을 이만큼 시도해도 안 생기면(pkl 없음·거래정지 등) 포기한다
_graph_tries: Dict[str, int] = {}
_graph_lock = threading.Lock()
_graph_running = False


def _pick_graph_path(date_str: str, code: str, name: str) -> str:
    return os.path.join(GRAPH_DIR_ROOT, date_str[:4], date_str[4:6], date_str[6:8],
                        '%s %s [%s].webp' % (date_str, name, code))


def _graph_worker(pairs: List[Tuple[str, str]], date_str: str):
    global _graph_running
    try:
        from job.batch_process import _run_subprocess   # 지연 import(순환 방지, 위 주석)
        argv = [GRAPH_PYTHON, '-u', '-X', 'utf8', GRAPH_SCRIPT] + ['%s=%s' % (c, n) for c, n in pairs]
        _run_subprocess(argv, cwd=os.path.dirname(os.path.dirname(GRAPH_SCRIPT)))
        made = [c for c, n in pairs if os.path.exists(_pick_graph_path(date_str, c, n))]
        _log.info('추천종목 그래프: 요청 %d건 중 %d건 파일 확인', len(pairs), len(made))
    except Exception as e:
        _log.error('추천종목 그래프 생성 실패: %s', e)
    finally:
        with _graph_lock:
            _graph_running = False


def ensure_pick_graphs(targets: Dict[str, str], date_str: str) -> int:
    """targets: 종목코드 -> 종목명. 오늘 그래프 파일이 없는 종목만 백그라운드 스레드로 만든다. 요청 건수를 돌려준다."""
    global _graph_running
    with _graph_lock:
        if _graph_running:
            return 0                       # 앞 회차가 아직 그리는 중 — 다음 회차(5분 뒤)에 남은 것을 다시 본다
        todo = []
        for code, name in targets.items():
            if os.path.exists(_pick_graph_path(date_str, code, name)):
                continue
            key = date_str + code
            if _graph_tries.get(key, 0) >= GRAPH_MAX_TRIES:
                continue
            _graph_tries[key] = _graph_tries.get(key, 0) + 1
            todo.append((code, name))
        if not todo:
            return 0
        _graph_running = True
    _log.info('추천종목 그래프 생성 요청: %d종목 %s', len(todo), ','.join(c for c, _ in todo[:10]))
    threading.Thread(target=_graph_worker, args=(todo, date_str), name='pick-graphs', daemon=True).start()
    return len(todo)


def log_config():
    """서버 시작 시 실제 적용 값을 한 줄로 남긴다(재시작 후 새 값 반영 확인용)."""
    _log.info('[config] interest_stock_picks v2: 스케줄 %s [%s], 등락 %.0f~%.0f%%, 폭발 %.0f배 미만, 유니버스 종가 %d↑ 20일거래대금 %.0f억↑, '
              '점수(5점 만점) %g점↑ 상위 %d, 화면 확정=%s:%s 회차(이후는 정규장 마감 후 참고), 적극매수 %g점↑/매수 %g점↑, 외국인 지분율 급증=%d일 +%.1f%%p↑(최대 %d, 보유 %.0f%% 미만 회색), '
              '첫 급등=+%.0f~%.0f%%/직전%d일 8%%↑없음/60일이격 하위%.0f%%/종가위치 %.1f↑, '
              '3일간 등락률(정규장 종가 기준)=%d거래일 %.0f%%↑ 추천 제외·화면 강조, '
              '그래프=추천+외국인급증·첫급등(★%.1f↑) 종목 중 오늘 파일 없는 것만 생성(종목당 최대 %d회 시도), 조건=%s',
              SCHEDULE_DESC, ' '.join('%sh:%sm' % (h, m) for _, h, m in SCHEDULE_CRONS),
              CHG_MIN, CHG_MAX, EXPLODE_X, UNIVERSE_MIN_CLOSE, UNIVERSE_MIN_AMT20 / 1e8,
              MIN_POINTS, MAX_N, FREEZE_HHMM[:2], FREEZE_HHMM[2:], STRONG_POINTS, BUY_POINTS,
              FOREIGN_SURGE_DAYS, FOREIGN_SURGE_PP, FOREIGN_SURGE_LIST_N, FOREIGN_SURGE_MIN_HOLD,
              FIRST_JUMP_CHG_MIN, FIRST_JUMP_CHG_MAX, FIRST_JUMP_QUIET_DAYS, FIRST_JUMP_MA60_PCT * 100, FIRST_JUMP_CLV_MIN,
              RUN3_DAYS, RUN3_EXCLUDE_PCT,
              FOREIGN_SURGE_SHOW_MIN_POINTS, GRAPH_MAX_TRIES,
              ','.join('%s[%.2f-%.2f]' % (f, lo, hi) for f, lo, hi, _ in CONDITIONS))


def run_interest_stock_picks():
    """스케줄러 등록용 래퍼 — 예외를 삼켜서 스케줄 전체가 죽지 않게 한다.
    ⚠️ 2026-09-24: 공휴일엔 원천 데이터가 전날 것 그대로라 5분마다 돌려봐야 결과가 똑같고,
    외국인/기관 순매수(ka10059) 조회까지 나가 API를 낭비한다 — is_krx_business_day()로 건너뛴다."""
    if not is_krx_business_day():
        return
    try:
        generate_picks()
    except Exception as e:
        _log.error('관심종목 추천 생성 실패: %s', e)


def load_latest_picks() -> Optional[Dict]:
    path = os.path.join(_OUT_DIR, 'latest.json')
    if not os.path.exists(path):
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return _normalize_points(json.load(f))
    except Exception as e:
        _log.error('관심종목 추천 로드 실패: %s', e)
        return None


def picks_day_dir(date_str: str) -> str:
    """YYYYMMDD -> logs/interest_stock_picks/<YYMM>/<DD> (2026-11-14 사용자 요청, 예: 2611/08).
    latest.json만 _OUT_DIR 바로 아래에 둔다. kiwoom_fire_strategy_mock._load_today_picks도 이 경로를 쓴다."""
    return os.path.join(_OUT_DIR, date_str[2:6], date_str[6:8])


def list_picks_files(date_str: str) -> List[str]:
    """그날 picks_<YYYYMMDD>_HHMM.json 전체 경로, 시간순. 새 구조(<YYMM>/<DD>/)에 없으면 예전
    평면 구조(_OUT_DIR 바로 아래)도 본다 — 2026-11-14 이전 파일 이전이 실패했을 때 대비."""
    prefix = f'picks_{date_str}_'
    for d in (picks_day_dir(date_str), _OUT_DIR):
        try:
            files = sorted(f for f in os.listdir(d) if f.startswith(prefix) and f.endswith('.json'))
        except OSError:
            continue
        if files:
            return [os.path.join(d, f) for f in files]   # 파일명이 picks_YYYYMMDD_HHMM.json이라 정렬 = 시간순
    return []


def list_picks_dates() -> List[str]:
    """추천 파일이 하나라도 있는 날짜(YYYYMMDD) 목록, 오름차순. 화면 달력 옆 ◀ ▶(데이터 있는
    이전/다음 날짜로 이동, 2026-11-29)용 — <YYMM>/<DD>/ 새 구조와 예전 평면 구조를 모두 본다."""
    pat = re.compile(r'^picks_(\d{8})_\d{4}\.json$')
    dates = set()

    def _scan(d):
        try:
            names = os.listdir(d)
        except OSError:
            return
        for name in names:
            m = pat.match(name)
            if m:
                dates.add(m.group(1))

    _scan(_OUT_DIR)
    try:
        months = [m for m in os.listdir(_OUT_DIR) if re.fullmatch(r'\d{4}', m)]
    except OSError:
        months = []
    for yymm in months:
        month_dir = os.path.join(_OUT_DIR, yymm)
        try:
            days = [d for d in os.listdir(month_dir) if re.fullmatch(r'\d{2}', d)]
        except OSError:
            continue
        for dd in days:
            _scan(os.path.join(month_dir, dd))
    return sorted(dates)


def _hhmm_of(path: str) -> str:
    return os.path.basename(path)[-9:-5]   # picks_YYYYMMDD_HHMM.json


def _reg_close_table() -> Dict:
    """kr_regular_session.csv → {'close': {(code, 'YYYY-MM-DD'): 정규장 종가}, 'dates': 거래일 오름차순}. 파일이 바뀔 때만 다시 읽는다."""
    try:
        mtime = os.path.getmtime(KR_REG_SESSION_CSV)
    except OSError:
        return _REG_CACHE
    if _REG_CACHE['mtime'] != mtime:
        try:
            df = pd.read_csv(KR_REG_SESSION_CSV, usecols=['code', 'date', 'reg_close'], dtype={'code': str, 'date': str})
            df = df[pd.to_numeric(df['reg_close'], errors='coerce') > 0]
            _REG_CACHE['close'] = {(c, d): float(v) for c, d, v in zip(df['code'], df['date'], df['reg_close'])}
            _REG_CACHE['dates'] = sorted(df['date'].unique())
            _REG_CACHE['mtime'] = mtime
        except Exception as e:
            _log.error('정규장 종가 캐시 읽기 실패(%s): %s', KR_REG_SESSION_CSV, e)
    return _REG_CACHE


def _run3_pct(code: str, date_iso: str, hhmm: str, price) -> Optional[float]:
    """3일간 등락률(%) — RUN3_DAYS 주석. hhmm은 회차 시각: 15:30 이후 회차는 그날 정규장 종가가 있으면 그 값을 쓴다
    (지난 날짜 소급용. 당일 실시간은 csv가 20:40에 갱신되므로 회차 가격 그대로). 기준일을 못 찾으면 None('-').
    ⚠️ 거래일 달력은 csv 날짜로 만든다 — 전날 20:40 갱신이 실패해 하루가 통째로 빠지면 기준일이 하루 밀린다.
    그래서 csv 마지막 날짜가 7일 넘게 묵었으면 계산하지 않는다."""
    t = _reg_close_table()
    if hhmm >= REGULAR_CLOSE_HHMM:
        price = t['close'].get((code, date_iso), price)
    try:
        price = float(price)
    except (TypeError, ValueError):
        return None
    if not price > 0:
        return None
    dates = t['dates']
    import bisect
    i = bisect.bisect_left(dates, date_iso)     # dates[:i] = 그날 이전 거래일
    if i < RUN3_DAYS:
        return None
    last_prev = dates[i - 1]
    if (datetime.date.fromisoformat(date_iso) - datetime.date.fromisoformat(last_prev)).days > 7:
        return None
    base = t['close'].get((code, dates[i - RUN3_DAYS]))
    if not base:
        return None
    return round((price / base - 1) * 100, 2)


def backfill_run3(start: str, end: str) -> int:
    """지난 picks 파일(YYYYMMDD start~end)의 picks / foreign_surge 행에 run3_pct를 채운다(2026-12-02 소급, 일회성).
    파일을 다시 쓰므로 tmp → os.replace로 원자적으로 바꾼다(모의 fire가 15:20 파일을 읽는 중일 수 있음). 반환: 고친 파일 수."""
    n = 0
    d = datetime.datetime.strptime(start, '%Y%m%d').date()
    last = datetime.datetime.strptime(end, '%Y%m%d').date()
    while d <= last:
        ds = d.strftime('%Y%m%d')
        for path in list_picks_files(ds):
            try:
                with open(path, 'r', encoding='utf-8') as f:
                    data = json.load(f)
            except Exception as e:
                _log.error('3일간 등락률 소급: 읽기 실패 %s: %s', path, e)
                continue
            hhmm = _hhmm_of(path)
            for key in ('picks', 'foreign_surge'):
                for row in data.get(key) or []:
                    if isinstance(row, dict) and row.get('stock_code'):
                        row['run3_pct'] = _run3_pct(row['stock_code'], d.isoformat(), hhmm, row.get('current_price'))
            tmp = path + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.replace(tmp, path)
            n += 1
        d += datetime.timedelta(days=1)
    return n


def _fixed_list_flow(now: datetime.datetime, picks: List[Dict]) -> Optional[Dict[str, Dict]]:
    """2026-12-02(사용자 지적: 21시에 기관 '집계 전'): 화면은 15:20 이후 15:20 회차를 확정 목록으로 고정해 보여주는데,
    그 파일의 외국인/기관 순매수는 15:20 시점 값이라 장중 미집계(기관 0 → None)가 밤까지 남았다.
    16시 이후 회차마다 확정 목록 종목의 최신 수급을 따로 담아 두고, load_display_picks가 그 값으로 덮어쓴다.
    이번 회차 picks에 있는 종목은 이미 조회한 값을 쓰고, 빠진 종목만 추가 조회한다(최대 MAX_N건).
    확정 파일 자체는 건드리지 않는다 — fire(15:21)·사후 검증은 15:20 원본을 본다."""
    files = [f for f in list_picks_files(now.strftime('%Y%m%d')) if _hhmm_of(f) <= FREEZE_HHMM]
    if not files:
        return None
    main = _read_json(files[-1])
    if not main:
        return None
    have = {p.get('stock_code'): p for p in picks}
    out = {}
    for p in main.get('picks') or []:
        code = p.get('stock_code')
        if not code:
            continue
        if code in have:
            q = have[code]
            out[code] = {'foreign': q.get('foreign_net'), 'institution': q.get('institution_net')}
            continue
        flow = _carry_forward_flow(code, get_investor_trend(code, env='real'))
        if flow:
            out[code] = {'foreign': flow.get('foreign'), 'institution': flow.get('institution')}
    return out


def _read_json(path: str) -> Optional[Dict]:
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return _normalize_points(json.load(f))
    except Exception as e:
        _log.error('관심종목 추천 로드 실패(%s): %s', path, e)
        return None


def load_display_picks(date_str: str) -> Optional[Dict]:
    """화면용: 그날 FREEZE_HHMM(15:20) 이후 회차가 있으면 15:20 결과를 '확정 목록'으로, 마지막 회차와 달라진 점을
    after_close로 붙여 반환한다(2026-11-29, FREEZE_HHMM 주석). 아직 15:20 전이면(또는 15:20 이후 회차가 없으면)
    마지막 회차를 그대로(fixed=False). 15:20 회차가 빠진 날은 15:20 이전 마지막 회차를 확정으로 쓴다."""
    if not date_str or not re.fullmatch(r'\d{8}', date_str):
        return None
    files = list_picks_files(date_str)
    if not files:
        return None
    latest_path = files[-1]
    if _hhmm_of(latest_path) <= FREEZE_HHMM:
        data = _read_json(latest_path)
        if data is not None:
            data['fixed'] = False
        return data
    before = [f for f in files if _hhmm_of(f) <= FREEZE_HHMM]
    if not before:                       # 15:20 전 회차가 하나도 없는 날(장애 등) — 마지막 회차를 그대로
        data = _read_json(latest_path)
        if data is not None:
            data['fixed'] = False
        return data
    main = _read_json(before[-1])
    latest = _read_json(latest_path)
    if main is None:
        return latest
    main['fixed'] = True
    main['fixed_hhmm'] = _hhmm_of(before[-1])
    if latest is not None and _hhmm_of(latest_path) >= AFTER_CLOSE_SHOW_HHMM:
        # 수급은 16시 이후 최신 값으로 덮어쓴다(_fixed_list_flow 주석). fixed_flow가 없는 예전 파일은
        # 최신 회차 picks에 같은 종목이 있을 때만 그 값을 쓴다.
        flows = dict(latest.get('fixed_flow') or {})
        for q in latest.get('picks') or []:
            flows.setdefault(q.get('stock_code'),
                             {'foreign': q.get('foreign_net'), 'institution': q.get('institution_net')})
        for p in main.get('picks') or []:
            fl = flows.get(p.get('stock_code'))
            if not fl:
                continue
            if fl.get('foreign') is not None:
                p['foreign_net'] = fl['foreign']
            if fl.get('institution') is not None:
                p['institution_net'] = fl['institution']
                p['institution_pending'] = False
        main['flow_updated_at'] = latest.get('generated_at')
        main_codes = [p.get('stock_code') for p in main.get('picks') or []]
        latest_picks = latest.get('picks') or []
        latest_codes = [p.get('stock_code') for p in latest_picks]
        main['after_close'] = {
            'generated_at': latest.get('generated_at'),
            'snapshot_at': latest.get('snapshot_at'),
            'new_picks': [p for p in latest_picks if p.get('stock_code') not in main_codes],
            'dropped': [{'stock_code': p.get('stock_code'), 'stock_name': p.get('stock_name')}
                        for p in main.get('picks') or [] if p.get('stock_code') not in latest_codes],
        }
    return main


def load_picks_for_date(date_str: str) -> Optional[Dict]:
    """특정 날짜(YYYYMMDD)에 생성된 추천 중 가장 마지막(최신) 결과를 반환한다.

    generate_picks()가 실행마다 latest.json과 별도로 picks_<YYYYMMDD_HHMM>.json도 남겨두므로
    (SCHEDULE_DESC), 화면에서 과거 날짜를 골랐을 때도 그날 마지막 생성분을 그대로
    다시 보여줄 수 있다 — 2026-09-21 날짜 검색 기능 추가. 그날 파일이 하나도 없으면 None."""
    if not date_str or not re.fullmatch(r'\d{8}', date_str):
        return None
    files = list_picks_files(date_str)
    if not files:
        return None
    path = files[-1]
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return _normalize_points(json.load(f))
    except Exception as e:
        _log.error('관심종목 추천 로드 실패(%s): %s', date_str, e)
        return None
