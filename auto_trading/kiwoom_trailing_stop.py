"""
키움 계좌 보유 종목 자동 청산.

━━━ 현재 운영 규칙 (2026-08-14~) ━━━
  (2026-10-01 현행화 — 아래 날짜 표기 이후 값이 여러 번 바뀌었다. 실제 값은 정의부 직접 확인)
  실전(KIWOOM_ENV=real): 손절 -6% + 보유 15영업일 상한. 트레일링 OFF. (v8 미소유 잔존분만 담당)
  모의(KIWOOM_ENV=mock): 손절 -6% + 보유 5영업일 상한. 트레일링 OFF. (2026-09-03 mock만 5로 재조정)
  환경별 분기는 MAX_HOLD_DAYS 정의부(max_hold_days_for) 주석 참고. TRAILING_ENABLED는 env 분기 없는 고정값.

  3년치(2023-04~2026-08, 신호 30,205건) 연도별 검증에서 트레일링이 4개 연도 '전부' 손실을
  냈다(현행 상회 0/4). 같은 신호에 청산만 바꾼 연도별 평균 %(왕복비용 0.2% 반영 전):
                              2023    2024    2025    2026    전체   비용후
    트레일링(최대15일)         -1.009  -1.290  -0.455  -0.384  -0.794  -0.994
    트레일링 튜닝(활성3/gap3)  -0.627  -0.724  -0.378  -0.362  -0.526  -0.726
    손절-6% + 5일 보유         -0.120  -0.075  +0.578  +0.705  +0.267  +0.067  ← 채택
  이 신호의 수익은 1~3일에 몰려 있는데(1일 +0.106% / 3일 +0.085% / 10일 -0.918% / 20일 -1.366%)
  트레일링은 +7%까지 올라야 켜지고 5%p 되돌릴 때까지 안 팔아, 수익 구간이 끝난 뒤에 나온다.
  ⚠️ 비용 후 +0.067%는 '간신히 본전 위'다. 2023·2024년은 개선 후에도 마이너스이고, pkl에
     상장폐지 종목이 빠져 있어(생존편향) 실제는 이보다 낮다.
  검증 스크립트: auto_trading/backtest/exit_validation_3y.py

━━━ 아래는 TRAILING_ENABLED=True로 되돌렸을 때의 규칙 (현재 비활성) ━━━
기본 전략 (수정하려면 아래 상수만 변경):
  - 손절            : -6%  → 전량 즉시 청산
  - 되돌림 손절     : 한 번이라도 +5%를 찍었던(트레일링 활성화된) 종목도 손절선은 동일하게 -6%
    → 전량 즉시 청산. 이익 구간까지 갔던 종목을 더 내주지 않기 위함(ARMED_GIVEBACK_STOP).
    ※ 현재 두 값이 같아 실질적인 동작 차이는 없다. 되돌림만 더 좁게 가져가려면
      ARMED_GIVEBACK_STOP만 STOP_LOSS_RATE보다 작은 폭으로 바꾸면 된다.
  - 목표가          : 비활성화(TARGET_RATES=[]). 익절은 전적으로 트레일링이 담당.
    고정 사다리(10/15/20%)는 상승 종목을 일찍 끊어 성과를 깎는 것으로 검증돼 껐다.
  - 트레일링 활성화 : 수익률 +7% 도달 후 고점 추적 시작
  - 트레일링 폭     : 고점 대비 -5%p 이탈 시 그 시점 잔여 수량의 1/3 매도
  - 최소 익절 보호선 : +3% (트레일링 청산선이 +3% 밑으로 내려가지 않도록 고정).
    활성화(+7%) - 폭(5%p) = +2% < 보호선(+3%)이라, 고점이 7~8% 구간이면 청산선이 항상
    보호선(3%)에 붙는다 — 고점이 8%를 넘어야 트리거선이 보호선 위로 올라가 정상적인
    고점-5%p 트레일링이 된다.
    ※ 보호선에 걸린 경우는 다른 트리거(1/3만 매도)와 달리 잔여 전량을 정리한다 — "발동선을
    갓 넘겼다가 바로 꺾이는 약한 모멘텀"이라 남겨봤자 대개 정체보호/되돌림손절로 이어진다는
    재검증 결과(1년 재현 데이터 87건 기준, 기하평균 +0.199%→+0.220%로 개선). 예전엔 반대로
    "1/3만 매도"로 바꾼 적이 있는데, 그때는 활성화 5%/보호선 1%라 거의 모든 트레일링이
    보호선에 걸리는 구조였다(지엔씨에너지 사례). 지금은 활성화·보호선을 같이 올려서 보호선이
    선택적으로만 걸리므로 전량청산이 유리하다.
  - 한 종목당 최대 3회(3분할)까지만 매도 — 목표가를 껐으므로 사실상 트레일링이 3분할을 다 쓴다
    (단, 보호선 트리거는 예외적으로 1회에 전량 정리).
    트레일링 매도는 "직전 매도 시점의 고점보다 더 높은 새 고점"을 갱신해야만 다시 트리거됨
    (같은 고점에서 반복 매도되는 것 방지).
  - 보유 중 추가 매수로 평단가가 바뀌면 고점/목표가 단계 등 진행상태는 리셋되고 새 평단가 기준으로
    사다리/트레일링을 처음부터 다시 평가함 (rate가 평단가 기준 값이라 예전 %는 더 이상 같은 척도가 아님).
  - 정체 보호: 트레일링 매도(갭 트리거)가 한 번 나간 뒤 그보다 더 높은 새 고점 없이 가격이
    계속 흘러내리면 트레일링이 재발동되지 않아 잔여 물량이 보호 없이 노출될 수 있음. 이를
    막기 위해 그 매도에 쓰인 트리거선(고점-5%p)보다 추가로 -6%p(STALL_GAP) 더 밀리면 잔여
    전량 청산. 고점이 높았던 종목(예: 고점 20% → 트리거 15% → 9%에서 정리)에 주로 작동한다.
    ※ 보호선 트리거는 애초에 1회에 전량 정리되므로(위 참고) 정체 보호가 뒤이어 평가될 잔여
    물량 자체가 없다 — 정체 보호는 사실상 갭 트리거로 시작한 포지션에만 해당한다.
  - 기업행위 방어: 액면분할·권리락 당일엔 증권사가 현재가만 먼저 조정하고 평단가/수량은 늦게
    조정하는 구간이 있어 손실률이 -50%대로 잘못 잡힐 수 있음. 일일 가격제한폭(±30%)을 넘는 급락이나
    정상적으로 도달 불가능한 손실률이 관측되면 매도하지 않고 경고만 남긴 뒤 자동매매를 일시 정지함
    (ANOMALY_DROP / ANOMALY_RATE). 값이 정상 범위로 돌아오면 자동 재개.

30초 간격으로 호출되는 것을 전제로 설계됨 (job/batch_runner.py에 등록).
실제 평가/매매는 is_market_open() 기준 월~금(평일 공휴일 제외, 2026-09-24부터
kiwoom_api.is_krx_business_day() 적용) **09:00~15:20(KRX 정규장)** 에서만 수행됨.
08:50~09:00(동시호가)과 15:20~15:30(KRX 종가 단일가매매)은 연속체결이 아니라서 제외한다.

NXT(넥스트트레이드) 프리 08:00~08:50 / 애프터 15:30~20:00은 2026-08-18에 제외했다 —
시장가 주문을 받지 않아 실계좌에서도 전량 거부됐다(407022). 상세는 is_market_open() 위 주석.
따라서 프리마켓 갭 하락은 09:00까지 방치된다. 실전 투자 전 KIWOOM_ENV=mock으로 먼저 검증할 것.

⚠️ 2026-09-14부터 KRX 시장구조 변경(사용자 제공, openapi.kiwoom.com 공지 seqid=60 — 페이지가
JS 렌더링이라 본문을 직접 확인은 못 했음, 아래는 전달받은 내용 그대로):
    09:00~15:20  정규장 (변경 없음)
    15:20~15:30  종가 단일가 (변경 없음)
    15:30~16:00  휴장 30분 (신설)
    16:00~20:00  KRX 자체 애프터마켓 (신설 — 기존 '시간외단일가' 폐지하고 대체.
                 NXT 애프터마켓 15:30~20:00과는 별개의 KRX 소속 세션)
정규장 미체결 주문은 이 애프터마켓으로 자동 이전되지 않는다(취소 후 신규 주문 필요) — 단,
이 프로젝트는 애프터마켓에 신규 지정가를 다시 걸지 않으므로 현재는 해당 없다.

is_market_open()은 여전히 09:00~15:20만 True다 — 이 신설 세션은 별도 게이트
(is_trailing_window_open / is_closing_auction_open, kiwoom_api.is_krx_aftermarket_open)로
2026-09-12부터 옵트인했다. 실측 결과(auto_trading/aftermarket_order_test.py):
  · **실전(real)** — 2026-09-14 18:55~19:12 실계좌 v8 트레일링 청산 3건으로 확인.
    시장가는 거부(return_code 20, "521790:해당 호가유형은 주문 불가능한 시간입니다")되지만
    **지정가는 정상 접수·체결**된다. 그래서 이 시간대의 매도(_sell(), 아래 참고)는 지정가로
    자동 전환한다. NXT(407022로 전량 거부)와는 다른 결과다 — 같은 '장외' 취급이 아니라
    KRX 자체 신규 세션이라 그렇다.
  · **모의(mock)** — 2026-09-15 19:04 `aftermarket_order_test.py`로 재확인: 지정가/시장가
    **가리지 않고 전부 거부**된다(`RC4058:모의투자 장종료`). 시세 조회는 되지만 주문 자체를
    안 받는다 — NXT 때(RC9000)와 같은 패턴. 그래서 `kiwoom_api.is_krx_aftermarket_open()`이
    **KIWOOM_ENV != 'real'이면 무조건 False**를 반환하도록 막아뒀다 — mock 프로세스(fire
    매수/레거시 청산)는 이 시간대에 애초에 시도하지 않는다.
"""
import os
import json
import logging
import logging.handlers
import datetime
import time
import unicodedata
from typing import Dict, Optional
from dotenv import load_dotenv, find_dotenv

from auto_trading.kiwoom_api import get_holdings_and_summary, sell_market, sell_limit, buy_market, get_current_price, get_current_price_and_name, \
    dump_holdings_raw, get_account_credentials, get_account_summary, get_filled_orders, env_path, \
    cancel_order, KIWOOM_ENV, VALID_ENVS, is_krx_aftermarket_open, get_unfilled_orders, \
    is_krx_business_day, KRX_HOLIDAYS, get_investor_trend, SchedulerTagFilter
from typing import List

dotenv_path = find_dotenv(usecwd=True) or ".env"
load_dotenv(dotenv_path=dotenv_path)

# 앱의 logs/app/*.log는 logging 모듈(waitress/werkzeug 로거)에 붙은 큐 핸들러만 거치므로
# print()는 그 파일에 남지 않는다. 실거래 이력은 반드시 남아야 해서 전용 파일로 별도 기록.
_LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'logs', 'kiwoom_trading')
os.makedirs(_LOG_DIR, exist_ok=True)

_log = logging.getLogger('kiwoom_trailing_stop')
if not _log.handlers:
    _log.setLevel(logging.INFO)
    _log.propagate = False  # 앱 root/waitress 로거로 전파 안 함 (logs/app 쪽에 중복 기록 방지)
    # 2026-09-11: 파일을 real/mock으로 나눠도(아래) "[손절관찰] ..." 한 줄만 복사해서 보면
    # 어느 계좌인지 구분이 안 된다는 지적 — 포맷 자체에 환경 태그를 박아 모든 줄에 강제로 붙인다.
    _formatter = logging.Formatter(f'%(asctime)s [%(src)s][{KIWOOM_ENV.upper()}] %(message)s')
    _log.addFilter(SchedulerTagFilter())   # 2026-12-02: 스케줄러 잡의 INFO는 [JOB], 나머지는 레벨 그대로

    # 서버(run.py)와 CLI(-m auto_trading.kiwoom_*)가 같은 파일에 동시에 쓰므로,
    # Windows에서 다중 프로세스 로테이션이 안전한 concurrent_log_handler 사용
    #
    # 2026-08-20: 모의 계좌를 별 프로세스(run_mock.py)로 동시에 돌리기 시작하면서 로그를 나눴다.
    # 파일 쓰기 자체는 ConcurrentTimedRotatingFileHandler 라 안전하지만, 한 파일에 섞이면
    # `[손절] ...` 한 줄만 보고 어느 계좌인지 알 수 없다.
    #   real -> trading.log        (기존 파일 그대로. 180일 백업 이력 연속성 유지)
    #   mock -> trading_mock.log
    _log_name = 'trading.log' if KIWOOM_ENV == 'real' else f'trading_{KIWOOM_ENV}.log'
    from concurrent_log_handler import ConcurrentTimedRotatingFileHandler
    _file_handler = ConcurrentTimedRotatingFileHandler(
        os.path.join(_LOG_DIR, _log_name), when='midnight', backupCount=180, encoding='utf-8'
    )
    _file_handler.setFormatter(_formatter)
    _log.addHandler(_file_handler)

    _console_handler = logging.StreamHandler()
    _console_handler.setFormatter(_formatter)
    _log.addHandler(_console_handler)

# ── 청산 파라미터 (2026-08-10 손절-6%/갭5%p로 재조정 — 복리성장률 기준) ────────
# 1차 조정(-0.03→-0.05, 갭 0.02→0.03)까지는 "평균 수익률(산술평균)"만 보고 골랐는데,
# 그 뒤 실거래 47건을 라운드트립(매수~완전청산) 단위로 다시 보니 산술평균이나 손익비만으로는
# "계좌가 실제로 얼마나 빨리 크는가"를 못 잡아낸다는 게 드러났다 — 변동성이 크면 산술평균이
# 양수여도 복리로는 깎아먹는다(변동성 마모). 그래서 실제 기하평균(=매매를 순서대로 복리
# 재투자했을 때의 평균 성장률, E[log(1+r)]로 계산)을 기준으로 다시 스윕했다.
#
# 검증 방법: 2_finding_stocks_with_increased_volume.py 의 신호 로직을 최근 1년 일봉(pkl)에
# 그대로 재현해 신호 37,151건 → fire 후보 19,293건(246거래일)을 복원하고, 기본조건 + 총상승률
# 낮은순 상위 7종목(n=1,700)에 실제 청산로직을 적용. 체결은 보수적으로 가정했다
# (손절은 시가가 이미 손절선 아래면 시가 체결 = 갭하락 반영, 트레일링은 트리거가 아닌 종가 체결).
#
#   [기하평균(복리성장률), 발동5%p 고정, 손절\갭]
#              3%p      4%p      5%p      6%p      7%p      8%p
#   -5%     +0.125%  +0.101%  +0.118%  +0.176%  +0.192%  +0.198%
#   -6%     +0.153%  +0.135%  +0.159%  +0.207%  +0.237%  +0.256%   ← 그리드 안에서 전체 최고
#   -7%     +0.096%  +0.091%  +0.127%  +0.161%  +0.185%  +0.192%
#
# 갭을 넓힐수록(6→8%p) 전체 숫자는 계속 좋아지지만, 분기별로 쪼개보면 그 개선이 전부
# 2025Q3(과거)에서 나오고 가장 최근 분기(26Q3)는 넓힐수록 더 나빠진다(과적합 신호,
# -5%/3%p 26Q3 -0.92% → -6%/8%p 26Q3 -2.02%). 그래서 그리드 최고점(-6%/8%p) 대신, 전체
# 개선과 최근 분기 악화의 균형이 맞는 손절-6%/갭5%p(기하평균 +0.159%, 26Q3 -1.75%)를 택했다.
# 손절 -7% 이상은 산술평균은 버틸만해도 변동성이 더 커져 기하평균이 오히려 꺾인다.
#
# ── 2026-11-14: mock만 -6% → -20% (사용자 요청, v2 추천 모의 테스트) ─────────────────
# v2 추천 2년 슬롯 시뮬(10종목, 10일 보유, 종가 매수, 비용 0.25%, 손절은 일봉 저가로 판정):
#   상위10 전체  손절없음 월+2.7%/MDD-54% | -6% +0.4%/-52% | -10% +0.4%/-47% | -15% +1.2% | -20% +2.0%/-54%
#   적극매수만   손절없음 월+0.7%/MDD-55% | -6% +1.0%/-53% | -10% +1.1% | -15% +2.4%/-51% | -20% +1.8%/-59%
# -6%는 출렁임 큰 중소형주가 잘린 뒤 다시 오르는 경우가 많아 이기는 비율이 50%→33%로 떨어졌다.
# -20%는 평소엔 거의 안 걸리고 거래정지·악재성 폭락만 막는 '사고 보험' 성격. 계좌 MDD는 어떤
# 폭이든 -50% 안팎으로 같았다(큰 손실은 시장 전체 급락에서 온다). 차이 대부분이 오차 범위라
# 모의 실측으로 판단할 것. real(-6%)은 근거(위 표, 구 fire 신호) 그대로 유지.
# ⚠️ ANOMALY_RATE(-25%) 아래로 한 번에 갭하락하면 손절이 아니라 '데이터 이상'으로 정지(halt)된다.
# 근거 스크립트: 세션 스크래치패드 exits.py / turn8.py.
def stop_loss_rate_for(env: Optional[str] = None) -> float:
    """env(mock/real)에 대응하는 STOP_LOSS_RATE. 대시보드(실전 프로세스)가 모의 계좌를 표시할 때도
    이 함수로 다시 계산해야 한다(max_hold_days_for()와 같은 이유)."""
    return -0.20 if (env or KIWOOM_ENV) == 'mock' else -0.06


