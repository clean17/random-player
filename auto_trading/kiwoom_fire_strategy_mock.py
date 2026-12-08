# -*- coding: utf-8 -*-
"""
fire(급상승 관심종목) 자동 매수 전략.

⚠️ 2026-11-14 변경 — 아래 1·2·3번은 폐기됐다. 지금 매수 대상은
   '오늘 v2 추천(job/interest_stock_picks.py) 상위 MAX_N개 전체(PICKS_BUY_LABELS, 2026-11-29 10→8)' ∪ '화면에서 직접 체크(reserved)'다
   (get_v2_buy_candidates). 청산은 kiwoom_trailing_stop (모의 손절 -20% / 보유 10영업일, 실전 -6% / 15영업일).
   reserved 체크는 평일 20:00 일괄 해제된다.
   시장폭 레짐 게이트(BREADTH_MIN)와 종가위치 필터(CLOSE_POS_MIN)는 각각 2026-08~09부터 0(꺼짐)이었고
   2026-11-14 코드에서 제거했다. 되살리려면 git 이력(이 날짜 직전 커밋)을 볼 것. 당시 검증 근거:
     시장폭 — 2026-06~08 3,045건: 0.40이면 7월 135건 통과 -3.06%, 0.50이면 42거래일 중 진입 2일.
              v2 추천 재검증(2년): 40% 미만 날 10일 -1.2~-1.7%, 50~60% +3.5%, 60%↑ +0.8%(단조 아님).
     종가위치 — 0.6 필터 있음/없음 CAGR 17.8%/19.4%(차이 노이즈 범위). v2 추천에선 구간별 차이 없음
              (0.6~0.85 +1.1%, 0.85↑ +0.6%) — v2 점수에 '위꼬리 짧음'이 이미 들어 있다.

매수 조건 (2026-08-05 기준, 1·2·3번은 2026-11-14 폐기):
  1. 시장폭 레짐 ON      : 전 종목 중 종가>MA20 비율 >= 40%. 미만이면 그날 진입 전면 차단
  2. fire 쿼리 통과     : get_interest_stocks_info(오늘-6일 ~ 오늘)를 총상승률 내림차순으로 받음.
                           쿼리 자체 조건(총상승률 8~12%, 당일 3~12%, 고점 대비 -3% 이내,
                           시총 700억↑, 거래대금 40억↑ 등)은 SQL에 있음
  3. reserved 교집합     : 위를 통과한 종목 중, 관심종목 화면에서 '자동매수 대상'으로 체크한
                           종목(reserved_stocks, flag=true)만 남긴다. 체크한 게 없으면 그날 매수 없음.
                           체크했어도 fire 조건을 못 넘기면 사지 않는다(교집합).
                           스케줄러엔 로그인 세션이 없어 user 구분 없이 flag=true 전체를 본다.
  4. 쿨다운 제외         : COOLDOWN_DAYS(2일) 내 재매수면 skip (1일에 샀으면 3일에 재매수 가능).
                           이미 보유 중인 종목도 fire 조건을
                           다시 통과하고 쿨다운만 지나면 추가 매수한다(2026-08-10부터, 종전엔 보유
                           중이면 무조건 skip). 추가매수로 평단가가 바뀌면 트레일링 상태는
                           kiwoom_trailing_stop.py의 evaluate_and_trade()가 새 평단가 기준으로
                           자동 리셋한다.
  5. 사이징             : 기준은 총자산이 아니라 '가용 현금'(총자산 - 보유종목 평가금액).
                           가용현금 × CASH_DEPLOY_RATIO(65%)가 그날 매수한도(deploy_limit).
                           예산은 후보마다 '남은 한도 ÷ min(남은 후보 수, 남은 슬롯 수)'로
                           재계산하고, 종목당 상한 = 한도 ÷ POS_CAP_DIVISOR(=BUY_SLOTS)로 제한한다.
                           하루 최대 BUY_SLOTS(5)종목. 배정 예산보다 주가가 비싸면(1주도 못 삼)
                           그 종목은 skip하고 그 예산은 뒤 후보로 흘러간다.
                           ⚠️ CASH_DEPLOY_RATIO는 '보유 목표 비율'이 아니라 '그날 남은 현금 중
                              신규 매수에 쓸 최대 비율'이다. 정상상태 보유비율은 u = h·r/(1+h·r)
                              (h=평균 보유일)이라 둘은 같은 값이 아니다. 현재 청산규칙(손절 -6% /
                              최대 5영업일)의 h는 3.48일이고, r=0.65의 실측 보유비율이 약 79%,
                              즉 현금 약 21%다. 목표 현금비율을 바꾸려면 이 대응표를
                              cash_ratio_test.py로 다시 뽑을 것.

쿨다운/슬롯 재검증 (2026-08-10, 포트폴리오 레벨 재시뮬레이션 — 246거래일 하루 단위 현금흐름 +
보유중 추가매수 반영. 1차는 초기자본 1000만원, 2차는 3천만원 가정):
  - 정렬방향: 낮은순이 슬롯7/15/20에서 모두 무작위·높은순을 압도(예: 슬롯20 기준 낮은순 +3.0%
    vs 무작위 -10.9% vs 높은순 -35.0%). 총상승률 '낮은순'을 계속 유지하는 근거.
  - 슬롯수: 7보다 15~20이 뚜렷하게 낫다(슬롯7 -9.7% → 슬롯15 -4.9% → 슬롯20 +3.0%, 유일하게
    양수·Sharpe+0.25). 다만 슬롯10만 예외적으로 나쁘게 나왔는데(-22.7%), 다른 슬롯에서
    정렬효과가 워낙 크고 일관돼서 이건 1개 경로짜리 백테스트의 노이즈로 판단하고 20을 택함.
  - 쿨다운 1차: 3일보다 0~2일이 전부 낫다(0일/1일 -18.8%, 2일 -18.4%, 3일 -22.7%, 1000만원 기준).
  - 쿨다운 2차(3천만원, 슬롯20): 0일(완전제거) +2.2%p 아니라 오히려 -0.6% ←→ 2일 +2.2%로 더 좋음.
    쿨다운을 완전히 빼면 낮은순위 후보 하나에 추가매수가 거의 매일 몰려(추가매수 641건 vs 2일일
    때 530건) 집중도가 과해지고 분산 효과가 줄었다 — 쿨다운이 자연스러운 분산 장치로도 작동한다.
    그래서 0일이 아니라 2일로 최종 확정.
  ⚠️ 계좌 자산이 작으면(예 300만원대) 슬롯20은 슬롯당 예산이 너무 작아져 매수 시도의 40%+가
     "1주도 못 사서" 버려진다(nocash율). 계좌가 3,000만원 이상일 때 슬롯20이 감당 가능한 걸로
     검증됨 — 계좌 규모가 그보다 작다면 슬롯을 줄이는 걸 고려할 것.
     3천만원 기준으로는 오히려 슬롯25(+4.4%, Sharpe0.30)가 20(-0.6%)보다 낫게 나왔다 — 계좌가
     실제로 3천만원 근처가 되면 슬롯을 20→25로 다시 올리는 걸 검토할 것(2026-08-10 기준 계좌는
     아직 700만원대라 지금은 20 유지).

사이징 재검증 (2026-08-11, auto_trading/backtest/fire_sizing_backtest.py — 201거래일 하루단위 현금흐름):
  계기: 2026-08-11 15:18 실매매에서 후보 18종목 중 7종목이 '1픽 예산(131,276원) < 현재가'로 skip돼
  11종목·한도의 47.5%만 집행하고 250만원이 남았다. 원인은 slot_budget을 루프 밖에서 한 번만
  계산해 skip된 슬롯 예산이 재분배되지 않는 것이었다.
  - 예산 재분배 방식은 '순차(남은한도/남은후보)'가 '균등(살 수 있는 후보 수로 나눠 동일 배분)'보다
    일관되게 우수했다. 균등안은 2026-04~07 구간에서 -6.9%로 현행(-6.8%)보다도 나빠 기각.
  - 종목당 상한은 필수다. 상한 없이 재분배하면 후보가 1개인 날(201일 중 7일)에 한도 전액이 한
    종목에 들어가 단일종목이 자본의 83%가 되고 MDD가 -13.8% → -26.9%로 2배가 된다.
  - reserved 20종목 유지를 전제로 divisor는 10으로 확정했다. 후보를 reserved 규모(20)로 제한하고
    랜덤 선정 5회 평균(760만원, r=0.70):
      divisor  8 : 총수익 34.4%  Sharpe 1.82  MDD -15.1%  한도소진 78.1%  현금 30.1%
      divisor 10 : 총수익 35.2%  Sharpe 1.98  MDD -13.2%  한도소진 71.8%  현금 34.3%  ← 채택
      divisor 12 : 총수익 33.9%  Sharpe 2.05  MDD -12.4%  한도소진 65.9%  현금 38.3%
      divisor 14 : 총수익 32.0%  Sharpe 2.06  MDD -12.0%  한도소진 60.6%  현금 42.0%
      divisor 20 : 총수익 25.0%  Sharpe 2.00  MDD -11.4%  한도소진 45.9%  현금 52.6%
    10이 총수익 1위이고 '낮은순으로만 reserved를 고른' 케이스에서도 1위(28.8%)라 선정 방식에
    robust하다. 12가 Sharpe·MDD는 약간 낫다(2.05/-12.4) — 현금을 더 남기는 대신 안정성을
    택하려면 12로 되돌리면 된다.
  - BUY_SLOTS는 20 유지. reserved 20종목이면 후보가 20을 넘지 못해 슬롯 25는 결과가 완전히
    동일하다(총수익·Sharpe·체결수 소수점까지 같음). 슬롯을 늘리는 건 reserved를 20개보다
    많이 유지할 때만 의미가 있다.
  - 아래 표는 후보를 제한하지 않은(fire 픽 전체 = 일평균 13.2종목) 조건이라 reserved 20 전제와
    다르다. divisor 선택은 위 표를 근거로 했고, 아래는 상한 자체의 필요성 근거로만 본다:
      현행(한도/20 고정)  총수익 19.5%  Sharpe 1.60  MDD -13.8%  보유비율 48.5%
      순차+상한20         21.7%        1.90        -12.2%       45.5%
      순차+상한12         32.0%        2.05        -12.2%       58.9%   ← 채택
      순차+상한10         33.5%        1.98        -12.9%       62.8%
      순차+상한8          33.2%        1.83        -14.3%       66.9%
    8 이하는 하락 구간(2026-04~07, 3천만원)에서 -8.1%로 현행 -7.0%보다 나빠져 배제했다. 상한을
    풀면 순차 재분배의 정렬 편향(금액가중 total_rate가 16.79까지, 현행 15.48)이 커지는데 그게
    하락장에서 독이 된다 — 위 '정렬방향: 높은순 -35%'와 방향이 같다.
  - 계좌 규모 효과가 아니다: 300만~3억까지 훑어도 상한12 우위가 +11~+19%p로 유지된다.
    nocash율은 19.0%(300만) → 0.0%(3억)로 사라지는데 우위는 그대로다.
  - 노출(보유비율) 확대 효과도 아니다: 보유비율을 ~60%로 맞춰 비교하면
      현행 + ratio 1.00   보유 62.1%  총수익 19.1%  Sharpe 1.26  MDD -16.9%
      상한12 + ratio 0.70 보유 58.9%  총수익 32.0%  Sharpe 2.05  MDD -12.2%
    같은 노출에서 13%p 차이난다. '남은한도/남은후보'가 후보 수에 반비례하는 자동 사이징이어서,
    후보가 적은 날(신호 희소)엔 크게 후보가 많은 날(시장 과열)엔 작게 산다. 후보수 구간별 투입은
    수익구간(후보 20개 이하, +0.45~0.64%/건) +16~19%, 손실구간(후보 31개+, -0.94%/건) -52%로
    이동한다. 반대로 현행에서 CASH_DEPLOY_RATIO만 올리면 모든 구간에 균등하게 더 넣어
    손실구간 투입까지 늘어 Sharpe가 1.60 → 1.26으로 무너진다.
  ⚠️ 한계: reserved 교집합을 재현할 수 없어 fire 픽 전체를 후보로 가정했다(그래서 위 '쿨다운/슬롯
     재검증'의 수치와 재현되지 않는다 — 현행 슬롯20이 여기선 +19.5%, 거기선 +3.0%. 두 표를
     나란히 비교하면 안 된다). 보유 포지션을 취득원가로 평가해 노출 큰 설정의 MDD가 과소평가된다.
     왕복비용 0.2%를 넣으면 현행 19.5→8.3%, 상한12 32.0→약 절반으로 깎인다(고회전 2,100건).

백테스트 근거 (fire_backtest_result.csv, 2025-09 ~ 2026-07, 2,658건):
  - fire 픽 전체 매수: 평균 +0.39%/건 (수수료 빼면 본전 이하)
  - H2 필터(20일 신고가 -1.6% 이내 + 당일 등락률 +12% 이상): 평균 +2.75%, 승률 48.6%
  - H2 + 시장폭 레짐: 평균 +3.50%, 승률 53%, 9개월 전부 플러스

  ⚠️ 2026-08-05 요청으로 H2 필터를 제거함. 위 백테스트 기준으로는 H2 없는 'fire 픽 전체 매수'가
     평균 +0.39%/건(수수료 차감 시 본전 이하) 구간에 해당한다. 다만 그 수치는 fire 픽 전체를 대상으로
     한 것이고 지금은 총상승률 상위 10개로 한정 + 레짐 필터가 남아 있어 완전히 같은 조건은 아니다.
     성과는 재검증이 필요하며, 되돌리려면 get_fire_candidates()에 _daily_metrics() 조건을 다시 걸면 된다.

진입 시점 (중요):
  백테스트의 매수가는 신호일 '종가'다(fire_backtest_result.csv의 buy 컬럼 = 해당일 종가로 확인됨).
  H2 필터도 20일 신고가 대비/당일 등락률이라 완성된 일봉을 전제한 지표다. 따라서 이 전략은
  장 마감 직전 1회만 평가/매수한다 (batch_runner의 kiwoom_fire_buy 잡, 평일 15:21).
  예전처럼 장중 :15/:35/:55로 21번 돌리면 아직 절반만 만들어진 일봉으로 판단하게 되고,
  급등 중인 장중 고점을 추격해 하루 매수 한도(BUY_SLOTS)를 아침에 소진한다. 실제로 2026-07-24
  HD현대에너지솔루션은 10:35에 196,600원에 샀는데 그날 종가가 164,000원(-16.6%),
  SK오션플랜트는 10:55에 20,450원에 샀는데 종가 18,350원(-10.3%)이었다.
  ⚠️ 2026-08-25: 15:18/19 연속거래 시장가 → 15:20~15:30 동시호가 시장가로 전환.
     연속거래 중 시장가는 '그 순간 현재가'에 체결되는데, 그건 '신호일 종가'라는 백테스트
     가정과 다르다 — 실측으로 15:18 매수~종가 사이 평균 -0.9% 추가 하락이 관측됐다.
     동시호가에 시장가로 넣으면 KRX가 15:30에 정하는 균형가격(그날 종가) 그대로
     체결되어 이 갭이 사라진다. 게이트는 is_market_open()이 아니라
     kiwoom_trailing_stop.is_closing_auction_open()(15:20~15:30)을 쓴다 — 15:20 이후를
     '장 마감'으로 보는 is_market_open()을 그대로 쓰면 이 구간 자체가 막힌다.

매수 후 청산은 kiwoom_trailing_stop.py의 30초 잡이 자동으로 담당한다.
2026-08-11 확인한 실제 값 (기존 '손절 -3% / 트레일링 -2%p' 표기는 코드와 달라 수정):
  STOP_LOSS_RATE=-0.06, TARGET_RATES=[](목표가 없음),
  TRAIL_ACTIVATE_RATE=+0.07 / TRAIL_GAP=0.05 / MIN_PROFIT_FLOOR=0.03.

실전 전 반드시 KIWOOM_ENV=mock으로 검증할 것.
"""
import os
import json
import datetime
import time
from typing import Dict, List, Optional, Tuple

