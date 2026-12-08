"""주식 관련 스케줄러 안내 — /stocks/interest/view '스케줄러' 탭의 데이터 (2026-11-29).

실행 시각은 **살아 있는 스케줄러**(job/batch_runner.scheduler, run.py 메인 프로세스)에서 읽는다 — 이 파일에 시각을
적어두지 않는 이유는 batch_runner에서 시각을 바꾸고 여기를 잊으면 화면이 거짓말을 하기 때문이다.
모의 프로세스(run_mock.py, create_mock_scheduler)는 별도 프로세스라 메모리를 볼 수 없어서 MOCK_JOBS에 정적으로 둔다
— batch_runner.create_mock_scheduler()를 바꾸면 여기도 같이 고칠 것.

이 파일이 담는 것(바뀌면 같이 고칠 것):
  * JOB_INFO   : 잡 함수 이름 -> 하는 일·실행 스크립트·읽는 것·쓰는 것. 스케줄에 있는데 여기 없는 잡은 화면에
                 '설명 없음'으로 뜬다(누락 감지). NON_STOCK_FUNCS에 넣으면 화면에서 뺀다.
  * PKL_COLUMNS: AutoSales data/pickle/{종목}.pkl 칸 설명과 그 칸을 쓰는 잡.
  * DATA_FILES : 잡 사이에서 주고받는 다른 데이터 파일.
  * DATA_NODES : (2026-12-03) '하루 흐름' 시각화용 — reads/writes 문장을 데이터 노드로 묶는 규칙, 최근 변경 시각을
                 읽을 경로, 그 데이터가 최종적으로 보이는 화면(result). reads/writes에 새 파일을 쓰면 여기도 확인할 것
                 (안 맞으면 화면에 '기타' 노드로 뜬다).
"""
import datetime
import os
import re
from typing import Dict, List, Optional

AS = r'C:\my-project\AutoSales.py'
RP = r'C:\my-project\random-player'
PKL_KR = AS + r'\data\pickle'
PKL_US = AS + r'\data\pickle_us'
BATCH_LOG_DIR = RP + r'\logs\job'

# 화면에서 뺄 잡(주식과 무관)
NON_STOCK_FUNCS = {
    'debug_scheduler', 'compress_directory_to_zip', 'run_crawl_ig_image', 'run_crawl_ai_image',
    'run_image_thumbs_job', 'cleanup_invalid_screens', 'generate_fullchain_pem_daily',
}

# 래퍼 잡: 실제 작업은 args[0] 함수다(평일·시간대 게이트만 건다)
WRAPPER_FUNCS = {
    'run_cumtom_time_only': '평일 09:20~20:00 사이에만 실제 실행',
    'run_weekdays_only': '평일에만 실제 실행',
}

GROUP_ORDER = ['데이터 수집', '관심·추천', '자동매매', '예측(LGBM)', '종목·기준 정보', '미장']

_PKL = PKL_KR + r'\{종목}.pkl'
_PKL_US = PKL_US + r'\{종목}.pkl'
_BASE = AS + r'\data\kr_base_price.json'
_SNAP = AS + r'\data\universe_snapshot.json'
_DB_INTEREST = 'DB interest_stocks (API /stocks/interest/insert 경유)'