STOP_LOSS_RATE = stop_loss_rate_for()
# 2026-08-26 사용자 요청: 손절선에 처음 닿은 순간 즉시 시장가로 팔지 않고, 이 시간(초) 동안
# 재확인해서 그때도 여전히 손절선 이하면 판다. ⚠️ 백테스트로 검증된 값이 아니다 — 위 표의
# -6%는 '닿으면 즉시 체결'을 가정해서 나온 수치라, 대기를 넣으면 실제 성과가 달라질 수 있다
# (장점: 30초 스파이크성 하락에 덜 낚인다 / 단점: 대기 중 추가로 더 빠지면 손절선보다 더
# 깊은 손실에서 팔린다). 사이클이 30초 간격이라 60초면 최소 2번 연속 확인된다.
# 2026-08-28: 이 모듈은 실전(v8 미소유 잔존종목)과 모의(fire) 양쪽에서 같이 쓰인다(KIWOOM_ENV로
# 프로세스가 갈림, kiwoom_api.py와 동일 패턴). 모의에서만 늘려달라는 요청이라 실전(60초,
# 실거래 검증 없이 바꾸지 않음)과 분리한다 — 마찬가지로 백테스트 근거는 없는 라이브 전용 값.
# 2026-08-31: 모의 90초 -> 150초 (사용자 요청, 근거 없음).
STOP_CONFIRM_SECONDS = 150 if KIWOOM_ENV == 'mock' else 60
# 고정 목표가 사다리는 비활성화 — 익절을 트레일링에 일임한다.
# 2026-06~08 데이터(3,045건)로 실제 청산로직을 재현해 검증한 결과, 10/15/20% 사다리는
# 상승 종목을 너무 일찍 끊어 오히려 성과를 깎았다(목표가 켬 -0.21% vs 끔 +0.08%).
# 다시 켜려면 [0.10, 0.15, 0.20] 처럼 값을 채우면 된다(빈 리스트면 목표가 트리거가 아예 안 걸림).
TARGET_RATES = []
# ── 트레일링 발동/보호선 (2026-08-10 발동5%→7%, 보호선1%→3%로 재조정) ─────────
# 발동을 7%로 올리면(갭5%p 고정) 승률/손익비는 거의 그대로인데 기하평균이 +0.159%→+0.198%로
# 개선된다 — "5%를 찍고 6%를 못 넘기는 애매한 종목"이 트레일링에 덜 걸리고 손절/만기청산으로
# 자연히 정리되면서, 정말 강하게 뻗는 종목만 트레일링을 타게 되기 때문.
#
# 보호선은 발동을 올리면 같이 올려야 한다 — 트리거선 = max(고점-갭, 보호선)인데, 고점이
# 발동선(=7%)일 때 갭(5%p)만으로 나오는 자연스러운 최소값이 7%-5%=2%다. 보호선이 이보다
# 낮으면(예: 옛 값 1%) 절대 안 걸리는 죽은 코드가 된다. 보호선을 3%로 올려야 다시 의미를 갖는다
# (1년 재현 데이터 1,700건 중 87건이 실제로 이 보호선에 걸림).
TRAIL_ACTIVATE_RATE = 0.07
TRAIL_GAP = 0.05
MIN_PROFIT_FLOOR = 0.03
# 한 번이라도 +7%(TRAIL_ACTIVATE_RATE)를 찍었던 종목은 이익을 손실로 되돌리지 않도록
# 손절선을 일반 손절과 같은 폭으로 잡아 잔여 전량 청산한다.
ARMED_GIVEBACK_STOP = -0.06
STALL_GAP = 0.06  # 정체 보호: 마지막 트레일링 매도 이후 새 고점 없이 그 트리거선보다 추가로 이만큼 더 밀리면 잔여 전량 청산

# ── 트레일링 비활성화 + 보유기간 상한 (2026-08-14) ──────────────────────────
# 3년치(2023-04~2026-08, 신호 30,205건) 연도별 검증 결과 트레일링 방식이 구조적으로 손실을
# 내고 있었다. 같은 신호에 청산만 바꿔 비교(왕복비용 0.2% 반영 전 / 연도별 평균 %):
#                              2023    2024    2025    2026    전체   비용후
#   트레일링(현행,최대15일)     -1.009  -1.290  -0.455  -0.384  -0.794  -0.994
#   트레일링 파라미터 튜닝      -0.627  -0.724  -0.378  -0.362  -0.526  -0.726
#     (활성3%/gap3%/최대3일)
#   손절-6% + 5일 보유          -0.120  -0.075  +0.578  +0.705  +0.267  +0.067  ← 채택
# 트레일링은 4개 연도 '전부'에서 다른 어떤 방식보다 나빴다(현행 상회 0/4). 파라미터를 당겨도
# 마이너스를 못 벗어난다 — 이 신호의 수익이 1~3일에 몰려 있는데 트레일링은 +7%까지 올라야
# 켜지고 거기서 5%p 되돌릴 때까지 안 팔아서, 수익 구간이 끝난 뒤에 나오기 때문이다.
# 반면 '손절 -6% + 5거래일 보유'는 4개 연도 전부에서 현행을 상회하고 비용 후에도 플러스였다.
#
# ⚠️ 3년 평균 +0.267%(비용 후 +0.067%)는 '간신히 본전 위'다. 2023·2024년은 개선 후에도
#    마이너스이고, pkl에 상장폐지 종목이 빠져 있어(생존편향) 실제는 이보다 낮다.
# 되돌리려면 TRAILING_ENABLED=True로 바꾸면 원래 로직이 그대로 살아난다.
#
# ── 2026-08-20: 계좌 환경별로 청산 규칙을 분리했었다 → 2026-08-26 다시 통일 ──────
# 같은 모듈이 실전/모의 두 프로세스에서 각각 import 된다(run.py / run_mock.py).
#
# 2026-08-20~25에는 real=트레일링 OFF/5일, mock=트레일링 ON/15일로 갈라뒀다 — mock 쪽에
# fire 매수와 짝이던 '예전 방식'(트레일링)을 실계좌와 나란히 관측하려는 목적이었다.
# 그런데 fire의 현재 진입 신호(interest_v2, 상대강도)로 다시 백테스트(2026-08-25,
# auto_trading/backtest/exit_rule_swap_test.py, OOS 부트스트랩 30회, mock 실제 사이징
# 20슬롯/2,400만원/ratio0.75)한 결과:
#   현행 mock(트레일링+15일)          평균 -42.1%  범위 -46.6~-38.7%  마이너스경로 100%
#   real 방식(손절-6%, 트레일링없음) + 5일   평균  -5.6%  범위 -19.1~+4.1%   마이너스경로  90%
#   real 방식 + 15일 (★ 이번에 채택)   평균 +16.6%  범위  +0.3~+31.4%  마이너스경로   0%
# 트레일링을 빼고 보유만 5→15일로 늘린 조합이 넷 중 가장 좋았다(트레일링을 유지한 채
# 보유만 줄이면 오히려 더 나빠짐 -51.4% — 문제는 보유일수가 아니라 트레일링/분할매도
# 메커니즘 자체였다). 그래서 real/mock 둘 다 '손절 -6% + 보유 15영업일, 트레일링 없음'으로
# 통일한다. v8이 산 종목은 이 모듈이 아니라 kiwoom_v8_exit.py가 별도로 담당하므로 영향
# 없다(v8 자체 트레일링은 2026-08-26 별도 검증에서 v8 신호에 오히려 우수한 것으로 확인돼
# 그대로 유지 — strategy-ab-backtest/v8_exit_compare.py 참고).
# ⚠️ real 수동매수는 고유의 백테스트 가능한 신호가 없어(사람이 그때그때 고르므로) fire
#    신호(interest_v2)를 근사치로 썼다 — 정밀한 근거는 아니고 '현재 갖고 있는 것 중 최선'이다.
# 되돌리려면(트레일링 재검증 등) TRAILING_ENABLED=True로 바꾸면 원래 로직이 살아난다.
TRAILING_ENABLED = False

# ── 2026-09-03: MAX_HOLD_DAYS 15 → mock만 5로 재조정 ──────────────────────────
# v1에 ATR14_norm/range_pct 변동성 필터가 들어간 뒤의 신호(새 v1 '1번째 신호일')로 실제
# 슬롯 수(40개, 동일비중, 종가위치 높은순 — kiwoom_fire_strategy_mock.py 실제 정렬 그대로)
# 포트폴리오 시뮬레이션한 결과, 보유기간이 짧을수록 일관되게 나았다(2년, 손절-6% 고정):
#   5일  CAGR 17.8%  MDD -17.0%  승률 43.4%   ← 채택(mock)
#   10일 CAGR 17.3%  MDD -24.0%  승률 36.8%
#   15일 CAGR 15.4%  MDD -20.8%  승률 33.8%   ← 기존값
#   20일 CAGR 15.2%  MDD -24.9%  승률 29.3%
# 무손절+5일이 근소하게 더 높았으나(18.7%/-15.0%) 하방보호가 없어 손절-6%+5일을 채택.
# real은 이 백테스트가 fire 신호(interest_v2 근사) 기반이라 real의 실제 상황(v8 잔존분,
# 수동매수 위주)과는 근거가 다르다고 보고 그대로 15 유지 — 새 근거 없이 real을 바꾸지 않는다.
# 되돌리려면 이 분기를 지우고 15로 고정.
#
# ── 2026-11-14: mock 5 → 10 (v2 추천 테스트용, 사용자 요청) ─────────────────
# 모의 fire 매수 대상이 v1 fire 쿼리에서 v2 추천(상위 10)으로 바뀌었다(kiwoom_fire_strategy_mock.py).
# v2 추천의 2년 슬롯 시뮬레이션(10종목, 종가 매수, 비용 0.25%)에서 보유기간별 월평균:
#   5일 약 0% / 10일 +2.7%(시장 급락 쉼 적용 시 +2.9~3.5%) / 20일 +1.5%(쉼 -5% 기준)
# 위 5일 근거는 v1 신호 기준이라 v2에는 맞지 않는다. (모의 손절은 같은 날 -6% → -20%로 따로
# 바꿨다 — 위 STOP_LOSS_RATE 주석 참고.) 근거: 세션 스크래치패드 portfolio_sim.py / sim2.py.
def max_hold_days_for(env: Optional[str] = None) -> int:
    """env(mock/real)에 대응하는 MAX_HOLD_DAYS. env가 None이면 이 프로세스의 KIWOOM_ENV를 쓴다.

    ⚠️ 대시보드(Flask)는 실전 프로세스 안에서 env 파라미터로 모의 계좌도 함께 조회한다
    (kiwoom_trailing_stop이 import될 때 이미 MAX_HOLD_DAYS가 그 프로세스의 KIWOOM_ENV 기준으로
    고정돼버리므로, 표시용으로는 반드시 이 함수로 요청 env 기준 값을 다시 계산해야 한다 —
    아니면 모의 계좌를 보고 있어도 실전 프로세스 값(15)이 뜬다. 실제 청산 로직은 이 프로세스가
    스스로의 KIWOOM_ENV로만 동작하므로 아래 MAX_HOLD_DAYS 상수 그대로 써도 안전하다)."""
    return 10 if (env or KIWOOM_ENV) == 'mock' else 15


MAX_HOLD_DAYS = max_hold_days_for()  # 이 영업일수를 넘겨 보유 중이면 잔여 전량 시장가 청산

# ── 2026-11-30: 확정 수급 '외국인·기관 둘 다 순매도'면 다음 날 시가 매도 (모의 전용, 사용자 요청) ──
# 15:21 fire로 산 종목의 그날 확정 수급(키움 ka10059, 20시 이후 확정)이 외국인·기관 모두 순매도면
# 20:35 잡(mark_flow_exits)이 표시해 두고, 다음 거래일 정규장 첫 사이클(09:00대, 시장가)에 전량 판다.
# 근거(키움 ka10059 2년 백필 2,778종목, 2024-04~2026-11, v2 상위 8, 세션 스크래치패드 rs/exit_next.py):
#   해당 종목 124건(상위 8의 3%) 10일 보유 -2.11% vs 다음날 시가 매도 +0.59%, 10일 -15% 손실 16.9%(나머지 9.7%).
#   상위 8 전체 평균 원수익 1.10% → 1.18%, 세 기간 모두 개선(P1 +0.05 / P2 +0.08 / P3 +0.29%p).
#   15:20 잠정 수급으로는 판정 불가(잠정 둘다매도 14건 중 확정 일치 8건) — 그래서 매수는 그대로 하고 다음 날 판다.
# 매수일 수급만 본다(전날·5일 누적 둘다매도는 효과 없음). 실전은 fire 매수가 꺼져 있고 v8은 검증 대상이 아니라 끈다.
FLOW_EXIT_ENABLED = (KIWOOM_ENV == 'mock')
FLOW_EXIT_FILE = env_path(os.path.join(os.path.dirname(__file__), 'kiwoom_flow_exit.json'))
FLOW_EXIT_KEEP_DAYS = 7   # 표시 후 이 날짜 수가 지나도록 팔리지 않은(이미 다른 이유로 청산 등) 표시는 지운다

# ── v8 전환용 마스터 스위치 (2026-08-19 추가) ────────────────────────────────
# v8 청산(auto_trading/kiwoom_v8_exit.py)으로 넘어갈 때 이걸 False 로 내린다.
# 둘 다 보유 종목 전체를 훑기 때문에 **동시에 켜두면 서로의 포지션을 다른 규칙으로 청산한다.**
# kiwoom_v8_exit 는 이 값이 True 면 스스로 실행을 거부한다(인터록).
LEGACY_EXIT_ENABLED = True

# ── 기업행위(액면분할·권리락)/데이터 이상 방어 ──────────────────────────────
# 액면분할 당일 아침엔 증권사가 '현재가는 분할 후 가격, 평단가·수량은 아직 조정 전'으로 주는
# 구간이 있다. 2026-07-16 티엘비(1:2 분할)에서 평단가 88,500 / 현재가 41,550으로 들어와
# rate=-53.66%로 오인, 개장 34초 만에 20주 전량 시장가 청산되며 실제 손실이 아니던 -939,000원이
# 확정된 사고가 있었다. 이런 값은 믿고 매매하면 안 되므로 아래 두 신호로 걸러 자동매매를 멈춘다.
#  - ANOMALY_DROP : 국내 증시 일일 가격제한폭이 ±30%라, 직전 관측가 대비 이 이상 급락은
#                   정상 시세 변동으로 설명되지 않는다(= 기업행위 또는 데이터 오류).
#  - ANOMALY_RATE : -6% 손절이 30초마다 도는 구조상 이만큼 깊은 손실률은 정상 경로로 도달 불가.
# 증권사가 평단가를 조정해 값이 정상 범위로 돌아오면 자동으로 매매를 재개한다.
ANOMALY_DROP = 0.35
ANOMALY_RATE = -0.25

# 모의/실전 상태·이력은 반드시 분리한다(env_path가 파일명에 _mock/_real을 붙임) — 섞이면
# 모의 계좌의 트레일링 상태·자산 기준점이 실전 매매를 조종한다. 상세는 env_path() docstring 참고.
STATE_FILE = env_path(os.path.join(os.path.dirname(__file__), 'kiwoom_trailing_state.json'))
TRADES_FILE = env_path(os.path.join(_LOG_DIR, 'trades.jsonl'))  # 실현손익 이력(승률/손익비 계산용) — 기록 누락 가능성 있음
BASELINE_FILE = env_path(os.path.join(_LOG_DIR, 'asset_baseline.json'))  # 일/주/월 시작 시점 총자산 스냅샷

# ── 수동매수 보호 (2026-09-16) ───────────────────────────────────────────────
# 사고: 2026-09-15 대시보드에서 수동으로 아모텍(052710)을 매수했는데, v8이 산 종목이
# 아니라서(v8_owned_codes에 없음) run_cycle()이 "그 외 전부"로 보고 기존 트레일링(손절
# -6%)을 그대로 적용했다 — 2026-09-16 09:10 -6.11%에서 230주 전량이 자동으로 손절
# 청산됐다(손익 -230,367원). 사용자가 직접 산 종목까지 자동매매가 건드리면 안 된다는
# 요청으로, "v8 소유"와 별개로 "수동매수" 종목도 자동청산 대상에서 뺀다.
# manual_buy() 가 성공할 때(그 시점에 v8 소유가 아니었다면) 이 목록에 등록하고,
# run_cycle()이 v8_owned와 같은 방식으로 건너뛴다. 종목이 실제로 보유목록에서 사라지면
# (확인된 전량 청산) 자동으로 등록 해제한다 — 그 뒤 같은 종목을 v8/fire가 다시 사면
# 정상적으로 자동관리 대상이 된다.
def _manual_owned_path(env: Optional[str] = None) -> str:
    return env_path(os.path.join(os.path.dirname(__file__), 'kiwoom_manual_owned.json'), env)


