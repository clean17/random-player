import os
import subprocess
import signal
import threading
import time
import logging
from collections import deque

try:
    import win32api
    import win32con
    import win32job
    _HAS_WIN32JOB = True
except ImportError:
    _HAS_WIN32JOB = False

_active_processes = set()
_active_processes_lock = threading.Lock()

_job = None
_job_lock = threading.Lock()

_batch_logger_lock = threading.Lock()

_BATCH_LOG_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'logs', 'job')


def _get_batch_logger() -> 'logging.Logger':
    """_run_subprocess 로 도는 배치 잡(엑셀 갱신 등)의 시작/성공/실패를 파일로 남긴다.

    2026-09-09: 이 헬퍼가 생기기 전엔 print()만 해서 서버 콘솔이 안 보이면(백그라운드
    실행) 어떤 잡이 언제 성공/실패했는지 사후에 확인할 방법이 없었다 — 187660(현대ADM->
    페니트리움바이오) 종목명이 몇 달째 안 바뀌었는데도 주간 엑셀 갱신(update_stocks_daily)
    잡이 실제로 도는지 로그로 확인이 안 됐던 사고 참고. kiwoom_api.get_trading_logger()와
    동일한 idempotent 파일 로거 패턴(logger.handlers 비었을 때만 부착)을 따른다.
    """
    log = logging.getLogger('batch_subprocess')
    if log.handlers:
        return log
    # 2026-10-11: 서버 기동 직후 여러 잡이 동시에 처음 호출하면 두 스레드가 모두 위 검사를 통과해 파일 핸들러가
    # 2개 붙을 수 있다 — 10/05·10/10·10/11 로그의 모든 줄이 같은 시각(ms)으로 두 번씩 기록된 원인으로 추정. 잠금 안에서 다시 확인한다.
    with _batch_logger_lock:
        if log.handlers:
            return log
        return _init_batch_logger(log)


def _init_batch_logger(log):
    os.makedirs(_BATCH_LOG_DIR, exist_ok=True)
    log.setLevel(logging.INFO)
    log.propagate = False  # 앱 root/waitress 로거로 전파 안 함(logs/app 쪽 중복 기록 방지)
    formatter = logging.Formatter('%(asctime)s [%(levelname)s] %(message)s')
    from concurrent_log_handler import ConcurrentTimedRotatingFileHandler
    file_handler = ConcurrentTimedRotatingFileHandler(
        os.path.join(_BATCH_LOG_DIR, 'batch_subprocess.log'),
        when='midnight', backupCount=90, encoding='utf-8'
    )
    file_handler.setFormatter(formatter)
    log.addHandler(file_handler)
    return log


def _get_job():
    """서버 프로세스 전용 Windows Job Object.
    kill_all_active_processes()는 서버가 SIGINT/SIGTERM으로 "정상 종료 절차"를 탈 때만
    호출된다 — 그런데 콘솔 창을 그냥 X로 닫거나 작업관리자로 강제 종료하면 그 절차 자체가
    안 불려서 자식(1_/2_/5_ 등)이 고아로 남는 사고가 반복됐다(2026-08-10, 서버 재시작 후에도
    069620.pkl 교체 실패가 재발). JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE를 건 Job에 자식을
    묶어두면, 이 핸들을 쥔 서버 프로세스가 '어떤 방식으로든' 죽는 순간 OS가 핸들을 정리하며
    이 Job에 속한 자식을 전부 강제 종료한다 — Python 코드 경로를 하나도 안 타도 되는,
    유일하게 100% 신뢰 가능한 방법."""
    global _job
    with _job_lock:
        if _job is None:
            _job = win32job.CreateJobObject(None, "")
            info = win32job.QueryInformationJobObject(_job, win32job.JobObjectExtendedLimitInformation)
            info['BasicLimitInformation']['LimitFlags'] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            win32job.SetInformationJobObject(_job, win32job.JobObjectExtendedLimitInformation, info)
        return _job


def _assign_to_job(pid):
    if not _HAS_WIN32JOB:
        return
    try:
        handle = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, pid)
        win32job.AssignProcessToJobObject(_get_job(), handle)
    except Exception as e:
        print(f"⚠️ Job Object 등록 실패(PID {pid}): {e}")