JOB_INFO: Dict[str, Dict] = {
    # ── 데이터 수집 ──
    'fetch_held_stock_data_priority': dict(
        group='데이터 수집', title='보유 종목 pkl 우선 갱신',
        script=AS + r'\job\0-2_priority_fetch_held_stock_data.py',
        what='실전·모의 계좌 보유 종목만 먼저 오늘 행을 만든다. 정기 갱신(09:10) 전 공백에 내계좌 등락률이 '
             '어제 값으로 보이던 문제 대응. 기준가 파일이 없으면 먼저 받는다.',
        reads=['키움 보유목록 kt00018 (실전·모의)', 'pykrx (네이버 차트)', '키움 기준가 ka10095'],
        writes=[_PKL + ' — 보유 종목만, 어제·오늘 행', _BASE],
        pkl_cols='OHLCV·PER/PBR/EPS (등락률·정규장 비율은 기존 값 유지)'),
    'fetch_stock_data': dict(
        group='데이터 수집', title='전 종목 pkl 장중 갱신',
        script=AS + r'\job\0_periodically_fetch_stock_data.py',
        what='전 종목 어제+오늘 일봉을 pykrx로 다시 받아 합친다. 액면분할이 감지되면 그 종목은 1200일 전체를 다시 받는다.',
        reads=['pykrx (네이버 차트: 종가 = 20:00 가격)'],
        writes=[_PKL + ' — 어제·오늘 행'],
        pkl_cols='OHLCV·PER/PBR/EPS (등락률·정규장 비율은 기존 값 유지)'),
    'update_stock_data_daily': dict(
        group='데이터 수집', title='전 종목 pkl 주간 전체 재수집',
        script=AS + r'\job\10_update_stock_data.py',
        what='전 종목 1200일치를 통째로 다시 받아 수정주가 기준을 맞춘다.',
        reads=['pykrx (네이버 차트)'],
        writes=[_PKL + ' — 전체 행'],
        pkl_cols='OHLCV (등락률·정규장 비율·PER/PBR/EPS는 기존 값 유지)'),
    'update_kr_regular_session': dict(
        group='데이터 수집', title='정규장 값·공식 등락률 반영',
        script=RP + r'\job\backfill_kr_official_close.py --minute-fetch --today --minute-apply',
        what='애프터마켓이 끝난 뒤 키움 30분봉으로 오늘 정규장(09:00~15:59) 값과 기준가를 구해, '
             '공식 등락률과 정규장 비율 4칸을 쓴다. 휴장일은 건너뜀.',
        reads=['키움 30분봉 ka10080 (전 종목 약 2,900회)'],
        writes=[_PKL + ' — 오늘 행', AS + r'\data\kr_regular_session.csv (분봉 캐시)'],
        pkl_cols='등락률(공식), 정규장종가비율·정규장고가비율·정규장저가비율·정규장거래량비율'),
    'collect_investor_flow': dict(
        group='데이터 수집', title='투자자별 수급 수집',
        script=AS + r'\job\12_collect_investor_flow.py --page-size 20 --overwrite',
        what='외국인·기관·개인 순매수와 외국인 지분율을 최근 20거래일치 받아 이어붙인다. 과거 백필이 안 돼 매일 모아야 한다.',
        reads=['네이버 모바일 API'],
        writes=[AS + r'\data\investor_flow.pkl']),

    # ── 관심·추천 ──
    'find_stocks': dict(
        group='관심·추천', title='v1 관심종목 탐색 + 전 종목 스냅샷',
        script=AS + r'\job\2_finding_stocks_with_increased_volume.py',
        what='전 종목 오늘 캔들을 pkl에 쓰고(등락률 = 현재가 ÷ 키움 기준가), 추천종목 v2용 전 종목 스냅샷을 남긴다. '
             '거래대금 40억↑·등락률 3%↑·변동성 컷·시총 700억↑·하락추세 아님·거래대금 5일평균 5배(코스닥)/6배(코스피) 미만이면 '
             '관심종목(v1)으로 등록하고 차트를 그린다. 16:00 이후 회차는 애프터마켓 가격 기준.',
        reads=[_PKL, _BASE, AS + r'\config\v1_filter_params.json', '토스 캔들·시세 API'],
        writes=[_PKL + ' — 오늘 행', _SNAP, _DB_INTEREST + " target='interest'",
                r'F:\interest_stocks\{년}\{월}\{일}\*.webp'],
        pkl_cols='오늘 행 OHLCV, 등락률(현재가 ÷ 기준가)'),
    'update_interest_stocks': dict(
        group='관심·추천', title='오늘 관심종목 데이터 갱신',
        script=AS + r'\job\1_periodically_update_today_interest_stocks.py',
        what='오늘 관심종목의 pkl 오늘 행과 차트, DB 값을 갱신한다. 실행 전 기준가 파일이 없으면 받는다.',
        reads=[_PKL, _BASE, '토스 캔들 API', 'DB interest_stocks'],
        writes=[_PKL + ' — 관심종목만, 오늘 행', _BASE, _DB_INTEREST, r'F:\interest_stocks\{년}\{월}\{일}\*.webp'],
        pkl_cols='오늘 행 OHLCV, 등락률'),
    'renew_interest_stocks_close': dict(
        group='관심·추천', title='관심종목 현재가 갱신',
        script=RP + r'\job\renew_stock_close.py renew_interest_stocks_close()',
        what='관심종목 목록의 현재가(last_close)를 토스 시세로 한 번에 갱신한다.',
        reads=['DB interest_stocks', '토스 Open API /api/v1/prices'],
        writes=['DB interest_stocks.last_close']),
    'verify_low_stock_data': dict(
        group='관심·추천', title='관심·저점 이탈 판정',
        script=RP + r'\job\renew_stock_close.py verify_low_stock_data()',
        what='오늘 저점매수·관심종목 중 15분 넘게 갱신이 없는 종목을 이탈(breakaway)로 바꾼다.',
        reads=['DB interest_stocks'],
        writes=['DB interest_stocks (이탈 표시)']),
    'find_low_stocks_v2': dict(
        group='관심·추천', title='저점매수 탐색 (룰 V2)',
        script=AS + r'\job\4_find_low_point_v2.py',
        what='5일선이 20일선 아래이고 최근 -3%가 있었는데 오늘 4%↑ 오른 종목 등 저점 반등 후보를 찾아 등록한다.',
        reads=[_PKL],
        writes=[_DB_INTEREST + " (저점매수)", r'F:\5below20\*.webp']),
    'find_low_stocks_v3': dict(
        group='관심·추천', title='저점매수 탐색 (룰 V3, 종가매수)',
        script=AS + r'\job\4_find_low_point_v3.py',
        what='15:20 1회. 최근 60거래일 +60% 이상 오른 종목이 최근 5거래일 -20% 이상 급락한 날을 종가매수 후보로 등록한다 '
             '(10거래일 뒤 시가 +15% 목표, 백테스트 적중률 약 21%). 이탈 판정 대상 아님.',
        reads=[_PKL],
        writes=[_DB_INTEREST + " (low_v3)", r'F:\5below20\*.webp']),
    'update_summary_stock_graph_daily': dict(
        group='관심·추천', title='관심·저점 차트 다시 그리기',
        script=AS + r'\job\5_generate_interest_stocks_graph.py',
        what='관심종목·저점매수 종목의 차트를 최신 pkl로 다시 그리고 차트 파일명을 DB에 반영한다.',
        reads=[_PKL, 'DB interest_stocks'],
        writes=[r'F:\interest_stocks\{년}\{월}\{일}\*.webp', r'F:\5below20\*.webp',
                'DB (API /stocks/interest/graph/bulk, /stocks/low/graph)']),
    'run_interest_stock_picks': dict(
        group='관심·추천', title='추천종목 v2 생성',
        script=RP + r'\job\interest_stock_picks.py',
        what='전 종목 스냅샷으로 10개 조건 점수를 매겨 6점(★3.0)↑ 상위 8개를 고르고, 외국인·기관 수급과 뉴스를 붙인다. '
             '스냅샷이 60분보다 오래되면 만들지 않는다. 화면은 15:20 회차를 그날 확정 목록으로 보여준다. '
             '점수를 매기는 모집단(유니버스)은 아래 "추천종목 유니버스" 구역 참고. '
             '추천·외국인 급증·첫 급등(★2.0↑) 종목은 오늘 그래프(실시간 탭과 같은 이미지)가 없으면 AutoSales 5-1_generate_picks_graph.py로 '
             '만든다(화면 추천 점수 칸 그래프 버튼용).',
        reads=[_SNAP, AS + r'\data\investor_flow.pkl', '키움 ka10059 (최대 10종목)', '토스 뉴스', _PKL + ' (그래프용, 읽기만)'],
        writes=[RP + r'\logs\interest_stock_picks\{YYMM}\{DD}\*.json',
                r'F:\interest_stocks\{년}\{월}\{일}\{날짜} {종목명} [{코드}].webp — 없을 때만']),
    'recalibrate_v1_filters': dict(
        group='관심·추천', title='v1 변동성 컷 분기 재보정',
        script=AS + r'\job\recalibrate_v1_filters.py',
        what='최근 1년 pkl로 v1 조건을 재현해 첫 신호일의 ATR·고저폭 분포에서 컷을 다시 뽑는다.',
        reads=[_PKL],
        writes=[AS + r'\config\v1_filter_params.json']),
    'clear_reserved_stocks_daily': dict(
        group='관심·추천', title='자동매수 대상 체크 해제',
        script=RP + r'\job\batch_process.py clear_reserved_stocks_daily()',
        what='그날 15:21 매수용으로 체크한 자동매수 대상(reserved)을 전부 해제한다.',
        reads=[], writes=['DB reserved 체크']),

    'cleanup_low_volume_favorites': dict(
        group='관심·추천', title='저거래대금 즐겨찾기 해제',
        script=RP + r'\job\batch_process.py cleanup_low_volume_favorites()',
        what='평일 21:00. 즐겨찾기 종목 중 오늘 거래대금(종가×거래량) 10억 이하이고 직전 5거래일 평균 20억 이하인 종목을 '
             '해제한다. pkl에 오늘 행이 없으면 판단하지 않고 둔다.',
        reads=[_PKL + ' (읽기만)', 'DB favorite_stocks'],
        writes=['DB favorite_stocks.flag = false']),

    # ── 자동매매 ──
    'run_v8_screen': dict(
        group='자동매매', title='v8 매수 후보 스크리닝 (실전)',
        script=RP + r'\auto_trading\kiwoom_v8_strategy.py run_v8_screen()',
        what='장 마감 후 1회. 신규 후보를 추가하고 유효기간이 지난 후보를 뺀다.',
        reads=[_PKL, RP + r'\auto_trading\v8_universe.json'],
        writes=[RP + r'\auto_trading\kiwoom_v8_pending_real.json']),
    'run_v8_buy': dict(
        group='자동매매', title='v8 지정가 매수 (실전)',
        script=RP + r'\auto_trading\kiwoom_v8_strategy.py run_v8_buy_cycle()',
        what='정규장·애프터마켓 동안 60초마다 후보의 지정가 조건을 확인해 매수한다.',
        reads=[RP + r'\auto_trading\kiwoom_v8_pending_real.json', _PKL, '키움 시세·계좌'],
        writes=['키움 주문', RP + r'\auto_trading\kiwoom_v8_pending_real.json',
                RP + r'\auto_trading\kiwoom_v8_positions_real.json',
                RP + r'\logs\kiwoom_trading\v8_signals_real.jsonl']),
    'run_v8_exit': dict(
        group='자동매매', title='v8 청산 (실전)',
        script=RP + r'\auto_trading\kiwoom_v8_exit.py run_v8_exit_cycle()',
        what='30초마다 v8 보유 종목을 ATR 샹들리에·트레일링·익절·보유기간 규칙으로 청산한다.',
        reads=[RP + r'\auto_trading\kiwoom_v8_positions_real.json', _PKL, '키움 계좌 kt00018'],
        writes=['키움 주문', RP + r'\auto_trading\kiwoom_v8_positions_real.json']),
    'run_v8_eod': dict(
        group='자동매매', title='v8 장 마감 정리 (실전)',
        script=RP + r'\auto_trading\kiwoom_v8_exit.py run_v8_eod()',
        what='당일 고가로 보유 종목의 고점(peak)을 갱신하고 재무장 여부를 판정한다.',
        reads=[_PKL], writes=[RP + r'\auto_trading\kiwoom_v8_positions_real.json']),
    'run_kiwoom_trailing_stop': dict(
        group='자동매매', title='트레일링·손절 청산',
        script=RP + r'\auto_trading\kiwoom_trailing_stop.py run_cycle()',
        what='실전: v8이 사지 않은 잔존 종목 청산. 모의: fire로 산 전 종목 청산(손절 -20%, 보유 10영업일, '
             '확정 수급 둘다매도 표시 종목은 다음날 09:00 시장가 매도).',
        reads=['키움 계좌 kt00018', RP + r'\auto_trading\kiwoom_trailing_state_{real|mock_계좌}.json',
               RP + r'\auto_trading\kiwoom_flow_exit_mock_{계좌}.json (모의)'],
        writes=['키움 주문', RP + r'\auto_trading\kiwoom_trailing_state_{real|mock_계좌}.json',
                RP + r'\logs\kiwoom_trading\trades_{real|mock_계좌}.jsonl']),
    'run_kiwoom_fire_buy': dict(
        group='자동매매', title='fire 동시호가 매수 (모의)',
        script=RP + r'\auto_trading\kiwoom_fire_strategy_mock.py run_fire_buy_cycle()',
        what='15:20~15:30 동시호가에 추천종목 v2 상위 8 ∪ 직접 체크 종목을 시장가로 산다(종가 체결). '
             '16~19시 잡은 모의 서버가 애프터마켓 주문을 거부해 사실상 무동작.',
        reads=[RP + r'\logs\interest_stock_picks\{YYMM}\{DD}\*.json', 'DB reserved 체크', _PKL],
        writes=['키움 주문 (모의)', RP + r'\auto_trading\kiwoom_fire_state_mock_{계좌}.json',
                RP + r'\logs\kiwoom_trading\trades_mock_{계좌}.jsonl']),
    'mark_kiwoom_flow_exits': dict(
        group='자동매매', title='확정 수급 판정 → 다음날 매도 예약 (모의)',
        script=RP + r'\auto_trading\kiwoom_trailing_stop.py mark_flow_exits()',
        what='오늘 fire로 산 종목의 확정 수급(20시 이후)이 외국인·기관 둘 다 순매도면 표시한다. '
             '다음 거래일 청산 잡이 09:00 첫 사이클에 시장가로 판다(2년 검증: 해당 종목 10일 보유 -2.1% vs 다음날 매도 +0.6%).',
        reads=[RP + r'\logs\kiwoom_trading\trades_mock_{계좌}.jsonl (오늘 fire 매수)', '키움 수급 ka10059'],
        writes=[RP + r'\auto_trading\kiwoom_flow_exit_mock_{계좌}.json']),
    'reconcile_kiwoom_fills': dict(
        group='자동매매', title='체결 정산 (장중)',
        script=RP + r'\auto_trading\kiwoom_trailing_stop.py reconcile_fills()',
        what='당일 거래이력에 실제 체결가·수량·수수료·세금을 채운다(ka10076은 당일분만 준다).',
        reads=['키움 체결내역 ka10076'], writes=[RP + r'\logs\kiwoom_trading\trades_*.jsonl']),
    'reconcile_kiwoom_fills_final': dict(
        group='자동매매', title='체결 정산 (최종)',
        script=RP + r'\auto_trading\kiwoom_trailing_stop.py reconcile_fills(finalize=True)',
        what='그날 마지막 정산. 이때까지 체결이 없는 매수는 미체결로 보고 거래이력·보유상태를 되돌린다.',
        reads=['키움 체결내역 ka10076'],
        writes=[RP + r'\logs\kiwoom_trading\trades_*.jsonl', '보유 상태 파일']),
    'log_kiwoom_account_summary': dict(
        group='자동매매', title='계좌 현황 로그',
        script=RP + r'\auto_trading\kiwoom_trailing_stop.py log_account_summary()',
        what='장중 10분마다 총자산·평가손익을 로그로 남긴다.',
        reads=['키움 계좌'], writes=[RP + r'\logs\kiwoom_trading\*.log']),
    'renew_kiwoom_token_job': dict(
        group='자동매매', title='키움 실전 토큰 갱신',
        script=RP + r'\auto_trading\renew_kiwoom_token.py',
        what='실전 접근 토큰을 새로 받아 .env와 메모리에 반영한다.',
        reads=['키움 au10001'], writes=[RP + r'\.env (KIWOOM 토큰)']),
    'renew_kiwoom_mock_token_job': dict(
        group='자동매매', title='키움 모의 토큰 갱신',
        script=RP + r'\auto_trading\renew_kiwoom_token.py --mock',
        what='모의 접근 토큰을 새로 받는다. 메인(06:55)과 모의 프로세스(06:57)가 각자 돌린다.',
        reads=['키움 au10001'], writes=[RP + r'\.env (KIWOOM 모의 토큰)']),

    # ── 예측 ──
    'predict_kr_stocks_lgbm': dict(
        group='예측(LGBM)', title='국장 LGBM 예측',
        script=AS + r'\job\multi_kor_stocks_lgbm.py',
        what='전 종목 공용 LightGBM 모델로 추론해 상승 확률이 높은 종목 차트를 만든다. '
             '2026-12-02부터 장중(15:13)에 pkl만 읽는다 — 수집은 2_finding·전 종목 pkl 장중 갱신이 한다.',
        reads=[_PKL + ' (읽기만, 오늘 봉 있는 종목만)', AS + r'\data\models\lgbm_global*'],
        writes=[r'F:\lgbm_stocks\*.webp (+ .json)', r'F:\lgbm_stocks_watch', AS + r'\data\predict\*']),
    'refresh_kr_lgbm_gallery': dict(
        group='예측(LGBM)', title='국장 예측 차트 이어 그리기',
        script=AS + r'\job\refresh_lgbm_gallery.py --market kr',
        what='예측 갤러리 차트를 신호일 + N거래일까지 최신 pkl로 이어 그린다.',
        reads=[_PKL, r'F:\lgbm_stocks\*.json'], writes=[r'F:\lgbm_stocks\*.webp']),
    'predict_us_stocks_lgbm': dict(
        group='예측(LGBM)', title='미장 LGBM 예측',
        script=AS + r'\job\multi_us_stocks_lgbm.py',
        what='나스닥 전 종목 공용 LightGBM 추론.',
        reads=[_PKL_US, AS + r'\data\models\lgbm_global_us*'],
        writes=[r'F:\lgbm_stocks_us\*.webp (+ .json)', AS + r'\data\predict\*']),
    'refresh_us_lgbm_gallery': dict(
        group='예측(LGBM)', title='미장 예측 차트 이어 그리기',
        script=AS + r'\job\refresh_lgbm_gallery.py --market us',
        what='미장 예측 갤러리 차트를 최신 pkl로 이어 그린다.',
        reads=[_PKL_US], writes=[r'F:\lgbm_stocks_us\*.webp']),

    # ── 종목·기준 정보 ──
    'update_stocks_daily': dict(
        group='종목·기준 정보', title='종목 목록 갱신 (엑셀)',
        script=AS + r'\job\update_kor_stocks_by_xls.py',
        what='기업 밸류업 홈페이지 엑셀로 회사명·시장·업종을 갱신하고 상장폐지 종목을 표시한다.',
        reads=['밸류업 통합홈페이지 엑셀'],
        writes=['DB stocks (API /stocks/update, /stocks/delisted-stock)']),
    'update_product_code': dict(
        group='종목·기준 정보', title='토스 productCode 채우기',
        script=RP + r'\job\renew_stock_close.py update_product_code()',
        what="국장 종목의 토스 productCode를 'A' + 종목코드로 채운다.",
        reads=['DB stocks'], writes=['DB stocks.product_code']),
    'refresh_krx_holidays_job': dict(
        group='종목·기준 정보', title='KRX 휴장일 갱신',
        script=RP + r'\auto_trading\kiwoom_api.py refresh_krx_holidays()',
        what='공공데이터 특일 API로 휴장일 캘린더를 갱신한다. 실패하면 기존 캐시 유지.',
        reads=['공공데이터 특일정보 API'], writes=[RP + r'\auto_trading\krx_holidays_cache.json']),

    # ── 미장 ──
    'fetch_us_stock_data': dict(
        group='미장', title='미장 pkl 일일 갱신',
        script=AS + r'\job\0-1_periodically_fetch_stock_data_us.py',
        what='미장 전 종목 최근 며칠치를 받아 합친다(분할 감지 시 전체 재수집).',
        reads=['yfinance'], writes=[_PKL_US]),
    'update_stock_data_us_weekly': dict(
        group='미장', title='미장 pkl 주간 전체 재수집',
        script=AS + r'\job\10-1_update_stock_data_us.py',
        what='미장 전 종목 1200일치를 통째로 다시 받아 분할·결손을 바로잡는다.',
        reads=['yfinance'], writes=[_PKL_US]),
}