def manual_owned_codes(env: Optional[str] = None) -> set:
    """수동매수로 등록되어 자동매매(v8/레거시 트레일링) 관리에서 제외된 종목코드."""
    path = _manual_owned_path(env)
    if os.path.exists(path):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                return set(json.load(f))
        except Exception:
            return set()
    return set()


def _save_manual_owned(codes: set, env: Optional[str] = None):
    path = _manual_owned_path(env)
    tmp = f'{path}.tmp.{os.getpid()}'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(sorted(codes), f, ensure_ascii=False)
    os.replace(tmp, path)


def mark_manual_owned(stk_cd: str, env: Optional[str] = None):
    """수동매수 성공 시 호출 — 이미 v8이 관리 중인 종목이면 손대지 않는다(호출부에서
    v8_owned_codes()로 먼저 걸러야 한다, manual_buy() 참고)."""
    codes = manual_owned_codes(env)
    if stk_cd not in codes:
        codes.add(stk_cd)
        _save_manual_owned(codes, env)
        _log.info(f'[수동매수 보호등록:{env or KIWOOM_ENV}] {stk_cd} — 자동청산(v8/레거시) 대상에서 제외')


def release_manual_owned(stk_cd: str, env: Optional[str] = None):
    codes = manual_owned_codes(env)
    if stk_cd in codes:
        codes.discard(stk_cd)
        _save_manual_owned(codes, env)
        _log.info(f'[수동매수 보호해제:{env or KIWOOM_ENV}] {stk_cd}')


# ── 대시보드용 환경별 경로 ────────────────────────────────────────────────────
# 2026-08-20: '내 계좌' 탭에서 모의/실전을 골라 볼 수 있게 하면서 추가했다.
# **자동매매(쓰기) 경로는 위 모듈 상수를 그대로 쓴다** — env를 넘기는 건 조회 경로뿐이다.
# 이렇게 분리해 두면 스케줄러 동작이 바뀌지 않는다.

def _trades_file(env: Optional[str] = None) -> str:
    if env is None:
        return TRADES_FILE
    return env_path(os.path.join(_LOG_DIR, 'trades.jsonl'), env)


def _baseline_file(env: Optional[str] = None) -> str:
    if env is None:
        return BASELINE_FILE
    return env_path(os.path.join(_LOG_DIR, 'asset_baseline.json'), env)


# KIWOOM_ENV(mock/real)에 맞는 계좌번호 쌍을 가져옴 — 모의/실전 계좌번호가 다르므로 직접 os.environ으로 읽지 않음
ACNT_NO, ACNT_PWD = get_account_credentials()


KRX_REGULAR_START = datetime.time(9, 0)
KRX_REGULAR_END = datetime.time(15, 20)       # 15:20~15:30은 KRX 종가 단일가매매(연속체결 아님)

# 넥스트트레이드(NXT, 대체거래소) 세션. 2026-08-18 실계좌 실측으로 **자동매매에서 제외**했다.
#   NXT_PREMARKET  08:00~08:50
#   NXT_AFTERMARKET 15:30~20:00
# 이 구간에 주문을 넣으면 거부된다:
#   mock : RC9000 모의투자에서는 해당업무가 제공되지 않습니다
#   real : 407022 주문이 불가능한 주문종류입니다   ← NXT는 시장가를 받지 않는다
# buy_market/sell_market은 항상 trde_tp='3'(시장가)를 보내므로(kiwoom_api.py:322-327)
# 실계좌에서도 NXT 구간은 통째로 거부됐다. 예전에는 is_market_open()이 이 구간을 열어둬서
# 청산 조건이 걸린 종목이 08:00~08:50 동안 30초마다 거부 로그를 쌓다가 09:00에야 체결됐다.
# 결과가 같으면서 로그만 더러워지므로 구간 자체를 뺀다.
# 다시 열려면 이 구간만 지정가(trde_tp='0' + 호가)로 보내는 분기가 먼저 필요하다.
NXT_PREMARKET_START = datetime.time(8, 0)
NXT_PREMARKET_END = datetime.time(8, 50)
NXT_AFTERMARKET_START = datetime.time(15, 30)
NXT_AFTERMARKET_END = datetime.time(20, 0)


def is_market_open() -> bool:
    """시장가 주문이 실제로 체결될 수 있는 구간인지. KRX 정규장만 True."""
    now = datetime.datetime.now()
    if not is_krx_business_day(now.date()):  # 주말+공휴일 제외 (2026-09-24)
        return False
    return KRX_REGULAR_START <= now.time() < KRX_REGULAR_END


# run_kiwoom_trailing_stop() 전용 종료 시각.
# 2026-08-24: fire 자동매수가 연속거래 시장가로 is_market_open()을 같이 쓰던 시절엔, 이걸
# KRX_REGULAR_END(15:20)와 맞추면 fire 매수 잡이 트리거되는 순간 이미 넘어가 있어 실행이
# 안 됐다 — 그래서 1분 일찍(15:19) 끊도록 trailing_stop만 별도 상수로 분리했었다.
# 2026-09-12: 그 이유가 없어졌다(2026-08-25에 fire 매수가 동시호가 전용 게이트
# is_closing_auction_open()으로 완전히 분리 이전 — is_market_open()을 더 이상 안 씀).
# 정규장 종료 시각(KRX_REGULAR_END)과 그대로 맞춘다(사용자 요청).
TRAILING_STOP_END = datetime.time(15, 20)


def is_trailing_window_open() -> bool:
    """run_kiwoom_trailing_stop() 전용 — 2026-09-12부터 is_market_open()과 정규장 구간이 완전히
    동일하다(TRAILING_STOP_END를 KRX_REGULAR_END와 맞춤, 위 상수 주석 참고).

    2026-09-12: 2026-09-14 신설 KRX 애프터마켓(16:00~20:00)도 허용한다(사용자 요청). 실측
    결과(2026-09-14/15, 모듈 docstring 참고): 실전은 지정가로 되고(_sell()이 자동 전환),
    모의는 지정가/시장가 다 거부된다(RC4058) — is_krx_aftermarket_open()이 mock이면 이미
    False를 반환하므로, 이 함수는 실전에서만 실질적으로 애프터마켓을 열어준다(모의는 이
    구간에서 그냥 원래대로 정규장 09:00~15:20만 True).

    2026-09-24: 주말뿐 아니라 평일 공휴일(추석 등)에도 False가 되도록
    is_krx_business_day()로 게이트를 옮겼다 — 안 그러면 이 함수가 이 모듈의 유일한
    바깥 게이트(job/batch_process.py:run_kiwoom_trailing_stop)라서, 공휴일 내내
    30초마다 run_cycle()이 돌며 보유상한 매도가 RC4010으로 거부만 반복 기록했다."""
    now = datetime.datetime.now()
    if not is_krx_business_day(now.date()):
        return False
    if KRX_REGULAR_START <= now.time() < TRAILING_STOP_END:
        return True
    return is_krx_aftermarket_open()


# fire 자동매수 전용 — 2026-08-25: 15:18/19 시장가(연속거래) 매수를 15:20~15:30 동시호가
# (단일가매매) 시장가 매수로 바꿨다. 백테스트는 '신호일 종가'를 매수가로 가정하는데
# (kiwoom_fire_strategy_mock.py 헤더 참고), 연속거래 중 시장가로 사면 그 순간의 현재가일 뿐
# 종가가 아니다 — 실측으로 15:18 매수 후 종가까지 평균 -0.9% 추가 하락이 관측됐다.
# 동시호가는 이 구간에 들어온 주문을 15:30에 KRX가 정하는 균형가격(=그날 종가) 하나로
# 전부 체결시키는 콜옥션이라, 시장가로 넣으면 정확히 '종가 매수'가 된다.
# ⚠️ is_market_open()과 별개 함수다 — is_market_open()은 15:20 이후 False라 그 함수를
#    그대로 쓰면 동시호가 구간 자체가 '장 마감'으로 막혀버린다.
CLOSING_AUCTION_START = datetime.time(15, 20)
CLOSING_AUCTION_END = datetime.time(15, 30)


def is_closing_auction_open() -> bool:
    """run_kiwoom_fire_buy() 전용 — 15:20~15:30 동시호가(단일가매매) 구간.

    2026-09-12: 2026-09-14 신설 KRX 애프터마켓(16:00~20:00)도 이 게이트로 허용하려 했다(모의
    매수예약, 사용자 요청). ⚠️ 2026-09-15 실측(모듈 docstring 참고): 모의투자 서버는 이
    시간대 주문을 지정가/시장가 가리지 않고 전부 거부한다(RC4058:모의투자 장종료). 그래서
    kiwoom_api.is_krx_aftermarket_open()이 mock이면 이미 False를 반환하도록 막아뒀다 — 이
    함수(및 그걸로 도는 job/batch_runner.py의 mock_fire_buy_aftermarket 잡)는 실질적으로
    다시 15:20~15:30 한 구간짜리 게이트가 됐다. 참고로 애프터마켓 자체는 동시호가(단일가)가
    아니라 정규장과 같은 접속매매(실시간 체결)라 '종가 매수' 가정도 어차피 깨졌을 구간이었다
    — 열렸어도 fire의 '신호일 종가 매수' 전제와는 안 맞았을 것."""
    now = datetime.datetime.now()
    if not is_krx_business_day(now.date()):  # 주말+공휴일 제외 (2026-09-24)
        return False
    if CLOSING_AUCTION_START <= now.time() < CLOSING_AUCTION_END:
        return True
    return is_krx_aftermarket_open()


def current_exchange() -> str:
    """주문을 넣을 거래소 코드.

    is_market_open()이 KRX 정규장만 통과시키므로 자동매매 경로에서는 항상 'KRX'다.
    수동 주문(--buy/--sell)은 is_market_open()을 거치지 않으므로 장 밖에서 호출될 수 있는데,
    그때 'NXT'를 보내면 407022로 거부된다. 어차피 거부될 주문이면 'KRX'로 보내
    '장종료'라는 이유가 정확히 찍히게 한다."""
    return 'KRX'


# 2026-09-14: 애프터마켓(16:00~20:00) 시장가 매도 거부 대응. kiwoom_v8_exit.py의
# AFTERMARKET_SELL_SLIPPAGE/_sell()과 같은 근거·같은 값이다(실측: 085620 등 4종목이
# '[2000](521790:해당 호가유형은 주문 불가능한 시간입니다.)', return_code 20 으로 거부).
# 이 모듈은 kiwoom_v8_strategy를 import 할 수 없다(반대 방향 import로 순환참조 — 위
# _record_trade를 v8_strategy가 이 모듈에서 가져간다) — 틱 라운딩을 독립적으로 둔다.
AFTERMARKET_SELL_SLIPPAGE = 0.01   # 현재가 대비 -1%