# 서브프로세스 실행 공용 헬퍼. 예전엔 아래 로직이 함수마다(12곳) 복붙되어 있었는데,
# 어디에도 등록되지 않은 채라 서버가 재시작(특히 os._exit)되면 그 시점에 실행 중이던
# 자식이 고아로 남아 무한정 실행됐다. 예: 2026-08-10 기준 7/28~8/7 사이 시작된
# 1_/2_/5_ 스크립트가 죽지 않고 계속 쌓여, 새로 스케줄된 정상 실행과 같은 pickle
# 파일에 동시에 쓰면서 "파일 교체 실패(WinError 5)"가 스케줄을 고쳐도 재발했다.
# _active_processes에 등록해두면 kill_all_active_processes()가 서버 종료 시 이걸 정리하고,
# Job Object에도 등록해 서버가 비정상 종료돼도 OS가 정리한다(이중 안전장치).
def _run_subprocess(argv, cwd=None):
    log = _get_batch_logger()
    # 2026-11-29: 라벨 = 스크립트 경로 + 뒤 인자. 예전엔 argv[-1]만 찍어서 인자가 붙는 잡은 '--mock'·'kr'·종목코드처럼
    # 무엇이 돌았는지 알 수 없었다. 스케줄러 탭(job/scheduler_catalog.last_runs)이 이 라벨로 최근 실행을 찾는다.
    _si = next((i for i, a in enumerate(argv or []) if str(a).lower().endswith(('.py', '.bat'))), None)
    script_label = (' '.join(str(a) for a in argv[_si:]) if _si is not None
                    else (argv[-1] if argv else str(argv)))
    log.info(f'시작: {script_label}')
    tail = deque(maxlen=50)
    line_count = 0

    process = subprocess.Popen(
        argv,
        cwd=cwd,                               # 자식 프로세스의 현재 작업 디렉토리(working directory) 를 지정
        stdout=subprocess.PIPE,                # 주석하면 자식 프로세스의 출력이 파이프로 캡처되지 않고 기본 출력 스트림으로 흘러간다
        stderr=subprocess.STDOUT,              # stderr도 stdout으로 합치기(편함)
        # 입력은 막는다(EOF). 안 막으면 서버 콘솔을 물려받아, 배치 파일 끝의 pause 가 키 입력을 기다리며 영영 멈췄다
        # (2026-10-11 확인: 10시 renew_chickchick_cert.bat 이 매일 다음 재시작까지 23시간 넘게 io 스레드를 붙잡음).
        stdin=subprocess.DEVNULL,
        text=True,                             # stdout에서 읽히는 값이 bytes가 아니라 str(문자열)로
        encoding="utf-8",                      # 부모도 UTF-8로 읽기
        errors="replace",                      # ignore 대신 replace 추천(문제 보이게)
        bufsize=1,
        creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,  # Windows에서 종료 제어용
    )
    _assign_to_job(process.pid)

    with _active_processes_lock:
        _active_processes.add(process)

    try:
        # 출력이 안 나와도 멈춘 것처럼 보이지 않게 poll 방식, 출력이 없는 구간에서 "멈춘 것처럼 보이는 문제" 예방하려면 추천(안정성 ↑)
        while True:
            line = process.stdout.readline()
            if line:
                print(line, end="")
                tail.append(line)
                line_count += 1
            elif process.poll() is not None:
                break
            else:
                time.sleep(0.05)

    except KeyboardInterrupt:  # "서버/스케줄러에서 돌리고 Ctrl+C로 끌 수 있다"면 잡는 게 맞음
        # Ctrl+C 받으면 자식도 같이 종료 시도
        try:
            process.send_signal(signal.CTRL_BREAK_EVENT)
            process.wait(timeout=5)
        except Exception:
            process.kill()
            process.wait()
        raise
    finally:
        process.wait()
        with _active_processes_lock:
            _active_processes.discard(process)

    if process.returncode != 0:
        print("returncode =", process.returncode)
        log.error(f'실패: {script_label} returncode={process.returncode} '
                  f'(총 {line_count}줄, 마지막 {len(tail)}줄)\n' + ''.join(tail))
    else:
        log.info(f'완료: {script_label} returncode=0 (총 {line_count}줄 출력)')

    return process


# 서버 종료 시(cleanup()에서 호출) 아직 살아있는 자식을 강제 종료한다.
# taskkill /T로 트리 전체를 죽여 자식의 자식(예: cmd /c 로 띈 경우)까지 정리한다.
def kill_all_active_processes():
    with _active_processes_lock:
        procs = list(_active_processes)

    for process in procs:
        if process.poll() is not None:
            continue
        try:
            print(f"🧹 자식 프로세스 강제 종료: PID {process.pid}")
            if os.name == 'nt':
                subprocess.call(['taskkill', '/F', '/T', '/PID', str(process.pid)])
            else:
                process.kill()
                process.wait()
        except Exception as e:
            print(f"⚠️ 자식 프로세스 종료 실패: PID {process.pid} {e}")


# ─────────────────────────────────────────────────────────────────────────────
# 서버 기동 시 1회 호출. 이전 세대가 남긴 고아 multiprocessing 워커를 정리한다.
#
# 왜 필요한가 —
#   AutoSales.py 쪽 배치(4_find_low_point_v2.py:600, 5_generate_interest_stocks_graph.py:213)는
#   ProcessPoolExecutor로 워커를 8~10개 띄운다. 서버가 정상 종료 절차를 못 타면
#   (예: Ctrl+Break — utils.common.register_shutdown_handlers 참고, 콘솔 X, 작업관리자 강제 종료)
#   kill_all_active_processes()가 안 불리고, 이때 Job Object 안전장치도 이 워커들까진 못 막는다.
#   venv\Scripts\python.exe 가 Store 파이썬을 자식으로 다시 띄우는 구조라, Job에 등록되는 건
#   스텁뿐이고 실제 인터프리터와 그 워커는 Job 밖이기 때문이다.
#   (2026-08-30 실측: IsProcessInJob(실제 인터프리터, 우리Job) = False)
#
#   게다가 이 워커들은 스스로 죽지도 않는다. 원래 부모가 죽으면 작업 큐 파이프에서 EOF를 받고
#   종료해야 하는데, 워커끼리 그 파이프의 쓰기 핸들을 서로 상속받고 있어서 하나라도 살아있는 한
#   아무도 EOF를 보지 못한다. 실제로 5일간 23개가 쌓여 CPU를 105분 갉아먹었다.
#
# 판정 근거 —
#   Windows는 부모가 죽어도 자식을 재부모화하지 않는다(Unix의 init 인계가 없다).
#   ParentProcessId 필드는 죽은 PID를 그대로 가리키는 허상이 되고, 그 PID는 나중에 다른
#   프로세스에 재사용될 수 있다. 그래서 OS의 PPID를 믿지 않고,
#     (1) 명령줄에 multiprocessing이 직접 박아둔 parent_pid=NNNN 를 1차 근거로 삼고
#     (2) 그 PID가 없거나, 살아있어도 워커보다 나중에 생성됐으면(=PID 재사용) 고아로 본다
#     (3) 우리 프로젝트 venv 로 실행된 것만 대상으로 한다 (남의 프로세스를 죽이지 않기 위해)
#     (4) min_age_sec 보다 어린 워커는 건너뛴다 (지금 막 뜨는 정상 풀과의 경합 방지)
# ─────────────────────────────────────────────────────────────────────────────
_MP_WORKER_VENVS = (
    r"c:\my-project\autosales.py\venv",
    r"c:\my-project\random-player\venv",
)


