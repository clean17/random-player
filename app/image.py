# image.py
import os
import re
import stat
from flask import Blueprint, request, jsonify, render_template, redirect, url_for, send_from_directory, abort, g, \
    send_file
from flask_login import login_required, current_user
from send2trash import send2trash
from jinja2 import Environment
from config.config import settings
from .accel import send_from_directory_accel
from .motion_photo import is_motion_photo, ensure_motion_video, MOTION_SUFFIX, OLD_MOTION_SUFFIXES
import random
import time
import io
import json
import logging
import functools
import urllib.parse
import shutil
from urllib.parse import unquote
from dataclasses import dataclass
from typing import Final, Optional
from datetime import datetime
import job.batch_runner as batch_runner

image_bp = Blueprint('image', __name__)


# 이미지 배열
ai_image_arr = []
ig_image_arr = []
cos_image_arr = []
moved_image_arr = []
refined_image_arr = []
ref_shuffled_images = None
ref_original_images = []  # 서버 시작/셔플 시점의 원본(이름순) 순서

# 설정
LIMIT_PAGE_NUM = 1000
IMAGE_DIR = settings['IMAGE_DIR']
IMAGE_DIR2 = settings['IMAGE_DIR2']
MOVE_DIR = settings['MOVE_DIR']
REF_IMAGE_DIR = settings['REF_IMAGE_DIR']
TRIP_IMAGE_DIR = settings['TRIP_IMAGE_DIR']
TEMP_IMAGE_DIR = settings['TEMP_IMAGE_DIR']
DEL_TEMP_IMAGE_DIR = settings['DEL_TEMP_IMAGE_DIR']
COS_DIR = settings['COS_DIR']
KOSPI_DIR = settings['KOSPI_DIR']
SP500_DIR = settings['SP500_DIR']
INTEREST_DIR = settings['INTEREST_DIR']
LOW_KOSPI_DIR = settings['LOW_KOSPI_DIR']

# 시장 디렉터리 매핑
DIRECTORY_MAP = {
    'kospi': KOSPI_DIR,
    'nasdaq': SP500_DIR,
    'interest': INTEREST_DIR,
    'kospil': LOW_KOSPI_DIR,
}

EXCLUDE_SUFFIXES: Final = (".zip", ".ini", ".Identifier")  # 불변 튜플


@dataclass
class DirConfig:
    base_dir: str
    image_arr: list
    template: str
    source_type: Optional[str] = None


DIR_CONFIG: Final = {
    'image':  DirConfig(IMAGE_DIR,  ai_image_arr,   'image_list_masonry.html'),
    'image2': DirConfig(IMAGE_DIR2, ig_image_arr,   'image_list_masonry.html', 'ig'),
    'cos':    DirConfig(COS_DIR,    cos_image_arr,  'image_list_masonry.html'),
    'move':   DirConfig(MOVE_DIR,   moved_image_arr,'image_list_masonry.html'),
    'refine': DirConfig(REF_IMAGE_DIR, refined_image_arr, 'image_list_masonry.html'),
}


def _list_ref_images():
    images = [
        f for f in os.listdir(REF_IMAGE_DIR)
        if os.path.isfile(os.path.join(REF_IMAGE_DIR, f))
           and not f.lower().endswith(EXCLUDE_SUFFIXES)
    ]
    images.sort(key=lambda x: x.lower())  # 이름순 정렬
    return images


# 정렬(원본 순서) 함수 — 서버에 원본 순서 배열(ref_original_images)을 보관한다
def initialize_sorted_images():
    global ref_shuffled_images, ref_original_images
    images = _list_ref_images()
    ref_original_images = list(images)
    ref_shuffled_images = images
    refined_image_arr[:] = images


# 셔플 함수 — 원본 순서 배열은 건드리지 않고 복사본만 섞는다
def initialize_shuffle_images():
    global ref_shuffled_images, ref_original_images
    images = _list_ref_images()
    ref_original_images = list(images)
    random.seed(time.time())
    random.shuffle(images)
    ref_shuffled_images = images
    refined_image_arr[:] = images


# 원본 순서 복원 — 저장해 둔 원본 순서 배열을 사용(그 사이 삭제된 파일은 제외)
def restore_original_images():
    global ref_shuffled_images
    images = [f for f in ref_original_images
              if os.path.isfile(os.path.join(REF_IMAGE_DIR, f))]
    ref_shuffled_images = images
    refined_image_arr[:] = images


# 서버 시작 시: 원본 순서 저장 후 셔플
initialize_shuffle_images()


def safe_mtime(path):
    try:
        return os.path.getmtime(path)  # 수정시간 (초 단위)
    except FileNotFoundError:
        print(f"[WARN] File missing: {path}")
        return 0  # 또는 float('-inf')


def get_images(start, count, page, dir, image_arr=None):
    if dir == REF_IMAGE_DIR:
        images = ref_shuffled_images

        if start >= len(images) and len(images) > 0:
            start = max(0, start - LIMIT_PAGE_NUM)
            page = max(1, page - 1)

        if image_arr is not None:
            image_arr[:] = images

    else:
        entries = []  # (mtime, path)

        for root, dirs, files in os.walk(dir):
            # thumb: 썸네일 / origin: 자르기 전 원본 백업(crop-image) — 둘 다 갤러리 목록에 넣지 않는다
            dirs[:] = [d for d in dirs if d not in ('thumb', 'origin')]
            for f in files:
                if f.lower().endswith(EXCLUDE_SUFFIXES):
                    continue

                full_path = os.path.join(root, f)

                # 목록을 만드는 사이에 다른 프로세스(스크래퍼/이동·삭제)가 파일을 옮기면 그 사이
                # 사라진 파일이 생긴다(2026-11-01 move 디렉토리에서 FileNotFoundError로 500).
                # isfile 따로 + 정렬 때 getmtime 따로 두 번 보지 말고 한 번에 stat 해서, 없어졌으면 건너뛴다.
                try:
                    st = os.stat(full_path)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    entries.append((st.st_mtime, full_path))

        # 수정시간 오름차순
        entries.sort(key=lambda e: e[0])
        full_paths = [p for _, p in entries]

        # dir 기준 상대경로로 변환
        images = [
            os.path.relpath(path, dir).replace("\\", "/")
            for path in full_paths
        ]

        if start >= len(images) and len(images) > 0:
            start = max(0, start - LIMIT_PAGE_NUM)
            page = max(1, page - 1)

        if image_arr is not None:
            image_arr[:] = images

    return images[start:start + count], page

def get_subdir_and_reels_images(start, limit, page, parent_dir, image_arr):
    pairs = []  # (rel_path, mtime)
    # subdir: 각 인스타그램 계정 폴더
    for subdir in os.listdir(parent_dir):
        subdir_path = os.path.join(parent_dir, subdir)
        if not os.path.isdir(subdir_path):
            continue
        # 1. subdir 바로 아래 파일
        for f in os.listdir(subdir_path):
            file_path = os.path.join(subdir_path, f)
            if os.path.isfile(file_path) and not f.lower().endswith(EXCLUDE_SUFFIXES):
                pairs.append((f"{subdir}/{f}", safe_mtime(file_path)))
        # 2. reels 서브디렉토리
        reels_path = os.path.join(subdir_path, "reels")
        if os.path.isdir(reels_path):
            for f in os.listdir(reels_path):
                file_path = os.path.join(reels_path, f)
                if os.path.isfile(file_path) and not f.lower().endswith(EXCLUDE_SUFFIXES):
                    pairs.append((f"{subdir}/reels/{f}", safe_mtime(file_path)))
        # 3. images 서브디렉토리
        images_path = os.path.join(subdir_path, "images")
        if os.path.isdir(images_path):
            for f in os.listdir(images_path):
                file_path = os.path.join(images_path, f)
                if os.path.isfile(file_path) and not f.lower().endswith(EXCLUDE_SUFFIXES):
                    pairs.append((f"{subdir}/images/{f}", safe_mtime(file_path)))

    pairs.sort(key=lambda x: x[1], reverse=True)  # mtime 내림차순 (최신 먼저)
    images = [rel for rel, _ in pairs]

    if start >= len(images) and len(images) > 0:
        start = max(0, start - LIMIT_PAGE_NUM)
        page = max(1, page - 1)

    image_arr[:] = images

    return images[start:start + limit], page


def get_reverse_images(start, count, dir):
    images = sorted(
        [f for f in os.listdir(dir) if not f.lower().endswith(EXCLUDE_SUFFIXES)],
        reverse=True
    )
    return images[start:start + count]


def fetch_images(start, limit, page, dir_path, image_arr, source_type=None):
    if source_type == "ig":
        return get_subdir_and_reels_images(start, limit, page, dir_path, image_arr)
    elif source_type == None:
        return get_images(start, limit, page, dir_path, image_arr)
    else:
        raise ValueError("Unknown source_type")


# 첫 페이지가 아니면 이미지 배열을 재사용
def get_image_page(start, limit, page, target_dir, image_arr, html, source_type=None):
    if page != 1:
        images = image_arr[start:start + limit]
    else:
        images, page = fetch_images(start, limit, page, target_dir, image_arr, source_type)

    if len(images) == 0:
        page = page - 1
        start = (page - 1) * limit
        images = image_arr[start:start + limit]

    images_length = len(image_arr)
    template_html = html

    return images, page, start, images_length, template_html


def warm_up_image_caches():
    for cfg in DIR_CONFIG.values():
        try:
            fetch_images(0, LIMIT_PAGE_NUM, 1, cfg.base_dir, cfg.image_arr, cfg.source_type)
        except Exception as e:
            print(f"[WARN] 캐시 워밍업 실패 ({cfg.base_dir}): {e}")


def resolve_dir_page(dir: str, page: int):
    cfg = DIR_CONFIG.get(dir)
    if cfg is None:
        return None
    start = (page - 1) * LIMIT_PAGE_NUM
    images, page, start, images_length, template_html = get_image_page(
        start, LIMIT_PAGE_NUM, page, cfg.base_dir, cfg.image_arr, cfg.template, cfg.source_type
    )
    return images, page, start, images_length, template_html


def get_stock_graphs(dir, start, count):
    all_items = os.listdir(dir)
    images = [f for f in all_items if os.path.isfile(os.path.join(dir, f))]
    # 정규식을 사용하여 날짜와 숫자 부분을 추출
    def sort_key(filename):
        # match = re.match(r"(\d{8}) \[\s*(-?\d+\.\d+)", filename)
        # if match:
        #     date_part = match.group(1)
        #     number_part = float(match.group(2))
        #     # 날짜는 숫자 그대로 비교, 숫자는 float로 변환하여 비교
        #     return date_part, number_part
        # else:
        #     # 패턴에 맞지 않는 경우를 대비하여 기본 정렬 키 반환
        #     return filename

        # match = re.match(r"(\d{4}-\d{2}-\d{2}|\d{8}) \[\s*(-?\d+\.\d+)", filename)
        match = re.match(r"(\d{4}-\d{2}-\d{2}|\d{8}) \[\s*([-+]?\d+\.\d+)", filename)
        if match:
            # 날짜 부분에서 '-' 제거
            date_part = match.group(1).replace('-', '')
            number_part = float(match.group(2))

            sort_number = 2 if number_part >= 0 else 1

            # 날짜는 숫자 그대로 비교, 숫자는 float로 변환하여 비교
            return date_part, sort_number, number_part
        else:
            # 패턴에 맞지 않는 경우를 대비하여 기본 정렬 키 반환
            return filename

    # 날짜 + 숫자로 내림차순 정렬
    images.sort(key=sort_key, reverse=True)
    return images[start:start + count]