def _round_tick_down(price: float) -> int:
    """호가단위 아래로 정렬(KRX 일반주식). 매도 지정가를 낮출수록 매수 호가와 더 빨리
    만나 체결이 빨라진다 — kiwoom_v8_strategy._round_tick과 같은 규칙, 독립 구현."""
    for bound, t in ((2000, 1), (5000, 5), (20000, 10), (50000, 50),
                     (200000, 100), (500000, 500)):
        if price < bound:
            return int(price // t * t)
    return int(price // 1000 * 1000)


def _sell(stk_cd: str, qty: int, cur_price: float, env: Optional[str] = None) -> dict:
    """자동 청산(손절/보유상한/트레일링/정체보호) 전용 매도 진입점.

    정규장은 지금까지처럼 시장가. 애프터마켓은 시장가가 거부되므로(위 주석) 현재가보다
    AFTERMARKET_SELL_SLIPPAGE만큼 낮춘 공격적 지정가로 대신 낸다 — 즉시 체결을 노린 것이지
    무제한으로 밀리는 진짜 시장가는 아니다. 수동 매도(manual_sell)는 건드리지 않는다 —
    거부되면 사용자가 화면에서 바로 보고 판단할 수 있어 자동 재시도 루프만큼 급하지 않다."""
    if not is_krx_aftermarket_open():
        return sell_market(stk_cd, qty, dmst_stex_tp=current_exchange(), env=env)
    limit_px = _round_tick_down(cur_price * (1.0 - AFTERMARKET_SELL_SLIPPAGE))
    res = sell_limit(stk_cd, qty, limit_px, dmst_stex_tp=current_exchange(), env=env)
    _log.info(f'[애프터마켓 지정가매도] {stk_cd} qty={qty} 현재가={cur_price:,.0f} -> 지정가={limit_px:,} -> {res}')
    return res


def _load_state() -> Dict:
    if not os.path.exists(STATE_FILE):
        return {}
    try:
        with open(STATE_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def _save_state(state: Dict):
    with open(STATE_FILE, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def order_accepted(result) -> bool:
    """주문 API 응답이 '접수 성공'인지. 거래 이력을 남기기 전에 반드시 통과시켜야 한다.

    2026-08-11: 주문이 거부돼도 _record_trade가 무조건 호출돼서, 체결되지 않은 주문이
    거래 이력에 남고 손익 집계까지 오염시켰다(예: 15:53 수동매수 3건이 NXT 미지원으로
    거부됐는데 매수 1주로 기록됨).

    키움 응답 형태:
      성공 {'ord_no': '0157630', 'dmst_stex_tp': 'KRX', 'return_code': 0, 'return_msg': '모의투자 매수주문완료'}
      거부 {'return_msg': '[2000](RC9000:모의투자에서는 해당업무가 제공되지 않습니다.)', 'return_code': 20}
           {'return_msg': '[2000](RC4058:모의투자 장종료)', 'return_code': 20}
    거부 응답에는 ord_no가 없고 return_code가 0이 아니다. 둘 다 확인한다.

    ⚠️ 이건 '주문 접수' 성공이지 '체결 완료'가 아니다. 실제 체결 수량·단가는
       reconcile_fills()가 당일 체결내역(ka10076)을 조회해 사후에 채운다.
       (2026-08-11 실측 21건은 전부 전량 체결·미체결 0건이었으나 보장은 아니다.)
    """
    if not isinstance(result, dict):
        return False   # 예외로 None이 돌아온 경우 등
    try:
        if int(result.get('return_code', -1)) != 0:
            return False
    except (TypeError, ValueError):
        return False
    return bool(result.get('ord_no'))



# ── 거래비용(수수료·세금) 추정치 (KIWOOM_AUTO_TRADING.md 근거) ───────────────────
# 2026-08-26: 손절 트리거는 키움 API의 수익률(prft_rt) 필드를 쓰는데 이 값은 수수료·세금까지
# 반영된 수치라, 거래이력에 찍히는 순수 가격差 pnl/rate(-5.19%)보다 항상 먼저(-6.0%) 닿는다
# ("손절 -6%인데 왜 -5.19%로 팔렸나" 문의). 거래이력에도 수수료·세금을 명시적으로 반영한
# net_pnl/net_rate를 추가해 트리거 기준과 눈으로 봤을 때 맞아떨어지게 한다.
#   모의투자: 2026-08-11 실측(매수 0.345% 수수료만 / 매도 0.546%=수수료~0.35%+거래세0.18%)
#   실계좌  : 온라인 수수료 공시 기준 추정(매수 0.015% / 매도 0.015%+거래세0.18%=0.195%)
FEE_RATES = {
    'mock': {'buy': 0.00345, 'sell': 0.00546},
    'real': {'buy': 0.00015, 'sell': 0.00195},
}


def _fee_rate(side: str, env: Optional[str] = None) -> float:
    return FEE_RATES.get(env or KIWOOM_ENV, FEE_RATES['real'])[side]


def _record_trade(stk_cd: str, stk_nm: Optional[str], side: str, reason: str,
                   qty: int, price: float, avg_price: float, pnl: float,
                   asset_ratio: Optional[float] = None, holding_ratio: Optional[float] = None,
                   rate: Optional[float] = None, peak_rate: Optional[float] = None,
                   trigger_level: Optional[float] = None, tranche: Optional[str] = None,
                   ord_no: Optional[str] = None, env: Optional[str] = None):
    """매수/매도 1건을 거래 이력 파일에 append. 대시보드 이력/기간별 손익 집계에 사용.
    asset_ratio  : 이 거래대금(qty*price)이 총자산에서 차지한 비율 (0.05 = 5%)
    holding_ratio: 매도 시 그 종목 보유수량 대비 이번에 판 비율 (0.33 = 33%). 매수는 None.
    rate         : 매도 시점 수익률(예: -0.05). "작게 여러 번 이기고 크게 한 번 진다"처럼
                   reason만으로는 안 보이는 걸 사후 분석하려면 필요.
    peak_rate    : 이 종목이 보유 중 찍었던 최고 수익률. armed 안 된 채 바로 손절된 건지,
                   한 번 올랐다가 되돌림으로 손절된 건지 구분하는 데 쓴다.
    trigger_level: 이 매도를 발동시킨 청산선(트레일링 트리거가/손절선).
    tranche      : 3분할 중 몇 번째인지 ('1/3'~'3/3'). 트레일링/목표가에만 사용.
    ord_no       : 주문번호. reconcile_fills()가 실제 체결내역(ka10076)과 이 건을 매칭하는 키다.
                   같은 종목·같은 수량을 하루에 두 번 거래할 수 있어(예: 2026-08-11 코칩 매도 2건)
                   종목+수량으로는 매칭이 어긋난다 — 반드시 ord_no로 붙여야 한다.

    ⚠️ pnl/rate는 기존 그대로 수수료·세금 미반영(가격差만)이다 — 일별/월별 집계
       (get_pnl_summary 등)의 과거 수치와 연속성을 깨지 않기 위해 그대로 둔다.
       수수료·세금을 반영한 값은 side='sell'일 때만 net_pnl/net_rate로 추가 기록한다.

    ⚠️ price/qty는 '주문 시점 조회가'와 '주문 수량'이다. 실제 체결가·체결수량이 아니다.
       reconcile_fills()가 나중에 fill_* 필드를 채워 넣는다(아래 참고)."""
    net_pnl = net_rate = None
    if side == 'sell' and avg_price > 0 and qty > 0:
        cost = avg_price * qty
        sell_fee = price * qty * _fee_rate('sell', env)
        buy_fee = cost * _fee_rate('buy', env)
        net_pnl = round(pnl - sell_fee - buy_fee, 2)
        net_rate = net_pnl / cost

    event = {
        'ts': datetime.datetime.now().isoformat(timespec='seconds'),
        'stk_cd': stk_cd,
        'stk_nm': stk_nm or stk_cd,
        'side': side,       # 'buy' / 'sell'
        'reason': reason,   # 'stop_loss' / 'giveback_stop' / 'trailing_gap' / 'trailing_floor' / 'target' / 'stall' / 'manual' / 'fire'
        'qty': qty,
        'price': price,
        'avg_price': avg_price,
        'pnl': pnl,
        'net_pnl': net_pnl,     # 수수료·세금 반영 순손익 (side='sell'만)
        'net_rate': net_rate,   # net_pnl 기준 수익률
        'asset_ratio': asset_ratio,
        'holding_ratio': holding_ratio,
        'rate': rate,
        'peak_rate': peak_rate,
        'trigger_level': trigger_level,
        'tranche': tranche,
        'ord_no': ord_no,
    }
    try:
        with open(_trades_file(env), 'a', encoding='utf-8') as f:
            f.write(json.dumps(event, ensure_ascii=False) + '\n')
    except OSError as e:
        _log.error(f'거래 기록 저장 실패: {e}')


def _match_legacy(ev: Dict, fills: List[Dict], used: set) -> Optional[Dict]:
    """ord_no가 없는 과거 기록용 폴백 매칭 — (종목, 매수/매도, 체결수량, 시각 근접) 으로 붙인다.

    수량만으로는 어긋난다(2026-08-11 코칩 매도 2건이 둘 다 9주). 주문시각(ord_tm, HHMMSS)과
    기록 시각의 차이가 가장 작은 것을 택하고, 150초를 넘으면 포기한다.
    이미 다른 기록에 붙은 체결(used)은 재사용하지 않는다.
    """
    try:
        t = datetime.datetime.fromisoformat(ev['ts'])
    except (KeyError, ValueError):
        return None
    ev_sec = t.hour * 3600 + t.minute * 60 + t.second
    code = str(ev.get('stk_cd') or '').zfill(6)
    best, best_gap = None, None
    for f in fills:
        if id(f) in used or f['stk_cd'] != code or f['side'] != ev.get('side'):
            continue
        if f['cntr_qty'] != ev.get('qty'):
            continue
        tm = f['ord_tm']
        if len(tm) < 6:
            continue
        f_sec = int(tm[:2]) * 3600 + int(tm[2:4]) * 60 + int(tm[4:6])
        gap = abs(f_sec - ev_sec)
        if best_gap is None or gap < best_gap:
            best, best_gap = f, gap
    if best is not None and best_gap is not None and best_gap <= 120:
        return best
    return None


def _reverse_unfilled_buys(events: List[Dict]) -> None:
    """확정 미체결 매수 건의 보유상태(트레일링 state)를 되돌린다.

    2026-09-08 069540(빛과전자) 사고로 추가 — fire 매수(kiwoom_fire_strategy_mock.py)는
    주문 '접수'만 확인하고 바로 체결된 것처럼 trades.jsonl 기록 + 보유상태를 만든다.
    상한가처럼 실제로 체결이 하나도 안 되는 경우, 20:10 최종 정산(reconcile_fills의
    finalize=True 호출)까지도 ka10076 체결내역에서 못 찾으면 그건 '아직 안 들어온 체결'이
    아니라 '끝내 체결 안 됨'으로 확정할 수 있다. 이 함수가 그 경우의 보유상태를 정리한다.
    같은 종목에 다른 진짜 매수가 겹쳐 있을 수 있어(추가매수), 이번 미체결분 수량만큼만
    빼고 남은 게 있으면 포지션 자체는 유지한다."""
    if not events:
        return
    state = _load_state()
    changed = False
    for ev in events:
        code = ev.get('stk_cd')
        pos = state.get(code)
        if not pos or pos.get('exited'):
            continue
        qty = int(ev.get('qty') or 0)
        if qty <= 0:
            continue
        remaining = int(pos.get('remaining_qty') or 0)
        original = int(pos.get('original_qty') or 0)
        if remaining <= qty and original <= qty:
            del state[code]   # 이번 미체결분이 사실상 이 포지션의 전부 — 통째로 취소
        else:
            pos['remaining_qty'] = max(0, remaining - qty)
            pos['original_qty'] = max(0, original - qty)
        changed = True
        _log.warning(f'[정산-미체결취소:{KIWOOM_ENV}] {ev.get("stk_nm")}({code}) '
                     f'매수 {qty}주 확정 미체결(ka10076 체결내역에 끝까지 없음) — 보유상태 되돌림')
    if changed:
        _save_state(state)


# 2026-09-14: '상태정리보류' 경고 쓰로틀 — run_cycle()이 30초마다 돌면서 entry_date가
# 오늘인(=finalize 전이라 손댈 수 없는) 종목을 매 사이클 그대로 다시 경고했다. 실측
# 사례(071200, 이 절 위 주석 187660/012210과 같은 계열): 15:21 매수, 15:30 정산부터
# '체결내역에없음'으로 잡혀 20:10 finalize까지 4시간 넘게 30초마다(480회) 같은 줄이 찍혔다.
# 원인 규명은 안 바뀐다(finalize 전엔 여전히 손대지 않는다) — 로그 빈도만 줄인다.
_STALE_WARN_INTERVAL_SEC = 600   # 10분에 한 번만 재출력
_last_stale_warn_ts: Dict[str, float] = {}


def _reverse_stale_unconfirmed_buy(stk_cd: str, entry_date_str: Optional[str]) -> bool:
    """'상태정리보류'로 하루 이상 방치된 종목이 사실 확정 미체결이었는지 확인하고, 맞으면
    trades.jsonl 매수기록을 지운다. 되돌리면(=지우면) True, 아니면 False.

    2026-09-11 187660/012210(모의) 사고로 추가 — reconcile_fills(finalize=True)는 ka10076이
    '당일분만' 주므로 진입일 당일(20:10)에만 확정 미체결을 판정할 수 있다. 그런데 그 진입일에
    finalize 로직 자체가 아직 배포 전이었거나 실패했다면(이번 사고가 정확히 이 경우 — 069540
    사고 수정이 09-08 저녁, 이 두 종목 진입은 09-09), 다음날부턴 그 매수기록이 영원히 '오늘'이
    아니게 되어 reconcile_fills가 다시는 못 본다 — '상태정리보류' 경고만 무기한 반복된다.
    entry_date가 오늘이 아닌데(=이미 하루 이상 지남, 당일 finalize 창을 확실히 지났다)
    trades.jsonl에 fill_qty 없는 매수기록이 그대로 남아 있으면 확정 미체결로 간주한다.
    """
    if not entry_date_str or entry_date_str >= datetime.date.today().isoformat():
        return False   # 오늘 진입분은 아직 당일 finalize 대상 — 여기서 손대지 않는다
    if not os.path.exists(TRADES_FILE):
        return False
    with open(TRADES_FILE, 'r', encoding='utf-8') as f:
        lines = [l.rstrip('\n') for l in f if l.strip()]
    kept = []
    found = False
    for line in lines:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            kept.append(line)
            continue
        if (not found and ev.get('side') == 'buy' and ev.get('stk_cd') == stk_cd
                and ev.get('fill_qty') is None
                and str(ev.get('ts', '')).startswith(entry_date_str)):
            found = True
            _log.warning(f'[정산-미체결취소(지연확인):{KIWOOM_ENV}] {ev.get("stk_nm")}({stk_cd}) '
                         f'{entry_date_str} 매수 {ev.get("qty")}주 — 진입일 당일 정산을 놓쳐 '
                         f'상태정리보류로 남아있던 확정 미체결 건. 거래이력에서 제거')
            continue
        kept.append(line)
    if found:
        with open(TRADES_FILE, 'w', encoding='utf-8') as f:
            f.write('\n'.join(kept) + ('\n' if kept else ''))
    return found


def reconcile_fills(dry_run: bool = False, session_date: Optional[str] = None,
                     finalize: bool = False) -> Dict:
    """당일 체결내역(ka10076)을 조회해 trades.jsonl 기록에 실제 체결 데이터를 채워 넣는다.

    finalize=True(그날 마지막 정산, 20:10 잡 전용)면 그래도 ka10076에서 못 찾은 매수
    기록은 '확정 미체결'로 보고 거래이력에서 제거 + 보유상태도 되돌린다(2026-09-08,
    069540 상한가 매수-접수-그러나-미체결 사고로 추가 — 자세한 배경은 위 docstring/
    _reverse_unfilled_buys 참고). ord_no가 없는 옛 기록(레거시 폴백 대상)은 신뢰도가
    낮아 되돌리지 않는다 — 새로 생기는 사고만 다음날부터 자동 정리된다.

    왜 주문 직후가 아니라 사후 정산인가:
      1. 시장가라도 체결까지 지연이 있어 주문 직후 조회하면 미체결로 보일 수 있다.
      2. 주문 루프(fire 매수는 15:18~15:20 2분 안에 최대 20건)에 조회 호출을 끼우면
         0.35초 rate limit × 건수만큼 늘어나 KRX 마감을 넘길 위험이 생긴다.
      3. 정산이 실패해도 주문 시점 기록은 이미 남아 있어 이력이 유실되지 않는다.

    ka10076은 날짜 파라미터가 없어 '당일분'만 준다 → 반드시 같은 날(장 마감 후) 실행해야 한다.
    이미 정산된 건(fill_qty 존재)은 건너뛰므로 여러 번 돌려도 안전하다(idempotent).

    채워 넣는 필드:
      fill_qty    실제 체결수량
      fill_price  실제 체결단가
      unfilled    미체결수량 (0이 아니면 부분체결)
      cmsn / tax  수수료 / 거래세
      slippage    주문 시점 조회가 대비 체결가의 유리한 정도(%). 매수는 싸게, 매도는 비싸게
                  체결되면 양수. 시장가 주문의 실질 비용을 재는 유일한 수단이다.
      fill_pnl    체결가 기준 손익 (매도만). 기존 pnl은 조회가 기준이라 값이 다를 수 있다.
    """
    if not (ACNT_NO and ACNT_PWD):
        _log.error(f'[정산:{KIWOOM_ENV}] 계좌 정보 미설정')
        return {'error': 'no_credentials'}
    if not os.path.exists(TRADES_FILE):
        return {'error': 'no_trades_file'}

    try:
        fills = get_filled_orders(ACNT_NO, ACNT_PWD)
    except Exception as e:
        _log.error(f'[정산:{KIWOOM_ENV}:{ACNT_NO}] 체결내역 조회 실패: {e}')
        return {'error': str(e)}

    by_ord = {f['ord_no']: f for f in fills if f['ord_no']}
    # ka10076은 '당일분'만 준다. 기본 대상은 오늘 기록이지만, 자정을 넘겨 돌리거나 과거
    # 세션을 소급 보정할 때는 session_date로 날짜를 명시한다.
    today = session_date or datetime.date.today().isoformat()
    used = set()

    lines = []
    with open(TRADES_FILE, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line:
                lines.append(line)

    updated = matched = skipped = no_ord_no = not_found = partial = legacy = 0
    reversed_buys = []   # finalize=True일 때 확정 미체결로 되돌릴 매수 이벤트
    out = []
    for line in lines:
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            out.append(line)
            continue

        # 당일 기록만 대상 (ka10076이 당일분만 주므로 과거 건은 손댈 수 없다)
        if not str(ev.get('ts', '')).startswith(today):
            out.append(line)
            continue
        if ev.get('fill_qty') is not None:
            skipped += 1
            out.append(line)
            continue
        ord_no = ev.get('ord_no')
        fill = by_ord.get(str(ord_no)) if ord_no else None
        via = 'ord_no'
        if fill is None:
            # ord_no가 없거나(과거 기록) 체결내역에서 못 찾은 경우 폴백 매칭
            fill = _match_legacy(ev, fills, used)
            via = 'legacy'
            if fill is None:
                if ord_no:
                    not_found += 1
                    # finalize=True(그날 마지막 정산)까지도 못 찾았다면 '아직 안 들어온
                    # 체결'이 아니라 '끝내 체결 안 됨'으로 확정한다 — ord_no없음(레거시
                    # 기록)은 신뢰도가 낮아 제외, 매수만 대상(매도는 위험 쪽 영향이 적음).
                    if finalize and ev.get('side') == 'buy':
                        reversed_buys.append(ev)
                        continue   # out에 안 넣음 = 거래이력에서 제거
                else:
                    no_ord_no += 1
                out.append(line)
                continue
            legacy += 1
        used.add(id(fill))
        matched += 1
        fp, fq = fill['cntr_pric'], fill['cntr_qty']
        ordered_price = float(ev.get('price') or 0)
        # 매수는 싸게, 매도는 비싸게 체결되면 유리(양수)
        slip = None
        if ordered_price > 0 and fp > 0:
            diff = (ordered_price - fp) if ev.get('side') == 'buy' else (fp - ordered_price)
            slip = round(diff / ordered_price * 100, 4)

        ev['fill_qty'] = fq
        ev['fill_price'] = fp
        ev['unfilled'] = fill['oso_qty']
        ev['cmsn'] = fill['cmsn']
        ev['tax'] = fill['tax']
        ev['slippage'] = slip
        ev['fill_src'] = via          # 'ord_no' = 정확 매칭 / 'legacy' = 종목+수량+시각 근접 매칭
        # 2026-08-26: ka10076의 ord_tm을 '체결시각'으로 쓸 수 있을까 시도했다가 폐기했다 —
        # 실측해보니(태광 15:21:41 주문 -> 15:30 동시호가 매칭 -> 정산 조회) ord_tm이 15:21:43로
        # 나왔다. 문서에도 '주문시각'이라고만 되어 있고, 실제로도 접수시각을 그대로 되돌려줄
        # 뿐 별도의 체결시각이 아니다. Kiwoom API가 체결시각을 따로 안 주므로 ev['ts'](주문
        # 접수시각)가 이 이력에서 얻을 수 있는 유일한 시각이다 — fill_qty 유무로 체결 확정
        # 여부만 판단하고, 시각은 굳이 별도 필드를 만들지 않는다.
        if ev.get('side') == 'sell' and ev.get('avg_price'):
            ev['fill_pnl'] = round((fp - float(ev['avg_price'])) * fq, 2)
        if fill['oso_qty']:
            partial += 1
            _log.error(f"[정산:{KIWOOM_ENV}:{ACNT_NO}] 부분체결 감지 {ev.get('stk_nm')}({ev.get('stk_cd')}) "
                       f"ord_no={ord_no} 주문 {ev.get('qty')}주 → 체결 {fq}주, 미체결 {fill['oso_qty']}주")
        updated += 1
        out.append(json.dumps(ev, ensure_ascii=False))

    stats = {'대상일': today, '체결내역': len(fills), '이력': len(lines), '매칭': matched,
             '폴백매칭': legacy, '갱신': updated, '이미정산': skipped, 'ord_no없음': no_ord_no,
             '체결내역에없음': not_found, '부분체결': partial, '미체결취소': len(reversed_buys)}
    if dry_run:
        _log.info(f'[정산-dry_run:{KIWOOM_ENV}:{ACNT_NO}]\n{_fmt_settle_stats(stats)}')
        return stats

    if updated or reversed_buys:
        tmp = TRADES_FILE + '.tmp'
        with open(tmp, 'w', encoding='utf-8') as f:
            f.write('\n'.join(out) + '\n')
        os.replace(tmp, TRADES_FILE)   # 원자적 교체 — 쓰다가 죽어도 원본이 남는다
    _reverse_unfilled_buys(reversed_buys)
    # 2026-12-01 사용자 요청: 15분마다 찍히는 정산 요약은 로그에서 뺀다(오류·부분체결 경고는 위에서 그대로 찍힌다).
    # _log.info(f'[정산:{KIWOOM_ENV}:{ACNT_NO}]\n{_fmt_settle_stats(stats)}')
    return stats


def _visual_width(s: str) -> int:
    """터미널 표시 폭 — 한글 등 전각 문자는 2칸으로 센다."""
    return sum(2 if unicodedata.east_asian_width(c) in ('W', 'F') else 1 for c in s)


def _fmt_settle_stats(stats: Dict) -> str:
    """정산 통계를 한 줄 dict 대신 '라벨  값' 정렬 다중행으로 만든다(한글 전각폭 반영)."""
    label_w = max(_visual_width(str(k)) for k in stats)
    return '\n'.join(
        f'    {k}{" " * (label_w - _visual_width(str(k)))} : {v}' for k, v in stats.items()
    )


def get_trade_history(limit: int = 200, env: Optional[str] = None) -> List[Dict]:
    """최근 거래 이력 (최신순). env로 조회할 계좌 환경을 지정(None이면 프로세스 기본값)."""
    path = _trades_file(env)
    if not os.path.exists(path):
        return []
    events = []
    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    events.reverse()
    return events[:limit]


def _iter_sell_events(env: Optional[str] = None) -> List[Dict]:
    """trades.jsonl에서 매도(side='sell') 이벤트만 읽어 (날짜 파싱된) dict 리스트로 반환."""
    events = []
    path = _trades_file(env)
    if not os.path.exists(path):
        return events
    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if ev.get('side') != 'sell':
                continue
            try:
                ev['_date'] = datetime.datetime.fromisoformat(ev['ts']).date()
            except (KeyError, ValueError):
                continue
            events.append(ev)
    return events


def _net_pnl(ev: Dict) -> float:
    """이벤트의 수수료·세금 반영 손익. net_pnl이 없는 옛 기록(2026-08-26 이전)만 가격差(pnl)로 폴백."""
    net = ev.get('net_pnl')
    return net if net is not None else ev.get('pnl', 0.0)


def get_pnl_summary(env: Optional[str] = None) -> Dict:
    """일별/주별/월별/전체 실현손익 합계·수익률 (매도 이벤트 기준, 수수료·세금 반영 순손익)."""
    today = datetime.date.today()
    week_start = today - datetime.timedelta(days=today.weekday())
    month_start = today.replace(day=1)

    buckets = {
        'daily': {'pnl': 0.0, 'cost': 0.0},
        'weekly': {'pnl': 0.0, 'cost': 0.0},
        'monthly': {'pnl': 0.0, 'cost': 0.0},
        'all': {'pnl': 0.0, 'cost': 0.0},
    }

    for ev in _iter_sell_events(env):
        pnl = _net_pnl(ev)
        cost = ev.get('avg_price', 0.0) * ev.get('qty', 0)
        ev_date = ev['_date']
        buckets['all']['pnl'] += pnl
        buckets['all']['cost'] += cost
        if ev_date == today:
            buckets['daily']['pnl'] += pnl
            buckets['daily']['cost'] += cost
        if ev_date >= week_start:
            buckets['weekly']['pnl'] += pnl
            buckets['weekly']['cost'] += cost
        if ev_date >= month_start:
            buckets['monthly']['pnl'] += pnl
            buckets['monthly']['cost'] += cost

    return {
        key: {'pnl': b['pnl'], 'rate': (b['pnl'] / b['cost']) if b['cost'] > 0 else 0.0}
        for key, b in buckets.items()
    }


def get_win_loss_ratio(env: Optional[str] = None) -> Optional[float]:
    """손익비(Risk-Reward Ratio) = 실현 평균이익 / 실현 평균손실(절대값, 수수료·세금 반영). 매도 이력 전체 기준.
    손실 거래가 하나도 없으면 None(무한대 취급)."""
    sells = _iter_sell_events(env)
    wins = [_net_pnl(ev) for ev in sells if _net_pnl(ev) > 0]
    losses = [-_net_pnl(ev) for ev in sells if _net_pnl(ev) < 0]
    if not losses:
        return None
    if not wins:
        return 0.0
    avg_win = sum(wins) / len(wins)
    avg_loss = sum(losses) / len(losses)
    return avg_win / avg_loss


def _load_baseline(env: Optional[str] = None) -> Dict:
    path = _baseline_file(env)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def _save_baseline(data: Dict, env: Optional[str] = None):
    with open(_baseline_file(env), 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _ensure_baseline(current_total_asset: float, env: Optional[str] = None) -> Dict:
    """일/주/월이 바뀌면 새 기준선을 기록. 기준선은 '전일 마지막 관측 자산'(사실상 전일 종가 자산)을
    사용한다 — 오늘 첫 조회 시점 자산으로 잡으면 그 전에 발생한 수익/손실이 0으로 묻히기 때문.
    API 오류로 총자산이 0/음수로 들어오면 기준선을 건드리지 않는다."""
    data = _load_baseline(env)
    if not current_total_asset or current_total_asset <= 0:
        return data

    today = datetime.date.today()
    week_start = today - datetime.timedelta(days=today.weekday())
    month_key = today.strftime('%Y-%m')
    changed = False

    # 새 기간의 시작 기준선 = 직전(전일)까지 관측된 마지막 자산. 없으면 현재값으로 초기화.
    rollover_base = data.get('last_asset') or current_total_asset

    if data.get('daily_date') != today.isoformat():
        data['daily_date'] = today.isoformat()
        data['daily_start'] = rollover_base
        changed = True
    if data.get('weekly_date') != week_start.isoformat():
        data['weekly_date'] = week_start.isoformat()
        data['weekly_start'] = rollover_base
        changed = True
    if data.get('monthly_date') != month_key:
        data['monthly_date'] = month_key
        data['monthly_start'] = rollover_base
        changed = True

    # 과거 버그(API 오류 시 0.0 저장) 복구: 기준선이 0/None이면 복원
    for key in ('daily_start', 'weekly_start', 'monthly_start'):
        if not data.get(key) or data[key] <= 0:
            data[key] = rollover_base
            changed = True

    if data.get('last_asset') != current_total_asset:
        data['last_asset'] = current_total_asset
        data['last_asset_date'] = today.isoformat()
        changed = True

    if changed:
        _save_baseline(data, env)
    return data


def record_cash_transfer(amount: float, note: str = '') -> Dict:
    """계좌 입출금(직접 이체)을 손익 기준선에 반영한다. 입금은 양수, 출금은 음수.

    자산기준 손익은 '현재 총자산 - 기준 자산'이라 입출금을 매매 손익과 구분하지 못한다.
    실제로 2026-08-14 실계좌에 259,052원을 입금했더니 오늘 손익이 +260,898원(+15.09%)으로
    잡혔다(같은 시각 체결기준 손익은 +1,846원). 키움 API에 입출금 조회가 없어 자동 감지가
    안 되므로, 이체할 때마다 이 함수로 기준선을 같이 올려/내려 주어야 한다.

        venv/Scripts/python.exe -m auto_trading.kiwoom_trailing_stop --transfer 259052
        venv/Scripts/python.exe -m auto_trading.kiwoom_trailing_stop --transfer -100000 --note "출금"

    기준선에 amount를 더하면 (현재자산 - (기준선+입금액)) 이 되어 입금분이 손익에서 빠진다.
    """
    data = _load_baseline()
    before = {k: data.get(k) for k in ('daily_start', 'weekly_start', 'monthly_start')}

    for key in ('daily_start', 'weekly_start', 'monthly_start'):
        if data.get(key):
            data[key] = float(data[key]) + amount

    # last_asset도 같이 올려야 다음 날 기준선 롤오버(rollover_base)가 어긋나지 않는다.
    if data.get('last_asset'):
        data['last_asset'] = float(data['last_asset']) + amount

    # 감사용 이력 — 나중에 "이 기준선이 왜 이 값인가"를 되짚을 수 있게 남긴다.
    data.setdefault('transfers', []).append({
        'ts': datetime.datetime.now().isoformat(timespec='seconds'),
        'amount': amount,
        'note': note,
    })
    _save_baseline(data)

    _log.info(f'[입출금반영] {amount:+,.0f}원 {note} — 기준선 '
              f'일 {before["daily_start"]:,.0f}→{data["daily_start"]:,.0f} / '
              f'주 {before["weekly_start"]:,.0f}→{data["weekly_start"]:,.0f} / '
              f'월 {before["monthly_start"]:,.0f}→{data["monthly_start"]:,.0f}')
    return data


def get_asset_based_pnl(current_total_asset: float, env: Optional[str] = None) -> Dict:
    """실제 총자산 변동 기준 일/주/월 손익. 거래 누락·수수료·세금과 무관하게 항상 정확함
    (trades.jsonl 기반 get_pnl_summary()의 실현손익 집계는 기록되지 않은 거래가 있으면 틀릴 수 있음)."""
    zero = {'pnl': 0.0, 'rate': 0.0}
    if not current_total_asset or current_total_asset <= 0:
        # API 오류 등으로 총자산이 비정상이면 기준선을 오염시키지 않고 0 반환
        return {'daily': dict(zero), 'weekly': dict(zero), 'monthly': dict(zero)}

    baseline = _ensure_baseline(current_total_asset, env)

    def calc(start):
        start = start if start and start > 0 else current_total_asset
        pnl = current_total_asset - start
        rate = (pnl / start) if start else 0.0
        return {'pnl': pnl, 'rate': rate}

    return {
        'daily': calc(baseline.get('daily_start')),
        'weekly': calc(baseline.get('weekly_start')),
        'monthly': calc(baseline.get('monthly_start')),
    }


def _fresh_position_state(qty: int) -> Dict:
    return {
        'original_qty': qty,
        'tranche_qty': max(1, qty // 3),
        'remaining_qty': qty,
        'peak_rate': None,
        'last_sold_peak': None,
        'thirds_sold': 0,
        'target_idx': 0,  # 다음에 확인할 TARGET_RATES 인덱스
        'exited': False,
        'last_price': None,  # 직전 사이클 관측 현재가 (기업행위 급락 감지용)
        'halted': False,     # 데이터 이상으로 자동매매 정지된 상태인지
        # MAX_HOLD_DAYS 계산 기준일. 실제 매수일이 아니라 '이 상태를 처음 만든 날'이다 —
        # 추가매수로 상태가 리셋되면 보유기간도 그 시점부터 다시 센다(평단가가 바뀌었으므로
        # 손절선과 마찬가지로 새 기준으로 보는 게 맞다).
        'entry_date': datetime.date.today().isoformat(),
    }


def _held_business_days(entry_date: Optional[str]) -> Optional[int]:
    """entry_date 이후 지난 영업일(월~금) 수. 공휴일은 반영하지 않으므로 실제 거래일보다 크거나
    같다 — 상한에 약간 일찍 걸릴 수 있는데, 늦게 파는 것보다 안전한 방향이라 그대로 둔다.
    ⚠️ 2026-09-24: TRADING_RULES.md 1-2절에 이게 "고치지 말 것"으로 명시돼 있다(백테스트 표
    D — 공휴일 낀 4일차 청산이 표본 최고 수익, exit_open_vs_close.py 실측). 의도적으로 유지."""
    if not entry_date:
        return None
    try:
        start = datetime.date.fromisoformat(entry_date)
    except (TypeError, ValueError):
        return None
    today = datetime.date.today()
    if today <= start:
        return 0
    days = 0
    cur = start
    while cur < today:
        cur += datetime.timedelta(days=1)
        if cur.weekday() < 5:   # 0=월 ~ 4=금
            days += 1
    return days


def _detect_data_anomaly(pos_state: Dict, rate: float, cur_price: float) -> Optional[str]:
    """증권사 데이터가 기업행위(액면분할·권리락) 등으로 어긋났는지 판단. 사유 문자열 또는 None."""
    if cur_price <= 0:
        return f'현재가가 {cur_price}원으로 조회됨 (시세 조회 실패)'

    last_price = pos_state.get('last_price')
    if last_price and cur_price <= last_price * (1 - ANOMALY_DROP):
        return (f'직전 관측가 {last_price:,.0f}원 → 현재가 {cur_price:,.0f}원 '
                f'({cur_price / last_price - 1:.1%}, 일일 가격제한폭 ±30% 초과)')

    if rate <= ANOMALY_RATE:
        return (f'손실률 {rate:.2%} (손절선 {STOP_LOSS_RATE:.1%}가 30초마다 도는 구조상 '
                f'정상적으로는 도달할 수 없는 값)')

    return None


def evaluate_and_trade(holding: Dict, pos_state: Optional[Dict], total_asset: float = 0.0,
                       flow_flag: Optional[Dict] = None) -> Dict:
    """holding 1건 평가 후 필요 시 매도 실행. 갱신된 pos_state 반환.
    total_asset: 자산기준 거래비율(asset_ratio) 계산용 총자산. 0/미상이면 비율 계산 생략.
    flow_flag  : mark_flow_exits()가 남긴 이 종목의 '확정 수급 둘다매도' 표시(없으면 None)."""
    stk_cd = holding['stk_cd']
    stk_nm = holding.get('stk_nm') or stk_cd
    qty = holding['qty']
    rate = holding['profit_rate']
    avg_price = holding['avg_price']
    cur_price = holding['cur_price']
    # est_fee는 '지금 보유수량 전량'을 판다고 가정한 수수료+세금 추정 합계다(kt00018 원본
    # sum_cmsn+tax). 부분수량만 팔 때는 수량 비례로 나눠 뺀다 — 수수료가 정확히 선형은
    # 아니지만(최소수수료 등) 전혀 안 빼는 것보다 훨씬 실제 순손익에 가깝다.
    full_qty = qty
    est_fee_total = holding.get('est_fee') or 0.0

    # 신규 종목/완전 청산 후 재진입은 물론, 추가 매수로 수량이 늘어난 경우도 상태를 새로 만든다.
    # rate(수익률)는 Kiwoom이 매번 평단가 기준으로 다시 계산해서 내려주므로, 추가매수로 평단가가
    # 바뀌면 peak_rate/target_idx 같은 %기반 진행상태는 새 평단가와 더 이상 같은 척도가 아니게 됨
    # → 보존하지 않고 새 평단가 기준으로 사다리/트레일링을 처음부터 다시 평가한다.
    if pos_state is None or pos_state.get('exited') or qty > pos_state.get('remaining_qty', 0):
        # 액면분할이 반영되면 수량이 늘어 여기서 상태가 리셋되는데, 분할 감지에 쓰는 직전 관측가와
        # 정지 상태까지 같이 날아가면 바로 다음 사이클에서 이상 징후를 놓친다. 계속 보유 중인
        # 포지션일 때만 넘겨받는다 (완전 청산 후 재진입은 예전 가격과 무관하므로 제외).
        carry_over = {}
        if pos_state is not None and not pos_state.get('exited'):
            carry_over = {
                'last_price': pos_state.get('last_price'),
                'halted': pos_state.get('halted', False),
                'halt_reason': pos_state.get('halt_reason'),
            }
        pos_state = _fresh_position_state(qty)
        pos_state.update({k: v for k, v in carry_over.items() if v})
    elif qty < pos_state['remaining_qty']:
        # 수동 매도 등으로 외부에서 수량이 줄어든 경우, 고점/분할 진행 상태는 유지하고 수량만 동기화
        pos_state['remaining_qty'] = qty

    if pos_state['remaining_qty'] <= 0:
        pos_state['exited'] = True
        return pos_state

    # 이전 버전(단일 목표가 target_hit) 상태 파일과의 호환: target_idx가 없으면 마이그레이션
    if 'target_idx' not in pos_state:
        pos_state['target_idx'] = 1 if pos_state.get('target_hit') else 0

    # MAX_HOLD_DAYS 도입(2026-08-14) 이전에 만들어진 상태에는 entry_date가 없다. 실제 매수일을
    # 알 수 없으므로 '오늘 처음 본 것'으로 잡는다 — 보유상한이 즉시 발동해 예상치 못한 전량
    # 청산이 일어나는 것보다, 오늘부터 다시 세는 쪽이 안전하다.
    if not pos_state.get('entry_date'):
        pos_state['entry_date'] = datetime.date.today().isoformat()

    # 0) 기업행위/데이터 이상 방어 — 손절·트레일링 등 어떤 매도보다 먼저 평가한다.
    #    값이 신뢰할 수 없으면 매도하지 않고 경고만 남긴 뒤 그대로 보유 (실손실 확정 방지).
    anomaly = _detect_data_anomaly(pos_state, rate, cur_price)
    if anomaly:
        if not pos_state.get('halted'):  # 30초마다 같은 경고가 쌓이지 않도록 최초 1회만
            _log.error(f'[데이터이상-자동매매정지] {stk_nm}({stk_cd}) {anomaly} | '
                       f'평단가={avg_price:,.0f}원 현재가={cur_price:,.0f}원 {qty}주. '
                       f'액면분할/권리락이면 증권사 평단가 조정 후 자동 재개됨. '
                       f'아니면 수동 확인 필요 (자동 매도 안 함).')
        pos_state['halted'] = True
        pos_state['halt_reason'] = anomaly
        pos_state['last_price'] = cur_price
        return pos_state

    if pos_state.get('halted'):
        _log.info(f'[자동매매재개] {stk_nm}({stk_cd}) 데이터 정상화 확인 '
                  f'(rate={rate:.2%} 평단가={avg_price:,.0f}원 현재가={cur_price:,.0f}원)')
        pos_state['halted'] = False
        pos_state.pop('halt_reason', None)

    pos_state['last_price'] = cur_price

    # 0-2) 확정 수급 둘다매도 다음날 매도 (모의 전용, FLOW_EXIT_ENABLED 주석 참고) — 손절 관찰(재확인 대기로
    #      return)보다 먼저 본다. 표시한 날(매수일) 다음 거래일 정규장에서만 판다.
    if (flow_flag and FLOW_EXIT_ENABLED and is_market_open()
            and str(flow_flag.get('date', '')) < datetime.date.today().isoformat()):
        sell_qty = pos_state['remaining_qty']
        fee_share = est_fee_total * (sell_qty / full_qty) if full_qty > 0 else 0.0
        pnl = (cur_price - avg_price) * sell_qty - fee_share
        trade_value = cur_price * sell_qty
        asset_ratio = (trade_value / total_asset) if total_asset > 0 else 0.0
        res = _sell(stk_cd, sell_qty, cur_price)
        if not order_accepted(res):
            _log.error(f'[수급매도-주문거부] {stk_nm}({stk_cd}) rate={rate:.2%} {sell_qty}주 → {res} '
                       f'(이력 미기록, 다음 사이클에 재시도)')
            return pos_state
        _log.info(f'[수급매도] {stk_nm}({stk_cd}) {flow_flag.get("date")} 확정 수급 외국인 '
                  f'{(flow_flag.get("foreign") or 0) / 1e8:+.1f}억 · 기관 {(flow_flag.get("institution") or 0) / 1e8:+.1f}억 '
                  f'둘 다 순매도 → 다음날 시장가 전량 청산 rate={rate:.2%} 매입가={avg_price:,.0f}원 '
                  f'현재가={cur_price:,.0f}원 {sell_qty}주, 손익={pnl:+,.0f}원 ord_no={res.get("ord_no")}')
        _record_trade(stk_cd, stk_nm, 'sell', 'flow_exit', sell_qty, cur_price, avg_price, pnl,
                      asset_ratio=asset_ratio, holding_ratio=1.0, rate=rate,
                      peak_rate=pos_state.get('peak_rate'), ord_no=res.get('ord_no'))
        pos_state['remaining_qty'] = 0
        pos_state['exited'] = True
        pos_state['flow_exit_sold'] = True   # run_cycle이 표시 파일에서 지운다
        return pos_state

    # 1) 손절 — 다른 조건과 무관하게 잔여 수량 전량 즉시 청산.
    #    단, 한 번이라도 +5%를 찍어 트레일링이 활성화됐던 종목은 이익을 손실로 되돌리지 않도록
    #    손절선을 -3%(ARMED_GIVEBACK_STOP)로 좁힌다. peak_rate는 이전 사이클까지 누적된 값이라
    #    이번 사이클의 고점 갱신(2번) 이전에 판단해도 문제 없음.
    was_armed = (pos_state.get('peak_rate') is not None
                 and pos_state['peak_rate'] >= TRAIL_ACTIVATE_RATE)
    stop_level = ARMED_GIVEBACK_STOP if was_armed else STOP_LOSS_RATE

    if rate <= stop_level:
        # 2026-08-26: 즉시 체결하지 않고 STOP_CONFIRM_SECONDS(60초) 재확인 — 최초 도달 시각을
        # pos_state에 남겨두고, 그 시간이 지난 뒤에도 여전히 손절선 이하일 때만 실제로 판다.
        # 도중에 손절선 위로 회복하면(else 분기) 관찰을 취소한다.
        # 2026-08-31 모의 전용 래칫: 확인 시점에 직전 확인가보다 올라 있으면(회복 중) 팔지
        # 않고 그 가격을 새 기준으로 다시 STOP_CONFIRM_SECONDS만큼 재관찰한다. 직전 확인가보다
        # 낮거나 같으면(계속 하락/정체) 그때 판다. 327260 사례(90초 확인 동안 -6%→-11.7%로
        # 계속 밀렸는데 그대로 팔림) 이후 사용자 요청 — 백테스트 근거 없음, 실전은 기존 단발
        # 확인 그대로 둔다.
        now = datetime.datetime.now()
        since_raw = pos_state.get('stop_watch_since')
        since_dt = None
        if since_raw:
            try:
                since_dt = datetime.datetime.fromisoformat(since_raw)
            except ValueError:
                since_dt = None
        if since_dt is not None and since_dt.date() != now.date():
            # 2026-09-01 103140 사고: 어제 장 마감까지 관찰이 안 끝난 채 상태가 남아있으면,
            # 오늘 첫 사이클에서 (지금 - 어제 시각)이 몇 시간짜리라 재확인 없이 바로 팔려버렸다.
            # 밤새 장이 닫혀있던 시간은 '기다린 시간'이 아니므로 날짜가 바뀌면 관찰을 새로
            # 시작한다.
            since_dt = None
        if since_dt is None:
            pos_state['stop_watch_since'] = now.isoformat()
            pos_state['stop_watch_price'] = cur_price
            _log.info(f'[손절관찰] {stk_nm}({stk_cd}) rate={rate:.2%} (손절선 {stop_level:.1%}) 최초 도달 — '
                      f'{STOP_CONFIRM_SECONDS}초 재확인 대기')
            return pos_state
        if (now - since_dt).total_seconds() < STOP_CONFIRM_SECONDS:
            return pos_state

        if KIWOOM_ENV == 'mock':
            watch_price = pos_state.get('stop_watch_price')
            if watch_price is not None and cur_price > watch_price:
                pos_state['stop_watch_since'] = now.isoformat()
                pos_state['stop_watch_price'] = cur_price
                _log.info(f'[손절관찰연장] {stk_nm}({stk_cd}) rate={rate:.2%} 현재가={cur_price:,.0f}원'
                          f'(직전확인가={watch_price:,.0f}원보다 회복) — {STOP_CONFIRM_SECONDS}초 재관찰')
                return pos_state

        sell_qty = pos_state['remaining_qty']
        fee_share = est_fee_total * (sell_qty / full_qty) if full_qty > 0 else 0.0
        pnl = (cur_price - avg_price) * sell_qty - fee_share
        trade_value = cur_price * sell_qty
        asset_ratio = (trade_value / total_asset) if total_asset > 0 else 0.0
        holding_ratio = 1.0  # 손절은 항상 잔여 전량
        label = '되돌림손절' if was_armed else '손절'
        peak_txt = f' 고점={pos_state["peak_rate"]:.2%}' if was_armed else ''
        res = _sell(stk_cd, sell_qty, cur_price)
        if not order_accepted(res):
            # 주문이 거부됐으면 이력도 남기지 않고 상태도 건드리지 않는다 —
            # exited로 바꿔버리면 이 종목이 다음 사이클부터 관리 대상에서 빠져 무방비가 된다.
            # 30초 뒤 사이클에서 같은 조건으로 재시도된다.
            _log.error(f'[{label}-주문거부] {stk_nm}({stk_cd}) rate={rate:.2%} {sell_qty}주 → {res} '
                       f'(이력 미기록, 다음 사이클에 재시도)')
            return pos_state
        _log.info(f'[{label}] {stk_nm}({stk_cd}) rate={rate:.2%}{peak_txt} (손절선 {stop_level:.1%}) '
                  f'매입가={avg_price:,.0f}원 현재가={cur_price:,.0f}원 '
                  f'{sell_qty}주 전량 청산, 손익={pnl:+,.0f}원, 거래대금={trade_value:,.0f}원(자산의 {asset_ratio:.1%}) '
                  f'ord_no={res.get("ord_no")}')
        _record_trade(stk_cd, stk_nm, 'sell', 'giveback_stop' if was_armed else 'stop_loss',
                      sell_qty, cur_price, avg_price, pnl,
                      asset_ratio=asset_ratio, holding_ratio=holding_ratio,
                      rate=rate, peak_rate=pos_state.get('peak_rate'), trigger_level=stop_level,
                      ord_no=res.get('ord_no'))
        pos_state['remaining_qty'] = 0
        pos_state['exited'] = True
        return pos_state
    elif pos_state.get('stop_watch_since') is not None:
        _log.info(f'[손절관찰해제] {stk_nm}({stk_cd}) rate={rate:.2%} 로 회복 — 재확인 취소')
        pos_state['stop_watch_since'] = None
        pos_state['stop_watch_price'] = None

    # 1-2) 보유기간 상한 — 손절 다음, 트레일링보다 먼저 본다.
    #      이 신호의 수익은 1~3일에 몰려 있고 그 뒤로 소멸한다(3년 검증: 1일 +0.106% /
    #      3일 +0.085% / 10일 -0.918% / 20일 -1.366%). 오래 들고 있는 것 자체가 손실이다.
    held = _held_business_days(pos_state.get('entry_date')) if MAX_HOLD_DAYS > 0 else None
    if held is not None and held >= MAX_HOLD_DAYS:
        sell_qty = pos_state['remaining_qty']
        fee_share = est_fee_total * (sell_qty / full_qty) if full_qty > 0 else 0.0
        pnl = (cur_price - avg_price) * sell_qty - fee_share
        trade_value = cur_price * sell_qty
        asset_ratio = (trade_value / total_asset) if total_asset > 0 else 0.0
        res = _sell(stk_cd, sell_qty, cur_price)
        if not order_accepted(res):
            _log.error(f'[보유상한-주문거부] {stk_nm}({stk_cd}) rate={rate:.2%} {sell_qty}주 → {res} '
                       f'(이력 미기록, 상태 유지, 다음 사이클에 재시도)')
            return pos_state
        _log.info(f'[보유상한청산] {stk_nm}({stk_cd}) rate={rate:.2%} 보유 {held}영업일'
                  f'(상한 {MAX_HOLD_DAYS}일, 진입 {pos_state.get("entry_date")}) '
                  f'매입가={avg_price:,.0f}원 현재가={cur_price:,.0f}원 '
                  f'{sell_qty}주 전량 청산, 손익={pnl:+,.0f}원, '
                  f'거래대금={trade_value:,.0f}원(자산의 {asset_ratio:.1%}) ord_no={res.get("ord_no")}')
        _record_trade(stk_cd, stk_nm, 'sell', 'max_hold', sell_qty, cur_price, avg_price, pnl,
                      asset_ratio=asset_ratio, holding_ratio=1.0, rate=rate,
                      peak_rate=pos_state.get('peak_rate'), ord_no=res.get('ord_no'))
        pos_state['remaining_qty'] = 0
        pos_state['exited'] = True
        return pos_state

    # TRAILING_ENABLED=False면 아래 트레일링/목표가/정체보호를 통째로 건너뛴다.
    # (3년 검증에서 트레일링이 4개 연도 전부 손실이었다 — 위 상수 주석 참고)
    if not TRAILING_ENABLED:
        return pos_state

    # 2) 트레일링 고점 갱신 (+5% 이상에서만 추적 시작)
    if rate >= TRAIL_ACTIVATE_RATE:
        pos_state['peak_rate'] = rate if pos_state['peak_rate'] is None else max(pos_state['peak_rate'], rate)

    peak_rate = pos_state['peak_rate']
    trailing_armed = peak_rate is not None and peak_rate >= TRAIL_ACTIVATE_RATE
    new_peak_since_last_sale = trailing_armed and (
        pos_state['last_sold_peak'] is None or peak_rate > pos_state['last_sold_peak']
    )
    trigger_level = max(peak_rate - TRAIL_GAP, MIN_PROFIT_FLOOR) if trailing_armed else None
    trailing_trigger = bool(trigger_level is not None and new_peak_since_last_sale and rate <= trigger_level)
    # 트레일링이 (고점-갭)이 아니라 보호선(MIN_PROFIT_FLOOR)에 걸려서 트리거된 경우 — 로그 구분 +
    # 아래에서 1/3 대신 잔여 전량 매도로 처리하는 데 쓴다.
    # 2026-08-04엔 "보호선 걸리면 전량청산" → "1/3만 매도"로 바꾼 적 있다(당시 발동5%/보호선1%라
    # 거의 모든 트레일링이 보호선에 걸려, 약하게 오른 종목도 무조건 전량 매도돼버렸음 — 지엔씨에너지
    # 고점 5.18% → 매수 12분 만에 전량 종료 사례). 2026-08-10 발동7%/보호선3%로 같이 올리면서
    # 재검증한 결과, 지금은 보호선이 "발동 직후 바로 꺾이는 약한 모멘텀"에만 선택적으로 걸리고
    # (1년 재현 데이터 1,700건 중 87건), 이 경우 1/3만 팔고 남기는 것보다 전량 정리가 승률·기하평균·
    # 최근 분기 안정성 모두 더 낫다(기하평균 +0.199%→+0.220%). 그래서 다시 전량청산으로 되돌렸다.
    trailing_floor_trigger = trailing_trigger and trigger_level <= MIN_PROFIT_FLOOR + 1e-9

    # 3) 목표가(+10/15/20%) — 단계별로 최초 1회씩 트리거 (도달한 가장 높은 단계까지 한 번에 반영)
    target_idx = pos_state['target_idx']
    target_trigger = target_idx < len(TARGET_RATES) and rate >= TARGET_RATES[target_idx]
    target_level = TARGET_RATES[target_idx] if target_trigger else None

    if pos_state['thirds_sold'] < 3 and (trailing_trigger or target_trigger):
        # 보호선 트리거는 1/3 분할이 아니라 잔여 전량을 정리한다 (위 trailing_floor_trigger 주석 참고).
        # 주문이 거부될 수 있으므로 상태(thirds_sold 등)는 '접수 성공' 확인 후에만 반영한다.
        # 미리 올려놓고 거부되면 분할 횟수만 소진돼 남은 물량이 관리에서 빠진다.
        floor_full_exit = trailing_floor_trigger and not target_trigger
        if floor_full_exit:
            next_thirds = 3
            sell_qty = pos_state['remaining_qty']
        else:
            next_thirds = pos_state['thirds_sold'] + 1
            # 마지막(3번째) 트리거는 나눗셈 나머지까지 포함해 잔여 수량 전부 정리
            sell_qty = pos_state['remaining_qty'] if next_thirds >= 3 \
                else min(pos_state['tranche_qty'], pos_state['remaining_qty'])

        if sell_qty > 0:
            fee_share = est_fee_total * (sell_qty / full_qty) if full_qty > 0 else 0.0
            pnl = (cur_price - avg_price) * sell_qty - fee_share
            trade_value = cur_price * sell_qty
            asset_ratio = (trade_value / total_asset) if total_asset > 0 else 0.0
            holding_ratio = sell_qty / pos_state['remaining_qty'] if pos_state['remaining_qty'] > 0 else 0.0
            res = _sell(stk_cd, sell_qty, cur_price)
            if not order_accepted(res):
                _log.error(f'[트레일링/목표가-주문거부] {stk_nm}({stk_cd}) rate={rate:.2%} '
                           f'{sell_qty}주 → {res} (이력 미기록, 상태 유지, 다음 사이클에 재시도)')
                return pos_state
            pos_state['thirds_sold'] = next_thirds
            tranche_txt = f'{pos_state["thirds_sold"]}/3'
            if target_trigger:
                reason = f'목표가{target_level:.0%}'
                reason_key = 'target'
            elif trailing_floor_trigger:
                reason = '트레일링-보호선'
                reason_key = 'trailing_floor'  # 트리거선이 보호선(+1%)에 붙어 발동 — 갭 트리거보다 이익이 작음
            else:
                reason = '트레일링'
                reason_key = 'trailing_gap'    # 고점-갭 트리거선에서 정상 발동
            trigger_txt = f'{trigger_level:.2%}' if trigger_level is not None else 'N/A'
            peak_txt2 = f'{peak_rate:.2%}' if peak_rate is not None else 'N/A'
            _log.info(f'[{reason} {tranche_txt}차] {stk_nm}({stk_cd}) rate={rate:.2%} '
                      f'peak={peak_txt2} 트리거선={trigger_txt} 매입가={avg_price:,.0f}원 현재가={cur_price:,.0f}원 '
                      f'{sell_qty}주 매도, 손익={pnl:+,.0f}원, 거래대금={trade_value:,.0f}원'
                      f'(자산의 {asset_ratio:.1%}, 보유수량의 {holding_ratio:.0%}), 잔여 {pos_state["remaining_qty"] - sell_qty}주 '
                      f'ord_no={res.get("ord_no")}')
            _record_trade(stk_cd, stk_nm, 'sell', reason_key,
                           sell_qty, cur_price, avg_price, pnl,
                           asset_ratio=asset_ratio, holding_ratio=holding_ratio,
                           rate=rate, peak_rate=peak_rate, trigger_level=trigger_level, tranche=tranche_txt,
                           ord_no=res.get('ord_no'))
            pos_state['remaining_qty'] -= sell_qty
        else:
            # 팔 수량이 0인 경우엔 주문 자체가 없으므로 분할 횟수만 기존과 동일하게 반영
            pos_state['thirds_sold'] = next_thirds

        if target_trigger:
            pos_state['target_idx'] += 1
        if trailing_trigger:
            pos_state['last_sold_peak'] = peak_rate

        if pos_state['remaining_qty'] <= 0 or pos_state['thirds_sold'] >= 3:
            pos_state['exited'] = True

    # 4) 정체 보호 — 트레일링이 한 번 나간 뒤(last_sold_peak 존재) 그 이후 새 고점 없이 그때 쓰인
    # 트리거선보다 STALL_GAP만큼 더 밀리면 잔여 전량 청산. 트레일링/목표가가 이번 사이클에 이미
    # 매도했다면(위 블록) 여기는 평가하지 않는다.
    elif pos_state['thirds_sold'] < 3 and pos_state['remaining_qty'] > 0 and pos_state['last_sold_peak'] is not None:
        gated = peak_rate is None or peak_rate <= pos_state['last_sold_peak']
        if gated:
            trig_used = max(pos_state['last_sold_peak'] - TRAIL_GAP, MIN_PROFIT_FLOOR)
            if rate <= trig_used - STALL_GAP:
                sell_qty = pos_state['remaining_qty']
                fee_share = est_fee_total * (sell_qty / full_qty) if full_qty > 0 else 0.0
                pnl = (cur_price - avg_price) * sell_qty - fee_share
                trade_value = cur_price * sell_qty
                asset_ratio = (trade_value / total_asset) if total_asset > 0 else 0.0
                res = _sell(stk_cd, sell_qty, cur_price)
                if not order_accepted(res):
                    _log.error(f'[정체보호-주문거부] {stk_nm}({stk_cd}) rate={rate:.2%} {sell_qty}주 → {res} '
                               f'(이력 미기록, 상태 유지, 다음 사이클에 재시도)')
                    return pos_state
                _log.info(f'[정체보호전량청산] {stk_nm}({stk_cd}) rate={rate:.2%} 직전고점={pos_state["last_sold_peak"]:.2%} '
                          f'트리거선={trig_used - STALL_GAP:.2%} 매입가={avg_price:,.0f}원 현재가={cur_price:,.0f}원 {sell_qty}주 전량 청산, '
                          f'손익={pnl:+,.0f}원, 거래대금={trade_value:,.0f}원(자산의 {asset_ratio:.1%}) '
                          f'ord_no={res.get("ord_no")}')
                _record_trade(stk_cd, stk_nm, 'sell', 'stall', sell_qty, cur_price, avg_price, pnl,
                              asset_ratio=asset_ratio, holding_ratio=1.0,
                              rate=rate, peak_rate=pos_state['last_sold_peak'],
                              trigger_level=trig_used - STALL_GAP, ord_no=res.get('ord_no'))
                pos_state['remaining_qty'] = 0
                pos_state['exited'] = True

    return pos_state


def log_config():
    """서버(스케줄러) 시작 시 1회 호출 — 지금 이 프로세스(실/모의)에 실제로 로드된 레거시
    청산 상수를 로그에 남긴다 (2026-09-15 사용자 요청, kiwoom_v8_strategy.log_config()와
    같은 목적 — 레거시는 real/mock 공용이라 어느 프로세스에서 찍혔는지는 로그 포맷의
    [REAL]/[MOCK] 태그로 구분한다). ⚠️ 상수를 하나라도 추가/변경하면 이 함수도 같이 갱신할 것."""
    _log.info(
        'legacy 청산 설정: LEGACY_EXIT_ENABLED=%s TRAILING_ENABLED=%s STOP_LOSS_RATE=%.0f%% '
        'STOP_CONFIRM_SECONDS=%d초 TRAIL_ACTIVATE_RATE=%.0f%% TRAIL_GAP=%.0f%% '
        'MIN_PROFIT_FLOOR=%.0f%% ARMED_GIVEBACK_STOP=%.0f%% STALL_GAP=%.0f%% '
        'MAX_HOLD_DAYS=%d영업일 ANOMALY_DROP=%.0f%% ANOMALY_RATE=%.0f%% '
        'AFTERMARKET_SELL_SLIPPAGE=%.0f%%',
        LEGACY_EXIT_ENABLED, TRAILING_ENABLED, STOP_LOSS_RATE * 100, STOP_CONFIRM_SECONDS,
        TRAIL_ACTIVATE_RATE * 100, TRAIL_GAP * 100, MIN_PROFIT_FLOOR * 100,
        ARMED_GIVEBACK_STOP * 100, STALL_GAP * 100, MAX_HOLD_DAYS, ANOMALY_DROP * 100,
        ANOMALY_RATE * 100, AFTERMARKET_SELL_SLIPPAGE * 100)
    _log.info('KRX 휴장일 캘린더: %d일 로드(API 자동갱신, kiwoom_api.refresh_krx_holidays) 오늘(%s) 거래일=%s',
              len(KRX_HOLIDAYS), datetime.date.today().isoformat(), is_krx_business_day())
    # 2026-11-22: 모의는 기록 파일이 계좌번호별로 나뉜다 — 재시작 후 이 줄의 파일명으로 새 계좌 적용을 확인
    _log.info('기록 파일(계좌별 분리): 거래이력=%s 자산기준점=%s 상태=%s',
              os.path.basename(TRADES_FILE), os.path.basename(BASELINE_FILE), os.path.basename(STATE_FILE))
    # 2026-11-30: 재시작 후 이 줄로 수급 매도 규칙이 켜졌는지 확인
    if FLOW_EXIT_ENABLED:
        _log.info('수급 매도: 켜짐 — 평일 20:35 그날 fire 매수 종목의 확정 수급(ka10059)이 외국인·기관 둘 다 '
                  '순매도면 다음 거래일 09:00 첫 사이클에 시장가 전량 매도 (표시 파일=%s, 보관 %d일)',
                  os.path.basename(FLOW_EXIT_FILE), FLOW_EXIT_KEEP_DAYS)
    else:
        _log.info('수급 매도: 꺼짐 (모의 전용 규칙)')


# ── 확정 수급 둘다매도 다음날 매도 (FLOW_EXIT_ENABLED 주석 참고) ─────────────────────────
# 표시 파일 형식: {종목코드: {'date': 'YYYY-MM-DD'(매수일=수급일), 'foreign': 원, 'institution': 원, 'stk_nm': ...}}
# run_cycle(30초)이 상태 파일(STATE_FILE)을 계속 덮어쓰므로 20:35 잡이 같은 파일을 고치면 경합한다 — 별도 파일로 둔다.

def _load_flow_exit_flags() -> Dict:
    try:
        with open(FLOW_EXIT_FILE, 'r', encoding='utf-8') as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_flow_exit_flags(flags: Dict):
    tmp = FLOW_EXIT_FILE + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(flags, f, ensure_ascii=False, indent=1)
    os.replace(tmp, FLOW_EXIT_FILE)


def _drop_flow_exit_flags(codes: List[str]):
    flags = _load_flow_exit_flags()
    for c in codes:
        flags.pop(c, None)
    try:
        _save_flow_exit_flags(flags)
    except OSError as e:
        _log.error(f'수급 매도 표시 파일 저장 실패: {e}')


def _today_fire_buys() -> Dict[str, str]:
    """오늘 거래이력의 fire 매수 {종목코드: 종목명}. 20:10 최종 정산이 미체결 매수를 이미 지운 뒤에 부른다."""
    today = datetime.date.today().isoformat()
    out: Dict[str, str] = {}
    path = _trades_file()
    if not os.path.exists(path):
        return out
    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            try:
                ev = json.loads(line)
            except ValueError:
                continue
            if ev.get('side') == 'buy' and ev.get('reason') == 'fire' and str(ev.get('ts', ''))[:10] == today:
                out[ev['stk_cd']] = ev.get('stk_nm') or ev['stk_cd']
    return out


def mark_flow_exits():
    """평일 20:35 (모의 프로세스) — 오늘 fire로 산 종목의 확정 수급을 보고 외국인·기관 둘 다 순매도면 표시한다.
    실제 매도는 다음 거래일 run_cycle → evaluate_and_trade 0-2) 단계가 한다."""
    if not FLOW_EXIT_ENABLED or not is_krx_business_day():
        return
    today = datetime.date.today()
    flags = _load_flow_exit_flags()
    # 오래된 표시 정리(다른 이유로 이미 청산돼 매도 단계에 안 걸린 것)
    cutoff = (today - datetime.timedelta(days=FLOW_EXIT_KEEP_DAYS)).isoformat()
    flags = {c: v for c, v in flags.items() if str(v.get('date', '')) >= cutoff}

    buys = _today_fire_buys()
    if not buys:
        _log.info('[수급판정] 오늘 fire 매수 없음')
        _save_flow_exit_flags(flags)
        return
    try:
        from auto_trading import kiwoom_v8_strategy as _v8
        skip = set(_v8.v8_owned_codes()) | manual_owned_codes()
    except Exception as e:
        _log.error(f'[수급판정] 소유권 조회 실패 — 이번 판정 건너뜀: {e}')
        return
    want_dt = today.strftime('%Y%m%d')
    marked, missing = [], []
    for stk_cd, stk_nm in buys.items():
        if stk_cd in skip:
            continue
        tr = None
        for attempt in range(3):   # ka10059가 간헐적으로 빈 값을 준다(get_investor_trend docstring)
            tr = get_investor_trend(stk_cd)
            if (tr and str(tr.get('date')) == want_dt
                    and tr.get('foreign') is not None and tr.get('institution') is not None):
                break
            tr = None
            time.sleep(1.0 + attempt)
        if tr is None:
            missing.append(stk_cd)
            continue
        frg, org = tr['foreign'], tr['institution']
        both = frg < 0 and org < 0
        _log.info(f'[수급판정] {stk_nm}({stk_cd}) 외국인 {frg / 1e8:+.1f}억 · 기관 {org / 1e8:+.1f}억'
                  f'{" → 둘 다 순매도, 다음날 시가 매도 예약" if both else ""}')
        if both:
            flags[stk_cd] = {'date': today.isoformat(), 'foreign': frg, 'institution': org, 'stk_nm': stk_nm}
            marked.append(stk_cd)
        else:
            flags.pop(stk_cd, None)
    _save_flow_exit_flags(flags)
    _log.info(f'[수급판정] 오늘 fire 매수 {len(buys)}종목 중 다음날 매도 예약 {len(marked)}종목 {marked}'
              + (f' | 수급 조회 실패 {missing} (예약 안 함)' if missing else ''))


def run_cycle():
    if not LEGACY_EXIT_ENABLED:
        return          # v8 청산으로 전환됨 (kiwoom_v8_exit.py)
    if not (ACNT_NO and ACNT_PWD):
        _log.error('KIWOOM_ACNT_NO / KIWOOM_ACNT_PWD가 .env에 설정되지 않음')
        return

    holdings, summary = get_holdings_and_summary(ACNT_NO, ACNT_PWD)
    if not holdings:
        return
    total_asset = summary['total_asset']

    state = _load_state()
    held_codes = set()

    # v8 이 매수한 종목은 kiwoom_v8_exit 가 담당한다(ATR 샹들리에 + 트레일링 절반 + 익절 +20%).
    # 여기서 제외하지 않으면 같은 포지션을 두 모듈이 서로 다른 규칙으로 팔아버린다.
    # 조회 실패 시에는 중복 매도 위험이 있으므로 기존 청산을 아예 건너뛴다(보수적 선택).
    try:
        from auto_trading import kiwoom_v8_strategy as _v8
        v8_owned = _v8.v8_owned_codes()
    except Exception as e:
        _log.error(f'v8 소유권 조회 실패 — 중복 매도를 막기 위해 기존 청산을 건너뜀: {e}')
        return
    manual_owned = manual_owned_codes()   # 위 '수동매수 보호' 주석 참고 — 이것도 v8_owned처럼 건너뛴다

    flow_flags = _load_flow_exit_flags() if FLOW_EXIT_ENABLED else {}
    flow_sold = []
    for holding in holdings:
        stk_cd = holding['stk_cd']
        if stk_cd in v8_owned or stk_cd in manual_owned:
            continue
        held_codes.add(stk_cd)
        state[stk_cd] = evaluate_and_trade(holding, state.get(stk_cd), total_asset,
                                           flow_flag=flow_flags.get(stk_cd))
        if state[stk_cd].pop('flow_exit_sold', False):
            flow_sold.append(stk_cd)
    if flow_sold:
        _drop_flow_exit_flags(flow_sold)

    # 수동매수 보호 등록 해제 — 그 종목이 실제로 보유목록에서 사라지면(확인된 전량 청산)
    # 더 이상 보호할 포지션이 없으므로 등록을 지운다. missing_codes(아래 legacy state 정리)와
    # 달리 여긴 '조회 누락 vs 진짜 청산'을 가리지 않는다 — 어차피 여기 있는 동안은 자동매매가
    # 손을 안 대므로, 오판해서 등록을 지워도 실제 매도가 나가는 게 아니라 다음 사이클에
    # v8/레거시 관리 대상으로 넘어갈 뿐이다(최악의 경우도 안전한 방향).
    held_codes_all = {h['stk_cd'] for h in holdings}
    for stk_cd in list(manual_owned):
        if stk_cd not in held_codes_all:
            release_manual_owned(stk_cd)

    # 더 이상 보유하지 않는(전량 매도/청산된) 종목은 상태 정리.
    # 2026-09-03: "이번 조회에 안 보이면 팔린 것"으로 바로 지웠더니, 키움 모의서버 kt00018
    # 조회가 일시적으로 특정 종목을 누락하는 문제(세션 조사로 확인, 실계좌엔 없음) 때문에
    # 실제로는 계속 보유 중인 종목의 상태(entry_date·트레일링 진행상황)가 삭제되고, 나중에
    # 그 종목이 다시 보이면 '신규 매수'로 오인해 entry_date가 오늘로 리셋됐다(425420 사례:
    # 8/25 매수인데 화면에 0/15로 표시 — MAX_HOLD_DAYS 강제청산 타이머도 같이 리셋되는
    # 부작용이 있었다). 매도 기록(trades.jsonl)에 이 상태의 entry_date 이후 실제 매도
    # 이벤트가 있을 때만 지우고, 없으면(단순 조회 누락으로 추정) 상태를 그대로 남겨
    # 다음 사이클에 다시 확인한다.
    missing_codes = [c for c in state if c not in held_codes]
    if missing_codes:
        sell_dates_by_code: Dict[str, list] = {}
        for ev in _iter_sell_events():
            sell_dates_by_code.setdefault(ev['stk_cd'], []).append(ev['_date'])
        for stk_cd in missing_codes:
            entry_date_str = state[stk_cd].get('entry_date')
            try:
                entry_date = datetime.date.fromisoformat(entry_date_str) if entry_date_str else None
            except ValueError:
                entry_date = None
            confirmed_sold = entry_date is None or any(
                d >= entry_date for d in sell_dates_by_code.get(stk_cd, [])
            )
            if confirmed_sold:
                del state[stk_cd]
                _last_stale_warn_ts.pop(stk_cd, None)
            elif _reverse_stale_unconfirmed_buy(stk_cd, entry_date_str):
                # 진입일 당일 finalize를 놓쳐 무기한 '상태정리보류'로 남을 뻔한 확정 미체결 —
                # trades.jsonl 정리는 위 함수가 이미 했으니 보유상태만 지운다.
                del state[stk_cd]
                _last_stale_warn_ts.pop(stk_cd, None)
            else:
                # 원인·처리(=finalize 전엔 안 건드림)는 그대로다. 종목당 10분에 한 번만
                # 재출력한다 — 30초 주기로 그대로 찍으면 finalize(20:10) 전까지 같은 줄이
                # 수백 번 반복된다(위 _STALE_WARN_INTERVAL_SEC 주석 참고).
                now_ts = time.time()
                if now_ts - _last_stale_warn_ts.get(stk_cd, 0.0) >= _STALE_WARN_INTERVAL_SEC:
                    _last_stale_warn_ts[stk_cd] = now_ts
                    _log.warning(f'[상태정리보류] {stk_cd} 보유목록에 없지만 매도기록도 없음 '
                                 f'(entry_date={entry_date_str}) — 조회 누락으로 보고 상태 유지')

    _save_state(state)


def log_account_summary():
    if not (ACNT_NO and ACNT_PWD):
        _log.error('KIWOOM_ACNT_NO / KIWOOM_ACNT_PWD가 .env에 설정되지 않음')
        return
    s = get_account_summary(ACNT_NO, ACNT_PWD)

    # 실제 총자산 변동 기준(거래 기록 누락·수수료·세금과 무관하게 항상 정확함, 미실현 손익 포함)
    asset_pnl = get_asset_based_pnl(s['total_asset'])
    # 체결(완료된 매도) 기준 실현손익 — 대시보드 '거래 수익' 태그와 동일 소스. 보유종목 평가변동은 반영 안 됨
    trade_pnl = get_pnl_summary()

    ratio = get_win_loss_ratio()
    ratio_str = f'{ratio:.2f}' if ratio is not None else '손실없음'

    # 금액은 오른쪽 정렬 한 열로, 체결기준 손익은 금액/수익률 두 열로 맞춰 찍는다.
    # (자산기준 손익은 asset_pnl로 계산돼 있지만 로그에는 안 찍는다 — 예전부터 주석 처리였음)
    amounts = [
        ('총자산', f'{s["total_asset"]:,.0f}원', ''),
        ('매입', f'{s["tot_pur_amt"]:,.0f}원', ''),
        ('평가', f'{s["tot_evlt_amt"]:,.0f}원', ''),
        ('평가손익', f'{s["tot_evlt_pl"]:+,.0f}원', f'{s["tot_prft_rt"]:+.2%}'),
    ]
    realized = [
        (f'{label}손익', f'{trade_pnl[key]["pnl"]:+,.0f}원', f'{trade_pnl[key]["rate"]:+.2%}')
        for label, key in (('오늘', 'daily'), ('주간', 'weekly'), ('월간', 'monthly'))
    ]
    rows = amounts + realized
    label_w = max(_visual_width(r[0]) for r in rows)
    amt_w = max(len(r[1]) for r in rows)
    rate_w = max(len(r[2]) for r in rows)

    def line(label, amt, rate):
        pad = ' ' * (label_w - _visual_width(label))
        tail = f'  ({rate.rjust(rate_w)})' if rate else ''
        return f'    {label}{pad}  {amt.rjust(amt_w)}{tail}'

    out = [f'[계좌현황:{KIWOOM_ENV}:{ACNT_NO}]']
    out += [line(*r) for r in amounts]
    out.append('    ── 체결기준 실현손익 ──')
    out += [line(*r) for r in realized]
    out.append(f'    손익비  {ratio_str}')
    _log.info('\n'.join(out))


def manual_buy(stk_cd: str, qty: Optional[int] = None, env: Optional[str] = None):
    """수동 시장가 매수. qty 생략 시 가용 현금(총자산-보유종목평가금액) 전액으로 매수.

    env: 'mock' | 'real' | None(프로세스 기본). 대시보드에서 계좌를 골라 주문할 때 쓴다 —
    화면에 모의 계좌를 띄워놓고 실전에 주문이 나가는 사고를 막기 위해 조회와 같은 env를 넘긴다.
    """
    acnt_no, acnt_pwd = get_account_credentials(env)
    if not (acnt_no and acnt_pwd):
        _log.error(f'[수동매수] 계좌 정보 미설정 (env={env or KIWOOM_ENV})')
        return {'return_code': -1, 'return_msg': f'계좌 정보 미설정 (env={env or KIWOOM_ENV})'}

    price, stk_nm = get_current_price_and_name(stk_cd, env=env)
    if price <= 0:
        _log.error(f'[수동매수] {stk_cd} 현재가 조회 실패')
        return {'return_code': -1, 'return_msg': f'{stk_cd} 현재가 조회 실패'}

    s = get_account_summary(acnt_no, acnt_pwd, env)
    total_asset = s['total_asset']
    if qty is None:
        cash = total_asset - s['tot_evlt_amt']
        qty = int(cash // price)

    if qty <= 0:
        _log.error(f'[수동매수] {stk_nm}({stk_cd}) 현재가={price:,}원, 매수 가능 수량 0')
        return {'return_code': -1, 'return_msg': f'{stk_nm}({stk_cd}) 현재가={price:,}원 — 매수 가능 수량 0'}

    trade_value = qty * price
    asset_ratio = (trade_value / total_asset) if total_asset > 0 else 0.0

    result = buy_market(stk_cd, qty, dmst_stex_tp=current_exchange(), env=env)
    if not order_accepted(result):
        # 모의투자는 NXT 주문(프리/애프터마켓)과 장종료 후 주문을 거부한다 → 이력에 남기지 않는다.
        _log.error(f'[수동매수-주문거부] {stk_nm}({stk_cd}) 현재가={price:,}원 {qty}주 → {result} '
                   f'(거래 이력에 기록하지 않음)')
        return result
    _log.info(f'[수동매수:{env or KIWOOM_ENV}] {stk_nm}({stk_cd}) 현재가={price:,}원 {qty}주 → {result}, '
              f'거래대금={trade_value:,.0f}원(자산의 {asset_ratio:.1%})')
    _record_trade(stk_cd, stk_nm, 'buy', 'manual', qty, price, price, 0.0, asset_ratio=asset_ratio,
                  ord_no=result.get('ord_no'), env=env)
    # 2026-09-16 사고 대응(위 '수동매수 보호' 주석 참고): v8이 이미 관리 중인 종목에 그냥
    # 더 사는 거라면 그대로 v8이 계속 관리하게 둔다 — v8 소유가 아닐 때만(신규 진입이든,
    # 레거시가 관리하던 종목에 추가매수하는 것이든) 자동청산 대상에서 뺀다.
    # 2026-09-17 사고(452280): 여기서 처음엔 kiwoom_v8_strategy.v8_owned_codes()('한 번이라도
    # v8이 주문한 적 있다', 무기한 유지)로 판단했었다. 그런데 v8이 당일 미체결로 끝난 주문은
    # release_ordered가 불릴 기회 자체가 없어 그 코드가 유령처럼 영원히 owned로 남는다
    # (거래소가 당일가 지정가를 장마감에 자동취소 → 다음날 아침엔 이미 미체결 목록에 없어서
    # kiwoom_v8_strategy.py의 '후보이탈 시 미체결 주문 취소+해제' 경로가 그 코드를 아예 보지
    # 못한다). 452280이 8/31 v8 주문 이후 실제 포지션 없이 17일간 owned로 남아 있다가, 오늘
    # 그 코드를 수동매수하자 이 분기가 '이미 v8 소유'로 오판해 보호 등록을 건너뛰었고, v8_exit이
    # 이 수동매수를 새 포지션으로 등록해 트레일링으로 팔아버렸다. 그래서 '한 번이라도 주문'이
    # 아니라 '지금 실제로 포지션을 추적 중인지'(kiwoom_v8_exit.v8_position_codes())로 바꿨다.
    try:
        from auto_trading import kiwoom_v8_exit as _v8x
        if stk_cd not in _v8x.v8_position_codes():
            mark_manual_owned(stk_cd, env)
    except Exception as e:
        _log.error(f'[수동매수] 보호등록 확인 실패 {stk_cd}: {e} (자동청산에서 안 빠질 수 있음 — 수동으로 확인할 것)')
    return result


def manual_sell(stk_cd: str, qty: int, env: Optional[str] = None):
    """수동 시장가 매도. qty는 실제 보유수량으로 자동 제한됨.

    env: 'mock' | 'real' | None(프로세스 기본). manual_buy()와 같은 이유로 조회와 동일한
    env를 받는다 — 화면의 계좌와 주문이 나가는 계좌가 어긋나면 안 된다.
    """
    acnt_no, acnt_pwd = get_account_credentials(env)
    if not (acnt_no and acnt_pwd):
        _log.error(f'[수동매도] 계좌 정보 미설정 (env={env or KIWOOM_ENV})')
        return {'return_code': -1, 'return_msg': f'계좌 정보 미설정 (env={env or KIWOOM_ENV})'}

    holdings, summary = get_holdings_and_summary(acnt_no, acnt_pwd, env)
    match = next((h for h in holdings if h['stk_cd'] == stk_cd), None)
    if not match:
        _log.error(f'[수동매도] {stk_cd} 보유 내역 없음')
        return {'return_code': -1, 'return_msg': f'{stk_cd} 보유 내역 없음'}

    sell_qty = min(qty, match['qty'])
    if sell_qty <= 0:
        _log.error(f'[수동매도] {stk_cd} 매도 가능 수량 0')
        return {'return_code': -1, 'return_msg': f'{stk_cd} 매도 가능 수량 0'}

    pnl = (match['cur_price'] - match['avg_price']) * sell_qty
    trade_value = match['cur_price'] * sell_qty
    total_asset = summary['total_asset']
    asset_ratio = (trade_value / total_asset) if total_asset > 0 else 0.0
    holding_ratio = sell_qty / match['qty'] if match['qty'] > 0 else 0.0

    result = sell_market(stk_cd, sell_qty, dmst_stex_tp=current_exchange(), env=env)
    if not order_accepted(result):
        _log.error(f'[수동매도-주문거부] {match["stk_nm"]}({stk_cd}) {sell_qty}주 → {result} '
                   f'(거래 이력에 기록하지 않음)')
        return result
    _log.info(f'[수동매도:{env or KIWOOM_ENV}] {match["stk_nm"]}({stk_cd}) 매입가={match["avg_price"]:,.0f}원 '
              f'현재가={match["cur_price"]:,.0f}원 {sell_qty}주 매도, 손익={pnl:+,.0f}원, '
              f'거래대금={trade_value:,.0f}원(자산의 {asset_ratio:.1%}, 보유수량의 {holding_ratio:.0%}) → {result}')
    _record_trade(stk_cd, match['stk_nm'], 'sell', 'manual', sell_qty, match['cur_price'], match['avg_price'], pnl,
                  asset_ratio=asset_ratio, holding_ratio=holding_ratio,
                  ord_no=result.get('ord_no'), env=env)
    if sell_qty >= match['qty']:
        # 전량 매도 — 더 보호할 포지션이 없으니 즉시 등록 해제한다(run_cycle()의 30초 주기를
        # 기다리지 않아도 됨). release_manual_owned는 등록 안 돼 있어도 안전하게 무시한다.
        release_manual_owned(stk_cd, env)
    return result


def manual_cancel_order(stk_cd: str, ord_no: str, side: str, qty: int = 0,
                        env: Optional[str] = None):
    """미체결 주문 취소(대시보드 '주문 목록'의 취소 버튼).

    side는 주문 목록 응답의 'buy'/'sell'을 그대로 받아 kt10003/kt10004 선택에 쓴다(내부적으로
    '1'/'2'로 변환). qty=0이면 잔량 전부 취소.

    ⚠️ v8이 낸 주문(v8_owned=True)을 취소해도 **v8 자신의 상태(kiwoom_v8_pending*.json)는
    그대로**다. v8은 다음 장중 주기(run_v8_buy_cycle)에서 해당 후보가 여전히 유효하다고
    판단하면 같은 자리에 주문을 다시 낼 수 있다 — 이 함수는 딱 "지금 이 주문"만 취소한다.
    """
    acnt_no, acnt_pwd = get_account_credentials(env)
    if not (acnt_no and acnt_pwd):
        _log.error(f'[수동취소] 계좌 정보 미설정 (env={env or KIWOOM_ENV})')
        return
    api_side = '1' if side == 'buy' else '2'
    result = cancel_order(ord_no, stk_cd, qty, side=api_side,
                          dmst_stex_tp=current_exchange(), env=env)
    if not order_accepted(result):
        _log.error(f'[수동취소-거부] {stk_cd} ord_no={ord_no} qty={qty or "전량"} -> {result}')
        return result
    _log.info(f'[수동취소:{env or KIWOOM_ENV}] {stk_cd} ord_no={ord_no} qty={qty or "전량"} -> {result}')
    return result


def manual_cancel_all_orders(env: Optional[str] = None, side: Optional[str] = None):
    """미체결 주문 일괄 취소(대시보드 '주문 목록'의 전체 취소 버튼, 2026-09-14).

    side=None 이면 매수/매도 전부, 'buy'/'sell' 이면 그쪽만 취소한다.

    ⚠️ manual_cancel_order 와 같은 한계가 그대로 적용된다 — **v8 자신의 상태
    (kiwoom_v8_pending_*.json)는 건드리지 않는다.** 전부 취소해도 자동 재주문이 켜져
    있으면 v8 이 다음 60초 주기에 같은 자리에 다시 건다. 취소 상태를 유지하려면
    `kiwoom_api.set_autobuy_enabled(False)`(대시보드의 '자동 재주문' 스위치)를 먼저 꺼야 한다.
    화면에서도 스위치가 켜져 있으면 경고한 뒤 확인을 받는다.

    반환: {'requested': n, 'cancelled': n, 'failed': n, 'results': [...]}
    """
    acnt_no, acnt_pwd = get_account_credentials(env)
    if not (acnt_no and acnt_pwd):
        _log.error(f'[전체취소] 계좌 정보 미설정 (env={env or KIWOOM_ENV})')
        raise ValueError(f'계좌 정보가 설정되지 않음 (env={env or KIWOOM_ENV})')

    rows = get_unfilled_orders(acnt_no, acnt_pwd, env=env)
    targets = []
    for r in rows:
        io = str(r.get('io_tp_nm') or '')
        r_side = 'buy' if '매수' in io else ('sell' if '매도' in io else '')
        if side and r_side != side:
            continue
        if int(r.get('oso_qty_num') or 0) <= 0:
            continue
        targets.append((r, r_side))

    results = []
    cancelled = failed = 0
    for r, r_side in targets:
        stk_cd = str(r.get('stk_cd') or '')
        ord_no = str(r.get('ord_no') or '')
        qty = int(r.get('oso_qty_num') or 0)
        api_side = '1' if r_side == 'buy' else '2'
        try:
            res = cancel_order(ord_no, stk_cd, qty, side=api_side,
                               dmst_stex_tp=current_exchange(), env=env)
            ok = order_accepted(res)
        except Exception as e:
            res, ok = {'return_msg': str(e)}, False
        if ok:
            cancelled += 1
        else:
            failed += 1
            _log.error(f'[전체취소-실패] {r.get("stk_nm")}({stk_cd}) ord_no={ord_no} '
                       f'{r_side} {qty}주 -> {res}')
        results.append({'stk_cd': stk_cd, 'stk_nm': r.get('stk_nm'), 'side': r_side,
                        'qty': qty, 'ord_no': ord_no, 'ok': ok,
                        'msg': res.get('return_msg') if isinstance(res, dict) else str(res)})

    _log.info(f'[전체취소:{env or KIWOOM_ENV}] 대상 {len(targets)}건 '
              f'(side={side or "전체"}) -> 성공 {cancelled} / 실패 {failed}')
    return {'requested': len(targets), 'cancelled': cancelled, 'failed': failed,
            'results': results}


if __name__ == '__main__':
    import sys
    if '--token' in sys.argv:
        # 토큰 수동 발급 (KIWOOM_ENV에 맞는 앱키/시크릿으로 발급 후 .env에 자동 저장)
        from auto_trading.kiwoom_api import _refresh_token, KIWOOM_ENV
        _refresh_token()
        print(f'[{KIWOOM_ENV}] 토큰 발급 완료 (.env에 저장됨)')
    elif '--dump' in sys.argv:
        # 모의투자 응답 원본 필드명 확인용
        dump_holdings_raw(ACNT_NO, ACNT_PWD)
    elif '--fills' in sys.argv:
        # 당일 체결내역 조회 (ka10076) — 정산 없이 확인만
        for _f in get_filled_orders(ACNT_NO, ACNT_PWD):
            print(f"{_f['ord_tm']:>8} {_f['ord_no']:>9} {str(_f['stk_nm'])[:10]:<12} {_f['side']:<5} "
                  f"주문{_f['ord_qty']:>4} 체결{_f['cntr_qty']:>4} 미체결{_f['oso_qty']:>3} "
                  f"@{_f['cntr_pric']:>10,.0f} 수수료{_f['cmsn']:>7,.0f} 세금{_f['tax']:>6,.0f}")
    elif '--reconcile' in sys.argv:
        # 당일 거래이력에 실제 체결 데이터 채워넣기. --dry-run이면 통계만.
        _d = None
        if '--date' in sys.argv:
            _d = sys.argv[sys.argv.index('--date') + 1]
        print(reconcile_fills(dry_run='--dry-run' in sys.argv, session_date=_d))
    elif '--transfer' in sys.argv:
        # 계좌 입출금을 손익 기준선에 반영 (입금 양수 / 출금 음수)
        # 사용법: python -m auto_trading.kiwoom_trailing_stop --transfer 259052 [--note "입금"]
        idx = sys.argv.index('--transfer')
        _args = sys.argv[idx + 1:]
        if not _args:
            print('사용법: python -m auto_trading.kiwoom_trailing_stop --transfer <금액> [--note "설명"]')
        else:
            _amt = float(_args[0].replace(',', ''))
            _note = ''
            if '--note' in sys.argv:
                _note = sys.argv[sys.argv.index('--note') + 1]
            _res = record_cash_transfer(_amt, _note)
            print(f'기준선 반영 완료: 일 {_res["daily_start"]:,.0f} / '
                  f'주 {_res["weekly_start"]:,.0f} / 월 {_res["monthly_start"]:,.0f}')
    elif '--buy' in sys.argv:
        # 사용법: python -m auto_trading.kiwoom_trailing_stop --buy <종목코드> [수량]
        # 수량 생략 시 가용 현금 전액으로 시장가 매수
        idx = sys.argv.index('--buy')
        args = sys.argv[idx + 1:]
        if not args:
            print('사용법: python -m auto_trading.kiwoom_trailing_stop --buy <종목코드> [수량]')
        else:
            _stk_cd = args[0]
            _qty = int(args[1]) if len(args) > 1 else None
            manual_buy(_stk_cd, _qty)
    elif '--sell' in sys.argv:
        # 사용법: python -m auto_trading.kiwoom_trailing_stop --sell <종목코드> <수량>
        idx = sys.argv.index('--sell')
        args = sys.argv[idx + 1:]
        if len(args) < 2:
            print('사용법: python -m auto_trading.kiwoom_trailing_stop --sell <종목코드> <수량>')
        else:
            manual_sell(args[0], int(args[1]))
    else:
        if is_market_open():
            run_cycle()
        else:
            print('장 시간이 아님 (평일 09:00~15:30만 동작)')