import pandas as pd

from auto_trading.kiwoom_api import buy_market, get_holdings_and_summary, get_account_credentials, \
    env_path, KIWOOM_ENV, is_autobuy_enabled
from auto_trading.kiwoom_trailing_stop import _log, _record_trade, order_accepted, \
    _load_state as _load_trailing_state, _save_state as _save_trailing_state, _fresh_position_state, \
    manual_owned_codes

# ── 전략 파라미터 ────────────────────────────────────────────────────────────
CHECK_DISPLAY_LIMIT = 20   # --check로 후보를 출력할 때만 쓰는 표시 개수 제한 (매수 로직과 무관)
_autobuy_off_logged = False   # '자동 재주문 OFF' 로그 반복 방지 래치 (run_fire_buy_cycle)
# 2026-09-14: 애프터마켓 잡은 1분마다 반복 호출된다(16:00~19:59, batch_runner.py
# mock_fire_buy_aftermarket). reserved 종목을 그날 이미 다 사서 쿨다운(COOLDOWN_DAYS)에
# 걸리면 나머지 시간 내내 매 분 "후보 X종목 ... 제외 후 0종목" / "집행 완료 — 0원"을
# 반복 출력한다 — 실측(2026-09-14 071200 사례) 4시간 동안 240회 동일한 줄. 살 게 없는
# 사이클(ranked 비어있음)은 이 주기로만 상세 로그를 남긴다("교집합 N종목" 첫 줄은 시세가
# 바뀌며 매 분 값이 달라 계속 남긴다 — 스크리너가 살아있다는 신호이기도 하다).
_FIRE_NOOP_LOG_INTERVAL_SEC = 900   # 15분 — reconcile_fills 15분 주기와 같은 리듬
_last_fire_noop_log_ts = 0.0
FIRE_WINDOW_DAYS = 6       # fire 집계 기간 (오늘-6일 ~ 오늘, 프론트 '관심' 탭과 동일) — get_fire_candidates()(이력/비교용)만 사용
_IS_MOCK_ENV = (KIWOOM_ENV == 'mock')
# (시장폭 BREADTH_MIN / 종가위치 CLOSE_POS_MIN 은 2026-11-14 제거 — 모듈 docstring 맨 위 참고)
CASH_DEPLOY_RATIO = 0.90 if _IS_MOCK_ENV else 0.65   # 가용 현금 중 자동매수에 쓸 최대 비율.
                           # ⚠️ 2026-08-24: 계좌 환경별로 분리했다. 기존 0.65는 real(슬롯5/divisor5/
                           #    소액) 기준으로 검증된 값인데, 실제로 이 값을 소비하는 건 mock(슬롯20/
                           #    divisor20/약 2,400만원)뿐이었다(real fire 매수는 batch_runner에서
                           #    꺼져 있음) — 설정 조합이 다른데 값만 그대로 갖다 썼더니 목표(현금
                           #    20%)와 실측(현금 약 31%)이 어긋났다. mock 전용 값을 다시 검증했다.
                           #
                           # [real] 0.65 유지 — 아래는 real 설정(슬롯5/divisor5/초기자본 199만원)
                           #   기준 부트스트랩 25회(하루 후보 80% 표집, 후보 상위 7개, 왕복비용 0.2%):
                           #   ratio 0.50 → 현금 30.8%  평균 +21.2%  최저 -15.9%  음수 8%   MDD -39.0%
                           #   ratio 0.65 → 현금 20.9%  평균 +17.1%  최저 -24.0%  음수 12%  MDD -43.9%  ← 채택
                           #   ratio 0.70 → 현금 18.1%  평균 +15.6%  최저 -26.1%  음수 12%  MDD -45.2%
                           #   ratio 0.80 → 현금 13.2%  평균 +10.6%  최저 -31.6%  음수 28%  MDD -47.8%
                           #   ratio 1.00 → 현금  5.3%  평균  +1.3%  최저 -37.7%  음수 52%  MDD -51.7%
                           # real fire 매수를 되살릴 때 이 값을 그대로 쓰면 된다(재검증까지는).
                           #
                           # [mock] 0.75로 변경(0.65→0.75, 사용자 요청 '현금 25% 정도로') — mock
                           #   설정(슬롯20/divisor20/초기자본 2,400만원, 후보 상위 20개)으로 다시
                           #   부트스트랩 30회(하루 후보 80% 표집):
                           #   ratio 0.65(구) → 현금 30.0%  평균 -1.2%  최저  -9.8%  음수 53%  MDD -32.8%
                           #   ratio 0.70     → 현금 27.3%  평균 -1.7%  최저 -10.8%  음수 57%  MDD -33.9%
                           #   ratio 0.75(신) → 현금 24.9%  평균 -2.6%  최저 -12.0%  음수 63%  MDD -34.8%  ← 채택
                           # ⚠️ 이 구간(229거래일) 데이터에서는 슬롯20 설정 자체가 전부 마이너스로
                           #    나오고, 노출을 늘릴수록(현금을 줄일수록) 일관되게 더 나빠진다 —
                           #    real과 같은 방향('노출을 늘리는 쪽이 항상 불리하다'). 25% 현금은
                           #    성과 최적점이 아니라 요청받은 목표치이고, 그 대가가 위 표다.
                           #
                           # [mock] 2026-09-23 0.80으로 재변경(사용자 요청, 실제 계좌 예시로 확인 후
                           #   진행). 위와 같은 방식으로 0.80을 추가해 다시 돌려도(최신 pkl, 251거래일
                           #   구간이라 위 229거래일 표와 절대수치는 다르지만) 추세는 동일하게
                           #   재현된다 — 비율을 올릴수록 계속 나빠진다:
                           #   ratio 0.65     → 현금 29.4%  평균 -3.8%  최저 -12.6%  음수 90%  MDD -32.4%
                           #   ratio 0.70     → 현금 26.8%  평균 -4.3%  최저 -12.8%  음수 90%  MDD -33.4%
                           #   ratio 0.75(구) → 현금 24.3%  평균 -5.1%  최저 -13.8%  음수 93%  MDD -34.3%
                           #   ratio 0.80(신) → 현금 22.0%  평균 -5.7%  최저 -15.2%  음수 97%  MDD -35.1%  ← 채택
                           # ⚠️ 0.80은 위 표에서도 전 지표(평균/최저/음수비율/MDD)가 0.75보다 나쁘다.
                           #    성과 근거가 아니라 사용자가 수치를 보고도 원해서 택한 값이다.
                           # [mock] 2026-10-04 0.90으로 재변경(사용자 요청 '90%까지 사도록'). 같은 스크립트로
                           #   0.75~0.90을 다시 돌렸다(최신 pkl, 256거래일, 슬롯20/divisor20/2,400만원/후보 20개):
                           #   ratio 0.75     → 현금 21.0%  총수익 +1.8%  Sharpe 0.19  MDD -35.7%
                           #   ratio 0.80(구) → 현금 18.7%  총수익 +0.9%  Sharpe 0.14  MDD -36.4%
                           #   ratio 0.85     → 현금 16.7%  총수익 +1.2%  Sharpe 0.16  MDD -37.3%
                           #   ratio 0.90(신) → 현금 14.7%  총수익 +0.7%  Sharpe 0.14  MDD -37.9%  ← 채택
                           # ⚠️ 0.80 대비 수익은 거의 같고(+0.9→+0.7%) MDD만 -36.4→-37.9%로 1.5%p 나빠진다 —
                           #    위와 같은 방향(노출을 늘릴수록 불리)이고, 이 구간에선 격차가 작다. 성과 근거가 아니라
                           #    사용자 요청이다. 되돌리려면 0.80으로(0.75가 가장 낫다). 변경은 서버 재시작 후 적용.
                           # 근거: auto_trading/backtest/cash_ratio_test.py
                           #   (venv/Scripts/python.exe auto_trading/backtest/cash_ratio_test.py
                           #    --capital 24000000 --slots 20 --divisor 20 --pool 20 --bootstrap 30
                           #    --ratios 0.65,0.70,0.75,0.80)