# Jinja2 템플릿에서 max와 min 함수 사용을 위한 설정
def environment(**options):
    env = Environment(**options)
    env.globals.update(max=max, min=min)
    return env


def count_non_zip_files(directory):
    return len([
        f for f in os.listdir(directory)
        if os.path.isfile(os.path.join(directory, f)) and not f.lower().endswith('.zip')
    ])


def clean_filename(filename):
    # Windows에서 허용되지 않는 문자(: * ? " < > | / \)를 _로 변경
    return re.sub(r'[<>:"/\\|?*]', '_', filename)




def safe_path_join(base_dir, rel_path):
    rel_path = unquote(rel_path).strip()
    base = os.path.realpath(base_dir)
    target = os.path.realpath(os.path.join(base, rel_path))
    # base 자신이거나 base 하위 경로만 허용 (심볼릭 링크 우회 차단)
    if target != base and not target.startswith(base + os.sep):
        raise ValueError(f"경로 탈출 감지: {rel_path}")
    return target


def delete_images_task(images_to_delete, dir):
    for image in images_to_delete:
        try:
            if dir == 'image2':
                dir_part  = os.path.dirname(image)
                file_part = os.path.basename(image)
                clean_file_part = clean_filename(unquote(file_part).strip())
                safe_path = safe_path_join(IMAGE_DIR2, os.path.join(dir_part, clean_file_part))
            elif dir in DIR_CONFIG:
                safe_path = safe_path_join(DIR_CONFIG[dir].base_dir, image)
            else:
                continue  # 알 수 없는 dir

            # 썸네일(thumb/<상대경로 확장자 뺌>.webp)도 같이 휴지통으로 — 원본이 이미 없어도 남은 썸네일은 정리한다.
            # move-image(원본 이동)가 하는 것과 같은 처리이고, utils/image_thumbs.py 가 만드는 경로와 같다.
            thumb_base = IMAGE_DIR2 if dir == 'image2' else DIR_CONFIG[dir].base_dir
            rel = os.path.relpath(safe_path, os.path.realpath(thumb_base)).replace('\\', '/')
            # normpath: send2trash(Windows)는 '\'와 '/'가 섞인 경로(IG 하위 폴더)를 거부한다(WinError -2147024809).
            webp_file = os.path.normpath(os.path.join(thumb_base, 'thumb', os.path.splitext(rel)[0] + '.webp'))
            if os.path.exists(webp_file):
                try:
                    send2trash(webp_file)
                except Exception as e:
                    print(f"[WARN] thumb delete failed: {webp_file} -> {e}")

            # 영상이면 포스터(thumb/video_poster/<상대경로>.webp)도 지운다 — 원본에서 다시 만들 수 있는 캐시라 휴지통을 거치지 않는다.
            from utils.image_thumbs import video_thumb_path
            poster_file = os.path.normpath(video_thumb_path(thumb_base, rel))
            if os.path.exists(poster_file):
                try:
                    os.remove(poster_file)
                except OSError as e:
                    print(f"[WARN] poster delete failed: {poster_file} -> {e}")

            if not os.path.exists(safe_path):
                # 이미 지워졌거나 잘못된 이름
                # print(f"[WARN] not found: {safe_path}")
                continue

            if dir in ('image', 'image2'):
                # base_dir 의 상위 디렉토리에 있는 deleted 로 이동(디렉토리 구조 없이 파일만, 이름 충돌 시 번호 부여)
                deleted_root = os.path.join(os.path.dirname(os.path.realpath(thumb_base)), 'deleted')
                dest = os.path.normpath(os.path.join(deleted_root, os.path.basename(rel)))
                os.makedirs(deleted_root, exist_ok=True)
                if os.path.exists(dest):
                    stem, ext = os.path.splitext(dest)
                    n = 1
                    while os.path.exists(f"{stem}_{n}{ext}"):
                        n += 1
                    dest = f"{stem}_{n}{ext}"
                shutil.move(safe_path, dest)
            else:
                send2trash(safe_path)

        except FileNotFoundError:
            print(f"[WARN] not found (caught): {image}")
        except Exception as e:
            # 다른 문제(권한, path traversal 등)
            print(f"[ERROR] delete failed: {image} -> {e}")


###################### image ########################

# ── 느린 요청 계측 ────────────────────────────────────────────────────────────
# 간헐적으로 10초 걸리는 /image/move-image 의 원인을 가리기 위한 로그(2026-10-02). 핸들러 안에서 걸린
# 시간이 임계값(기본 1초)을 넘으면 단계별 시간과 함께 app 로그에 남긴다. 이 로그가 안 찍혔는데 화면에서
# 느렸다면 지연은 핸들러 밖(대기열·GIL·nginx·네트워크)이다 — 반대로 찍혔다면 steps 에 병목 단계가 나온다.
_slow_log = logging.getLogger('image.slow')


def _ensure_slow_log_handlers():
    # 앱 로그(config/logger_config.py)는 로거마다 핸들러를 직접 붙이고 root 로 전파하지 않는 구조다. 게다가
    # 기본 로거에는 NO_LOGS_URLS 필터가 걸려 있어 '/image/move-image' 가 들어간 메시지는 통째로 사라진다.
    # 그래서 필터가 없는 'waitress.queue' 로거가 쓰는 핸들러(콘솔+파일 큐)를 첫 사용 시 그대로 빌려 쓴다.
    if _slow_log.handlers:
        return
    borrowed = logging.getLogger('waitress.queue').handlers
    if borrowed:
        for h in borrowed:
            _slow_log.addHandler(h)
        _slow_log.setLevel(logging.INFO)
        _slow_log.propagate = False


class _timed:
    """with _timed('trash'): ... — 단계 시간을 g.steps 에 기록한다."""
    def __init__(self, name):
        self.name = name

    def __enter__(self):
        self.t = time.perf_counter()

    def __exit__(self, *exc):
        try:
            steps = getattr(g, 'steps', None)
        except RuntimeError:   # 요청 밖(백그라운드 스레드에서 move_image_core 호출) — 계측 생략
            return
        if steps is None:
            steps = g.steps = {}
        steps[self.name] = round(time.perf_counter() - self.t, 3)