# 모의 프로세스(run_mock.py) 잡 — 별도 프로세스라 정적으로 둔다. batch_runner.create_mock_scheduler()와 맞출 것.
MOCK_JOBS: List[Dict] = [
    dict(id='mock_renew_token', func='renew_kiwoom_mock_token_job', cron=dict(hour=6, minute=57)),
    dict(id='mock_fire_buy', func='run_kiwoom_fire_buy', cron=dict(day_of_week='mon-fri', hour=15, minute=21)),
    dict(id='mock_fire_buy_aftermarket', func='run_kiwoom_fire_buy',
         cron=dict(day_of_week='mon-fri', hour='16-19', minute='*')),
    dict(id='mock_trailing_stop', func='run_kiwoom_trailing_stop', interval=dict(seconds=30)),
    dict(id='mock_account_summary', func='log_kiwoom_account_summary', interval=dict(minutes=10)),
    dict(id='mock_reconcile_fills', func='reconcile_kiwoom_fills_final',
         cron=dict(day_of_week='mon-fri', hour=20, minute=10)),
    dict(id='mock_flow_exit_mark', func='mark_kiwoom_flow_exits',
         cron=dict(day_of_week='mon-fri', hour=20, minute=35)),
    dict(id='mock_reconcile_fills_15m', func='reconcile_kiwoom_fills',
         cron=dict(day_of_week='mon-fri', hour='9-19', minute='*/15')),
]