# ── 2026-08-20: 계좌 환경별로 슬롯 수를 분리한다 ───────────────────────────
# 슬롯 수의 적정값은 **계좌 규모**에 달려 있다. 아래 docstring 근거를 그대로 따른 것:
#   "계좌 자산이 작으면(예 300만원대) 슬롯20은 슬롯당 예산이 너무 작아져 매수 시도의 40%+가
#    '1주도 못 사서' 버려진다. 계좌가 3,000만원 이상일 때 슬롯20이 감당 가능한 걸로 검증됨"
#   "3천만원 기준으로는 오히려 슬롯25(+4.4%, Sharpe0.30)가 20(-0.6%)보다 낫게 나왔다"
#   real : 189만원  -> 5   (2026-08-14 부트스트랩 근거, 아래 표)
#   mock : 3,000만원 -> 20  (위 근거. 25도 후보지만 검증치가 1경로짜리라 20으로 둔다)
# fire 매수는 현재 real 에서 꺼져 있으므로(batch_runner 의 kiwoom_fire_buy 주석) 실질적으로
# 이 값은 mock 에만 적용된다. 그래도 명시적으로 갈라 둔다.
_IS_MOCK = (KIWOOM_ENV == 'mock')
BUY_SLOTS = 20 if _IS_MOCK else 5   # 하루 최대 신규 매수 종목 수. real 은 20→5 (2026-08-14).
                           # 새 전략(첫 신호일 + 종가위치>=0.6 + 손절-6%/5일보유)으로
                           # 부트스트랩 25회(후보 80% 표집, 초기자본 229만원) 결과:
                           #   슬롯 3 : 평균 +11.1%  표준편차 17.2  최저 -25.6%
                           #   슬롯 5 : 평균 +18.0%  표준편차  9.6  최저 -12.3%  ← 채택
                           #   슬롯10 : 평균 +14.0%  표준편차  8.5  최저  -4.7%
                               #   슬롯20 : 평균  +1.2%  표준편차  4.9
                           #
                           # 슬롯5가 나은 이유는 두 가지다(수수료와는 무관하다):
                           #  1. 자본 활용도 — 슬롯20은 1픽 예산이 8만원까지 쪼개져 33.6%가
                           #     1주도 못 사고 스킵된다. 한도가 남아도 투입을 못 해서 11개월
                           #     누적 투입이 1.27억(슬롯20) vs 1.88억(슬롯5)으로 벌어진다.
                           #  2. 상위 집중 — 종가위치 상위만 담게 되고, 상위로 좁힐수록 성과가
                           #     단조 증가한다(상위20 +0.664 → 10 +0.898 → 5 +1.166 → 3 +1.879).
                           # ⚠️ '거래 건수가 줄어 수수료를 아낀다'는 이유가 아니다 — 국내 주식
                           #    수수료는 거래대금 비례라 건수와 무관하고, 실제로는 투입액이 큰
                           #    슬롯5의 수수료가 더 크다(37.6만원 vs 슬롯20 25.4만원).
                           # ⚠️ 계좌가 500만원을 넘으면 10이 더 안정적이다(표준편차·최저값 우위).
                           # 동적 슬롯(현금/50만원 등)은 기각 — 손실→현금감소→슬롯감소→집중도
                           # 상승의 되먹임으로 표준편차가 26~37까지 뛴다(최저 -70%).
                           # ⚠️ 위 +18.0%는 부트스트랩 '평균'이고 분포가 -12.3~+38.4%로 넓다.
                           #    같은 조건의 단일 경로는 229만원 → 227만원(사실상 본전)이었다.
                           #    11개월(2025-09-08~2026-08-11, 224거래일) 기준이며 생존편향 포함.
                           # 근거: auto_trading/backtest/slot_sizing_test.py
                           # 2026-08-11부터 '1픽 예산의 분모'가 아니라 종목 수 상한으로만 쓴다
                           # (예산은 POS_CAP_DIVISOR가 결정).