def _log_slow(threshold=1.0):
    def deco(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            t = time.perf_counter()
            try:
                return fn(*args, **kwargs)
            finally:
                total = time.perf_counter() - t
                if total > threshold:
                    _ensure_slow_log_handlers()
                    _slow_log.warning('[느린요청] %s %.1fs 단계=%s ip=%s', request.path, total,
                                      getattr(g, 'steps', {}), request.remote_addr)
        return wrapper
    return deco


@image_bp.route('/pages', methods=['GET'])
@login_required
def image_list():
    # ?title=video-call&dir=temp
    # if current_user.username == settings['GUEST_USERNAME']:

    template_html = 'image_list.html'
    dir = request.args.get('dir')
    selected_dir = request.args.get('selected_dir')
    # print('selected_dir', selected_dir)
    if selected_dir in ("None", "null", "undefined", ""):
        selected_dir = None
    search = request.args.get('search', '').strip()
    subdir_list = []
    images = []
    images_length = 0
    page = int(request.args.get('page', 1))
    start = (page - 1) * LIMIT_PAGE_NUM

    # 게스트
    if (hasattr(current_user, 'username') and current_user.username == settings['GUEST_USERNAME']) or dir == 'temp' or dir == 'trip':
        # template_html = 'image_list.html'
        template_html = 'image_list_masonry.html' # 개발중
        subdir_list = sorted([d for d in os.listdir(TEMP_IMAGE_DIR) if os.path.isdir(os.path.join(TEMP_IMAGE_DIR, d))])

        # 선택된 title 값 가져오기 (없다면 첫 번째 값 자동 선택)
        if not selected_dir or selected_dir not in subdir_list:
            # selected_dir = subdir_list[0] if subdir_list else ''  # 첫 번째 항목 자동 선택
            selected_dir = subdir_list[0] if subdir_list else TEMP_IMAGE_DIR  # 첫 번째 항목 자동 선택

        target_dir = os.path.join(TEMP_IMAGE_DIR, selected_dir)
        if selected_dir == 'video-call':
            all_files = sorted(
                [f for f in os.listdir(target_dir) if not f.lower().endswith(EXCLUDE_SUFFIXES)],
                reverse=True
            )
            images = all_files[start:start + LIMIT_PAGE_NUM]
            images_length = len(all_files)
        else:
            tmp_arr = []
            images, page = get_images(start, LIMIT_PAGE_NUM, page, target_dir, tmp_arr)
            images_length = len(tmp_arr)
            # 갤럭시 모션포토 판별은 여기서 하지 않는다 — 페이지 로드 뒤 /image/motion-flags 로 받아 배지를 단다.
            # (2026-11-25: 1000장 XMP 판별이 캐시가 빈 첫 조회에 ~6초 걸려 페이지 응답을 붙잡았다)
        dir = 'temp'

    # elif dir == 'trip':
    #     images, page = get_images(start, LIMIT_PAGE_NUM, page, TRIP_IMAGE_DIR)
    #     images_length = count_non_zip_files(TRIP_IMAGE_DIR)
    #     template_html = 'trip_image_list.html'


    # 공통 기능 : 캐시 배열 슬라이싱 (풀스캔은 /fetch 에서만)
    elif dir in DIR_CONFIG:
        cfg = DIR_CONFIG[dir]
        source_arr = cfg.image_arr
        if search:
            source_arr = [f for f in source_arr if f.replace('\\', '/').startswith(search)]
        images = source_arr[start:start + LIMIT_PAGE_NUM]
        if len(images) == 0 and page > 1:
            page = page - 1
            start = (page - 1) * LIMIT_PAGE_NUM
            images = source_arr[start:start + LIMIT_PAGE_NUM]
        images_length = len(source_arr)
        template_html = cfg.template

        if dir == 'refine' and request.args.get('slide') == 'y':
            slide_images, _ = get_images(0, images_length, page, REF_IMAGE_DIR)
            return jsonify({"slide_show_images": slide_images})

    elif dir == 'stock':
        market = request.args.get('market') or ''
        return redirect(url_for("image.stock-graph-list", market=market, page=page))
    else:
        template_html = 'image_list.html'

    total_pages = (images_length + LIMIT_PAGE_NUM-1) // LIMIT_PAGE_NUM

    return render_template(template_html, images=images, page=page,
                           total_pages=total_pages, images_length=images_length, dir=dir,
                           selected_dir=selected_dir, subdir_list=subdir_list,
                           search=search, version=int(time.time()))


@image_bp.route('/motion-flags', methods=['POST'])
@login_required
@_log_slow()
def motion_flags():
    """갤러리(dir=temp)가 로드 뒤 부른다 — 받은 파일명 중 갤럭시 모션포토인 것만 돌려준다.
    body: {"selected_dir": "...", "files": ["a.jpg", ...]} → {"motion": ["a.jpg", ...]}"""
    payload = request.get_json(silent=True) or {}
    selected_dir = payload.get('selected_dir') or ''
    files = payload.get('files') or []
    if not isinstance(files, list):
        abort(400, 'files must be a list')
    try:
        base_dir = safe_path_join(TEMP_IMAGE_DIR, selected_dir) if selected_dir else TEMP_IMAGE_DIR
    except ValueError:
        abort(400, 'Invalid selected_dir')
    motion = []
    for name in files[:LIMIT_PAGE_NUM]:
        if not isinstance(name, str):
            continue
        try:
            path = safe_path_join(base_dir, name)
        except ValueError:
            continue
        if is_motion_photo(path):
            motion.append(name)
    return jsonify({'motion': motion})


@image_bp.route('/fetch', methods=['GET'])
@login_required
def fetch_image_list():
    template_html = 'image_list_masonry.html'
    dir = request.args.get('dir')
    selected_dir = request.args.get('selected_dir')
    if selected_dir in ("None", "null", "undefined", ""):
        selected_dir = None
    search = request.args.get('search', '').strip()
    subdir_list = []
    images = []
    images_length = 0
    page = int(request.args.get('page', 1))
    start = (page - 1) * LIMIT_PAGE_NUM

    # 공통 기능 : 첫번째 페이지에서만 풀 스캔
    if dir in DIR_CONFIG:
        resolve_dir_page(dir, page)
        if search:
            pass  # 검색 필터는 /pages에서 처리

    return redirect(url_for('image.image_list', dir=dir, page=page,
                            selected_dir=selected_dir, search=search or None))


@image_bp.route('/refresh-cache', methods=['GET'])
def refresh_image_cache():
    """화면의 fetch-image-button(/image/fetch)이 하는 일 — 디렉터리 풀 스캔으로 서버의 이미지 목록 배열을 갱신 —
    만 로그인 없이 한다. 스크랩 잡(별 프로세스)이 작업을 끝낸 뒤 부른다(utils/image_cache_refresh.py).
    로그인이 없는 대신 서버 로컬(127.0.0.1)에서 직접 들어온 요청만 받는다. nginx 를 거친 요청은
    X-Forwarded-For/X-Real-IP 가 붙으므로 외부에서는 404 로 보인다."""
    if (request.remote_addr not in ('127.0.0.1', '::1')
            or request.headers.get('X-Forwarded-For') or request.headers.get('X-Real-IP')):
        abort(404)

    dir = request.args.get('dir')
    if dir not in DIR_CONFIG:
        return jsonify({'status': 'error', 'message': f'unknown dir: {dir}'}), 400

    resolve_dir_page(dir, 1)   # 첫 페이지 = 풀 스캔(get_image_page 참고)
    return jsonify({'status': 'success', 'dir': dir, 'count': len(DIR_CONFIG[dir].image_arr)})


@image_bp.route('/move-image', methods=['POST'], endpoint='move-image')
@login_required
@_log_slow()
def move_image():
    body, code = move_image_core(request.get_json(silent=True) or {})
    return jsonify(body), code


def move_image_core(payload):
    """move-image 본체 — (응답 dict, HTTP 코드). 요청 밖(AI 1차 분류 일괄 이동, app/image_curate.py)에서도 부른다."""
    # imagepath의 값에 따라 src_path 결정
    imagepath = payload.get('imagepath')
    subpath = payload.get('subpath', '')
    filename = payload.get('filename')

    if not imagepath:
        return {'status': 'error', 'message': 'imagepath is required'}, 400

    if not filename:
        return {'status': 'error', 'message': 'filename is required'}, 400

    filename = urllib.parse.unquote(filename)

    filename = os.path.join(
        os.path.dirname(filename),
        clean_filename(os.path.basename(filename))
    )
    dest_path = os.path.join(
        MOVE_DIR,
        clean_filename(os.path.basename(filename))
    )

    ref_dest_path = os.path.join(
        REF_IMAGE_DIR,
        clean_filename(os.path.basename(filename))
    )

    name_without_ext = os.path.splitext(filename)[0]

    # send2trash(os.path.join(IMAGE_DIR2, new_path)) # 휴지통으로 보낸다

    # filename의 os.path.dirname 부분은 clean_filename을 거치지 않으므로(하위 폴더 구조 보존 목적),
    # 실제 파일 경로는 반드시 safe_path_join으로 base_dir 밖 탈출 여부를 검증한다.
    try:
        if imagepath in DIR_CONFIG:
            cfg = DIR_CONFIG[imagepath]
            src_path = safe_path_join(cfg.base_dir, filename)
            thumb_dir = os.path.join(cfg.base_dir, "thumb")
            if imagepath == "move":
                dest_path = ref_dest_path
        elif imagepath == "refine":
            src_path = safe_path_join(REF_IMAGE_DIR, filename)
            thumb_dir = os.path.join(REF_IMAGE_DIR, "thumb")
        elif imagepath == "trip":
            src_path = safe_path_join(TRIP_IMAGE_DIR, filename)
            thumb_dir = os.path.join(TRIP_IMAGE_DIR, "thumb")
        elif imagepath == "temp":
            dest_path = os.path.join(DEL_TEMP_IMAGE_DIR, filename)
            src_path = safe_path_join(TEMP_IMAGE_DIR, os.path.join(subpath, filename))
            thumb_dir = os.path.join(TEMP_IMAGE_DIR, subpath, "thumb")
        else:
            return {'status': 'error', 'message': 'Invalid imagepath'}, 400

        webp_file = safe_path_join(thumb_dir, name_without_ext + ".webp")
        from utils.image_thumbs import VIDEO_THUMB_SUBDIR
        poster_file = safe_path_join(os.path.join(thumb_dir, VIDEO_THUMB_SUBDIR), name_without_ext + ".webp")   # 영상 포스터
        motion_files = [safe_path_join(thumb_dir, name_without_ext + sfx)   # 모션포토 영상 캐시(옛 무음 캐시 포함)
                        for sfx in (MOTION_SUFFIX,) + OLD_MOTION_SUFFIXES]
    except ValueError:
        return {'status': 'error', 'message': 'Invalid filename'}, 400

    # 모션포토 영상 캐시는 옮기지 않고 지운다 — 원본에서 언제든 다시 만들 수 있는 캐시라 휴지통을 거치지 않는다.
    with _timed('thumb_trash'):
        for motion_file in motion_files:
            if os.path.exists(motion_file):
                os.remove(motion_file)

    def drop_thumbs():
        # 옮길 곳이 갤러리가 아니거나(temp → 삭제 폴더) 원본이 이미 없을 때: 남은 썸네일·포스터를 정리한다.
        if os.path.exists(webp_file):
            send2trash(webp_file)
        if os.path.exists(poster_file):
            os.remove(poster_file)

    # print('src_path', src_path)
    with _timed('src_exists'):
        src_exists = os.path.exists(src_path)
    if src_exists:
        # os.rename(src_path, dest_path) # OS ERROR : 다른 드라이브로 이동시킬 수 없다, shutil 사용을 권장
        with _timed('move'):
            shutil.move(src_path, dest_path) # src_path > dest_path 이동

        # 썸네일(이미지·영상 포스터)도 따라 옮긴다 — 다시 만드는 것보다 싸다. 없거나 낡았으면 도착지에서 새로 만든다.
        with _timed('thumb'):
            if imagepath == 'temp':
                drop_thumbs()
            else:
                from utils.image_thumbs import move_thumb
                move_thumb(src_path, os.path.realpath(os.path.dirname(thumb_dir)), dest_path, os.path.dirname(dest_path))

        # 자른 이미지면 원본 백업(origin/)·자르기 기록도 같이 옮긴다 — move → refine, refine → move 등
        dst_dir = 'refine' if imagepath == 'move' else ('move' if imagepath != 'temp' else None)
        if dst_dir:
            src_dir = imagepath if imagepath in DIR_CONFIG else None
            src_rel = (os.path.relpath(src_path, os.path.realpath(DIR_CONFIG[src_dir].base_dir)).replace(os.sep, '/')
                       if src_dir else os.path.basename(src_path))
            try:
                with _timed('origin'):
                    _carry_crop_origin(src_dir, src_rel, dst_dir, os.path.basename(dest_path))
            except OSError as e:
                print(f'[WARN] crop origin carry failed: {src_rel} -> {dst_dir}: {e}')

        if dst_dir == 'refine':
            _schedule_curate_embed()

        raw_filename = urllib.parse.unquote(payload.get('filename', ''))
        if imagepath in DIR_CONFIG:
            arr = DIR_CONFIG[imagepath].image_arr
            arr[:] = [p for p in arr if p != raw_filename]

        return {'status': 'success'}, 200
    else:
        with _timed('thumb_trash'):
            drop_thumbs()   # 원본이 이미 없어도 남은 썸네일은 정리한다
        return {'status': 'error', 'message': 'File not found'}, 404



# ── 이미지 자르기(dir=move) ──────────────────────────────────────────────────
# 갤러리에서 영역을 골라 3:4 비율로 잘라 **같은 파일명으로 덮어쓴다**(2026-10-02, 사용자 요청).
#  - 원본은 <base_dir>/origin/<상대경로> 에 1회만 백업한다(이미 있으면 그게 최초 원본이라 덮지 않는다).
#    origin/ 은 갤러리 목록(get_images)과 썸네일 생성(utils/image_thumbs.py)에서 제외된다.
#  - 리샘플: 확대는 BICUBIC + 넓고 약한 언샤프(부드럽되 선명도는 유지), 축소는 LANCZOS 만(_render_crop 참고).
#  - 포맷은 확장자 그대로: PNG 는 무손실, JPG 는 품질 95·크로마 서브샘플링 없음, WEBP 는 품질 95.
#  - 원본의 수정시각을 유지한다(move 갤러리는 수정시각 순 정렬이라, 바꾸면 편집한 이미지가 맨 뒤로 튄다).
#    그래서 브라우저 캐시(1일) 회피용 버전값은 수정시각이 아니라 '편집한 시각'을 따로 기록해 쓴다(img_v).
#  - 저장 즉시 썸네일(thumb/<이름>.webp)도 새로 만든다.
CROP_RATIO = (3, 4)            # 1440x1920 = 3:4 (최대공약수 480). 2026-10-02 53:72(1060x1440)에서 변경
# refine(야짤2024) 추가 2026-10-10 — move 에서 자른 이미지를 refine 으로 옮겨도 원본 백업(origin/)이 같이 따라가므로
# (move_image → _carry_crop_origin) refine 에서도 다시 자르기·원본으로 되돌리기·원본 보기가 된다.
CROP_DIRS = ('move', 'refine')
CROP_MAX_UNIT = 2000           # 출력 최대 6000 x 8000
_CROP_FORMATS = {'.jpg': 'JPEG', '.jpeg': 'JPEG', '.jfif': 'JPEG', '.png': 'PNG', '.webp': 'WEBP'}
_EDIT_VER_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                              'logs', 'image_edits', 'versions.json')


