from flask import Blueprint, render_template, request, jsonify
from urllib.parse import urlencode
import os
from datetime import datetime
from flask_login import login_required
from config.config import settings
from zipfile import ZipFile
from utils.ffmpeg.generate_thumbnail import convert_file
from utils.ffmpeg.webm_to_mp4 import convert_webm_to_mp4
from .image import clean_filename
import uuid
import time
from mimetypes import guess_type


upload = Blueprint('upload', __name__)

TEMP_IMAGE_DIR = settings['TEMP_IMAGE_DIR']
HTM_DIRECTORY = settings['HTM_DIRECTORY']
TT_DIRECTORY = settings['TT_DIRECTORY']

IMAGE_EXTENSIONS = {'.jpg', '.jpeg', '.png', '.gif', '.bmp', '.webp', '.tiff', '.jfif'}
VIDEO_EXTENSIONS = {'.mp4', '.mov', '.avi', '.mkv', '.wmv', '.webm'}
ARCHIVE_EXTENSIONS = {'.zip'}
# title='htm' 버킷은 웹페이지 스냅샷 저장용으로 html 업로드가 의도된 기능이라 별도 허용
HTML_EXTENSIONS = {'.html', '.htm', '.mhtml'}
ALLOWED_UPLOAD_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS | ARCHIVE_EXTENSIONS
# 이 title(temp 하위 폴더)에 올리는 파일은 썸네일을 만들지 않는다 — 사진이 아니라 작업 자료
THUMB_EXCLUDE_TITLES = {'유틸'}

@upload.route('/', methods=['GET'])
@login_required
def get_file_upload_html():
    title = request.args.get('title')
    title_list = sorted([d for d in os.listdir(TEMP_IMAGE_DIR) if os.path.isdir(os.path.join(TEMP_IMAGE_DIR, d))])
    return render_template('file_uploader.html', title_list=title_list, previous_title=title, version=int(time.time()))

def _save_one(file, index, total_files, title, target_dir):
    """업로드 파일 1개를 처리하고 (saved_info 목록, 거부 사유 or None) 을 돌려준다.
    예외는 호출자가 파일 단위로 잡는다."""
    # 경로 이동(../) 및 구분자 제거: 클라이언트가 보낸 filename은 전적으로 신뢰 불가
    filename = clean_filename(os.path.basename(file.filename))
    name, ext = os.path.splitext(filename)
    # UUID 생성
    name = name[:50]  # 원본 파일명이 과도하게 길면 경로 제한(260자)에 걸림 — 앞부분만 유지
    uuid_filename = f"{name}_{uuid.uuid4().hex}{ext.lower()}"
    file_ext = os.path.splitext(filename)[1].lower()
    allowed_extensions = ALLOWED_UPLOAD_EXTENSIONS | (HTML_EXTENSIONS if title == 'htm' else set())

    if file_ext not in allowed_extensions:
        return [], "허용되지 않은 확장자"

    saved = []
    # 압축 파일인 경우
    if file_ext in ARCHIVE_EXTENSIONS:
        # 임시로 업로드된 압축파일 저장
        archive_path = os.path.join(target_dir, filename)
        file.save(archive_path)

        # 압축 해제 후, 추출된 파일들의 경로를 saved_files에 추가
        try:
            with ZipFile(archive_path, 'r') as zip_ref:
                zip_ref.extractall(target_dir)
                # zip 내부 파일도 확장자 화이트리스트 재검증(허용 안 된 파일은 즉시 삭제)
                extracted_paths = []
                for extracted_file in zip_ref.namelist():
                    full_extracted_path = os.path.join(target_dir, extracted_file)
                    if not os.path.isfile(full_extracted_path):
                        continue
                    if os.path.splitext(extracted_file)[1].lower() not in allowed_extensions:
                        os.remove(full_extracted_path)
                        continue
                    extracted_paths.append(full_extracted_path)
                # 압축 파일 안의 파일에는 썸네일을 만들지 않는다 — 하위 폴더마다 thumb/ 이 따로 생기는데
                # 갤러리는 <선택한 폴더>/thumb/<상대경로> 에서 찾으므로 어차피 쓰이지 않는다.
                for extracted_path in extracted_paths:
                    mime_type, _ = guess_type(filename)
                    saved.append({
                        "name": filename,
                        "type": mime_type or "application/octet-stream"
                    })
        except Exception as e:
            current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S,%f")[:-3]
            print(f"### {current_time} - Error while extracting {archive_path}: {e}")
        finally:
            # 압축 해제 후 임시 압축파일은 삭제 (필요시)
            if os.path.exists(archive_path):
                os.remove(archive_path)

    # 영상통화 녹화일 경우
    elif file_ext in ['.webm']:
        file_path = os.path.join(target_dir, f"{uuid_filename}")
        file.save(file_path)
        if os.path.getsize(file_path) < 1024:  # 1KB 이하라면 사실상 빈 파일
            os.remove(file_path)
            return [], "업로드된 파일이 손상되었거나 비어 있습니다."
        mp4_path = convert_webm_to_mp4(file_path, target_dir)
        mime_type, _ = guess_type(uuid_filename)
        saved.append({
            "name": uuid_filename,
            "type": mime_type or "application/octet-stream",
            "mp4_file": mp4_path,
        })
    else:
        file_path = os.path.join(target_dir, f"{uuid_filename}")
        file.save(file_path)
        if title not in THUMB_EXCLUDE_TITLES:
            try:
                convert_file(file_path, index, total_files)
            except Exception as e:
                # 썸네일 실패가 원본 저장 성공을 가리거나 뒤 파일 처리를 막으면 안 된다
                print(f"⚠️ 썸네일 생성 실패(원본은 저장됨): {uuid_filename}: {e}")
        mime_type, _ = guess_type(uuid_filename)
        params = {
            'filename': uuid_filename,
            'dir': 'temp',
            'selected_dir': title
        }
        query_str = urlencode(params)  # filename, title 값만 알아서 인코딩
        url = f"https://chickchick.kr/image/images?{query_str}"
        saved.append({
            "name": uuid_filename,
            "type": mime_type or "application/octet-stream",
            "url": url
        })
    return saved, None