def sweep_orphan_mp_workers(min_age_sec=120, dry_run=False):
    try:
        import psutil
    except ImportError:
        print("⚠️ psutil 없음 — 고아 워커 청소를 건너뛴다")
        return []

    import re
    now = time.time()
    killed = []

    for proc in psutil.process_iter(['pid', 'name', 'cmdline', 'create_time']):
        try:
            info = proc.info
            if not (info['name'] or '').lower().startswith('python'):
                continue

            cmdline = ' '.join(info['cmdline'] or ())
            # multiprocessing spawn 워커만
            if 'spawn_main' not in cmdline or '--multiprocessing-fork' not in cmdline:
                continue
            # 우리 프로젝트 venv 로 뜬 것만
            if not any(v in cmdline.lower() for v in _MP_WORKER_VENVS):
                continue
            # 갓 뜬 워커는 건드리지 않는다
            age = now - info['create_time']
            if age < min_age_sec:
                continue

            m = re.search(r'parent_pid=(\d+)', cmdline)
            if not m:
                continue
            parent_pid = int(m.group(1))

            # 부모가 살아있고, 워커보다 먼저 생성됐다면 정상 — 건너뛴다.
            # (부모가 워커보다 나중에 생성됐다면 PID가 재사용된 것이므로 고아로 본다)
            try:
                parent = psutil.Process(parent_pid)
                if parent.create_time() <= info['create_time']:
                    continue
                reason = f"부모 PID {parent_pid} 는 PID 재사용된 다른 프로세스"
            except psutil.NoSuchProcess:
                reason = f"부모 PID {parent_pid} 없음"

            hours = age / 3600
            if dry_run:
                print(f"   [DRY-RUN] 고아 워커 PID {info['pid']} ({hours:.1f}시간 방치) — {reason}")
            else:
                print(f"🧹 고아 워커 정리: PID {info['pid']} ({hours:.1f}시간 방치) — {reason}")
                proc.kill()
            killed.append(info['pid'])

        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        except Exception as e:
            print(f"⚠️ 고아 워커 검사 중 예외 (PID {info.get('pid')}): {e}")

    if killed:
        verb = "발견" if dry_run else "정리"
        print(f"🧹 고아 multiprocessing 워커 {len(killed)}개 {verb}")
    return killed


def _reload_kiwoom_tokens_into_memory():
    """갱신 subprocess가 .env에 쓴 새 토큰을 이 프로세스 메모리에도 반영한다(2026-10-06).
    subprocess는 .env만 고쳐서, 안 하면 서버가 어제 토큰을 들고 있다가 09:00 첫 호출이 401로 막힌다.
    실패해도 갱신 자체는 끝난 상태라(.env 저장됨) 예외를 삼키고, 401 재발급 경로가 안전장치로 남는다."""
    log = _get_batch_logger()
    try:
        from auto_trading.kiwoom_api import reload_tokens_from_env_file
        log.info(f'키움 토큰 메모리 재로딩: {reload_tokens_from_env_file()}')
    except Exception as e:
        log.error(f'키움 토큰 메모리 재로딩 실패(401 재발급 경로로 폴백): {e}')


def renew_kiwoom_token_job():
    print('    ############################### renew_kiwoom_token ###############################')
    venv_python = r"C:\my-project\random-player\venv\Scripts\python.exe"
    py_script = r"C:\my-project\random-player\auto_trading\renew_kiwoom_token.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\random-player")
    _reload_kiwoom_tokens_into_memory()


def renew_kiwoom_mock_token_job():
    # 실전 토큰(위 renew_kiwoom_token_job)은 매일 07:00에 선제 갱신되는데, 모의투자 토큰은
    # 예정된 갱신이 없어서 kiwoom_api._call()의 401 재시도 로직에만 기대고 있었다(2026-08-12,
    # 실계좌 토큰 07:00:06 발급 후 모의투자 토큰이 08:00:47에 예정 없이 재발급된 것으로 확인 —
    # 이전 모의 토큰이 만료된 시점에 트레일링 30초 잡이 401을 맞고 그제서야 반응형으로 갱신됨).
    # 그 반응형 경로는 그대로 두고(장애 시 자동 복구 안전장치), 매일 아침 선제 갱신도 추가한다.
    print('    ############################### renew_kiwoom_mock_token ###############################')
    venv_python = r"C:\my-project\random-player\venv\Scripts\python.exe"
    py_script = r"C:\my-project\random-player\auto_trading\renew_kiwoom_token.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script, "--mock"], cwd=r"C:\my-project\random-player")
    _reload_kiwoom_tokens_into_memory()