def _load_edit_versions():
    try:
        with open(_EDIT_VER_PATH, 'r', encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


_edit_versions = _load_edit_versions()

# 마지막으로 확정한 틀(최초 원본 기준 좌표)과 출력 단위. '원본으로 되돌리기' 때 같은 틀을 다시 씌우는 데 쓴다.
# 두 번 이상 자른 경우에도 최초 원본(origin/) 좌표로 환산해 저장하므로, 되돌린 원본 위에 정확히 같은 영역이 잡힌다.
_CROP_HIST_PATH = os.path.join(os.path.dirname(_EDIT_VER_PATH), 'crop_history.json')
try:
    with open(_CROP_HIST_PATH, 'r', encoding='utf-8') as _f:
        _crop_history = json.load(_f)
except (OSError, ValueError):
    _crop_history = {}


# AI(Real-ESRGAN)로 확정한 이미지 기록 — 자르기 화면의 'AI' 배지용(2026-11-28). {'<dir>/<filename>': 확정 시각(ms)}
# 파일만 봐서는 AI 처리 여부를 알 수 없어 확정 때 남긴다(이 기록 전 AI 로 자른 이미지는 표시되지 않는다).
# AI 결과 위에서 다시 자르면(AI 없이도) 여전히 AI 가 만든 픽셀이라 기록을 유지하고, 원본으로 되돌릴 때만 지운다.
_AI_MARK_PATH = os.path.join(os.path.dirname(_EDIT_VER_PATH), 'ai_upscaled.json')
try:
    with open(_AI_MARK_PATH, 'r', encoding='utf-8') as _f:
        _ai_marks = json.load(_f)
except (OSError, ValueError):
    _ai_marks = {}


def _save_ai_marks():
    try:
        os.makedirs(os.path.dirname(_AI_MARK_PATH), exist_ok=True)
        with open(_AI_MARK_PATH + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(_ai_marks, f, ensure_ascii=False)
        os.replace(_AI_MARK_PATH + '.tmp', _AI_MARK_PATH)
    except OSError as e:
        print(f'[WARN] ai mark save failed: {e}')


def _save_crop_history():
    try:
        os.makedirs(os.path.dirname(_CROP_HIST_PATH), exist_ok=True)
        with open(_CROP_HIST_PATH + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(_crop_history, f, ensure_ascii=False)
        os.replace(_CROP_HIST_PATH + '.tmp', _CROP_HIST_PATH)
    except OSError as e:
        print(f'[WARN] crop history save failed: {e}')


def _origin_box(key, used_box, cur_size, had_backup):
    """이번 틀(used_box, 지금 파일 좌표)을 최초 원본 좌표로 환산. 지금 파일이 이미 한 번 잘린 결과면
    (had_backup) 직전 기록(원본에서 어떤 영역을 어떤 크기로 만들었는지)으로 거꾸로 환산한다. 모르면 None."""
    x, y, w, h = used_box
    if not had_backup:
        return [x, y, w, h]
    prev = _crop_history.get(key)
    if not prev or list(prev.get('out') or []) != list(cur_size):
        return None                       # 직전 결과 크기와 다르면(기록 없음/다른 경로로 바뀜) 환산 불가
    px, py, pw, ph = prev['box']
    sx, sy = pw / cur_size[0], ph / cur_size[1]
    return [px + x * sx, py + y * sy, w * sx, h * sy]


def _adopt_moved_history(dir_, filename):
    """다른 갤러리 키에 남은 자르기 기록을 지금 갤러리 키로 가져온다.
    기록을 같이 옮기는 _carry_crop_origin 은 2026-10-10 에 생겼는데, 그 전에 move → refine 으로 옮겨진 이미지는
    원본 백업만 refine/origin/ 에 있고 기록은 'move/<이름>' 에 남아 있었다(2026-10-11 실측: refine 원본 백업
    2,160개 중 1,912개). 그래서 refine 에서 '원본으로 되돌리기'를 하면 이전 틀을 못 찾아 처음 연 것처럼 열렸다.
    자르기·되돌리기 때 그 자리에서 옮긴다 — 기록 파일은 서버가 통째로 다시 쓰므로 밖에서 일괄 수정하면 덮인다.
    반대편 갤러리에 같은 이름 파일이 지금 있으면 그 파일의 기록이라 건드리지 않는다."""
    key = f'{dir_}/{filename}'
    other = {'refine': 'move', 'move': 'refine'}.get(dir_)
    if key in _crop_history or not other:
        return
    okey = f'{other}/{filename}'
    if okey not in _crop_history:
        return
    try:
        if os.path.exists(safe_path_join(DIR_CONFIG[other].base_dir, filename)):
            return
    except ValueError:
        return
    _crop_history[key] = _crop_history.pop(okey)
    _save_crop_history()


@image_bp.app_template_global('img_v')
def img_v(dir, filename):
    """편집된 이미지만 캐시 회피용 버전값(편집 시각). 편집 안 된 이미지는 None → url_for 가 v 를 빼고 만든다."""
    return _edit_versions.get(f'{dir}/{filename}')


def _soften_jaggies(img):
    """확대 결과의 계단현상(원본 픽셀·JPG 블록이 커진 경계)을 경계 보존 블러(양방향 필터)로 완화한다.
    평평한 곳과 경계 주변의 들쭉날쭉함만 고르게 하고 뚜렷한 경계는 남긴다. 2026-10-03 사용자 요청(D안):
    move 실사진 2배 확대 비교에서 Bicubic 만 쓴 것보다 계단이 줄고 질감은 대부분 유지, 1080x1440 기준 약 40ms.
    색 거리만 보는 필터라 RGB/BGR 순서와 무관하고, 투명도(알파)는 건드리지 않는다."""
    import numpy as np
    import cv2
    from PIL import Image
    if img.mode == 'RGBA':
        rgb, alpha = img.convert('RGB'), img.getchannel('A')
    else:
        rgb, alpha = img.convert('RGB'), None
    out = Image.fromarray(cv2.bilateralFilter(np.asarray(rgb), 7, 25, 7))
    if alpha is not None:
        out.putalpha(alpha)
    return out


# ── AI 업스케일(Real-ESRGAN, ncnn-vulkan 실행 파일) ─────────────────────────────
# 'AI로 확정' 때만 쓴다(2026-10-03 사용자 요청). 파이썬 패키지 없이 tools/realesrgan 의 공식 배포 실행 파일을 호출하므로
# 자동매매가 쓰는 venv 에 영향이 없다. move 실사진 비교: 경계·머리카락·직선이 또렷해지고 계단현상이 사라지는 대신
# 평평한 면의 질감이 매끈해지고, 확정 1회 약 5.5~6.5초(그중 약 3초는 매번 프로그램·모델을 띄우는 시간).
# GPU 하나를 쓰므로 동시에 하나씩만 돌린다(_AI_LOCK). 실패·시간초과면 호출부가 일반 방식으로 저장한다.
_REALESRGAN_EXE = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                               'tools', 'realesrgan', 'realesrgan-ncnn-vulkan.exe')
_REALESRGAN_MODEL = 'realesrgan-x4plus'
_AI_TIMEOUT_SEC = 60
# AI 입력 최대 가로(px). 영역이 저장 크기보다 크면 저장 크기(최대 이 값)로 먼저 줄여서 넣는다 — 처리 시간이 입력 크기에
# 비례해서(move 실사진, RTX 3070: 540x720 4.3초 / 810x1080 6.5초 / 1080x1440 9.9초) 최대 약 10초로 묶는다.
_AI_MAX_INPUT_W = 1080
import threading as _threading
_AI_LOCK = _threading.Lock()


def _ai_upscale(region, out_w, out_h):
    """region(PIL)을 Real-ESRGAN 으로 4배 키운 뒤 (out_w, out_h)로 LANCZOS 축소. 투명도는 BICUBIC 으로 따로 키워 붙인다."""
    import subprocess
    import tempfile
    from PIL import Image
    if not os.path.isfile(_REALESRGAN_EXE):
        raise RuntimeError('AI 업스케일 실행 파일이 없어요(tools/realesrgan)')
    alpha = region.getchannel('A') if region.mode == 'RGBA' else None
    with tempfile.TemporaryDirectory(prefix='crop_ai_') as td:
        ip, op = os.path.join(td, 'in.png'), os.path.join(td, 'out.png')
        region.convert('RGB').save(ip, 'PNG', compress_level=1)
        with _AI_LOCK:
            r = subprocess.run([_REALESRGAN_EXE, '-i', ip, '-o', op, '-n', _REALESRGAN_MODEL],
                               cwd=os.path.dirname(_REALESRGAN_EXE), capture_output=True, timeout=_AI_TIMEOUT_SEC,
                               creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if r.returncode != 0 or not os.path.isfile(op):
            raise RuntimeError(f'AI 업스케일 실패(code {r.returncode})')
        with Image.open(op) as up:
            out = up.convert('RGB').resize((out_w, out_h), Image.LANCZOS)
    if alpha is not None:
        out.putalpha(alpha.resize((out_w, out_h), Image.BICUBIC))
    return out


# ── AI 결과와 원본 확대 섞기(2026-11-23 사용자 선택 — "⑥ 엣지 AI 70% + 피부결 1.8배") ──────────────
# AI 100% 는 피부·천의 결을 지워 인위적으로 매끈해진다는 피드백. 흐린 refine 자르기 20장(선명도 하위, 19~29 / 중앙값 261)으로
# 1:1 비교를 반복해 사용자가 직접 골랐다(tools/upscale_test.py, logs/upscale_test/20261123_214658):
#   AI 60%+원본 40% 블렌드 → 여전히 매끈 / AI+원본 질감 재주입 → 피부결 과함 / 엣지만 AI → 채택 기반.
#   엣지 AI 비중 100→90→85→80→75→70 중 70, 평평한 면 원본 결 강조 1.5→1.6→1.7→1.8배 중 1.8.
#   국소 대비(음영) 강조는 "나이 들어 보인다"로 제외.
# 윤곽·머리카락(엣지 마스크)은 AI 70% + 원본 확대 30%, 평평한 면은 원본 확대 + 원본 미세 결(고주파) 0.8배 추가.
_AI_EDGE_WEIGHT = 0.7        # 엣지에서 AI 비중
_AI_FLAT_DETAIL = 0.8        # 평평한 면에 더하는 원본 고주파 배율(1 + 0.8 = 결 1.8배)


def _ai_blend(ai_img, region, out_w, out_h):
    """AI 결과(ai_img, out 크기)를 원본 확대본과 엣지 마스크로 섞는다. 투명도는 ai_img 의 것을 유지한다."""
    import numpy as np
    from PIL import Image, ImageFilter
    scale = out_w / float(region.width)
    base = region.convert('RGB').resize((out_w, out_h), Image.BICUBIC if out_w > region.width else Image.LANCZOS)
    A = np.asarray(ai_img.convert('RGB'), dtype=np.float32)
    B = np.asarray(base, dtype=np.float32)
    # 엣지 마스크: 밝기 기울기 상위 30%~5% 구간을 0→1 로, 부드럽게 번지게(피부·천 잔결은 0 쪽)
    g = np.asarray(base.convert('L').filter(ImageFilter.GaussianBlur(max(1.0, scale * 0.5))), dtype=np.float32)
    gx = np.zeros_like(g)
    gy = np.zeros_like(g)
    gx[:, 1:-1] = g[:, 2:] - g[:, :-2]
    gy[1:-1, :] = g[2:, :] - g[:-2, :]
    mag = np.hypot(gx, gy)
    lo, hi = np.percentile(mag, 70), np.percentile(mag, 95)
    m = np.clip((mag - lo) / max(hi - lo, 1e-3), 0, 1)
    m = np.asarray(Image.fromarray((m * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(max(2.0, scale))),
                   dtype=np.float32)[..., None] / 255.0
    # 원본 미세 결: 원본 1픽셀이 확대본에서 차지하는 크기 정도의 고주파
    hp = B - np.asarray(base.filter(ImageFilter.GaussianBlur(max(0.8, scale * 0.6))), dtype=np.float32)
    w = _AI_EDGE_WEIGHT * m
    mix = w * A + (1 - w) * B + (1 - m) * _AI_FLAT_DETAIL * hp
    out = Image.fromarray(np.clip(mix + 0.5, 0, 255).astype(np.uint8))
    if ai_img.mode == 'RGBA':
        out.putalpha(ai_img.getchannel('A'))
    return out


_CROP_MAX_OVERSCAN = 8      # 틀 한 변이 이미지 한 변의 몇 배까지 허용할지(너무 크면 거의 전부가 블러 여백)
_PAD_BLUR_FRAC = 0.03       # 여백 블러 반경 = 틀 가로 × 이 값. 편집 화면(.crop-bg)의 blur 도 같은 비율로 맞춘다
_PAD_BG_ZOOM = 1.1          # 여백용 배경은 틀을 덮는 크기의 이 배로 키워 중앙을 자른다(블러 가장자리 번짐 가림) — 화면 CSS scale 과 동일


def _pad_region(im, x, y, w, h, out_w):
    """틀(x, y, w, h — 이미지 좌표, 이미지 밖으로 나가도 됨)을 이미지로 채우고, 이미지 밖 여백은 같은 이미지를
    틀에 꽉 차게(cover) 키워 블러한 것으로 채운 PIL 이미지를 돌려준다. 편집 화면의 미리보기와 같은 구성.
    틀이 매우 클 수 있어(세로로 긴 이미지 전체 = 수만 px) 저장 가로(out_w)보다 크면 그 크기로 줄여서 그린다 —
    호출부는 region.width 로 확대/축소를 판단한다."""
    from PIL import Image, ImageFilter
    W, H = im.size
    k = min(1.0, out_w / float(w))                  # 틀 → 작업 해상도 배율
    rw, rh = max(1, int(round(w * k))), max(1, int(round(h * k)))
    # 배경: 블러는 해상도가 필요 없으므로 아주 작게 만들어 블러한 뒤 키운다
    f = min(1.0, 256.0 / max(rw, rh))
    bw, bh = max(1, int(round(rw * f))), max(1, int(round(rh * f)))
    s = max(bw / float(W), bh / float(H)) * _PAD_BG_ZOOM
    sw, sh = max(bw, int(round(W * s))), max(bh, int(round(H * s)))
    small = im.convert('RGB').resize((sw, sh), Image.BILINEAR)
    l, t = (sw - bw) // 2, (sh - bh) // 2
    small = small.crop((l, t, l + bw, t + bh)).filter(ImageFilter.GaussianBlur(max(1.0, bw * _PAD_BLUR_FRAC)))
    bg = small.resize((rw, rh), Image.BICUBIC)
    if im.mode == 'RGBA':
        bg = bg.convert('RGBA')
    # 이미지가 틀과 겹치는 부분만 그 위에 올린다(틀 좌표 → 작업 해상도)
    ix0, iy0 = max(0, x), max(0, y)
    ix1, iy1 = min(W, x + w), min(H, y + h)
    if ix1 > ix0 and iy1 > iy0:
        px0, py0 = int(round((ix0 - x) * k)), int(round((iy0 - y) * k))
        px1, py1 = int(round((ix1 - x) * k)), int(round((iy1 - y) * k))
        pw, ph = max(1, px1 - px0), max(1, py1 - py0)
        part = im.crop((ix0, iy0, ix1, iy1))
        if (pw, ph) != part.size:
            part = part.resize((pw, ph), Image.LANCZOS)
        bg.paste(part, (px0, py0))
    return bg


_CROP_ROTATE = {90: 'ROTATE_270', 180: 'ROTATE_180', 270: 'ROTATE_90'}   # 시계 방향 각도 → PIL(반시계 기준) 전치


def _render_crop(src_path, box, out_w, out_h, ai=False, meta=None, rotate=0):
    """원본(EXIF 회전 반영)에서 box=(x, y, w, h)를 잘라 (out_w, out_h)로 리샘플한 PIL 이미지.
    rotate(0/90/180/270, 시계 방향 — 2026-11-05 편집 창 회전 버튼)면 원본을 먼저 돌리고, box 는 돌린 이미지 좌표다.
    ai=True 면 확대·축소와 상관없이 Real-ESRGAN 을 쓴다(원본이 흐릿할 때 노이즈·블록·흐림 정리용으로도 쓰므로 —
    2026-10-03 사용자 요청, 처음엔 확대일 때만 썼다). meta(dict)를 주면 {'ai_used': bool, 'ai_note': 사유}를 채운다."""
    from PIL import Image, ImageOps
    with Image.open(src_path) as im:
        im = ImageOps.exif_transpose(im)
        if rotate in _CROP_ROTATE:
            im = im.transpose(getattr(Image, _CROP_ROTATE[rotate]))
        W, H = im.size
        x, y, w, h = box
        # 틀은 이미지 밖으로 나갈 수 있다 — 세로로 긴 이미지는 좌우(2026-10-26), 가로로 긴 이미지는 위아래(2026-11-28)로,
        # 이미지 전체를 3:4 에 담도록 축소했을 때. 각 변은 이미지의 _CROP_MAX_OVERSCAN 배까지. 이미지 밖은 블러로 채운다.
        w = max(1, min(int(round(w)), int(W * _CROP_MAX_OVERSCAN)))
        h = max(1, min(int(round(h)), int(H * _CROP_MAX_OVERSCAN)))
        x = max(1 - w, min(int(round(x)), W - 1))
        y = max(1 - h, min(int(round(y)), H - 1))
        if im.mode not in ('RGB', 'RGBA'):
            has_alpha = im.mode in ('LA', 'PA') or (im.mode == 'P' and 'transparency' in im.info)
            im = im.convert('RGBA' if has_alpha else 'RGB')
        if x >= 0 and y >= 0 and x + w <= W and y + h <= H:
            region = im.crop((x, y, x + w, y + h))
        else:
            region = _pad_region(im, x, y, w, h, out_w)
        out = None
        if meta is not None:
            meta.update(ai_used=False, ai_note=None)
        if ai:
            try:
                ai_in = region
                max_in_w = min(out_w, _AI_MAX_INPUT_W)
                if region.width > max_in_w:   # 축소·1:1 이면 저장 크기로 먼저 줄여 넣는다(시간 제한) → AI 4배 → 저장 크기 (region 은 w 보다 작을 수 있다 — _pad_region)
                    ai_in = region.resize((max_in_w, max(1, round(region.height * max_in_w / region.width))), Image.LANCZOS)
                out = _ai_blend(_ai_upscale(ai_in, out_w, out_h), region, out_w, out_h)
                if meta is not None:
                    meta['ai_used'] = True
            except Exception as e:   # noqa: BLE001 — 실패하면 일반 확대로 저장한다
                import subprocess
                if meta is not None:
                    meta['ai_note'] = (f'AI 처리 시간 초과({_AI_TIMEOUT_SEC}초)' if isinstance(e, subprocess.TimeoutExpired)
                                       else str(e)[:120])
        if out is None and out_w > region.width:
            # 확대: BICUBIC 만, 선명화 없음(2026-10-03 사용자 요청). LANCZOS 는 확대 시 경계에 밝고 어두운 띠(링잉)를
            # 만들어 날카롭게 보인다. 경과: LANCZOS+UnsharpMask(1.0,50%) → BICUBIC+UnsharpMask(1.6) 20→15→12→9→5% → 없음.
            # move 실사진 8장 기준 날카로움(처음 방식=100%): 지금 66% / 5% 언샤프 68% / BILINEAR 53%(확연히 흐림).
            out = _soften_jaggies(region.resize((out_w, out_h), Image.BICUBIC))
        elif out is None:
            # 축소: LANCZOS 만으로 충분히 선명하다 — 추가 선명화는 과해진다
            out = region.resize((out_w, out_h), Image.LANCZOS)
        icc = im.info.get('icc_profile')
    return out, icc, (x, y, w, h), (W, H)


def _save_image(img, path, fmt, icc=None):
    kw = {}
    if icc:
        kw['icc_profile'] = icc
    if fmt == 'JPEG':
        img.convert('RGB').save(path, 'JPEG', quality=95, subsampling=0, optimize=True, **kw)
    elif fmt == 'PNG':
        # 무손실(압축 수준은 크기·속도만 바꾼다). 2026-10-03 optimize=True → compress_level=6 → 3:
        # move 실제 PNG 1080x1440 기준 저장 2,251ms → 196ms, 파일 +8% (자르기 확정이 매번 2~3초 걸리던 원인)
        img.save(path, 'PNG', compress_level=3, **kw)
    else:
        img.save(path, 'WEBP', quality=95, method=6, **kw)


def _schedule_curate_embed():
    """refine 이미지가 바뀌면(이동해 들어옴·자르기·되돌리기) 정리 화면용 임베딩/특징을 백그라운드로 갱신한다
    (app/image_curate.py schedule_embed — 마지막 요청 60초 뒤 한 번, 바뀐 파일만 GPU 계산). 실패해도 갤러리는 영향 없음.
    image_curate 가 이 모듈을 import 하므로 순환을 피하려고 여기서 늦게 import 한다."""
    try:
        from app.image_curate import schedule_embed
        schedule_embed()
    except Exception as e:  # noqa: BLE001
        print(f'[WARN] curate embed schedule failed: {e}')


@image_bp.route('/crop-image', methods=['POST'], endpoint='crop-image')
@login_required
# @_log_slow()   # 2026-10-11 끔 — 확대 렌더(특히 AI)는 원래 수 초~10초 걸려 매번 [느린요청] 경고가 찍혔다
def crop_image():
    """payload: dir, filename, box{x,y,w,h}(원본 픽셀, EXIF 회전 반영 후 좌표), unit(출력 = CROP_RATIO 각 항 × unit),
    rotate(0/90/180/270 시계 방향 — 있으면 box 는 그만큼 돌린 이미지 좌표),
    preview(true면 결과 이미지만 돌려주고 파일은 건드리지 않는다)."""
    if hasattr(current_user, 'username') and current_user.username == settings['GUEST_USERNAME']:
        return jsonify({'status': 'error', 'message': 'forbidden'}), 403
    p = request.get_json(silent=True) or {}
    dir_ = p.get('dir')
    filename = urllib.parse.unquote(p.get('filename') or '')
    if dir_ not in CROP_DIRS or not filename:
        return jsonify({'status': 'error', 'message': 'invalid dir/filename'}), 400
    base = DIR_CONFIG[dir_].base_dir
    try:
        src = safe_path_join(base, filename)
        b = p.get('box') or {}
        box = (float(b['x']), float(b['y']), float(b['w']), float(b['h']))
        unit = int(p.get('unit'))
        rotate = int(p.get('rotate') or 0) % 360
    except (ValueError, KeyError, TypeError):
        return jsonify({'status': 'error', 'message': 'invalid parameters'}), 400
    if rotate not in (0, 90, 180, 270):
        return jsonify({'status': 'error', 'message': 'invalid rotate'}), 400
    fmt = _CROP_FORMATS.get(os.path.splitext(src)[1].lower())
    if fmt is None or not os.path.isfile(src):
        return jsonify({'status': 'error', 'message': 'unsupported or missing file'}), 400
    unit = max(1, min(unit, CROP_MAX_UNIT))
    out_w, out_h = CROP_RATIO[0] * unit, CROP_RATIO[1] * unit

    with _timed('render'):
        meta = {}
        img, icc, used_box, orig_size = _render_crop(src, box, out_w, out_h, ai=bool(p.get('ai')), meta=meta,
                                                     rotate=rotate)

    if p.get('preview'):
        buf = io.BytesIO()
        _save_image(img, buf, fmt, icc)
        buf.seek(0)
        resp = send_file(buf, mimetype={'JPEG': 'image/jpeg', 'PNG': 'image/png'}.get(fmt, 'image/webp'))
        resp.headers['Cache-Control'] = 'no-store'
        return resp

    ver, err = _commit_crop(dir_, filename, base, src, img, icc, fmt, used_box, orig_size, unit, out_w, out_h, meta, rotate)
    if err:
        return jsonify({'status': 'error', 'message': err}), 409
    return jsonify({'status': 'success', 'v': ver, 'size': [out_w, out_h], 'box': list(used_box),
                    'original_size': list(orig_size), 'has_origin': True,
                    'ai_used': meta.get('ai_used', False), 'ai_note': meta.get('ai_note')})


def _commit_crop(dir_, filename, base, src, img, icc, fmt, used_box, orig_size, unit, out_w, out_h, meta, rotate=0):
    """렌더한 결과 img 를 src 에 저장하고 부수 처리(최초 원본 백업·썸네일·자르기 기록·AI 표시·편집 버전·임베딩 예약).
    crop_image 와 curate 의 '전체 AI 확정'(ai_reconfirm_full)이 같이 쓴다. (ver, None) 또는 (None, 오류 메시지)."""
    rel = os.path.relpath(src, os.path.realpath(base)).replace(os.sep, '/')
    st = os.stat(src)
    with _timed('backup'):
        backup = os.path.normpath(os.path.join(base, 'origin', rel))
        had_backup = os.path.exists(backup)
        if not had_backup:                    # 최초 원본만 보관(두 번째 편집부터는 이미 있는 백업을 유지)
            os.makedirs(os.path.dirname(backup), exist_ok=True)
            shutil.copy2(src, backup)
    with _timed('save'):
        tmp = src + '.croptmp'
        _save_image(img, tmp, fmt, icc)
        # Windows 는 다른 요청이 그 파일을 읽는 중(열린 핸들)이면 교체를 거부한다 — 잠깐 재시도하고,
        # 그래도 안 되면 원본은 그대로 두고 오류를 돌려준다.
        for attempt in range(5):
            try:
                os.replace(tmp, src)
                break
            except PermissionError:
                if attempt == 4:
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                    return None, '파일이 사용 중이라 저장하지 못했어요. 잠시 후 다시 시도해 주세요'
                time.sleep(0.3)
        os.utime(src, (st.st_atime, st.st_mtime))   # 원본 수정시각 유지 → 갤러리 순서 그대로
    with _timed('thumb'):
        _rebuild_thumb(base, rel, src)
    hist_key = f'{dir_}/{filename}'
    _adopt_moved_history(dir_, filename)   # 다시 자를 때도 최초 원본 좌표로 환산하려면 직전 기록이 필요하다
    # 회전해서 자른 틀은 최초 원본 좌표로 환산할 수 없다 — 기록을 지운다('원본으로 되돌리기' 후 이전 틀 복원만 안 됨)
    obox = None if rotate else _origin_box(hist_key, used_box, orig_size, had_backup)
    if obox is None:
        _crop_history.pop(hist_key, None)
    else:
        _crop_history[hist_key] = {'box': [round(v, 2) for v in obox], 'unit': unit, 'out': [out_w, out_h]}
    _save_crop_history()
    if meta.get('ai_used'):
        _ai_marks[hist_key] = int(time.time() * 1000)
        _save_ai_marks()
    ver = _bump_edit_version(dir_, filename)
    if dir_ == 'refine':
        _schedule_curate_embed()
    return ver, None


def ai_reconfirm_full(dir_, filename):
    """curate '전체 AI 확정' — 자르기 화면에서 '원본으로 되돌리기' → 'AI로 확정'을 차례로 누른 효과를 이미지 크기를
    바꾸지 않고 낸다(2026-12-01 사용자 요청). 지금 파일 크기(cw×ch)가 결과 크기다.
    - 원본 백업이 있고 마지막 확정 틀(원본 좌표)이 있으면 그 틀을 원본에서 다시 잘라 AI 로 만든다(= 되돌리기 후 이전 틀 복원 + AI 확정).
      틀 기록이 없으면 원본 전체를 쓰되, 가로세로 비율이 지금과 1% 넘게 다르면 크기를 지킬 수 없어 건드리지 않는다.
    - 백업이 없으면(한 번도 안 자른 이미지) 지금 이미지 전체를 같은 크기로 AI 처리한다.
    AI 가 실제로 못 돌았으면(시간 초과·실패) 아무것도 바꾸지 않는다 — 렌더를 먼저 하고 성공했을 때만 복원·저장한다.
    이미 AI 확정 표시(_ai_marks — 편집 창 'AI 업스케일' 배지)가 있으면 건드리지 않고 {'ok': False, 'skipped': True}.
    돌려주는 값: {'ok': bool, 'v': 버전, 'size': [w, h], 'note': 사유}"""
    from PIL import Image, ImageOps
    try:
        base, src, rel, backup = _crop_paths(dir_, filename)
    except ValueError:
        return {'ok': False, 'note': 'invalid dir/filename'}
    fmt = _CROP_FORMATS.get(os.path.splitext(src)[1].lower())
    if fmt is None or not os.path.isfile(src):
        return {'ok': False, 'note': '지원하지 않는 형식이거나 파일이 없어요'}

    def _size(path):
        with Image.open(path) as im:
            return ImageOps.exif_transpose(im).size

    _adopt_moved_history(dir_, filename)
    if f'{dir_}/{filename}' in _ai_marks:       # 'AI 업스케일' 배지(crop_info 의 ai)가 붙은 이미지는 건너뛴다(2026-12-01 사용자 요청)
        return {'ok': False, 'skipped': True, 'note': '이미 AI 확정된 이미지(AI 배지)'}
    cw, ch = _size(src)
    has_backup = os.path.isfile(backup)
    last = _crop_history.get(f'{dir_}/{filename}')
    render_src = backup if has_backup else src
    if has_backup:
        ow, oh = _size(backup)
        if last and last.get('box') and last['box'][2] > 0 and last['box'][3] > 0:
            box = tuple(float(v) for v in last['box'])
        elif abs(ow / oh - cw / ch) / (cw / ch) <= 0.01:
            box = (0.0, 0.0, float(ow), float(oh))
        else:
            return {'ok': False, 'note': '이전 틀 기록이 없고 원본 비율이 달라 크기를 유지할 수 없어요'}
    else:
        box = (0.0, 0.0, float(cw), float(ch))

    meta = {}
    with _timed('render'):
        img, icc, used_box, orig_size = _render_crop(render_src, box, cw, ch, ai=True, meta=meta)
    if not meta.get('ai_used'):
        return {'ok': False, 'note': 'AI 처리 실패 — ' + str(meta.get('ai_note') or '사유 없음')}

    if has_backup:                              # 원본으로 되돌리기(crop_restore 와 같은 처리) — 곧바로 결과로 덮어쓴다
        for attempt in range(5):
            try:
                os.replace(backup, src)
                break
            except PermissionError:
                if attempt == 4:
                    return {'ok': False, 'note': '파일이 사용 중이라 되돌리지 못했어요'}
                time.sleep(0.3)
        _crop_history.pop(f'{dir_}/{filename}', None)
        if _ai_marks.pop(f'{dir_}/{filename}', None) is not None:
            _save_ai_marks()
    ver, err = _commit_crop(dir_, filename, base, src, img, icc, fmt, used_box, orig_size,
                            max(1, round(cw / CROP_RATIO[0])), cw, ch, meta)
    if err:
        return {'ok': False, 'note': err}
    return {'ok': True, 'v': ver, 'size': [cw, ch], 'note': None}


def _rebuild_thumb(base, rel, src):
    """편집/복원 직후 썸네일을 다시 만든다. utils/image_thumbs.py 와 같은 규칙: 이미 작으면(100KB 이하)
    썸네일 없이 원본을 그대로 보내고, 썸네일이 원본보다 커지면 만들지 않는다."""
    from utils.image_thumbs import make_thumb, thumb_path, SMALL_BYTES
    tp = os.path.normpath(thumb_path(base, rel))
    size = os.path.getsize(src)
    data = None if size <= SMALL_BYTES else make_thumb(src)
    if data is None or len(data) >= size:
        if os.path.exists(tp):
            os.remove(tp)
        return
    os.makedirs(os.path.dirname(tp), exist_ok=True)
    with open(tp + '.tmp', 'wb') as f:
        f.write(data)
    os.replace(tp + '.tmp', tp)


def _bump_edit_version(dir_, filename):
    """캐시 회피용 버전값(편집/복원 시각)을 기록하고 돌려준다.
    밀리초 단위 + 같은 파일은 항상 이전 값보다 크게 — 초 단위였을 때 확정과 되돌리기가 같은 1초 안에 일어나면
    버전값이 같아져, 브라우저가 되돌린 원본 대신 방금 받은 잘린 이미지를 캐시에서 그대로 보여줬다(틀이 엉뚱하게 튐)."""
    key = f'{dir_}/{filename}'
    ver = max(int(time.time() * 1000), int(_edit_versions.get(key) or 0) + 1)
    _edit_versions[key] = ver
    _save_edit_versions()
    return ver


def _save_edit_versions():
    try:
        os.makedirs(os.path.dirname(_EDIT_VER_PATH), exist_ok=True)
        with open(_EDIT_VER_PATH + '.tmp', 'w', encoding='utf-8') as f:
            json.dump(_edit_versions, f, ensure_ascii=False)
        os.replace(_EDIT_VER_PATH + '.tmp', _EDIT_VER_PATH)
    except OSError as e:
        print(f'[WARN] edit version save failed: {e}')


def _origin_path(dir_, rel):
    return os.path.normpath(os.path.join(DIR_CONFIG[dir_].base_dir, 'origin', rel))


def _carry_crop_origin(src_dir, src_rel, dst_dir, dst_rel):
    """이미지를 다른 갤러리로 옮길 때(move ↔ refine 등) 그 이미지의 원본 백업(origin/)·자르기 기록·편집 버전도
    같이 옮긴다(2026-10-10). 예전엔 잘린 파일만 옮겨져 원본이 move/origin/ 에 남았고, refine 에서는 원본을 볼 방법이
    없었다. 옮겨오는 파일에 원본이 없는데 도착지에 같은 이름의 백업이 있으면 그건 다른(예전) 파일의 원본이다 —
    그대로 두면 '원본으로 되돌리기'가 엉뚱한 이미지를 되살리므로 origin/_orphan/ 으로 비켜 둔다
    (UNC 경로는 휴지통이 없어 send2trash 가 영구 삭제될 수 있어 지우지 않는다)."""
    if dst_dir not in CROP_DIRS:
        return
    src_bk = _origin_path(src_dir, src_rel) if src_dir in CROP_DIRS else None
    dst_bk = _origin_path(dst_dir, dst_rel)
    if src_bk and os.path.isfile(src_bk):
        os.makedirs(os.path.dirname(dst_bk), exist_ok=True)
        try:
            os.replace(src_bk, dst_bk)        # 같은 볼륨이면 이름만 바뀐다(도착지에 옛 백업이 있으면 덮는다)
        except OSError:
            shutil.move(src_bk, dst_bk)
    elif os.path.isfile(dst_bk):
        orphan = os.path.normpath(os.path.join(DIR_CONFIG[dst_dir].base_dir, 'origin', '_orphan',
                                               f'{int(time.time())}_{os.path.basename(dst_rel)}'))
        os.makedirs(os.path.dirname(orphan), exist_ok=True)
        os.replace(dst_bk, orphan)

    sk, dk = f'{src_dir}/{src_rel}', f'{dst_dir}/{dst_rel}'
    hist = _crop_history.pop(sk, None)
    stale = _crop_history.pop(dk, None)
    if hist is not None:
        _crop_history[dk] = hist
    if hist is not None or stale is not None:
        _save_crop_history()
    # AI 확정 기록도 따라간다(도착지에 남은 같은 이름의 옛 기록은 다른 이미지 것이라 버린다)
    ai_mark = _ai_marks.pop(sk, None)
    ai_stale = _ai_marks.pop(dk, None)
    if ai_mark is not None:
        _ai_marks[dk] = ai_mark
    if ai_mark is not None or ai_stale is not None:
        _save_ai_marks()
    # 편집 버전(캐시 회피용 v)은 새로 올린다 — 도착지 URL 로 예전에 본 같은 이름의 다른 이미지가 브라우저 캐시에서 나오지 않게
    had_ver = _edit_versions.pop(sk, None) is not None
    if had_ver or dk in _edit_versions:
        _bump_edit_version(dst_dir, dst_rel)   # 저장까지 한다


def _crop_paths(dir_, filename):
    """(base, src, rel, backup) — 잘못된 dir/경로면 ValueError."""
    if dir_ not in CROP_DIRS or not filename:
        raise ValueError('invalid dir/filename')
    base = DIR_CONFIG[dir_].base_dir
    src = safe_path_join(base, filename)
    rel = os.path.relpath(src, os.path.realpath(base)).replace(os.sep, '/')
    backup = os.path.normpath(os.path.join(base, 'origin', rel))
    return base, src, rel, backup


@image_bp.route('/crop-info', methods=['GET'], endpoint='crop-info')
@login_required
def crop_info():
    """편집 창이 '원본으로 되돌리기' 버튼을 보일지 정하는 용도 — origin/ 에 백업이 있는지.
    ai: AI(Real-ESRGAN)로 확정한 적이 있는지(_ai_marks) — 편집 창 'AI' 배지용."""
    dir_ = request.args.get('dir')
    filename = urllib.parse.unquote(request.args.get('filename') or '')
    try:
        _, _, _, backup = _crop_paths(dir_, filename)
    except ValueError:
        return jsonify({'status': 'error', 'message': 'invalid dir/filename'}), 400
    ai = f'{dir_}/{filename}' in _ai_marks
    # ov: 원본 백업의 수정시각 — 원본 보기 URL 의 캐시 회피용(같은 이름에 다른 원본이 들어오면 값이 바뀐다)
    try:
        ov = int(os.path.getmtime(backup))
    except OSError:
        return jsonify({'status': 'success', 'has_origin': False, 'ai': ai})
    return jsonify({'status': 'success', 'has_origin': True, 'ov': ov, 'ai': ai})


@image_bp.route('/crop-restore', methods=['POST'], endpoint='crop-restore')
@login_required
@_log_slow()
def crop_restore():
    """origin/ 의 백업을 원래 자리로 되돌린다(백업 파일을 그대로 옮기므로 내용·수정시각 모두 최초 원본).
    되돌린 뒤에는 백업이 없어지고, 다시 자르면 그때 새로 백업된다."""
    if hasattr(current_user, 'username') and current_user.username == settings['GUEST_USERNAME']:
        return jsonify({'status': 'error', 'message': 'forbidden'}), 403
    p = request.get_json(silent=True) or {}
    dir_ = p.get('dir')
    filename = urllib.parse.unquote(p.get('filename') or '')
    try:
        base, src, rel, backup = _crop_paths(dir_, filename)
    except ValueError:
        return jsonify({'status': 'error', 'message': 'invalid dir/filename'}), 400
    if not os.path.isfile(backup):
        return jsonify({'status': 'error', 'message': '되돌릴 원본 백업이 없어요'}), 404
    with _timed('restore'):
        for attempt in range(5):           # 다른 요청이 파일을 읽는 중이면 Windows 가 교체를 거부한다
            try:
                os.replace(backup, src)
                break
            except PermissionError:
                if attempt == 4:
                    return jsonify({'status': 'error', 'message': '파일이 사용 중이라 되돌리지 못했어요. 잠시 후 다시 시도해 주세요'}), 409
                time.sleep(0.3)
    with _timed('thumb'):
        _rebuild_thumb(base, rel, src)
    ver = _bump_edit_version(dir_, filename)
    # 마지막 확정 틀(원본 좌표)을 돌려줘서 편집 창이 같은 틀을 다시 씌우게 한다. 원본으로 돌아갔으니 기록은 지운다
    # (다음 확정은 원본에서 새로 시작 → 그때 다시 기록된다).
    _adopt_moved_history(dir_, filename)
    last = _crop_history.pop(f'{dir_}/{filename}', None)
    _save_crop_history()
    if _ai_marks.pop(f'{dir_}/{filename}', None) is not None:   # 최초 원본으로 돌아갔으니 AI 기록도 지운다
        _save_ai_marks()
    if dir_ == 'refine':
        _schedule_curate_embed()
    return jsonify({'status': 'success', 'v': ver, 'has_origin': False,
                    'last_crop': {'box': last['box'], 'unit': last['unit']} if last else None})


# @image_bp.route('/delete-images/<path:filename>', methods=['POST'], endpoint='delete-images')
# 어디서 사용하는지 확인 필요
@image_bp.route('/delete-images', methods=['POST'], endpoint='delete-images')
@login_required
def delete_images():
    # images_to_delete = request.form.getlist('images[]')
    dir = request.args.get('dir')
    data = request.get_json()
    # 'account/p/{파일명}'
    images_to_delete = data.get("images", [])

    batch_runner.scheduler.add_job(
        delete_images_task,
        trigger='date',
        run_date=datetime.now(),
        args=[images_to_delete, dir],
        executor='io',
        id=f"delete_images_{time.time_ns()}",
        replace_existing=False
    )

    # 루프가 끝난 뒤 한 번에 삭제(모든 중복 제거, in-place 갱신으로 참조 유지)
    to_delete = set(images_to_delete)
    if dir in DIR_CONFIG:
        arr = DIR_CONFIG[dir].image_arr
        if arr:
            arr[:] = [p for p in arr if p not in to_delete]
    elif dir == 'refine' and refined_image_arr:
        refined_image_arr[:] = [p for p in refined_image_arr if p not in to_delete]

    search = (data.get("search") or "").strip()
    page = int(data.get("page", 1))
    if search:
        page = 1
    # if dir == 'image2':
    #     global ig_image_arr
    #     ig_image_arr = ig_image_arr[LIMIT_PAGE_NUM:]
    #     total_pages = (len(ig_image_arr) + LIMIT_PAGE_NUM-1) // LIMIT_PAGE_NUM
    #
    #     return render_template('image_list.html', images=ig_image_arr[:LIMIT_PAGE_NUM], page=page, title=None,
    #                            total_pages=total_pages, images_length=len(ig_image_arr), dir=dir,
    #                            selected_dir=None, dir_list=[], version=int(time.time()))
    # else:
    #     return redirect(url_for('image.image_list', page=page, dir=dir))

    # return redirect(url_for('image.image_list', page=page, dir=dir))
    # return jsonify(redirect=url_for('image.image_list', page=page, dir=dir)), 200
    return jsonify({"redirect": url_for('image.image_list', page=page, dir=dir, search=search or None)}), 200 # 명시적 표기








IMAGE_CACHE_SECONDS = 60 * 60 * 24   # 갤러리 이미지 브라우저 캐시(1일) — 같은 이미지를 다시 볼 때 재요청을 줄인다


def _send_cached(directory, filename):
    """send_from_directory + 브라우저 캐시. 로그인이 필요한 이미지라 공용(프록시) 캐시는 막고 private으로만 둔다.
    ETag/Last-Modified는 그대로라 만료 후에는 304로 재검증된다.
    본문은 nginx 가 보낸다(X-Accel-Redirect) — 이유는 app/accel.py."""
    return send_from_directory_accel(directory, filename, max_age=IMAGE_CACHE_SECONDS, private=True)


@image_bp.route('/images')
@login_required
@_log_slow()
def get_image():
    filename = request.args.get('filename')
    if not filename:
        # 잘린 URL(예: 'filenam…_xxx.png' 처럼 말줄임표가 들어간 주소를 붙여넣은 경우)로 filename 파라미터가
        # 없으면 unquote_plus(None) 에서 500 이 났다 — 잘못된 요청이므로 400 으로 답한다.
        abort(400, 'filename required')
    filename = urllib.parse.unquote_plus(filename)
    dir = request.args.get('dir')
    selected_dir = request.args.get('selected_dir', '')
    original = request.args.get('original', '') in ('1', 'true')

    market = request.args.get('market') or ''
    directory = DIRECTORY_MAP.get(market.lower())


    if dir in DIR_CONFIG:
        base_dir = DIR_CONFIG[dir].base_dir
    elif dir == 'refine':
        base_dir = REF_IMAGE_DIR
    elif dir == 'trip':
        base_dir = TRIP_IMAGE_DIR
    elif dir == 'temp':
        base_dir = TEMP_IMAGE_DIR
        if selected_dir:
            base_dir = os.path.join(TEMP_IMAGE_DIR, selected_dir)
    elif dir == 'stock':
        if directory is not None:
            return _send_cached(directory, filename)  # 없으면 함수가 404를 응답함
        else:
            abort(404)  # 유효하지 않은 market 값에 대해 404 에러 반환
    else:
        abort(400, 'Invalid dir')

    if request.args.get('origin') == '1' and dir in CROP_DIRS:
        # 자르기 전 원본 백업(<base>/origin/<파일명>) — 슬라이드쇼의 원본/현재 토글(static/js/image.js)
        return _send_cached(os.path.join(base_dir, 'origin'), filename)

    if original:
        # 원본 요청 시 썸네일을 건너뛰고 원본 파일을 바로 반환
        return _send_cached(base_dir, filename)

    # thumb 서브디렉토리에 동일 이름 .webp 있으면 우선 반환
    thumb_dir = os.path.join(base_dir, 'thumb')
    if not os.path.isdir(thumb_dir):
        # raise FileNotFoundError(f"thumb_dir이 존재하지 않습니다: {thumb_dir}")
        return _send_cached(base_dir, filename)

    name_without_ext, _ = os.path.splitext(filename)
    webp_path = os.path.join(thumb_dir, name_without_ext + '.webp')
    if os.path.exists(webp_path):
        return _send_cached(thumb_dir, name_without_ext + '.webp')

    return _send_cached(base_dir, filename)

@image_bp.route('/motion')
@login_required
@_log_slow()
def get_motion_video():
    """갤럭시 모션포토에 들어 있는 영상(H.264 로 변환해 캐시한 mp4). 모션포토가 아니면 404.
    처음 요청 때만 추출·변환(약 1초)하고 이후엔 thumb/<이름>.motion-av.mp4 를 바로 보낸다 — app/motion_photo.py"""
    filename = request.args.get('filename')
    if not filename:
        abort(400, 'filename required')
    filename = urllib.parse.unquote_plus(filename)
    dir = request.args.get('dir')
    selected_dir = request.args.get('selected_dir', '')
    try:
        if dir == 'temp':
            base_dir = safe_path_join(TEMP_IMAGE_DIR, selected_dir) if selected_dir else TEMP_IMAGE_DIR
        elif dir == 'trip':
            base_dir = TRIP_IMAGE_DIR
        elif dir in DIR_CONFIG:
            base_dir = DIR_CONFIG[dir].base_dir
        else:
            abort(400, 'Invalid dir')
        src_path = safe_path_join(base_dir, filename)
    except ValueError:
        abort(400, 'Invalid filename')
    if not os.path.isfile(src_path):
        abort(404)
    out = ensure_motion_video(src_path)
    if not out:
        abort(404)
    return _send_cached(os.path.dirname(out), os.path.basename(out))


@image_bp.route('/shuffle/ref-images', methods=['POST'], endpoint='shuffle/ref-images')
@login_required
def shuffle_image():
    dir = request.args.get('dir')
    page = int(request.args.get('page', 1))

    initialize_shuffle_images()

    # return jsonify({'status': 'success'})
    return jsonify({"redirect": url_for('image.image_list', page=page, dir=dir)}), 200 # 명시적 표기


@image_bp.route('/shuffle/ref-images/restore', methods=['POST'], endpoint='shuffle/ref-images/restore')
@login_required
def restore_image_order():
    dir = request.args.get('dir')
    page = int(request.args.get('page', 1))

    restore_original_images()

    return jsonify({"redirect": url_for('image.image_list', page=page, dir=dir)}), 200


###################### stock ##########################

@image_bp.route('/stock-graph-list/<market>', methods=['GET'], endpoint='stock-graph-list')
@login_required
def stock_graph_list(market):
    directory = DIRECTORY_MAP.get(market.lower())
    page = int(request.args.get('page', 1))
    start = (page - 1) * LIMIT_PAGE_NUM

    if directory is not None:
        images = get_stock_graphs(directory, start, LIMIT_PAGE_NUM)
    else:
        abort(404)  # 유효하지 않은 market 값에 대해 404 에러 반환

    images_length = len(os.listdir(directory))
    total_pages = (images_length + LIMIT_PAGE_NUM-1) // LIMIT_PAGE_NUM

    # print(market, directory, total_pages, images)
    return render_template(
        # 'stock_graph_list.html',
        'image_list.html',
        dir='stock', images=images, page=page, total_pages=total_pages, market=market,
        images_length = images_length,
        version=int(time.time())
    )

@image_bp.route('/stock-graphs/<market>/<filename>', endpoint='stock-graphs')
@login_required
def get_stock_graph(market, filename):
    directory = DIRECTORY_MAP.get(market.lower())

    if market.lower() == 'interest':
    # if market.lower() == 'interest' or market.lower() == 'kospil':
        # directory = DIRECTORY_MAP.get('interest')
        # URL 인코딩된 파일명 대응
        filename = unquote(filename)

        match = re.match(r"^(\d{4})(\d{2})(\d{2})", filename)
        if not match:
            abort(404)

        year, month, day = match.groups()
        target_dir = os.path.join(directory, year, month, day)
    else:
        target_dir = directory

    if target_dir is not None:
        return send_from_directory(target_dir, filename)
    else:
        abort(404)  # 유효하지 않은 market 값에 대해 404 에러 반환

@image_bp.route('/move-stock-image/<market>/<path:filename>', methods=['POST'], endpoint='move-stock-image')
@login_required
def move_stock_image(market, filename):
    # filename = unquote(filename)  # URL 디코딩 처리
    directory = DIRECTORY_MAP.get(market.lower())
    filename = unquote(filename)

    if directory is None:
        return jsonify({'status': 'error', 'message': 'Invalid market specified'}), 400

    try:
        src_path = safe_path_join(directory, filename)
    except ValueError:
        return jsonify({'status': 'error', 'message': 'Invalid filename'}), 400
    # dest_path = os.path.join(MOVE_DIR, filename)
    if os.path.exists(src_path):
        try:
            # shutil.move(src_path, dest_path)
            send2trash(src_path)
            return jsonify({'status': 'success'})
        except Exception as e:
            return jsonify({'status': 'error', 'message': str(e)}), 500
    else:
        return jsonify({'status': 'error', 'message': 'File not found'}), 404


# ── 예측종목(LightGBM) ──────────────────────────────────────────────────────
# job/multi_kor_stocks_lgbm.py, job/multi_us_stocks_lgbm.py (AutoSales.py) 결과.
# 시장당 폴더 1개(F:\lgbm_stocks, F:\lgbm_stocks_us)에 파일이 그대로 쌓인다 — 위 kospi/nasdaq와
# 같은 방식. 날짜 조회는 폴더가 아니라 파일명 앞의 YYYYMMDD를 파싱해서 한다.
# [2026-09-21] kr_watch = 트랙 B(관찰 목록). ⚠️ 매수 신호가 아니다 —
# AutoSales.py의 job/multi_kor_stocks_lgbm.py는 매수 신호(트랙 A)가 0건인 날에만
# raw 상위 2개를 이 폴더에 넣는다. 실측 실행 건당 -0.79%로 사면 평균적으로 손해다.
# 사이드카 json의 "track" 필드가 "alert"/"watch"로 구분되므로 화면에서 반드시 구분해 렌더할 것.
LGBM_DIR_MAP = {
    'kr': r'F:\lgbm_stocks',
    'us': r'F:\lgbm_stocks_us',
    'kr_watch': r'F:\lgbm_stocks_watch',
}
LGBM_FILENAME_DATE_RE = re.compile(r'^(\d{8})')


def _lgbm_available_dates(directory):
    if not os.path.isdir(directory):
        return []
    dates = set()
    for name in os.listdir(directory):
        m = LGBM_FILENAME_DATE_RE.match(name)
        if m:
            dates.add(m.group(1))
    return sorted(dates, reverse=True)


@image_bp.route('/lgbm-stocks/<market>', methods=['GET'], endpoint='lgbm-stock-list')
@login_required
def lgbm_stock_list(market):
    market = market.lower()
    directory = LGBM_DIR_MAP.get(market)
    if directory is None:
        abort(404)

    dates = _lgbm_available_dates(directory)
    date_str = request.args.get('date') or (dates[0] if dates else datetime.today().strftime('%Y%m%d'))
    if not re.fullmatch(r'\d{8}', date_str):
        abort(400)

    page = int(request.args.get('page', 1))
    start = (page - 1) * LIMIT_PAGE_NUM

    if os.path.isdir(directory):
        all_names = [f for f in os.listdir(directory) if f.startswith(date_str)
                     and os.path.isfile(os.path.join(directory, f))]
        images_length = len(all_names)
        # get_stock_graphs()는 디렉터리 전체를 대상으로 정렬하므로, 이 날짜 파일만 걸러낸
        # 리스트는 직접 정렬한다 — 확률(파일명의 %) 내림차순.
        def _proba_key(filename):
            m = re.search(r'\[\s*([-+]?\d+\.\d+)%\s*\]', filename)
            return -float(m.group(1)) if m else 0.0
        all_names.sort(key=_proba_key)
        images = all_names[start:start + LIMIT_PAGE_NUM]
    else:
        images, images_length = [], 0
    total_pages = max(1, (images_length + LIMIT_PAGE_NUM - 1) // LIMIT_PAGE_NUM)

    # [2026-10-08] 국장 시장 국면 상태 — AutoSales.py job/multi_kor_stocks_lgbm.py가 매 실행마다
    # F:\lgbm_stocks\_status_kr.json에 남긴다. 매수 신호가 없는 날 "고장인지, 국면 때문인지"를
    # 화면에서 바로 보이게 한다(최고 점수 vs 임계값, 변동성/추세). 없거나 깨져도 화면은 정상 렌더.
    regime = None
    if market in ('kr', 'kr_watch'):
        try:
            with open(os.path.join(LGBM_DIR_MAP['kr'], '_status_kr.json'), encoding='utf-8') as f:
                regime = json.load(f)
        except Exception:
            regime = None

    return render_template(
        'lgbm_stock_list.html',
        market=market, date=date_str, dates=dates,
        images=images, page=page, total_pages=total_pages,
        images_length=images_length, regime=regime,
        version=int(time.time()),
    )


@image_bp.route('/lgbm-stocks/<market>/<filename>', endpoint='lgbm-stock-graph')
@login_required
def get_lgbm_stock_graph(market, filename):
    market = market.lower()
    directory = LGBM_DIR_MAP.get(market)
    if directory is None:
        abort(404)
    return send_from_directory(directory, filename)