MAX_TOTAL_HOLDINGS = 40 if _IS_MOCK else None   # 2026-09-03: kt00018 조회가 40종목을 넘으면
                           # 일부 보유가 누락되는 문제(세션 조사로 확인, real엔 없음)가 있어
                           # 확인 자체가 어렵다. 총 보유종목이 이 값 이상이면 그날은 신규매수를
                           # 하지 않는다(BUY_SLOTS와 달리 '하루 신규매수 수'가 아니라 '총 보유'
                           # 상한). real은 fire 매수가 꺼져 있어 None(무제한, 미사용).
POS_CAP_DIVISOR = 10 if _IS_MOCK else BUY_SLOTS  # 종목당 상한 = 매수한도 / 분모.
                           # 2026-11-14 mock 20 → 10 (사용자 요청): v2 추천은 하루 최대 10종목이라
                           # 분모 20이면 종목당 가용현금×90%÷20 = 4.5%로 현금 절반 이상이 놀았다.
                           # v2 슬롯 시뮬(10종목 동일비중, 각 10%)에 맞춰 종목당 약 9%로 올린다.
                           # 아래 2026-08-11 경고(기대값 0 이하 전략은 노출 확대 불리)는 v1 fire 기준이다 —
                           # v2는 2년 재현에서 10일 시장 대비 +0.5~+0.8%p였지만 모의 실측으로 확인할 것.
                           # (이하 종전 주석) 종목당 상한 = 매수한도 / 20 = 가용현금의 3.5%.
                           # ⚠️ 2026-08-11: 한때 10으로 내렸다가 되돌렸다. 근거였던
                           # fire_backtest_result.csv가 목표가 +15%가 살아 있던 구버전 규칙이라
                           # 건당 기대값을 +0.39%로 과대평가하고 있었다. 현재 청산규칙으로 재생성한
                           # CSV(auto_trading/backtest/fire_backtest_regen.py)에서는 기대값이 0 근처(-0.74% ~ +0.16%,
                           # 일중 근사의 비관/낙관 극단)이고, 그 조건에서는 상한을 풀수록 손실이
                           # 커진다(divisor 10이 20보다 비관 -12.2%p / 낙관 -17.0%p 나쁨).
                           # 기대값이 0 이하인 전략에서는 노출을 늘리는 쪽이 항상 불리하다.
                           # 상한을 다시 풀려면 기대값이 확실히 플러스임을 먼저 입증해야 한다.
                           # reserved가 20개 이하인 동안 이 값(=BUY_SLOTS)은 아래 순차 재분배를
                           # 무력화해 2026-08-11 이전 동작과 정확히 같아진다.
POS_CAP_ASSET_RATIO = 0.025 if _IS_MOCK else None   # 2026-11-23 mock: 종목당 상한 = 총자산 × 2.5%.
                           # 종전(현금×90%÷10)은 기준이 '남은 현금'이라 첫날 10종목에 현금 81%를 쓰고
                           # 2~9일엔 남은 현금이 줄어 콩알만큼만 사는 구조였다(사용자 지적). 총자산 기준
                           # 고정 비중이면 10일 보유 로테이션에서 매일 비슷한 금액이 들어간다.
                           # 2.5% ≈ 하루 평균 4종목 × 10일 = 동시 보유 40종목(MAX_TOTAL_HOLDINGS)에 맞춘 값.
                           # 하루 매수 수는 실측 전 추정치 — 모의 실측 후 재조정. 총 매수는 여전히
                           # deploy_limit(주문가능현금×CASH_DEPLOY_RATIO)로 제한된다. None이면 종전 방식.
COOLDOWN_DAYS = 2          # 같은 종목 재매수 금지 기간. 1일에 샀으면 3일에 재매수 가능. 3→2
                           # (아래 조건이 "<"라서: diff=(오늘-마지막매수일).days, diff < 2이면 skip.
                           #  1일 매수 → 2일 diff1 skip, 3일 diff2 → 재매수 허용)

REBUY_PROFIT_CAP = 0.05    # 2026-08-29: 이미 보유 중인 종목의 추가매수 차단 상한(평단가 기준
                           # 수익률 >= 5%면 자동매수예약에 있어도 추가매수 skip). 재매수 시
                           # entry_date가 리셋돼 MAX_HOLD_DAYS를 무력화하는 문제(kiwoom_trailing_stop.py
                           # evaluate_and_trade())에 대한 대응 — 실거래 재매수 이벤트(n=3,960)로
                           # 직접 백테스트해 0~20% 구간을 스윕한 결과 게이트가 있는 쪽이 모든
                           # 구간에서 강하게·유의하게 우수했고(무차단 평균 -0.35%/승률28.1% vs
                           # 5% 상한 평균 +4.08%/승률44.7%), 0~5% 구간 내에서는 임계값 차이가
                           # 통계적으로 무의미해 사용자가 이미 보유 40종목 분산 효과를 해치지
                           # 않는 보수적인 쪽인 5%로 확정. 문서/추정이 아니라 위 백테스트 수치가
                           # 근거이니, 바꾸려면 auto_trading/backtest/로 재검증할 것.

# ── 2026-11-14: 매수 대상 = v2 추천(PICKS_BUY_LABELS) ∪ 화면에서 직접 체크(reserved) ─────────
# 종전: fire SQL(get_interest_stocks_info) ∩ reserved. fire 쿼리 계열(v1)은 2년 재현에서
# 시장 대비 -2.5~-3.2%p(10일)였고, 위 get_fire_candidates() docstring의 재검증도 건당 -0.4~-0.5%였다.
# v2 추천(job/interest_stock_picks.py)은 같은 기준에서 +0.5~+0.8%p라 모의 계좌로 실전 검증한다.
# 15:21 시점 추천은 15:20 잡이 만든 것(스냅샷은 15:00 시작분 = 15:00~15:13 시세)이다.
PICKS_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                         'logs', 'interest_stock_picks')
PICKS_BUY_LABELS = ('적극매수', '매수', '관심')   # v2 라벨 중 자동매수할 것 = 추천 상위 MAX_N개 전체(2026-11-29 10→8).
                           # 2026-11-14 적극매수만 → 전체(사용자 요청). 2년 슬롯 시뮬(10종목, 10일 보유,
                           # 손절 없음)에서 상위10 전체 월 +2.7% vs 적극매수만 +0.7%. 다만 종목별 분석에선
                           # 반대(예전 10점 만점 기준 8점↑ = 새 4점↑, 시장 대비 +1.18%p vs 상위10 +0.87%p)라 둘 다 오차 범위 — 모의 실측으로 판단.