def run_crawl_ai_image():
    print('    ############################### run_crawl_ai_image ###############################')
    venv_python = r"C:\my-project\random-player\venv\Scripts\python.exe"
    py_script = r"C:\my-project\random-player\job\scrap\scrap_ai_by_playwright_async.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\random-player")


def run_crawl_ig_image():
    print('    ############################### run_crawl_gm_image ###############################')
    venv_python = r"C:\my-project\random-player\venv\Scripts\python.exe"
    py_script = r"C:\my-project\random-player\job\scrap\scrap_gm_playwrigit.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\random-player")


'''
cd /d C:\my-project\AutoSales.py
venv\Scripts\activate
python multi_kor_stocks.py
'''
def predict_stock_graph(stock):
    print(f'    ############################### predict_stock_graph : {stock} ###############################')
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    if stock == 'kospi':
        py_script = r"C:\my-project\AutoSales.py\job\multi_kor_stocks.py"
    if stock == 'nasdaq':
        py_script = r"C:\my-project\AutoSales.py\job\new_nasdaq_multi.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


# 전 종목 공용 LightGBM 예측(job/train_global_lgbm.py로 미리 학습된 모델) — 위 predict_stock_graph
# (구버전 multi_kor_stocks.py/new_nasdaq_multi.py)와는 별개 트랙. 결과는 F:\lgbm_stocks\<YYYYMMDD>\
# <kr|us>\ 에 저장되고 /image/lgbm-stocks/<kr|us> 로 조회한다(app/image.py 참고).
def predict_kr_stocks_lgbm():
    # print('    ############################### predict_kr_stocks_lgbm ###############################')
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\multi_kor_stocks_lgbm.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


def predict_us_stocks_lgbm():
    # print('    ############################### predict_us_stocks_lgbm ###############################')
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\multi_us_stocks_lgbm.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


def collect_investor_flow():
    """국장 투자자별 수급(외국인/기관/개인 순매수)을 매일 이어붙인다.

    왜 매일 돌려야 하나 — 과거 백필이 불가능하다(2026-09-19 확인).
      * KRX(pykrx) 투자자별 거래실적 API: HTTP 400 "LOGOUT"으로 죽었다(펀더멘털 API와 동일).
      * 네이버 데스크톱 frgn 페이지: JS 렌더링으로 바뀌어 HTML 파싱 불가.
      * 네이버 모바일 API: 살아있으나 page=1·pageSize<=50 — 최근 50거래일만 받을 수 있다.
    즉 오늘 안 모으면 그날 데이터는 영구히 사라진다. 자세한 내용은 AutoSales.py 쪽
    job/12_collect_investor_flow.py docstring과 KR_SELECTION_ROADMAP.md 참고.

    --page-size 20: 매일 돌리므로 4주치면 충분하다(네트워크 부담 감소).
    --overwrite: 같은 날짜를 다시 받으면 새 값으로 갱신한다. 장 마감 직후 값이 잠정치일
    수 있어 다음 날 확정치로 정정되게 하려는 것이다. 소스가 날짜별 실측값이라 2026-09-05
    PER/PBR 사고(현재 스냅샷을 과거 전체에 방송)와는 성격이 다르고, API가 최근 50일만
    돌려주므로 덮어쓰기 범위도 그 안으로 제한된다.
    """
    # print('    ############################### collect_investor_flow ###############################')
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\12_collect_investor_flow.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script,
                     "--page-size", "20", "--overwrite"],
                    cwd=r"C:\my-project\AutoSales.py")


def refresh_kr_lgbm_gallery():
    """국장 LGBM 갤러리 차트를 신호일 이후까지 이어 그린다(파일 대체)."""
    # print('    ############################### refresh_kr_lgbm_gallery ###############################')
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\refresh_lgbm_gallery.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script, "--market", "kr"],
                    cwd=r"C:\my-project\AutoSales.py")


def refresh_us_lgbm_gallery():
    """미장 LGBM 갤러리 차트를 신호일 이후까지 이어 그린다(파일 대체)."""
    # print('    ############################### refresh_us_lgbm_gallery ###############################')
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\refresh_lgbm_gallery.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script, "--market", "us"],
                    cwd=r"C:\my-project\AutoSales.py")


# ── 오늘 기준가 파일 (AutoSales 등락률 계산용, 2026-11-17) ─────────────────────────────────
# AutoSales의 utils.update_today_ohlcv_from_amount()가 오늘 등락률을 '토스 일봉 종가 / 기준가'로
# 계산하는데, 토스 공식 API엔 기준가가 없어 pkl 직전 종가로 대신했다. 그런데 2026-09-14 KRX
# 애프터마켓(16:00~20:00) 신설 뒤 일봉 종가는 20:00 마지막 체결가라 다음 날 기준가(정규장 종가)와
# 매일 어긋난다 — 036710 2026-11-11: 실제 +29.82%(상한가)가 +32.37%로, 005930 2026-11-17: 실제
# -1.68%가 -0.62%로 계산됐다. AutoSales는 키움을 안 쓰므로 여기서 키움 ka10095로 전 종목 기준가를
# 하루 한 번 받아 파일로 넘긴다(100종목/회 -> 약 29회). 형식은 AutoSales utils._load_kr_base_prices()와 맞출 것.
KR_BASE_PRICE_PATH = r"C:\my-project\AutoSales.py\data\kr_base_price.json"
_KR_PICKLE_DIR = r"C:\my-project\AutoSales.py\data\pickle"
_KR_BASE_PRICE_MIN_COVERAGE = 0.5   # 이 비율 미만만 받아지면 저장하지 않고 다음 실행에서 다시 받는다
_kr_base_price_lock = threading.Lock()