# AutoSales data/pickle/{종목}.pkl 칸 설명
PKL_COLUMNS: List[Dict] = [
    dict(col='(인덱스) 날짜', dtype='DatetimeIndex', desc='거래일. 오름차순.', by='—'),
    dict(col='시가', dtype='float64', desc='정규장 시가(09:00). 애프터마켓과 무관.', by='pykrx 수집 잡, 2_finding(오늘 행)'),
    dict(col='고가', dtype='float64', desc='09:00~20:00 통합 고가(2026-09-14부터 애프터마켓 포함).', by='pykrx 수집 잡, 2_finding'),
    dict(col='저가', dtype='float64', desc='09:00~20:00 통합 저가(애프터마켓 포함).', by='pykrx 수집 잡, 2_finding'),
    dict(col='종가', dtype='float64', desc='20:00 마지막 체결가(9/14부터). 9/13 이전은 정규장 종가. 수정주가.',
         by='pykrx 수집 잡, 2_finding'),
    dict(col='거래량', dtype='float64', desc='09:00~20:00 통합 거래량.', by='pykrx 수집 잡, 2_finding'),
    dict(col='등락률', dtype='float64 (%)',
         desc='공식 등락률 = 정규장 종가 ÷ 기준가 − 1. 장중엔 현재가 ÷ 기준가, 16:00~20:40은 애프터마켓 가격 기준, '
              '20:40에 공식값으로 확정. 재수집 때 기존 값 유지.',
         by='2_finding(장중), 20:40 정규장 반영'),
    dict(col='PER / PBR / EPS', dtype='float64', desc='밸류에이션 지표. 재수집 때 비어 있으면 기존 값으로 채운다.',
         by='pykrx 수집 잡'),
    dict(col='정규장종가비율', dtype='float64',
         desc='정규장 종가 ÷ 종가. 정규장 종가 = 종가 × 비율. 비어 있으면 1.0(9/13 이전, 오늘 20:40 전).',
         by='20:40 정규장 반영'),
    dict(col='정규장고가비율', dtype='float64', desc='정규장 고가 ÷ 고가.', by='20:40 정규장 반영'),
    dict(col='정규장저가비율', dtype='float64', desc='정규장 저가 ÷ 저가.', by='20:40 정규장 반영'),
    dict(col='정규장거래량비율', dtype='float64', desc='정규장 거래량 ÷ 거래량.', by='20:40 정규장 반영'),
]

PKL_NOTES = [
    '파일 하나 = 종목 하나. 약 1200 달력일(4년 남짓)을 담는다.',
    '정규장 값이 필요하면: 정규장 X = X × 정규장X비율 (비어 있으면 1.0). 기준가(D) = 정규장 종가(D−1). '
    '권리락·분할 다음날은 KRX가 기준가를 따로 정하니 등락률은 칸 값을 쓴다.',
    '비율로 저장하는 이유: 액면분할·권리락 때 수정주가로 과거 가격 전체가 다시 받아지는데, 단위 없는 비율은 그대로 유효하다.',
    '쓰기는 AutoSales utils.safe_replace_pickle(잠금 + 원자적 교체)로만 한다. random-player 쪽은 읽기만 한다'
    '(예외: 20:40 정규장 반영은 같은 잠금 파일을 쓴다).',
    '미장 pkl(data/pickle_us)은 Open/High/Low/Close/Volume/PER/PBR/EPS 칸이다(yfinance, 등락률 없음).',
]

DATA_FILES: List[Dict] = [
    dict(path=_SNAP, desc='전 종목 피처 스냅샷(추천종목 v2 입력). 2_finding이 20분마다 쓴다.',
         writer='find_stocks', readers='run_interest_stock_picks'),
    dict(path=_BASE, desc='오늘 키움 기준가(전 종목). 2_finding이 등락률 계산에 쓴다.',
         writer='update_interest_stocks, fetch_held_stock_data_priority', readers='find_stocks, update_interest_stocks'),
    dict(path=AS + r'\data\investor_flow.pkl', desc='종목·날짜별 외국인/기관/개인 순매수, 외국인 지분율.',
         writer='collect_investor_flow', readers='run_interest_stock_picks'),
    dict(path=AS + r'\data\kr_regular_session.csv', desc='30분봉으로 구한 정규장 OHLCV·기준가 캐시.',
         writer='update_kr_regular_session', readers='update_kr_regular_session'),
    dict(path=AS + r'\config\v1_filter_params.json', desc='v1 변동성 컷(ATR14/종가, 오늘 고저폭).',
         writer='recalibrate_v1_filters', readers='find_stocks'),
    dict(path=RP + r'\logs\interest_stock_picks', desc='추천종목 v2 결과 JSON(5분마다).',
         writer='run_interest_stock_picks', readers='run_kiwoom_fire_buy, 화면 추천종목 탭'),
    dict(path=RP + r'\auto_trading\kiwoom_v8_pending_real.json', desc='v8 매수 대기 후보.',
         writer='run_v8_screen, run_v8_buy', readers='run_v8_buy'),
    dict(path=RP + r'\auto_trading\kiwoom_v8_positions_real.json', desc='v8 보유 포지션(고점·진입가 등).',
         writer='run_v8_buy, run_v8_exit, run_v8_eod', readers='run_v8_exit, 화면 내계좌'),
]

# ── 하루 흐름 시각화(2026-12-03): JOB_INFO의 reads/writes 문장을 데이터 노드로 묶는다 ──────────────
# 위에서부터 차례로 보고 처음 맞는 노드로 간다(소문자 부분 문자열). 어디에도 안 맞는 문장은 그 문장 자체가 노드('기타')가 된다.
# kind: source(외부 API) / pkl / file(JSON·CSV) / db / output(차트·주문·로그) — 화면 색 구분용.
# result: 이 데이터가 최종적으로 보이는 곳(화면). probe: 최근 변경 시각을 읽을 경로(file=파일, dir=폴더 수정시각,
# nested=이름이 가장 큰 하위 폴더를 따라 내려가 가장 최근 파일).
DATA_NODES: List[Dict] = [
    dict(id='order', label='키움 주문', kind='output', pats=['키움 주문'],
         result='체결되면 내 계좌 탭 보유·평가에 반영'),
    dict(id='src_kiwoom', label='키움 API', kind='source', pats=['키움']),
    dict(id='src_pykrx', label='pykrx (네이버 차트)', kind='source', pats=['pykrx']),
    dict(id='src_toss', label='토스 API', kind='source', pats=['토스']),
    dict(id='src_naver', label='네이버 모바일 API', kind='source', pats=['네이버 모바일']),
    dict(id='src_yf', label='yfinance', kind='source', pats=['yfinance']),
    dict(id='src_public', label='공공·KRX 자료', kind='source', pats=['공공데이터', '밸류업']),
    dict(id='pkl_us', label='미장 pkl (종목별 일봉)', kind='pkl', pats=['pickle_us'],
         path=PKL_US, probe=(PKL_US, 'dir'), result='미장 LGBM 예측 입력'),
    dict(id='pkl_kr', label='국장 pkl (종목별 일봉)', kind='pkl', pats=[r'\pickle\{'],
         path=_PKL, probe=(PKL_KR + r'\005930.pkl', 'file'), result='차트·추천 점수·LGBM·자동매매 계산의 원천'),
    dict(id='base', label='기준가 kr_base_price.json', kind='file', pats=['kr_base_price'], path=_BASE, probe=(_BASE, 'file')),
    dict(id='snap', label='전 종목 스냅샷 universe_snapshot.json', kind='file', pats=['universe_snapshot'],
         path=_SNAP, probe=(_SNAP, 'file')),
    dict(id='flow', label='수급 investor_flow.pkl', kind='file', pats=['investor_flow'],
         path=AS + r'\data\investor_flow.pkl', probe=(AS + r'\data\investor_flow.pkl', 'file'),
         result='추천종목 탭 외국인·기관 수급 칸'),
    dict(id='regcsv', label='정규장 캐시 kr_regular_session.csv', kind='file', pats=['kr_regular_session'],
         path=AS + r'\data\kr_regular_session.csv', probe=(AS + r'\data\kr_regular_session.csv', 'file')),
    dict(id='v1param', label='v1 변동성 컷 v1_filter_params.json', kind='file', pats=['v1_filter_params'],
         path=AS + r'\config\v1_filter_params.json', probe=(AS + r'\config\v1_filter_params.json', 'file')),
    dict(id='picks_json', label='추천종목 결과 JSON', kind='file', pats=[r'logs\interest_stock_picks'],
         path=RP + r'\logs\interest_stock_picks', probe=(RP + r'\logs\interest_stock_picks', 'nested'),
         result='추천종목 탭(추천·마감 후 참고·첫 급등·외국인 급증) · 모의 fire 15:21 매수 대상'),
    dict(id='v8_universe', label='v8 유니버스 v8_universe.json', kind='file', pats=['v8_universe'],
         path=RP + r'\auto_trading\v8_universe.json', probe=(RP + r'\auto_trading\v8_universe.json', 'file')),
    dict(id='v8_pending', label='v8 매수 대기 후보', kind='file', pats=['kiwoom_v8_pending'],
         path=RP + r'\auto_trading\kiwoom_v8_pending_real.json',
         probe=(RP + r'\auto_trading\kiwoom_v8_pending_real.json', 'file')),
    dict(id='v8_pos', label='v8 보유 포지션', kind='file', pats=['kiwoom_v8_positions'],
         path=RP + r'\auto_trading\kiwoom_v8_positions_real.json',
         probe=(RP + r'\auto_trading\kiwoom_v8_positions_real.json', 'file'), result='내 계좌 탭 v8 청산 상태'),
    dict(id='trail_state', label='트레일링 보유 상태', kind='file', pats=['kiwoom_trailing_state', '보유 상태 파일'],
         path=RP + r'\auto_trading\kiwoom_trailing_state_*.json'),
    dict(id='fire_state', label='fire 매수 상태 (모의)', kind='file', pats=['kiwoom_fire_state'],
         path=RP + r'\auto_trading\kiwoom_fire_state_mock_*.json'),
    dict(id='flow_exit', label='수급 매도 예약 (모의)', kind='file', pats=['kiwoom_flow_exit'],
         path=RP + r'\auto_trading\kiwoom_flow_exit_mock_*.json'),
    dict(id='trades', label='거래·신호 이력 (jsonl)', kind='output', pats=['trades_', 'v8_signals'],
         path=RP + r'\logs\kiwoom_trading\*.jsonl', probe=(RP + r'\logs\kiwoom_trading', 'dir')),
    dict(id='acct_log', label='계좌 현황 로그', kind='output', pats=[r'kiwoom_trading\*.log'],
         path=RP + r'\logs\kiwoom_trading\*.log'),
    dict(id='env_token', label='.env 키움 토큰', kind='file', pats=['.env']),
    dict(id='holidays', label='휴장일 캐시', kind='file', pats=['krx_holidays'],
         path=RP + r'\auto_trading\krx_holidays_cache.json', probe=(RP + r'\auto_trading\krx_holidays_cache.json', 'file')),
    dict(id='db_interest', label='DB interest_stocks', kind='db',
         pats=['db interest_stocks', 'db (api /stocks/interest', '/stocks/low/graph'],
         result='실시간·관심종목·저점매수 탭 목록'),
    dict(id='db_stocks', label='DB stocks (종목 목록)', kind='db', pats=['db stocks'], result='종목 검색·목록'),
    dict(id='db_fav', label='DB favorite_stocks', kind='db', pats=['db favorite'], result='즐겨찾기 탭'),
    dict(id='db_reserved', label='DB 자동매수 체크', kind='db', pats=['db reserved'], result='자동매수 대상 탭 · 모의 fire 매수 대상'),
    dict(id='chart_interest', label='관심·추천 차트 F:\\interest_stocks', kind='output', pats=[r'f:\interest_stocks'],
         path=r'F:\interest_stocks', probe=(r'F:\interest_stocks', 'nested'),
         result='실시간·관심종목 탭 차트 · 추천종목 그래프 버튼'),
    dict(id='chart_low', label='저점 차트 F:\\5below20', kind='output', pats=[r'f:\5below20'],
         path=r'F:\5below20', probe=(r'F:\5below20', 'dir'), result='저점매수 탭 차트'),
    dict(id='lgbm_us', label='미장 LGBM 차트', kind='output', pats=[r'f:\lgbm_stocks_us'],
         path=r'F:\lgbm_stocks_us', probe=(r'F:\lgbm_stocks_us', 'dir'), result='AI 추천 종목 탭(미장)'),
    dict(id='lgbm_kr', label='국장 LGBM 차트', kind='output', pats=[r'f:\lgbm_stocks'],
         path=r'F:\lgbm_stocks', probe=(r'F:\lgbm_stocks', 'dir'),
         result='AI 추천 종목 탭 · 추천종목 탭 AI 추천 종목 표'),
    dict(id='lgbm_model', label='LGBM 모델', kind='file', pats=[r'data\models']),
    dict(id='lgbm_predict', label='예측 기록 data\\predict', kind='file', pats=[r'data\predict']),
]