PICKS_MAX_AGE_MIN = 30             # 추천 파일이 이보다 오래됐으면 v2 쪽 후보는 쓰지 않는다(체크 종목만 산다)
PKL_DIR = r'C:\my-project\AutoSales.py\data\pickle'
_LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'logs', 'kiwoom_trading')
# 쿨다운·당일 매수건수는 계좌별 상태다. 모의/실전이 섞이면 모의에서 산 종목의 쿨다운이 실전 매수를
# 막고, _daily 카운트도 뒤섞인다. 상세는 kiwoom_api.env_path() docstring 참고.
FIRE_STATE_FILE = env_path(os.path.join(os.path.dirname(__file__), 'kiwoom_fire_state.json'))

ACNT_NO, ACNT_PWD = get_account_credentials()


# ── fire 후보 + H2 필터 ─────────────────────────────────────────────────────

def _daily_metrics(stk_cd: str) -> Optional[Tuple[float, float]]:
    """(dist_20d_high %, ret_1d %) 반환 — 로그/사후분석용 참고 지표. 매수 필터로는 쓰지 않는다.
    pkl 데이터가 오늘자가 아니면 None (장중 20분 주기 갱신 전제)."""
    path = os.path.join(PKL_DIR, '{}.pkl'.format(stk_cd))
    if not os.path.exists(path):
        return None
    try:
        df = pd.read_pickle(path)
    except Exception:
        return None
    df = df.iloc[:, :4]
    df.columns = ['open', 'high', 'low', 'close']
    df = df.dropna()
    if len(df) < 21:
        return None
    if df.index[-1].date() != datetime.date.today():
        return None  # 오늘 데이터 아직 없음 (fetch_stock_data 갱신 전)
    close = df['close'].iloc[-1]
    prev_close = df['close'].iloc[-2]
    high20 = df['high'].tail(20).max()
    if high20 <= 0 or prev_close <= 0:
        return None
    dist = (close / high20 - 1) * 100
    ret1d = (close / prev_close - 1) * 100
    return dist, ret1d


def get_fire_candidates(limit: Optional[int] = None, end_date: Optional[datetime.date] = None) -> List[Dict]:
    """fire 쿼리(SQL 조건 통과) 결과를 반환. 정렬은 SQL의 ORDER BY(총상승률 DESC, 웹 화면과 공유)를
    그대로 따른다 — 이 함수 자체는 더 이상 매수 순서를 정하지 않는다.

    end_date: 기본 None(=오늘). get_interest_stocks_info의 SQL은 endDate가 '오늘'이고 09:00
    이후면 '오늘 신호가 실제로 발생한 종목만' 통과시킨다(app/repository/stocks/stocks.py
    fire_condition 주석 참고) — 그래서 장이 막 열린 시각엔 그날 신호가 아직 없어 후보가 0으로
    나온다(2026-09-21 실사고). end_date에 과거 날짜(예: 직전 거래일)를 넘기면 이 '오늘 신호'
    게이트가 자연히 빠져, '그날 당시 fire 조건을 통과했던' 상태 그대로 후보를 다시 얻을 수
    있다 — 예약 종목을 다음 거래일 장 시작 직후 사고 싶을 때 이걸로 우회한다.

    ⚠️ 2026-09-03 제거: 예전엔 여기서 총상승률 오름차순(낮은 순)으로 재정렬해 그 순서가 곧
    매수 순서라고 문서화돼 있었다(2026-08 결정, 근거는 그 시절 3,255건 시뮬레이션 +2.35%).
    하지만 08-14 종가위치 정렬 도입 이후 `run_fire_buy_cycle()`이 이 리스트를 받자마자
    `ranked.sort(key=lambda c: c['_close_pos'], reverse=True)`로 완전히 재정렬해버려서(해당 함수의
    "종가위치 필터 + 정렬" 절 참고), 여기서 어떤 순서로 반환하든 실제 매수 순서엔 전혀 영향이
    없는 죽은 코드였다. 게다가 새 v1 필터(40억/4%박스/ATR·range) 적용 후 재검증한 결과 총상승률
    낮은 순은 종가위치 높은순은 물론 무작위·총상승률 높은순보다도 나빴다(건당 -0.541% vs
    각각 -0.411%/-0.454%/-0.327%, 3,833건/217일 — 근거·표는 TRADING_RULES.md 2절 "매수 대상
    정렬" 참고). 이득이 없는 재정렬을 계속 유지할 이유가 없어 제거했다.

    limit은 출력용 제한일 뿐, 매수 경로에서는 자르지 않는다 — 자르면 내가 체크한(reserved) 종목이
    순위가 낮다는 이유로 조용히 제외돼 '체크했는데 왜 안 사지?'가 되기 때문.
    (예전엔 여기서 H2 필터로 한 번 더 걸렀으나 2026-08-05 요청으로 제거 — 상단 docstring 참고)"""
    from app.repository.stocks.stocks import get_interest_stocks_info
    end = end_date or datetime.date.today()
    start = (end - datetime.timedelta(days=FIRE_WINDOW_DAYS)).isoformat()
    rows = get_interest_stocks_info(start, end.isoformat())

    candidates = []
    for row in rows:
        stk_cd = str(row.get('stock_code') or '').zfill(6)
        if not stk_cd or stk_cd == '000000':
            continue
        metrics = _daily_metrics(stk_cd)  # 참고 지표(로그용) — 없어도 매수는 진행
        candidates.append({
            'stk_cd': stk_cd,
            'stk_nm': row.get('stock_name'),
            'total_rate': row.get('total_rate_of_increase'),
            'dist_20d_high': round(metrics[0], 2) if metrics else None,
            'ret_1d': round(metrics[1], 2) if metrics else None,
        })

    if limit is not None:
        candidates = candidates[:limit]
    return candidates


def _load_today_picks() -> Optional[Dict]:
    """오늘 생성된 가장 최근 v2 추천 파일. latest.json은 잡이 쓰는 도중일 수 있어(원자적 쓰기 아님)
    picks_<오늘>_HHMM.json을 최신순으로 읽고, 깨진 파일이면 그 이전 파일로 넘어간다.
    경로: PICKS_DIR/<YYMM>/<DD>/ (2026-11-14부터, job/interest_stock_picks.picks_day_dir()와 같은 규칙 —
    그 모듈을 import하면 이 모의 프로세스가 추천 잡 의존성까지 끌어오므로 경로만 같은 규칙으로 만든다)."""
    import glob
    today = datetime.date.today().strftime('%Y%m%d')
    day_dir = os.path.join(PICKS_DIR, today[2:6], today[6:8])
    for path in sorted(glob.glob(os.path.join(day_dir, f'picks_{today}_*.json')), reverse=True):
        try:
            with open(path, 'r', encoding='utf-8') as f:
                data = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if data.get('scheme') != 'v2':
            continue
        return data
    return None


def _last_reserved_reset(now: Optional[datetime.datetime] = None) -> datetime.datetime:
    """가장 최근의 '평일 20:00'(체크 일괄 해제 시각). 이보다 먼저 체크된 reserved는 무효로 본다 —
    해제 잡(batch_runner clear_reserved_stocks_daily)이 서버 중단 등으로 안 돌았어도 묵은 체크를
    사지 않게 하는 이중 장치. 금요일 20:00 이후 주말에 체크한 것은 월요일 15:21에 유효하다."""
    now = now or datetime.datetime.now()
    d = now.date()
    while True:
        t = datetime.datetime.combine(d, datetime.time(20, 0))
        if d.weekday() < 5 and t <= now:
            return t
        d -= datetime.timedelta(days=1)