def ensure_kr_base_prices() -> None:
    """오늘(KRX 영업일, 09:00 이후) 기준가 파일이 없으면 받아서 원자적으로 쓴다. 이미 오늘 것이면 바로 리턴.

    09:00 전엔 키움 기준가가 전날 값일 수 있어 받지 않는다(그 시간 AutoSales는 pkl 폴백 그대로).
    실패해도 예외를 올리지 않는다 — 뒤의 AutoSales 스크립트는 파일이 없으면 기존 폴백으로 돈다."""
    import re
    import json
    import datetime as _dt
    log = _get_batch_logger()
    try:
        from auto_trading.kiwoom_api import is_krx_business_day, get_base_prices
        now = _dt.datetime.now()
        if not is_krx_business_day(now.date()) or now.time() < _dt.time(9, 0):
            return
        today = now.strftime('%Y%m%d')
        with _kr_base_price_lock:
            try:
                with open(KR_BASE_PRICE_PATH, 'r', encoding='utf-8') as f:
                    if json.load(f).get('date') == today:
                        return
            except (OSError, ValueError):
                pass
            codes = sorted(n[:-4] for n in os.listdir(_KR_PICKLE_DIR)
                           if re.fullmatch(r'[0-9][0-9A-Z]{5}\.pkl', n))
            started = time.perf_counter()
            base = get_base_prices(codes)
            if len(base) < len(codes) * _KR_BASE_PRICE_MIN_COVERAGE:
                log.error(f'kr_base_price: 기준가 {len(base)}/{len(codes)}종목만 받아져 저장 안 함(다음 실행에서 재시도)')
                return
            tmp = KR_BASE_PRICE_PATH + '.tmp'
            with open(tmp, 'w', encoding='utf-8') as f:
                json.dump({'date': today, 'fetched_at': now.isoformat(timespec='seconds'), 'base': base}, f)
            os.replace(tmp, KR_BASE_PRICE_PATH)
            log.info(f'kr_base_price: 오늘({today}) 기준가 {len(base)}/{len(codes)}종목 저장 '
                     f'({time.perf_counter() - started:.1f}초) -> {KR_BASE_PRICE_PATH}')
    except Exception as e:
        log.error(f'kr_base_price: 기준가 파일 생성 실패(AutoSales는 pkl 직전 종가 폴백): {e}')


def update_interest_stocks():
    ensure_kr_base_prices()
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\1_periodically_update_today_interest_stocks.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


def find_stocks():
    ensure_kr_base_prices()
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\2_finding_stocks_with_increased_volume.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


# 신호 재설계 병행검증(target='interest_v2') — find_stocks(기존 2_)와 완전히 분리된 트랙.
# 기존 화면/자동매수는 target='interest'만 보므로 이 결과는 실거래에 영향을 주지 않는다.
def find_stocks_advanced():
    ensure_kr_base_prices()
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\2_finding_stocks_advanced.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


# find_stocks_advanced(v2)의 상대강도 밴드·신고가근접 컷을 분기마다 재보정
# (config/v2_filter_params.json 갱신). 2026-09-02, 시장 분위기가 바뀌면 값이 낡을 수
# 있다는 원본 스크립트 경고에 대응 — pkl 재분석이라 몇 분 걸리므로 새벽에 돌린다.
def recalibrate_v2_filters():
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\recalibrate_v2_filters.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


# 2_finding_stocks_with_increased_volume(v1)의 변동성 필터(ATR14_norm/오늘 고저폭) 컷을
# 분기마다 재보정 (config/v1_filter_params.json 갱신). 2026-09-03, recalibrate_v2_filters와
# 동일한 이유 — 시장 변동성 국면이 바뀌면 중앙값 컷이 낡을 수 있다.
def recalibrate_v1_filters():
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\recalibrate_v1_filters.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


def find_low_stocks():
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\4_find_low_point.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


def find_low_stocks_v2():
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\4_find_low_point_v2.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


def find_low_stocks_v3():
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\4_find_low_point_v3.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


def find_low_stocks_us():
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\4-1_find_low_point_us.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


def update_stocks_daily():
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    # py_script = r"C:\my-project\AutoSales.py\job\update_kor_stocks_periodically.py"   # pykrx는 더이상 종목 리스트를 가져올 수 없음
    py_script = r"C:\my-project\AutoSales.py\job\update_kor_stocks_by_xls.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


def update_stock_data_daily():
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\10_update_stock_data.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


def update_summary_stock_graph_daily():
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\5_generate_interest_stocks_graph.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


# 전체 종목 데이터 파일(pkl)을 갱신
def fetch_stock_data():
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\0_periodically_fetch_stock_data.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")

def fetch_us_stock_data():
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\0-1_periodically_fetch_stock_data_us.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")