def _node_of(text: str) -> str:
    t = (text or '').lower()
    for n in DATA_NODES:
        if any(p.lower() in t for p in n['pats']):
            return n['id']
    return 'x:' + (text or '').split(' — ')[0].split(' (')[0].strip()


def _probe_mtime(probe) -> Optional[str]:
    """최근 변경 시각 'YYYY-MM-DD HH:MM:SS'. 화면 요청마다 도니 큰 폴더를 훑지 않는다."""
    if not probe:
        return None
    path, how = probe
    try:
        if how == 'nested':
            cur = path
            for _ in range(5):
                subs = sorted(e.name for e in os.scandir(cur) if e.is_dir())
                if not subs:
                    break
                cur = os.path.join(cur, subs[-1])
            ts = max((e.stat().st_mtime for e in os.scandir(cur) if e.is_file()), default=None)
        else:
            ts = os.path.getmtime(path)
        return datetime.datetime.fromtimestamp(ts).strftime('%Y-%m-%d %H:%M:%S') if ts else None
    except OSError:
        return None


def flow_nodes(rows: List[Dict]) -> List[Dict]:
    """rows(잡 행)에 in_nodes/out_nodes를 붙이고, 쓰이는 노드 목록을 돌려준다."""
    used = {}
    by_id = {n['id']: n for n in DATA_NODES}
    for r in rows:
        r['in_nodes'], r['out_nodes'] = [], []
        for key, src in (('in_nodes', r.get('reads') or []), ('out_nodes', r.get('writes') or [])):
            for text in src:
                nid = _node_of(text)
                if nid not in r[key]:
                    r[key].append(nid)
                if nid not in used:
                    base = by_id.get(nid)
                    used[nid] = (dict(id=nid, label=base['label'], kind=base['kind'], path=base.get('path'),
                                      result=base.get('result'), mtime=_probe_mtime(base.get('probe')))
                                 if base else dict(id=nid, label=nid[2:], kind='etc'))
    order = {n['id']: i for i, n in enumerate(DATA_NODES)}
    return sorted(used.values(), key=lambda n: (order.get(n['id'], 999), n['label']))


# 래퍼가 실제 실행을 막는 범위(batch_runner.run_cumtom_time_only / run_weekdays_only와 같게): (시작분, 끝분, 평일만)
WRAPPER_GATES = {
    'run_cumtom_time_only': (9 * 60 + 20, 20 * 60, True),
    'run_weekdays_only': (0, 1439, True),
}


def gate_ranges(fires: Dict[str, List[List[int]]], gate) -> Dict[str, List[List[int]]]:
    lo, hi, weekdays = gate
    out = {}
    for d, ranges in fires.items():
        if weekdays and datetime.date.fromisoformat(d).weekday() >= 5:
            continue
        rr = [[max(a, lo), min(b, hi)] for a, b in ranges if b >= lo and a <= hi]
        if rr:
            out[d] = rr
    return out