@upload.route('/', methods=['POST'], strict_slashes=False)
@login_required
def upload_file():
    try:
        if 'files[]' not in request.files:
            return jsonify({"error": "No file uploaded"}), 400

        uploaded_files = request.files.getlist("files[]")  # Uppy로 업로드된 파일 리스트
        title = request.form.get("title", "no_title")  # 'title' 데이터 받기
        if title == "":
            title = "no_title"
        title = clean_filename(os.path.basename(title))  # 경로 이동(../) 및 구분자 제거
        saved_files = []
        rejected = []  # [{"name":..., "reason":...}] — 거부/실패한 파일 (화면·로그로 확인용)

        # 지정한 타이틀로 하위 디렉토리 생성
        target_dir = os.path.join(TEMP_IMAGE_DIR, title)
        if title == 'htm':
            target_dir = HTM_DIRECTORY
        elif title == 'tt':
            target_dir = TT_DIRECTORY

        os.makedirs(target_dir, exist_ok=True)  # 디렉토리 생성

        total_files = len(uploaded_files)
        print(f"[upload] title={title} 수신 {total_files}개")
        for index, file in enumerate(uploaded_files, start=1):
            if not (file and file.filename):  # 파일명이 없으면 건너뜀
                rejected.append({"name": "", "reason": "파일명 없음"})
                continue
            # 2026-11-25: 파일 단위로 예외를 잡는다. 종전엔 한 파일에서 예외가 나면 요청 전체가 500이 되어
            # 뒤 파일이 저장되지 않았고(91개 중 41개만 저장된 사고), webm 은 첫 파일에서 바로 return 했다.
            try:
                saved, reason = _save_one(file, index, total_files, title, target_dir)
            except Exception as e:
                saved, reason = [], f"{type(e).__name__}: {e}"
                print(f"### ❌ [upload] {index}/{total_files} 저장 실패 {file.filename}: {reason}")
            if reason:
                rejected.append({"name": file.filename, "reason": reason})
                print(f"[upload] {index}/{total_files} 거부/실패 {file.filename}: {reason}")
            saved_files.extend(saved)

        print(f"[upload] title={title} 완료: 수신 {total_files} / 저장 {len(saved_files)} / 거부·실패 {len(rejected)}")

        # 영상통화 녹화(webm 1개) 업로드는 종전 응답 형식을 유지한다 (클라이언트가 mp4_file 을 사용)
        if total_files == 1 and saved_files and saved_files[0].get("mp4_file"):
            return jsonify({"result": "success", "mp4_file": saved_files[0]["mp4_file"]})

        return jsonify({"status": "success", "files": saved_files, "rejected": rejected,
                        "received": total_files})
    except Exception as e:
        current_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S,%f")[:-3]
        print(f"### {current_time} - ❌ 업로드 처리 중 오류: {e}")
        return jsonify({"error": "업로드 중 오류가 발생했습니다."}), 500