def fetch_held_stock_data_priority():
    """실계좌+모의계좌 보유 종목만 09:01에 우선 pkl 갱신 (2026-09-18 033640 사고 대응).

    정기 전체 갱신(fetch_stock_data, 09~15시 :10/:30/:50)이 돌기 전인 09:00~09:10 구간엔
    보유 종목 pkl에 아직 '오늘' 행이 없다 — 이 틈에 kt00018의 pred_close_pric 결함으로
    app/stock.py의 등락률 계산이 pkl 폴백(_day_change_rate_from_pkl)을 타면, 마지막 두 행이
    '어제 vs 그제'가 되어 실제로는 0%인데 전날치 등락률이 그대로 노출된다. 보유 종목만
    먼저 갱신해서 그 틈을 없앤다. 보유 종목이 없으면(계좌 조회 실패 포함) 아무것도 안 한다."""
    from auto_trading.kiwoom_api import get_account_credentials, get_holdings

    codes = set()
    for env in ('real', 'mock'):
        try:
            acnt_no, acnt_pwd = get_account_credentials(env)
            if acnt_no and acnt_pwd:
                codes.update(h['stk_cd'] for h in get_holdings(acnt_no, acnt_pwd, env))
        except Exception as e:
            _get_batch_logger().error(f'fetch_held_stock_data_priority: {env} 계좌 조회 실패: {e}')

    if not codes:
        return

    ensure_kr_base_prices()
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\0-2_priority_fetch_held_stock_data.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script, *sorted(codes)],
                     cwd=r"C:\my-project\AutoSales.py")


# 국장 공식 등락률·정규장 OHLCV 자동 갱신 (2026-11-29). 자세한 건 job/backfill_kr_official_close.py docstring(분봉 방식).
# pkl 일봉은 9/14부터 09:00~20:00 통합값이라, 키움 30분봉으로 그날 정규장(09:00~15:59) 값과 기준가를 구해
# pkl '등락률'·'정규장X비율'을 쓴다. 20:40 = 애프터마켓(~20:00) 봉이 다 나오고, 2_finding(마지막 20:15 시작)이
# 그날 행의 등락률을 20:25쯤까지 다시 쓴 뒤.
KR_OFFICIAL_CLOSE_SCRIPT = r"C:\my-project\random-player\job\backfill_kr_official_close.py"


def update_kr_regular_session():
    from auto_trading.kiwoom_api import is_krx_business_day
    import datetime as _dt
    if not is_krx_business_day():
        return
    today = _dt.date.today().isoformat()
    venv_python = r"C:\my-project\random-player\venv\Scripts\python.exe"
    _run_subprocess([venv_python, "-u", "-X", "utf8", KR_OFFICIAL_CLOSE_SCRIPT,
                     "--minute-fetch", "--today", "--minute-apply", "--since", today],
                    cwd=r"C:\my-project\random-player")


# 미장 pkl 주 1회 전체 갱신(1500일). 국장 update_stock_data_daily에 대응하는 미국판 —
# 지금까지 미장엔 전체 갱신이 없어 최근 5일 병합만 반복됐고, 그 결과 가격 오염이
# 미장 65% vs 국장 1.9%로 벌어졌다(2026-09-09 점검).
def update_stock_data_us_weekly():
    venv_python = r"C:\my-project\AutoSales.py\venv\Scripts\python.exe"
    py_script = r"C:\my-project\AutoSales.py\job\10-1_update_stock_data_us.py"
    _run_subprocess([venv_python, "-u", "-X", "utf8", py_script], cwd=r"C:\my-project\AutoSales.py")



def generate_fullchain_pem_daily():
    print('    ############################### generate_fullchain_pem_daily ###############################')
    _run_subprocess(["cmd", "/c", r"C:\nginx\nginx-1.26.2\ssl\renew_chickchick_cert.bat"])
    _run_subprocess(["cmd", "/c", r"C:\nginx\nginx-1.26.2\ssl\make_fullchain.bat"])


def run_kiwoom_trailing_stop():
    # is_market_open()이 아니라 전용 게이트(15:19 종료) — fire 자동매수(15:19 시작)와
    # is_market_open()을 공유하면 fire가 트리거되는 순간 이미 막혀버린다.
    from auto_trading.kiwoom_trailing_stop import run_cycle, is_trailing_window_open, _log
    if not is_trailing_window_open():
        return
    try:
        run_cycle()
    except Exception as e:
        _log.error(f'run_kiwoom_trailing_stop 실패: {e}')


def refresh_krx_holidays_job():
    """KASI 특일 정보 API로 KRX 휴장일 캘린더 갱신 (2026-09-24 추가). 주 1회면 충분 —
    실패해도 kiwoom_api.KRX_HOLIDAYS는 기존 캐시/하드코딩 폴백을 그대로 유지한다."""
    from auto_trading.kiwoom_api import refresh_krx_holidays
    from auto_trading.kiwoom_trailing_stop import _log
    try:
        ok = refresh_krx_holidays()
        _log.info('KRX 휴장일 캘린더 갱신 %s', '성공' if ok else '실패(기존 값 유지)')
    except Exception as e:
        _log.error(f'refresh_krx_holidays_job 실패: {e}')


def log_kiwoom_account_summary():
    from auto_trading.kiwoom_trailing_stop import log_account_summary, is_market_open, _log
    if not is_market_open():
        return
    try:
        log_account_summary()
    except Exception as e:
        _log.error(f'log_kiwoom_account_summary 실패: {e}')