def fire_ranges(trigger, tz, day0: datetime.date, ndays: int = 7) -> Dict[str, List[List[int]]]:
    """날짜별 실행 분(0~1439)을 이어지는 구간 [시작, 끝]으로. 60초 이하 간격 잡은 하루 전체 한 구간."""
    from apscheduler.triggers.interval import IntervalTrigger
    out: Dict[str, List[List[int]]] = {}
    for k in range(ndays):
        d = day0 + datetime.timedelta(days=k)
        start = tz.localize(datetime.datetime(d.year, d.month, d.day))
        end = start + datetime.timedelta(days=1)
        mins: List[int] = []
        if isinstance(trigger, IntervalTrigger) and trigger.interval.total_seconds() <= 60:
            sd = getattr(trigger, 'start_date', None)
            if sd is not None and sd >= end:
                continue
            first = 0 if (sd is None or sd <= start) else int((sd - start).total_seconds() // 60)
            out[d.isoformat()] = [[first, 1439]]
            continue
        now = start
        for _ in range(1500):
            try:
                nxt = trigger.get_next_fire_time(None, now)
            except Exception:
                break
            if nxt is None or nxt >= end:
                break
            nxt = nxt.astimezone(tz)
            mins.append(nxt.hour * 60 + nxt.minute)
            now = nxt.replace(second=0, microsecond=0) + datetime.timedelta(minutes=1)
        ranges: List[List[int]] = []
        for m in mins:
            if ranges and m - ranges[-1][1] <= 1:
                ranges[-1][1] = m
            else:
                ranges.append([m, m])
        if ranges:
            out[d.isoformat()] = ranges
    return out


# ── 트리거를 사람이 읽는 문장으로 ──
_DOW = {'mon-fri': '평일', 'sat': '토요일', 'sun': '일요일', 'mon': '월요일', 'tue': '화요일', 'wed': '수요일',
        'thu': '목요일', 'fri': '금요일', 'sat,sun': '주말', '*': '매일'}


def _is_num(s: str) -> bool:
    return bool(re.fullmatch(r'\d+', s))


def _hour_text(h: str) -> str:
    if h == '*':
        return '매시'
    if _is_num(h):
        return '%02d시' % int(h)
    m = re.fullmatch(r'(\d+)-(\d+)', h)
    if m:
        return '%02d~%02d시' % (int(m.group(1)), int(m.group(2)))
    return h + '시'


def _minute_text(mi: str) -> str:
    if mi == '*':
        return '매분'
    m = re.fullmatch(r'\*/(\d+)', mi)
    if m:
        return '%s분마다' % m.group(1)
    m = re.fullmatch(r'(\d+)-(\d+)/(\d+)', mi)
    if m:
        return '%s분마다(%02d~%02d분)' % (m.group(3), int(m.group(1)), int(m.group(2)))
    if re.fullmatch(r'[\d,]+', mi):
        return ' · '.join('%02d분' % int(x) for x in mi.split(','))
    return mi + '분'


def describe_cron(f: Dict[str, str]) -> str:
    """CronTrigger 필드(dict: 이름 -> 식 문자열)를 문장으로."""
    dow = f.get('day_of_week', '*')
    head = _DOW.get(dow, dow)
    if f.get('month', '*') != '*':
        head = '%s월 %s일' % (f['month'].replace(',', '·'), f.get('day', '*'))
    h, mi = f.get('hour', '*'), f.get('minute', '0')
    if _is_num(h) and _is_num(mi):
        return '%s %02d:%02d' % (head, int(h), int(mi))
    if _is_num(h) and re.fullmatch(r'[\d,]+', mi):
        return '%s %s' % (head, ', '.join('%02d:%02d' % (int(h), int(x)) for x in mi.split(',')))
    return '%s %s %s' % (head, _hour_text(h), _minute_text(mi))


def describe_interval(td: datetime.timedelta) -> str:
    s = int(td.total_seconds())
    if s % 3600 == 0:
        return '%d시간마다' % (s // 3600)
    if s % 60 == 0:
        return '%d분마다' % (s // 60)
    return '%d초마다' % s


def describe_trigger(trigger) -> str:
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger
    if isinstance(trigger, CronTrigger):
        return describe_cron({fld.name: str(fld) for fld in trigger.fields})
    if isinstance(trigger, IntervalTrigger):
        return describe_interval(trigger.interval)
    return str(trigger)


# ── 최근 실행(배치 서브프로세스 로그) ──
_LOG_RE = re.compile(r'^(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}),\d+ \[\w+\] (시작|완료|실패): (.+?)(?: returncode=(-?\d+).*)?$')


def last_runs(max_files: int = 8) -> Dict[str, Dict]:
    """batch_subprocess.log(오늘 + 최근 회전본)에서 스크립트 파일명별 마지막 시작/종료를 찾는다.
    _run_subprocess로 도는 잡(AutoSales 스크립트 등)만 기록된다 — 매매 잡(in-process)은 없다."""
    out: Dict[str, Dict] = {}
    try:
        names = [n for n in os.listdir(BATCH_LOG_DIR) if n.startswith('batch_subprocess.log')]
    except OSError:
        return out
    # 오늘 파일이 가장 최신, 회전본은 날짜 접미사 내림차순
    names.sort(key=lambda n: ('9999' if n == 'batch_subprocess.log' else n[-10:]), reverse=True)
    for n in names[:max_files]:
        try:
            with open(os.path.join(BATCH_LOG_DIR, n), 'r', encoding='utf-8', errors='replace') as f:
                lines = f.readlines()
        except OSError:
            continue
        for line in reversed(lines):
            m = _LOG_RE.match(line.rstrip('\n'))
            if not m:
                continue
            ts, kind, label, rc = m.groups()
            exact, base = _label_keys(label)
            if not base:
                continue
            for key in (exact, '*' + base):   # 정확한 키(파일명+인자)와 파일명만 키 둘 다에 기록
                rec = out.setdefault(key, {})
                if kind == '시작':
                    rec.setdefault('started', ts)
                elif 'finished' not in rec:
                    rec['finished'] = ts
                    rec['ok'] = (kind == '완료')
                    rec['returncode'] = int(rc) if rc is not None else None
    return out


def _label_keys(label: str):
    """'C:\\...\\x.py --a b' -> ('x.py --a b', 'x.py'). .py/.bat가 없는 옛 형식 라벨(2026-11-29 전, argv[-1]만 찍던
    때의 '--mock'·'kr' 등)은 (None, None)."""
    toks = label.strip().split(' ')
    if not toks or not toks[0].lower().endswith(('.py', '.bat')):
        return None, None
    base = os.path.basename(toks[0])
    return ' '.join([base] + toks[1:]), base


def _find_run(script: Optional[str], runs: Dict) -> Optional[Dict]:
    """카탈로그 script 문자열로 최근 실행을 찾는다. 인자까지 같은 기록을 먼저, 없으면 파일명만으로.
    인자가 실행마다 바뀌는 잡(보유 종목코드, --since 날짜)은 파일명으로 찾힌다."""
    if not script:
        return None
    exact, base = _label_keys(script)
    if not base:
        return None
    if exact in runs:
        return runs[exact]
    # 같은 스크립트를 인자만 바꿔 여러 잡이 쓰면(토큰 실전/--mock, 갤러리 kr/us) 파일명 키는 섞이므로 쓰지 않는다
    if sum(1 for i in JOB_INFO.values() if _label_keys(i.get('script') or '')[1] == base) > 1:
        return None
    return runs.get('*' + base)


def _job_row(job_id: str, func_name: str, when: str, next_run, process: str, runs: Dict, note: str = '') -> Dict:
    info = JOB_INFO.get(func_name)
    row = dict(id=job_id, func=func_name, when=when, process=process,
               next_run=next_run.strftime('%Y-%m-%d %H:%M:%S') if next_run else None,
               group=(info or {}).get('group', '설명 없음'), title=(info or {}).get('title', func_name),
               documented=info is not None, note=note)
    if info:
        row.update(script=info.get('script'), what=info.get('what'), reads=info.get('reads', []),
                   writes=info.get('writes', []), pkl_cols=info.get('pkl_cols'))
        # 'x.py func()' 형식은 프로세스 안 함수 호출이라 배치 로그에 실행 기록이 남지 않는다
        row['logged'] = bool(info.get('script')) and '()' not in info['script']
        run = _find_run(info.get('script'), runs)
        if run:
            row['last_run'] = run
    return row


def build_scheduler_info() -> Dict:
    from job import batch_runner
    import pytz
    runs = last_runs()
    rows: List[Dict] = []
    sch = getattr(batch_runner, 'scheduler', None)
    live = bool(sch is not None and getattr(sch, 'running', False))
    seen_funcs = set()
    tz = pytz.timezone('Asia/Seoul')
    now = datetime.datetime.now(tz)
    day0 = now.date()
    ndays = 7
    if live:
        for j in sch.get_jobs():
            fname = getattr(j.func, '__name__', str(j.func))
            note = ''
            gate = WRAPPER_GATES.get(fname) if j.args else None
            if fname in WRAPPER_FUNCS and j.args:
                note = WRAPPER_FUNCS[fname]
                fname = getattr(j.args[0], '__name__', fname)
            if fname in NON_STOCK_FUNCS:
                continue
            seen_funcs.add(fname)
            rows.append(_job_row(j.id, fname, describe_trigger(j.trigger), j.next_run_time, '실전(run.py)', runs, note))
            fires = fire_ranges(j.trigger, tz, day0, ndays)
            rows[-1]['fires'] = gate_ranges(fires, gate) if gate else fires

    # 모의 프로세스 잡: 정적 정의로 다음 실행 시각을 계산
    from apscheduler.triggers.cron import CronTrigger
    from apscheduler.triggers.interval import IntervalTrigger
    for m in MOCK_JOBS:
        if 'cron' in m:
            trig = CronTrigger(timezone=tz, **m['cron'])
        else:
            trig = IntervalTrigger(timezone=tz, **m['interval'])
        try:
            nxt = trig.get_next_fire_time(None, now)
        except Exception:
            nxt = None
        rows.append(_job_row(m['id'], m['func'], describe_trigger(trig), nxt, '모의(run_mock.py)', runs))
        rows[-1]['fires'] = fire_ranges(trig, tz, day0, ndays)

    nodes = flow_nodes(rows)
    wd = '월화수목금토일'
    days = [dict(date=(day0 + datetime.timedelta(days=k)).isoformat(),
                 label='%s (%s)' % ((day0 + datetime.timedelta(days=k)).strftime('%m/%d'), wd[(day0 + datetime.timedelta(days=k)).weekday()]),
                 today=(k == 0)) for k in range(ndays)]

    missing = sorted(set(JOB_INFO) - seen_funcs - {m['func'] for m in MOCK_JOBS}) if live else []
    rows.sort(key=lambda r: (GROUP_ORDER.index(r['group']) if r['group'] in GROUP_ORDER else 99,
                             r['title'], r['process'], r['id']))
    return dict(
        generated_at=now.strftime('%Y-%m-%d %H:%M:%S'), live=live, jobs=rows,
        groups=GROUP_ORDER + ['설명 없음'],
        catalog_not_scheduled=[dict(func=f, title=JOB_INFO[f]['title']) for f in missing],
        pkl=pkl_overview(), data_files=DATA_FILES, universe=universe_overview(),
        scoring=scoring_overview(), lgbm=lgbm_overview(),
        nodes=nodes, days=days, now_min=now.hour * 60 + now.minute,
    )


# ── 추천종목 v2 점수 설명 (스케줄러 탭 '추천종목 점수 계산' 구역) ──────────────────────────
# 구간·상수는 job/interest_stock_picks.py에서 그대로 읽는다. 여기엔 피처 계산식 설명만 둔다
# (계산식은 AutoSales.py/universe_snapshot.py snapshot_features와 같아야 한다 — 바뀌면 같이 고칠 것).
FEATURE_FORMULA = {
    'atr_n': 'ATR14 ÷ 종가 (하루 평균 출렁임 크기)',
    'vr5_20': '최근 5일 평균 진폭 ÷ 20일 평균 진폭',
    'vr20_60': '20일 평균 진폭 ÷ 60일 평균 진폭',
    'tv5_20': '최근 5일 평균 거래대금 ÷ 20일 평균 거래대금',
    'tvr': '오늘 거래대금 ÷ 직전 5일 평균 거래대금',
    'max_rx10': '최근 10일 중 (고가−저가) ÷ 전날 ATR14의 최댓값',
    'hi60': '종가 ÷ 60일 최고가 (1이면 신고가)',
    'upwick': '위꼬리 길이 ÷ 종가 = (고가 − max(시가, 종가)) ÷ 종가',
    'spk20': '최근 20일 중 +5%↑ 오른 날 수',
    'ma60_gap': '종가 ÷ 60일 이동평균 − 1 (%)',
}


def scoring_overview() -> Dict:
    try:
        from job import interest_stock_picks as ip
    except Exception as e:
        return dict(error='interest_stock_picks를 읽지 못했다: %s' % e)
    conds = [dict(feat=f, lo=round(lo * 100), hi=round(hi * 100), desc=desc, formula=FEATURE_FORMULA.get(f, ''))
             for f, lo, hi, desc in ip.CONDITIONS]
    n = len(ip.CONDITIONS)
    steps = [
        '유니버스(위 구역) 안에서 종목마다 10개 피처를 계산한다(입력: universe_snapshot.json, 20분마다 갱신).',
        '피처마다 그날 유니버스 안 백분위(0~100%%)를 매긴다. 백분위가 아래 표의 "적정 구간" 안이면 %g점, 밖이면 0점. '
        '합계 0~%g점 (★5.0 = %d개 모두 충족, 2026-12-02 10점 만점에서 5점 만점으로 변경).' % (ip.POINT_PER_CONDITION, ip.POINTS_MAX, n),
        '구간은 "높을수록 좋다"가 아니라 2년 백테스트에서 10일 뒤 시장 대비 수익이 좋았던 범위다. '
        '예: 변동성은 너무 작아도(안 움직임) 너무 커도(이미 과열) 나빠서 중간 40~80%만 점수를 준다.',
        '게이트(점수와 별개로 반드시 통과): 오늘 등락률 %g%% 이상 %g%% 미만 + 오늘 고저폭 < 전날 ATR14×%g '
        '+ 최근 10일 최대 고저폭 < ATR14×%g (거래 폭발 종목 제외).' % (ip.CHG_MIN, ip.CHG_MAX, ip.EXPLODE_X, ip.EXPLODE_X),
        '게이트 통과 + %g점(★%.1f)↑ 종목을 점수순으로 정렬(동점은 60일 고가에 더 가까운 순), 상위 %d개가 추천이다.'
        % (ip.MIN_POINTS, ip.MIN_POINTS, ip.MAX_N),
        '등급: %g점↑ 적극매수, %g점↑ 매수. 외국인·기관 수급은 화면 참고용이고 점수·등급에는 넣지 않는다'
        '(2년 수급 백필로 검증해도 개선 없음, 2026-11-29).' % (ip.STRONG_POINTS, ip.BUY_POINTS),
        '%s:%s 회차가 그날 확정 목록이고 모의 계좌 fire가 15:21 동시호가에 이 목록을 산다. 이후 회차는 "정규장 마감 후 참고".'
        % (ip.FREEZE_HHMM[:2], ip.FREEZE_HHMM[2:]),
        '근거(2년 재현 2024-09~2026-11, 당일 종가 매수 → 10거래일 뒤 종가, 유니버스 평균 대비): 상위 8 평균 +1.1%p, '
        '기간별 +1.4 / +1.1 / +0.2%p. 상세는 job/INTEREST_PICKS_V2.md.',
    ]
    return dict(conditions=conds, steps=steps)


# ── LGBM 예측 설명 (스케줄러 탭 'LGBM 예측' 구역) ──────────────────────────────────────────
# 모델 값(목표·기간·학습 기간·검증 AUC)은 data/models/*_meta.json, 임계값은 추론 스크립트의 RAW_THRESHOLD를
# 매번 읽는다(스크립트는 import하면 바로 추론을 돌리므로 정규식으로만 읽는다).
LGBM_FEATURE_GROUPS = ('이동평균 이격(5·10·20·60일), RSI·MACD·ADX·CCI·볼린저·얼티밋 오실레이터, '
                       '수익률(1·3·5·10·20·60·120일), 20·60·252일 고점·저점 거리, 거래량 비율·추세, '
                       '변동성 국면(ATR·볼린저 폭 수축), 캔들 모양(꼬리·몸통·종가 위치), 연속 상승일 등 44개')
LGBM_MARKETS = [
    dict(key='kr', title='국장 LGBM', meta='lgbm_global_meta.json', script='multi_kor_stocks_lgbm.py',
         when='평일 15:13 예측(장중 pkl, 2026-12-02~ / 이전 17:30), 20:30 차트 이어 그리기(그날 최종 캔들)',
         universe='종목 목록(DB /stocks/kor) 전체 중 종가 3,000원↑ · 최근 3일 평균 거래대금 20억↑ · 마지막 봉이 10일 이내',
         extra=['단기 급등 제외: 3일 전 대비 +100%↑ 또는 5일 전 대비 +60%↑',
                '"마지막 봉이 10일 이내" = 상폐·거래정지로 갱신이 멈춘 종목(pkl 마지막 날짜가 달력 10일보다 오래됨)을 빼는 데이터 신선도 조건.',
                '트랙 A(매수 신호): raw 확률 ≥ 임계값인 종목 전부 → F:\\lgbm_stocks. 몇 주씩 0건인 날이 이어질 수 있다'
                '(절대 임계값 설계라 시장 국면에 따라 신호가 몰리거나 끊긴다).',
                '트랙 B(관찰, 매수 신호 아님): A가 0건인 날만 60일선 위 종목 중 (raw 백분위 − 변동성 백분위) 상위 2개 → '
                'F:\\lgbm_stocks_watch. 실측 건당 +0.4%, 상승확률 45.9%라 참고용이다.',
                '오늘 신호가 없으면 이유(최고 점수와 임계값 차이, 국면)를 F:\\lgbm_stocks\\_status_kr.json에 남겨 갤러리에 표시한다.'],
         out='F:\\lgbm_stocks\\{YYYYMMDD} 종목 [코드].webp + .json (갤러리 /image/lgbm-stocks/kr)'),
    dict(key='us', title='미장 LGBM', meta='lgbm_global_us_meta.json', script='multi_us_stocks_lgbm.py',
         when='평일 14:30 예측(전날 밤 미국 장 마감 데이터), 14:35 차트 이어 그리기',
         universe='나스닥 상장 종목 중 종가 $10↑ · 최근 3일 평균 거래대금 $50M↑ · 시가총액 $5B↑ · 마지막 봉이 10일 이내',
         extra=['단기 급등 제외: 3일 전 대비 +100%↑ 또는 5일 전 대비 +60%↑',
                '"마지막 봉이 10일 이내" = 상폐·거래정지로 갱신이 멈춘 종목(pkl 마지막 날짜가 달력 10일보다 오래됨)을 빼는 데이터 신선도 조건.',
                '모델도 이 유니버스로만 학습했다(2026-12-02 교체: 목표 +4%→+7%, 시총 $10B→$5B). '
                '소형주까지 넣으면 변동성 큰 종목이 상위를 차지해 같은 날 평균보다 못했다(2026-12-01 비교).',
                'raw 확률 ≥ 임계값인 종목 전부를 신호로 저장한다(관찰 트랙 없음). 임계값은 10거래일당 5개 수준이라 신호 없는 날이 많다.'],
         out='F:\\lgbm_stocks_us\\{YYYYMMDD} 종목 [티커].webp + .json (갤러리 /image/lgbm-stocks/us)'),
]


def lgbm_overview() -> Dict:
    import json
    common = [
        '종목마다 따로 학습하지 않는다. 전 종목 데이터를 모아 학습한 공용 LightGBM 이진분류 모델 1개를 시장별로 쓴다'
        '(학습: AutoSales.py/job/train_global_lgbm.py, 스케줄 없이 수동 실행 — 재학습 시점은 아래 "학습 데이터 끝").',
        '목표: "앞으로 N거래일 안에 종가가 X% 이상 오른 적이 있나"(예/아니오). 모델은 그 확률(raw)을 낸다.',
        '입력 피처: ' + LGBM_FEATURE_GROUPS + '. 국장·미장 피처 구성이 같다. 추천종목 v2와 달리 수급·업종은 안 쓴다.',
        '선정은 raw 확률로 하고(임계값 = 하루 몇 개가 나오도록 최근 구간에서 정한 값), 화면에 보이는 확률은 '
        '검증 구간으로 맞춘 보정값(isotonic, 최대 95%)이다 — raw 그대로는 실제 적중률과 달라서.',
        '예측 다음 단계 잡이 차트를 신호일 이후 N거래일까지 최신 pkl로 이어 그려, 실제로 올랐는지 갤러리에서 바로 확인할 수 있다.',
        '자동매매와 연결돼 있지 않다(실전 v8·모의 fire 모두 이 신호를 쓰지 않는다). 참고용 갤러리다.',
    ]
    markets = []
    for m in LGBM_MARKETS:
        d = dict(m)
        try:
            with open(os.path.join(AS, 'data', 'models', m['meta']), encoding='utf-8') as f:
                meta = json.load(f)
            d['horizon'] = meta.get('horizon')
            d['threshold_pct'] = meta.get('threshold_pct')
            d['train_from'] = meta.get('min_date')
            d['train_to'] = str(meta.get('train_max_date') or '')[:10]
            d['val_auc'] = round(float(meta['val_auc']), 3) if meta.get('val_auc') is not None else None
            d['n_features'] = len(meta.get('feature_cols') or [])
        except Exception as e:
            d['error'] = '모델 메타를 읽지 못했다: %s' % e
        try:
            with open(os.path.join(AS, 'job', m['script']), encoding='utf-8') as f:
                mm = re.search(r'^RAW_THRESHOLD\s*=\s*([0-9.]+)', f.read(), re.M)
            d['raw_threshold'] = float(mm.group(1)) if mm else None
        except Exception:
            d['raw_threshold'] = None
        markets.append(d)
    return dict(common=common, markets=markets)


# 추천종목 v2 유니버스 설명(스케줄러 탭 '추천종목 유니버스' 구역). 수치는 최신 스냅샷에서 매번 다시 센다.
UNIVERSE_MIN_ROWS = 150   # AutoSales.py/universe_snapshot.py MIN_ROWS와 같아야 한다(바꾸면 같이 고칠 것)
UNIVERSE_NOTES = [
    '추천종목 v2가 점수를 매기는 모집단이다. 10개 조건의 백분위(예: 변동성 40~80% 구간)도 이 안에서 매긴다.',
    '출발점은 2_finding(v1 관심종목 탐색, 20분마다)이 도는 국내 상장 종목 목록(DB /stocks/kor, 코스피+코스닥 약 2,670)이다. '
    '2_finding이 종목마다 오늘 캔들을 pkl에 쓰면서 universe_snapshot.json에 피처를 남긴다.',
    '스냅샷에서 빠지는 종목: pkl 이력 %d거래일 미만(신규 상장), 오늘 거래량 0(거래정지 — 거래량 0인 날을 빼고 계산해 오늘 행이 안 생긴다).'
    % UNIVERSE_MIN_ROWS,
    '유니버스 = 스냅샷의 오늘 행 중 종가 1,000원↑ 그리고 최근 20거래일 평균 거래대금(종가×거래량, 애프터마켓 포함) 30억↑.',
    '크기는 시장 거래가 활발할수록 커진다. 2년(2024-09~2026-11) 하루 평균 약 620, 많을 때(2026-05) 약 910, '
    '적을 때(2026-11) 약 470. 대부분이 거래대금 조건에서 빠진다(20일 평균 거래대금 중앙값이 몇억 원 수준).',
    '로그 "관심종목 추천(v2) 생성: 유니버스 N -> 게이트 -> 6점↑ -> 최종"의 첫 숫자가 이 크기다. '
    '게이트 = 오늘 등락 4~12% + 거래 폭발(범위·10일 최대 4배↑) 아님.',
]


def universe_overview() -> Dict:
    """최신 universe_snapshot.json으로 오늘 유니버스를 단계별로 센다. 실패하면 설명만 돌려준다."""
    import json
    out = dict(notes=UNIVERSE_NOTES, snapshot=_SNAP)
    try:
        from job.interest_stock_picks import UNIVERSE_MIN_CLOSE as min_close, UNIVERSE_MIN_AMT20 as min_amt
    except Exception:
        min_close, min_amt = 1000, 3_000_000_000
    out['min_close'], out['min_amt20'] = min_close, min_amt
    try:
        with open(_SNAP, encoding='utf-8') as f:
            snap = json.load(f)
        rows = snap.get('rows') or []
        dates = [r.get('date') for r in rows if r.get('date')]
        today = max(dates) if dates else None
        t = [r for r in rows if r.get('date') == today]
        close_ok = [r for r in t if (r.get('close') or 0) >= min_close]
        uni = [r for r in close_ok if (r.get('amt20') or 0) >= min_amt]
        out['generated_at'] = snap.get('generated_at')
        out['date'] = today
        out['steps'] = [
            dict(label='스냅샷 전체 행', n=len(rows), note='오늘 행이 없는 종목(거래정지 등)은 마지막 거래일 행이 남아 있다'),
            dict(label='오늘(%s) 행' % today, n=len(t), note='이력 %d거래일↑, 오늘 거래가 있는 종목' % UNIVERSE_MIN_ROWS),
            dict(label='종가 %s원↑' % format(min_close, ','), n=len(close_ok), note='%d종목 제외' % (len(t) - len(close_ok))),
            dict(label='20일 평균 거래대금 %d억↑ = 유니버스' % (min_amt // 100_000_000), n=len(uni),
                 note='%d종목 제외' % (len(close_ok) - len(uni))),
        ]
        bins = [(0, 5), (5, 10), (10, 30), (30, 100), (100, None)]
        amts = sorted((r.get('amt20') or 0) / 1e8 for r in t)
        out['amt_bins'] = [dict(label=('%d억↑' % lo) if hi is None else ('%d~%d억' % (lo, hi)),
                                n=sum(1 for a in amts if a >= lo and (hi is None or a < hi))) for lo, hi in bins]
        out['amt_median'] = round(amts[len(amts) // 2], 1) if amts else None
    except Exception as e:
        out['error'] = '스냅샷을 읽지 못했다: %s' % e
    return out


def pkl_overview(sample_code: str = '005930') -> Dict:
    """pkl 폴더 요약 + 표본 1종목의 실제 칸·마지막 3행. 전 종목을 읽지 않는다(화면 요청마다 도는 값)."""
    import pandas as pd
    info = dict(columns=PKL_COLUMNS, notes=PKL_NOTES, dir=PKL_KR, dir_us=PKL_US)
    try:
        names = [n for n in os.listdir(PKL_KR) if n.endswith('.pkl')]
        info['file_count'] = len(names)
        info['file_count_us'] = len([n for n in os.listdir(PKL_US) if n.endswith('.pkl')])
    except OSError:
        pass
    p = os.path.join(PKL_KR, sample_code + '.pkl')
    try:
        df = pd.read_pickle(p)
        df = df[~df.index.duplicated(keep='last')].sort_index()
        tail = df.tail(3).copy()
        if '종가' in tail and '정규장종가비율' in tail:
            tail['(계산) 정규장종가'] = (tail['종가'] * tail['정규장종가비율'].fillna(1.0)).round(0)
        info['sample'] = dict(
            code=sample_code, rows=len(df),
            first=str(df.index[0])[:10], last=str(df.index[-1])[:10],
            mtime=datetime.datetime.fromtimestamp(os.path.getmtime(p)).strftime('%Y-%m-%d %H:%M:%S'),
            columns=[str(c) for c in tail.columns],
            tail=[dict(date=str(i)[:10], values=[None if pd.isna(v) else round(float(v), 4) for v in r])
                  for i, r in zip(tail.index, tail.values)],
        )
    except Exception as e:
        info['sample_error'] = str(e)
    return info