def get_v2_buy_candidates() -> List[Dict]:
    """매수 후보 = 오늘 v2 추천 중 PICKS_BUY_LABELS 라벨 ∪ 직접 체크(reserved, flag=true).
    체크 종목은 v2 추천에 없어도 산다(체크는 매일 20:00 일괄 해제 — batch_process.clear_reserved_stocks_daily).
    추천 파일이 없거나 PICKS_MAX_AGE_MIN보다 오래됐으면 체크 종목만 남는다."""
    cands = {}
    picks = _load_today_picks()
    if picks is None:
        _log.info('[fire] 오늘 v2 추천 파일 없음 — 직접 체크 종목만 대상')
    else:
        gen = datetime.datetime.fromisoformat(picks['generated_at'])
        age = (datetime.datetime.now() - gen).total_seconds() / 60
        if age > PICKS_MAX_AGE_MIN:
            _log.error(f'[fire] v2 추천이 {age:.0f}분 묵음(생성 {picks["generated_at"]}) — 직접 체크 종목만 대상')
        else:
            for p in picks.get('picks', []):
                if p.get('label') in PICKS_BUY_LABELS:
                    cd = str(p.get('stock_code') or '').zfill(6)
                    # 2026-12-02 점수 5점 만점(조건당 0.5점). 'points_max'가 없는 예전(10점 만점) 파일은 ÷2로 환산
                    pts = float(p.get('points') or 0)
                    if picks.get('points_max') is None:
                        pts /= 2
                    cands[cd] = {'stk_cd': cd, 'stk_nm': p.get('stock_name'),
                                 'src': f"v2 {p.get('label')} {pts:g}점", 'points': pts}

    from app.repository.stocks.stocks import get_reserved_stock_codes
    try:
        reserved = get_reserved_stock_codes(since=_last_reserved_reset())
    except Exception as e:
        _log.error(f'[fire] reserved 목록 조회 실패 — 체크 종목 제외하고 진행: {e}')
        reserved = set()
    for cd in reserved:
        if cd in cands:
            cands[cd]['src'] += '+체크'
        else:
            cands[cd] = {'stk_cd': cd, 'stk_nm': cd, 'src': '직접 체크', 'points': 0}

    out = []
    for c in cands.values():
        metrics = _daily_metrics(c['stk_cd'])  # 참고 지표(로그용) — 없어도 매수는 진행
        c['dist_20d_high'] = round(metrics[0], 2) if metrics else None
        c['ret_1d'] = round(metrics[1], 2) if metrics else None
        out.append(c)
    return out


# ── 자동 매수 사이클 ─────────────────────────────────────────────────────────

def _load_fire_state() -> Dict:
    if not os.path.exists(FIRE_STATE_FILE):
        return {}
    try:
        with open(FIRE_STATE_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError):
        return {}


def _save_fire_state(state: Dict):
    with open(FIRE_STATE_FILE, 'w', encoding='utf-8') as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def log_config():
    """서버(스케줄러) 시작 시 1회 호출 — 지금 이 프로세스(모의 전용)에 실제로 로드된 fire
    매수 상수를 로그에 남긴다 (2026-09-15 사용자 요청, kiwoom_v8_strategy.log_config()와
    같은 목적). ⚠️ 상수를 하나라도 추가/변경하면 이 함수도 같이 갱신할 것."""
    try:   # 2026-11-29: 추천 개수(상위 N)는 추천 모듈 상수 — 여기 하드코딩하지 않고 실제 값을 찍는다
        from job.interest_stock_picks import MAX_N as _picks_n, RUN3_EXCLUDE_PCT as _run3_x
    except Exception:
        _picks_n, _run3_x = '?', '?'
    _log.info(
        'fire 매수 설정: CASH_DEPLOY_RATIO=%.0f%% '
        'BUY_SLOTS=%d POS_CAP_DIVISOR=%d POS_CAP_ASSET_RATIO=%s COOLDOWN_DAYS=%d일 REBUY_PROFIT_CAP=%.0f%% '
        'MAX_TOTAL_HOLDINGS=%s | 매수대상=v2 추천 상위 %s(%s, 3일간 +%s%%↑ 제외) ∪ 직접체크 (추천 유효 %d분)',
        CASH_DEPLOY_RATIO * 100, BUY_SLOTS, POS_CAP_DIVISOR,
        ('총자산의 %.1f%%' % (POS_CAP_ASSET_RATIO * 100)) if POS_CAP_ASSET_RATIO is not None else '없음(한도/분모)',
        COOLDOWN_DAYS, REBUY_PROFIT_CAP * 100, MAX_TOTAL_HOLDINGS, _picks_n, '/'.join(PICKS_BUY_LABELS), _run3_x, PICKS_MAX_AGE_MIN)