def reconcile_kiwoom_fills():
    """당일 거래이력에 실제 체결 데이터(체결가/체결수량/수수료/세금/슬리피지)를 채워넣는다.
    ka10076이 '당일분'만 주므로 반드시 같은 날 장 마감 후에 돌려야 한다.
    is_market_open() 체크를 하지 않는다 — 조회 전용이고, 장 마감 후에 도는 것이 목적이다.
    ⚠️ 2026-09-24: 다만 휴장일(공휴일)엔 '당일분'이 원천적으로 있을 수 없으므로
    is_krx_business_day()로만 걸러 헛조회를 막는다 — 시간대 체크(장중/마감후)는 그대로 안 함.
    장중 15분 간격 잡 전용 — finalize 안 함(그날 아직 안 끝났으니 '확정 미체결' 판단은
    reconcile_kiwoom_fills_final()의 몫)."""
    from auto_trading.kiwoom_api import is_krx_business_day
    from auto_trading.kiwoom_trailing_stop import reconcile_fills, _log
    if not is_krx_business_day():
        return
    try:
        reconcile_fills()
    except Exception as e:
        _log.error(f'reconcile_kiwoom_fills 실패: {e}')


def reconcile_kiwoom_fills_final():
    """그날의 마지막 정산(20:10 전용). 2026-09-08 069540 사고로 추가 — 이 시점까지도
    ka10076 체결내역에서 못 찾은 매수는 '아직 체결 안 들어옴'이 아니라 '끝내 체결 안 됨'
    (상한가 등)으로 보고 거래이력/보유상태를 되돌린다. 자세한 배경은
    auto_trading/kiwoom_trailing_stop.py의 reconcile_fills/_reverse_unfilled_buys 참고.
    ⚠️ 2026-09-24: 휴장일엔 '당일분' 체결이 있을 수 없어 되돌릴 것도 없으므로
    is_krx_business_day()로 건너뛴다(게이트 덕에 애초에 오늘 새 주문 자체가 없었을 것)."""
    from auto_trading.kiwoom_api import is_krx_business_day
    from auto_trading.kiwoom_trailing_stop import reconcile_fills, _log
    if not is_krx_business_day():
        return
    try:
        reconcile_fills(finalize=True)
    except Exception as e:
        _log.error(f'reconcile_kiwoom_fills_final 실패: {e}')


def clear_reserved_stocks_daily():
    """평일 20:00 — 자동매수 대상(reserved) 체크 전부 해제 (2026-11-14 사용자 요청).
    체크는 '그날 15:21 매수용'이라 다음 날까지 남으면 의도치 않게 다시 사게 된다."""
    from auto_trading.kiwoom_trailing_stop import _log
    try:
        from app.repository.stocks.stocks import clear_all_reserved_stocks
        n = clear_all_reserved_stocks()
        _log.info(f'[reserved] 20:00 자동매수 대상 체크 일괄 해제 {n}건')
    except Exception as e:
        _log.error(f'clear_reserved_stocks_daily 실패: {e}')


# ── 거래대금 낮은 즐겨찾기 자동 해제 (2026-12-02 사용자 요청) ───────────────────────────
FAV_CLEAN_TODAY_MAX = 1_000_000_000      # 오늘 거래대금 10억 이하 AND
FAV_CLEAN_AVG5_MAX = 2_000_000_000       # 직전 5거래일 평균 거래대금 20억 이하 -> 즐겨찾기 해제
FAV_CLEAN_PKL_DIR = r"C:\my-project\AutoSales.py\data\pickle"


def log_favorite_cleanup_config():
    from auto_trading.kiwoom_trailing_stop import _log
    _log.info(f'[즐겨찾기 정리] 평일 21:00 — 오늘 거래대금 {FAV_CLEAN_TODAY_MAX // 100_000_000}억 이하 AND '
              f'직전 5거래일 평균 {FAV_CLEAN_AVG5_MAX // 100_000_000}억 이하면 즐겨찾기 해제 (거래대금=종가×거래량, pkl 기준)')


def cleanup_low_volume_favorites():
    """평일 21:00 — 즐겨찾기 중 오늘 거래대금 10억 이하이고 직전 5거래일 평균 20억 이하인 종목을 해제한다.
    거래대금 = 종가×거래량(애프터마켓 포함, 추천종목 v2 amt20과 같은 정의). 21:00엔 20:40 공식값 반영이 끝난 뒤다.
    pkl에 오늘 행이 없거나(휴장·거래정지·수집 실패) 이력이 6거래일 미만이면 판단 근거가 없어 건너뛴다(해제 안 함)."""
    import datetime as _dt
    import pandas as pd
    from auto_trading.kiwoom_trailing_stop import _log
    try:
        from auto_trading.kiwoom_api import is_krx_business_day
        today = _dt.date.today()
        if not is_krx_business_day(today):
            return
        from app.repository.stocks.stocks import get_all_favorite_stock_codes, clear_favorite_stocks_by_codes
        codes = sorted(get_all_favorite_stock_codes())
        remove, skipped = [], []
        for code in codes:
            try:
                df = pd.read_pickle(os.path.join(FAV_CLEAN_PKL_DIR, f'{code}.pkl'))
                df = df[~df.index.duplicated(keep='last')].sort_index()
                if len(df) < 6 or df.index[-1].date() != today:
                    skipped.append(code)
                    continue
                amt = (df['종가'] * df['거래량']).astype(float)
                t_amt, avg5 = float(amt.iloc[-1]), float(amt.iloc[-6:-1].mean())
                if pd.isna(t_amt) or pd.isna(avg5):
                    skipped.append(code)
                    continue
                if t_amt <= FAV_CLEAN_TODAY_MAX and avg5 <= FAV_CLEAN_AVG5_MAX:
                    remove.append((code, t_amt, avg5))
            except Exception:
                skipped.append(code)
        n = clear_favorite_stocks_by_codes([c for c, _, _ in remove])
        detail = ', '.join(f'{c}(오늘 {t / 1e8:.1f}억/5일 {a / 1e8:.1f}억)' for c, t, a in remove)
        _log.info(f'[즐겨찾기 정리] 대상 {len(codes)}종목 중 {n}건 해제, 판단 불가(오늘 행 없음 등) {len(skipped)}건. {detail}')
    except Exception as e:
        _log.error(f'cleanup_low_volume_favorites 실패: {e}')