def run_fire_buy_cycle(candidates_end_date: Optional[datetime.date] = None):
    """15:21 동시호가: v2 추천 상위 MAX_N(8) ∪ 직접 체크 → 쿨다운/보유수익률상한/일일한도 거르고 시장가 매수.

    candidates_end_date: 기본 None(=오늘, 정기 15:21 잡과 동일 동작). get_fire_candidates()의
    '오늘 신호 필요' 게이트(09:00 이후)를 우회해 특정 과거 시점 기준 fire 후보로 사고 싶을 때만
    넘긴다(예: 직전 거래일 종가 기준으로 다음 거래일 장 시작 직후 매수 — 2026-09-21 1회성 사고
    대응, get_fire_candidates() docstring 참고)."""
    if not (ACNT_NO and ACNT_PWD):
        _log.error('[fire] 계좌 정보 미설정')
        return

    # 2026-09-14: 대시보드 '자동 재주문' 스위치(kiwoom_api.is_autobuy_enabled). 모의 계좌의
    # 자동매수는 이 함수뿐이라 여기 한 곳만 막으면 된다. 청산(trailing_stop)은 그대로 돈다.
    # 이 프로세스는 KIWOOM_ENV=mock 고정이므로 env 인수 없이 자기 환경 파일을 읽는다.
    # 애프터마켓 잡이 1분마다 돌아(16:00~19:59 = 240회) 매번 찍으면 로그가 묻힌다 — 래치로 1회만.
    global _autobuy_off_logged, _last_fire_noop_log_ts
    if not is_autobuy_enabled():
        if not _autobuy_off_logged:
            _autobuy_off_logged = True
            _log.info('[fire] 매수 스킵 — 자동 재주문 OFF (대시보드 스위치)')
        return
    _autobuy_off_logged = False

    # 2026-11-14: 매수 대상 = 오늘 v2 추천(PICKS_BUY_LABELS) ∪ 직접 체크(reserved). 종전 fire SQL ∩ reserved
    # 방식은 폐기(PICKS_DIR 정의부 주석 참고). candidates_end_date는 v2 경로에선 쓰지 않는다
    # (과거 시점 fire 후보 재현용이었음 — get_fire_candidates()는 --check 비교용으로만 남김).
    candidates = get_v2_buy_candidates()
    passed = len(candidates)
    if not candidates:
        _log.info('[fire] 매수 대상 없음 (v2 추천 0건, 직접 체크 0건)')
        return
    candidates.sort(key=lambda c: c['points'], reverse=True)
    # 2026-09-16: 수동매수 보호 종목 제외 — reserved 교집합이어도 사용자가 대시보드에서
    # 직접 산 종목이면 fire가 "이미 보유 중이니 추가매수"로 취급해 더 사들이면 안 된다
    # (kiwoom_trailing_stop.manual_owned_codes, 같은 날 052710 손절 사고의 매수판 버전).
    # 신규 진입 여부와 무관하게 아예 후보에서 뺀다 — 이 종목은 자동매매가 손대지 않는다.
    _manual = manual_owned_codes()
    if _manual:
        excluded = sorted({c['stk_cd'] for c in candidates} & _manual)
        if excluded:
            candidates = [c for c in candidates if c['stk_cd'] not in _manual]
            _log.info(f'[fire] 수동매수 보호 종목 {len(excluded)}건 후보에서 제외 {excluded}')
    _log.info(f'[fire] 매수 대상 {passed}종목 (수동매수 보호 제외 후 {len(candidates)}): '
              + ', '.join(f"{c['stk_nm']}({c['stk_cd']}) {c['src']}" for c in candidates))
    if not candidates:
        return

    state = _load_fire_state()
    today = datetime.date.today()
    daily = state.get('_daily', {})
    buys_today = daily.get('count', 0) if daily.get('date') == today.isoformat() else 0
    buys_at_cycle_start = buys_today   # '집행 완료' 로그에서 오늘 누적 vs 이번 사이클 신규를 구분하는 데 쓴다
    if buys_today >= BUY_SLOTS:
        return

    holdings, summary = get_holdings_and_summary(ACNT_NO, ACNT_PWD)
    # 2026-08-29: entry_date 오프바이원 버그 수정용 — 매수 직전 보유수량을 기억해뒀다가,
    # 체결 직후 이 총량으로 트레일링 상태를 바로 만든다(아래 buy_market 성공 지점 참고).
    held_qty_before = {h['stk_cd']: int(h.get('qty') or 0) for h in holdings}
    # REBUY_PROFIT_CAP 판정용 — 이미 보유 중인 종목의 평단가(추가매수 여부 판단에만 쓴다).
    held_avg_price = {h['stk_cd']: float(h.get('avg_price') or 0) for h in holdings}
    # MAX_TOTAL_HOLDINGS 판정용 — 신규(미보유) 종목을 살 때만 늘어난다. 이미 보유 중인
    # 종목의 추가매수는 종목 수를 안 늘리므로 이 카운트와 무관하게 계속 허용된다.
    held_count = sum(1 for q in held_qty_before.values() if q > 0)

    # 사이징 기준은 총자산이 아니라 '가용 현금'. 그중 CASH_DEPLOY_RATIO 까지만 쓰고
    # 나머지는 손대지 않는다(버퍼). deployed 누적으로 총 사용액이 그 한도를 넘지 않도록 막는다.
    #
    # ⚠️ 2026-08-21: 가용현금을 **주문가능금액(kt00001 ord_alow_amt)** 으로 바꿨다.
    # 종전 `총자산 - 총평가금액` 은 두 가지로 틀렸다.
    #   1) 매수 당일에는 평가금액이 아직 0/과소라 가용현금이 과대평가된다.
    #      실제 사고(2026-08-20 모의): 같은 날 3회 실행하는 동안 매번 '현금 3,000만원'으로
    #      보고돼 한도가 새로 잡혔고, 누적 29,865,615원을 매수해 D+2 예수금이 -61,556원
    #      (미수금)이 됐다. 주문가능금액을 썼다면 2회차부터 한도가 줄어 막혔다.
    #   2) 추정예탁자산은 '예수금+평가금액'이 아니라 결제·비용을 반영한 추정치여서, 계좌가
    #      거의 full 투자 상태면 이 차가 음수까지 간다.
    # 주문가능금액은 이미 결제 예정분과 증거금을 반영한 값이라 같은 날 재실행에도 안전하다.
    # 조회 실패 시에는 종전 근사식으로 폴백한다(사이징이 멈추는 것보다 낫다).
    try:
        from auto_trading.kiwoom_api import get_deposit
        cash = get_deposit(ACNT_NO, ACNT_PWD)['ord_alow_amt']
    except Exception as e:
        cash = summary['total_asset'] - summary['tot_evlt_amt']
        _log.error(f'[fire] 주문가능금액 조회 실패 — 근사식으로 폴백 ({cash:,.0f}원): {e}')
    deploy_limit = max(0.0, cash) * CASH_DEPLOY_RATIO
    # 종목당 상한 (2026-08-11 도입). 재분배가 소수 종목에 몰리는 것을 막는 안전장치이자
    # 실질 사이징 기준. 근거는 위 docstring '사이징 재검증' 참고.
    if POS_CAP_ASSET_RATIO is not None and summary['total_asset'] > 0:
        pos_cap = min(deploy_limit, summary['total_asset'] * POS_CAP_ASSET_RATIO)
    else:
        pos_cap = deploy_limit / POS_CAP_DIVISOR if POS_CAP_DIVISOR > 0 else deploy_limit
    deployed = 0.0

    if pos_cap <= 0:
        _log.info(f'[fire] 가용 현금 부족 — 현금 {cash:,.0f}원, 매수 예산 {deploy_limit:,.0f}원')
        return

    # 쿨다운 제외는 예산 배분 '전에' 끝내야 한다 — 아래 재분배 분모가 '남은 후보 수'라서,
    # 어차피 사지 않을 종목이 분모에 남아 있으면 예산이 실제보다 잘게 쪼개진다.
    # 2026-08-10 재검증: 쿨다운을 0일(완전 제거)로 뺐다가 도로 2일로 되돌림 — 포트폴리오
    # 시뮬레이션(3천만원/슬롯20)에서 0일이 2일보다 더 나빴다(-0.6% vs +2.2%). 쿨다운이 없으면
    # 낮은순위 후보 하나에 추가매수가 거의 매일 몰려(추가매수 641건 vs 530건) 집중도가 과해지고
    # 분산 효과가 줄었다 — 쿨다운이 자연스러운 분산 장치로도 작동하고 있었다는 뜻.
    live = []
    for cand in candidates:
        last_buy = state.get(cand['stk_cd'])
        if last_buy:
            try:
                if (today - datetime.date.fromisoformat(last_buy)).days < COOLDOWN_DAYS:
                    continue
            except ValueError:
                pass
        live.append(cand)

    # ── 현재가 조회 + 정렬 (종가위치 필터는 2026-11-14 제거 — 모듈 docstring 참고) ──
    from auto_trading.kiwoom_api import get_intraday_range
    ranked = []
    skipped_profit_cap = 0
    for cand in live:
        rng = get_intraday_range(cand['stk_cd'])
        if rng is None:
            continue
        price = rng[0]
        # REBUY_PROFIT_CAP: 이미 보유 중이고 평단가 기준 수익률이 상한 이상이면 자동매수예약에
        # 있어도 추가매수하지 않는다(근거는 위 REBUY_PROFIT_CAP 정의부 주석 참고).
        held_qty = held_qty_before.get(cand['stk_cd'], 0)
        avg_price = held_avg_price.get(cand['stk_cd'], 0)
        if held_qty > 0 and avg_price > 0:
            profit_rate = price / avg_price - 1.0
            if profit_rate >= REBUY_PROFIT_CAP:
                skipped_profit_cap += 1
                _log.info(f"[fire] {cand.get('stk_nm', cand['stk_cd'])}({cand['stk_cd']}) "
                          f"보유중 수익률 {profit_rate:.1%} >= {REBUY_PROFIT_CAP:.0%} 상한 — 추가매수 skip")
                continue
        ranked.append({**cand, '_price': price})
    # 2026-11-14: v2 점수 높은순. 후보가 슬롯(BUY_SLOTS)보다 적어 순서가 매수 여부를 가르진
    # 않지만, 예산이 바닥날 때 점수 높은 쪽이 먼저 사지게 한다.
    ranked.sort(key=lambda c: c['points'], reverse=True)

    # ranked가 비면(오늘 이미 다 사서 쿨다운에 전부 걸림 등) 이번 사이클엔 확실히 0건
    # 매수한다 — 아래 for 루프가 그냥 안 돈다. 그런 '살 게 없는' 사이클의 상세 로그는
    # 15분에 한 번만 남긴다(위 _FIRE_NOOP_LOG_INTERVAL_SEC 주석 참고). ranked가 있으면
    # (뭔가 매수를 시도할 수 있으면) 매번 남긴다 — 그게 진짜 새 정보다.
    actionable = bool(ranked)
    now_ts = time.time()
    should_log_detail = actionable or (now_ts - _last_fire_noop_log_ts) >= _FIRE_NOOP_LOG_INTERVAL_SEC
    if should_log_detail:
        if not actionable:
            _last_fire_noop_log_ts = now_ts
        _log.info(f'[fire] 후보 {len(candidates)}종목(쿨다운 제외 {len(live)} → '
                  f'보유수익률상한 {skipped_profit_cap}종목 '
                  f'제외 후 {len(ranked)}종목) / '
                  f'가용현금 {cash:,.0f}원 → 매수한도 {deploy_limit:,.0f}원({CASH_DEPLOY_RATIO:.0%}), '
                  f'종목당 상한 {pos_cap:,.0f}원('
                  f'{"총자산×%.1f%%" % (POS_CAP_ASSET_RATIO * 100) if POS_CAP_ASSET_RATIO is not None else "한도/%d" % POS_CAP_DIVISOR}'
                  f'), 최대 {BUY_SLOTS}종목')

    skipped_price = 0   # 배정 예산으로 1주도 못 사 건너뛴 종목 수 (사후 진단용)

    for k, cand in enumerate(ranked):
        if buys_today >= BUY_SLOTS:
            break
        stk_cd = cand['stk_cd']
        price = cand['_price']

        is_new_position = held_qty_before.get(stk_cd, 0) <= 0
        if MAX_TOTAL_HOLDINGS is not None and is_new_position and held_count >= MAX_TOTAL_HOLDINGS:
            _log.info(f'[fire] {cand["stk_nm"]}({stk_cd}) 총 보유종목 {held_count}개 >= '
                      f'{MAX_TOTAL_HOLDINGS} 상한 — 신규매수 skip (기존 보유 추가매수는 계속 허용)')
            continue

        # 남은 한도를 '앞으로 실제로 살 수 있는 종목 수'로 재분할 → 비싸서 못 산 종목의
        # 예산이 뒤 후보로 흘러간다. 종목당 상한(pos_cap)과 한도 잔액으로 이중 제한.
        #
        # 분모는 '남은 후보'와 '남은 슬롯' 중 작은 쪽이다. 2026-08-18 수정 — 예전엔 남은
        # 후보 수만 썼는데, 후보가 슬롯보다 많은 날엔 한도를 후보 수로 잘게 쪼개 놓고
        # 슬롯이 먼저 소진돼 한도의 (후보-슬롯)/후보가 통째로 남았다.
        # 실제 사고: 2026-08-14 후보 7 / 슬롯 20 / divisor 20이라 종목당 상한이
        # 69,640원까지 쪼개져 한도 1,392,796원 중 325,840원(23%)만 집행됐다.
        remaining = min(len(ranked) - k, BUY_SLOTS - buys_today)
        budget = (deploy_limit - deployed) / max(1, remaining)
        spendable = min(budget, pos_cap, deploy_limit - deployed)
        qty = int(spendable // price)
        if qty <= 0:
            skipped_price += 1
            _log.info(f'[fire] {cand["stk_nm"]}({stk_cd}) 매수 예산 부족 '
                      f'(배정 예산 {spendable:,.0f}원 < 현재가 {price:,.0f}원)')
            continue

        trade_value = qty * price
        asset_ratio = (trade_value / summary['total_asset']) if summary['total_asset'] > 0 else 0.0

        ref = ''
        if cand['dist_20d_high'] is not None:
            ref = f'신고가대비 {cand["dist_20d_high"]:+.1f}%, 당일 {cand["ret_1d"]:+.1f}%, '
        result = buy_market(stk_cd, qty)
        if not order_accepted(result):
            # 주문 거부(장종료·NXT 미지원 등)는 체결이 아니므로 이력에 남기지 않고
            # deployed(한도 소진)에도 반영하지 않는다 — 반영하면 뒤 후보 예산이 잘못 줄어든다.
            _log.error(f'[fire매수-주문거부] {cand["stk_nm"]}({stk_cd}) 현재가={price:,}원 {qty}주 '
                       f'→ {result} (이력 미기록, 슬롯 미소진)')
            continue
        deployed += trade_value
        if is_new_position:
            held_count += 1
        _log.info(f'[fire매수 {buys_today + 1}/{BUY_SLOTS}] {cand["stk_nm"]}({stk_cd}) 현재가={price:,}원 {qty}주 '
                  f'({cand["src"]}, {ref.rstrip(", ")}) '
                  f'거래대금={trade_value:,.0f}원(자산의 {asset_ratio:.1%}) '
                  f'누적 {deployed:,.0f}/{deploy_limit:,.0f}원 → {result}')
        _record_trade(stk_cd, cand['stk_nm'], 'buy', 'fire', qty, price, price, 0.0, asset_ratio=asset_ratio,
                      ord_no=result.get('ord_no'))

        # 2026-08-29: entry_date 오프바이원 버그 근본수정. 원래는 이 종목을
        # kiwoom_trailing_stop.py의 30초 사이클이 '처음 발견'하는 순간(_fresh_position_state)
        # entry_date=오늘로 찍었는데, 그 사이클은 09:00~15:19에만 돌고 fire 매수는 15:19~15:30
        # 동시호가라 그날 안에는 절대 발견을 못 해 무조건 다음 거래일에 entry_date가 찍혔다
        # (실측: 5종목 전부 매수일+1일). 여기서 체결 직후 바로 정확한 오늘 날짜로 트레일링
        # 상태를 만들어두면, 다음 사이클이 '이미 있는 상태'로 보고 안 덮어쓴다 — 재매수로
        # 수량이 늘어도 이 총량(held_qty_before + 이번 매수량)으로 새로 잡으므로 evaluate_and_trade()
        # 의 리셋 분기(qty > remaining_qty)를 그대로 타지 않고 여기서 먼저 정확히 맞춰진다.
        # 재매수 시 트레일링 진행상태를 새로 시작하는 기존 정책(위 모듈 docstring 17~19행)은
        # 그대로 유지 — 여기서도 매번 새 _fresh_position_state를 만들어 같은 정책을 따른다.
        try:
            tstate = _load_trailing_state()
            existing = tstate.get(stk_cd)
            carry_over = {}
            if existing is not None and not existing.get('exited'):
                carry_over = {
                    'last_price': existing.get('last_price'),
                    'halted': existing.get('halted', False),
                    'halt_reason': existing.get('halt_reason'),
                }
            total_qty = held_qty_before.get(stk_cd, 0) + qty
            fresh = _fresh_position_state(total_qty)
            fresh.update({k: v for k, v in carry_over.items() if v})
            tstate[stk_cd] = fresh
            _save_trailing_state(tstate)
        except Exception as e:
            _log.error(f'[fire매수] entry_date 즉시기록 실패 {stk_cd}: {e} '
                       f'(치명적이지 않음 — 다음 트레일링 사이클이 예전처럼 +1일로 기록함)')

        state[stk_cd] = today.isoformat()
        buys_today += 1
        state['_daily'] = {'date': today.isoformat(), 'count': buys_today}
        _save_fire_state(state)

    # 한도를 얼마나 못 썼는지와 그 원인을 매일 한 줄로 남긴다. 2026-08-14처럼 '현금은 있는데
    # 조금밖에 안 샀다'가 다시 생겼을 때 로그만 보고 원인이 후보 부족인지 상한인지 슬롯인지
    # 바로 구분하기 위한 것 — 진단용이고 매수 로직에는 영향이 없다.
    unspent = deploy_limit - deployed
    reasons = []
    if buys_today >= BUY_SLOTS:
        reasons.append(f'슬롯 {BUY_SLOTS}개 소진')
    if skipped_price:
        reasons.append(f'가격이 배정예산 초과 {skipped_price}종목')
    if len(ranked) < BUY_SLOTS:
        reasons.append(f'후보 부족({len(ranked)} < 슬롯 {BUY_SLOTS})')
    held = summary['tot_evlt_amt'] + deployed
    hold_ratio = (held / summary['total_asset']) if summary['total_asset'] > 0 else 0.0
    # 2026-09-14: {buys_today}는 '오늘 누적' 체결 수(daily state)라 이번 사이클에 새로
    # 산 게 0건이어도 "11종목 0원"처럼 마치 이번에 11개를 사고 0원 쓴 것처럼 읽혔다
    # (071200 사례 — 애프터마켓 1분 반복 잡이 쿨다운으로 막힌 채 계속 이렇게 찍음).
    # 누적/신규를 분리해서 헷갈리지 않게 한다.
    bought_this_cycle = buys_today - buys_at_cycle_start
    if should_log_detail:
        _log.info(f'[fire] 집행 완료 — 이번 사이클 신규 {bought_this_cycle}종목 {deployed:,.0f}원 '
                  f'(한도 {deploy_limit:,.0f}원의 {deployed / deploy_limit:.0%}), '
                  f'오늘 누적 {buys_today}종목, 미사용 {unspent:,.0f}원'
                  f'{" — " + ", ".join(reasons) if reasons else ""} / '
                  f'매수 후 보유비율 약 {hold_ratio:.0%} (현금 약 {1 - hold_ratio:.0%})')


if __name__ == '__main__':
    import sys
    if '--check' in sys.argv:
        # 매수 없이 현재 후보만 확인
        cands = sorted(get_v2_buy_candidates(), key=lambda c: c['points'], reverse=True)
        print(f'매수 대상(v2 {"/".join(PICKS_BUY_LABELS)} ∪ 직접 체크) {len(cands)}건 '
              f'(매수한도=가용현금의 {CASH_DEPLOY_RATIO:.0%}, '
              f'종목당 상한={"총자산×%.1f%%" % (POS_CAP_ASSET_RATIO * 100) if POS_CAP_ASSET_RATIO is not None else "한도/%d" % POS_CAP_DIVISOR}, '
              f'최대 {BUY_SLOTS}종목)')
        for i, c in enumerate(cands, 1):
            ref = (f' 신고가대비 {c["dist_20d_high"]:+.1f}% 당일 {c["ret_1d"]:+.1f}%'
                   if c['dist_20d_high'] is not None else ' (pkl 오늘자 없음)')
            print(f'  {i:2d}. {c["stk_nm"]}({c["stk_cd"]}) {c["src"]}{ref}')
    elif '--run' in sys.argv:
        from auto_trading.kiwoom_trailing_stop import is_closing_auction_open
        if is_closing_auction_open():
            run_fire_buy_cycle()
        else:
            print('동시호가 시간(15:20~15:30)이 아님')
    else:
        print('사용법: python -m auto_trading.kiwoom_fire_strategy_mock --check | --run')