def mark_kiwoom_flow_exits():
    """평일 20:35 (모의 프로세스) — 오늘 fire 매수 종목의 확정 수급이 외국인·기관 둘 다 순매도면
    다음 거래일 시가 매도로 표시한다(2026-11-30). 근거는 kiwoom_trailing_stop.FLOW_EXIT_ENABLED 주석."""
    from auto_trading.kiwoom_trailing_stop import mark_flow_exits, _log
    try:
        mark_flow_exits()
    except Exception as e:
        _log.error(f'mark_kiwoom_flow_exits 실패: {e}')


def run_kiwoom_fire_buy():
    # is_market_open()이 아니라 동시호가 전용 게이트(15:20~15:30) — 2026-08-25부터
    # 연속거래 시장가(15:18/19) 대신 동시호가 시장가로 바꿔 '종가 매수'가 되게 한다.
    from auto_trading.kiwoom_trailing_stop import is_closing_auction_open, _log
    if not is_closing_auction_open():
        return
    try:
        from auto_trading.kiwoom_fire_strategy_mock import run_fire_buy_cycle
        run_fire_buy_cycle()
    except Exception as e:
        _log.error(f'run_kiwoom_fire_buy 실패: {e}')

# ── v8 전략 (매일 스크리닝 + 지정가 매수) ────────────────────────────────────
# 근거: C:\my-project\strategy-ab-backtest\ANALYSIS_V8.md
# ⚠️ 기존 fire(15:18 시장가 추격) / kiwoom_trailing_stop 과 **동시에 켜지 말 것**.
#    방향이 정반대이고, 둘 다 보유 종목 전체를 훑어 서로의 포지션을 청산한다.
#    각 모듈의 V8_ENABLED / V8_EXIT_ENABLED 가 False 면 아래 함수들은 즉시 반환한다.
def run_v8_screen():
    from auto_trading.kiwoom_v8_strategy import run_v8_screen as _f
    from auto_trading.kiwoom_trailing_stop import _log
    try:
        _f()
    except Exception as e:
        _log.error(f'run_v8_screen 실패: {e}')


def run_v8_buy():
    # ⚠️ kiwoom_trailing_stop.is_market_open()이 아니라 kiwoom_v8_strategy.is_market_open()을
    # 쓴다. 두 함수는 이름이 같지만 다른 것이다 — trailing_stop 쪽은 "시장가 주문이 체결될
    # 수 있는 구간"만 의도적으로 좁게(09:00~15:20) 잡아놓은 함수고(레거시 fire 손절용),
    # v8_strategy 쪽은 2026-09-12부터 KRX 애프터마켓(16:00~20:00)도 포함하도록 넓어졌다.
    # 2026-09-14 사고: 여기서 좁은 쪽을 그대로 썼더니 run_v8_buy_cycle() 자체는 이미
    # 애프터마켓을 지원하는데(내부에서 v8_strategy.is_market_open() 재확인) 이 바깥 게이트가
    # 먼저 막아서 애프터마켓엔 호출조차 안 됐다 — daily_candidates()가 재계산되지 않아
    # 15:55 스크리닝이 비운 state['day'] 캐시가 그대로 남고, 그 결과 대시보드 실시간gap/
    # 주문목록의 gap·score가 애프터마켓 내내 빈 채로 보였다.
    from auto_trading.kiwoom_v8_strategy import run_v8_buy_cycle as _f, is_market_open
    from auto_trading.kiwoom_trailing_stop import _log
    try:
        if is_market_open():
            _f()
    except Exception as e:
        _log.error(f'run_v8_buy 실패: {e}')


def run_v8_exit():
    # 위 run_v8_buy()와 같은 이유로 kiwoom_v8_strategy.is_market_open()을 쓴다.
    # kiwoom_v8_exit.run_v8_exit_cycle() 내부도 이미 v8.is_market_open()으로 재확인하므로
    # (kiwoom_v8_exit.py 참고) 이 바깥 게이트만 좁은 쪽이면 청산도 애프터마켓엔 전혀 안 돌았다.
    from auto_trading.kiwoom_v8_exit import run_v8_exit_cycle as _f
    from auto_trading.kiwoom_v8_strategy import is_market_open
    from auto_trading.kiwoom_trailing_stop import _log
    try:
        if is_market_open():
            _f()
    except Exception as e:
        _log.error(f'run_v8_exit 실패: {e}')


def run_v8_eod():
    from auto_trading.kiwoom_v8_exit import run_v8_eod as _f
    from auto_trading.kiwoom_trailing_stop import _log
    try:
        _f()
    except Exception as e:
        _log.error(f'run_v8_eod 실패: {e}')
