"""자른/확대한 버전 ↔ 원본 중복 찾기 (2026-11-23 사용자 요청).

    venv_imgml/Scripts/python.exe tools/image_curate/crop_dups.py          # 증분(바뀐 쌍만)
    venv_imgml/Scripts/python.exe tools/image_curate/crop_dups.py --full   # 전부 다시

문제: 중복 탭은 CLIP 유사도 ≥ 0.97(scoring.DUP_THR)만 묶는데, 같은 사진을 더 확대해서 자른 버전은 CLIP 이
0.87~0.96 으로 떨어진다. 그 구간엔 같은 촬영의 연속 컷·무관한 인물 사진도 흔해서(app/image_curate.py 유사 검색 설명:
가장 비슷한 1장 중앙값 0.904) 기준만 낮출 수는 없다.

방법: CLIP 으로 후보만 좁히고(각 이미지의 상위 K_NEIGHBORS 이웃 중 유사도 CAND_LO 이상, DUP_THR 미만) 픽셀로 확인한다.
  1) SIFT 특징 정합 + RANSAC 닮음변환(확대·이동·회전) — 자르기/확대는 정확히 이 변환이다
  2) 한 장을 변환해 다른 장에 겹치고, 겹친 영역의 흑백 정규화 상관(NCC). 같은 사진이면 0.99 안팎(필터·문구·스티커가
     얹혀도 0.95 이상), 연속 컷(윙크·살짝 다른 포즈)은 배경이 같아 특징은 맞아도 0.5~0.93 에 머문다.

채택 기준 근거(2026-11-23 실측, refine 3,449장, 후보 22,796쌍 — 특징 192초 + 검증 260초):
  - NCC ≥ 0.95 인 33쌍을 눈으로 확인: 전부 같은 사진(확대 0.61~1.40배 자르기, 문구·스티커 추가본 포함).
    그중 CLIP 최저 0.871 — 이 구간을 지금 중복 탭은 전혀 못 잡는다.
  - NCC 0.80~0.95 는 대부분 연속 컷이라 뺐다(워터마크만 다른 같은 사진 1~2쌍도 여기 있지만 정밀도 우선).
  - NCC 0.963 이지만 정합점 42개·회전 1.1° 인 1쌍은 윙크만 다른 연속 컷 → MIN_INLIERS 80(나머지 진짜 쌍은 최소 175).
  - 회전은 진짜 쌍 전부 0° — 자르기에는 회전이 없어서 MAX_ROT 3° 로 둔다.

캐시: cache/crop_pairs.json — 후보 쌍마다 결과(일치 여부 포함)와 양쪽 파일 서명(크기·mtime, embed 캐시 값)을 남겨
다음엔 바뀐 쌍만 계산한다. 키는 파일명(base_name)이라 refine ↔ 보관함 이동은 다시 계산하지 않는다.
정리 화면(app/image_curate.py)이 embed.py·features.py 다음에 이어서 실행하고, 중복 탭이 ok 쌍을 CLIP 쌍과 함께 묶는다.
GPU 는 쓰지 않는다(OpenCV CPU).
"""
import argparse
import json
import os
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, List, Optional, Tuple

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

import cv2
import numpy as np
from PIL import Image, ImageFile

from tools.image_curate import scoring
from tools.image_curate.common import (CACHE_DIR, CROP_PATH, GONE_PREFIX, base_name, list_images_with_review,
                                       load_cache, resolve_ref_dir, utf8_stdout)

ImageFile.LOAD_TRUNCATED_IMAGES = True
Image.MAX_IMAGE_PIXELS = None

VERSION = 1              # 아래 값(검증 방법)을 바꾸면 올린다 — 캐시를 버리고 다시 계산
K_NEIGHBORS = 8          # 이미지마다 CLIP 상위 몇 장을 후보로
CAND_LO = 0.80           # 후보 CLIP 하한(실측 진짜 쌍 최저 0.871 — 더 크게 확대한 것까지 여유)
SIDE = 768               # 특징 추출 해상도(긴 변)
N_FEATURES = 1000
RATIO = 0.75             # Lowe 비율 검사
MIN_GOOD = 12            # RANSAC 에 넣을 최소 대응점
NCC_SIDE = 256           # 겹침 상관 계산 해상도(긴 변)
MIN_NCC = 0.95
MIN_INLIERS = 80
MAX_ROT = 3.0            # 도
MIN_OVERLAP = 0.3        # 작은 쪽(자른 쪽) 이미지 넓이 대비 겹친 영역


def _params() -> Dict:
    return {'v': VERSION, 'side': SIDE, 'nf': N_FEATURES, 'ratio': RATIO, 'ncc_side': NCC_SIDE}


def _load(path: str) -> Tuple[np.ndarray, np.ndarray]:
    """(특징용 흑백 SIDE, 상관용 흑백 NCC_SIDE) — 같은 비율로 줄인다."""
    im = Image.open(path)
    im.draft('L', (SIDE, SIDE))
    im = im.convert('L')
    w, h = im.size
    f = min(1.0, SIDE / max(w, h))
    if f < 1:
        im = im.resize((max(1, round(w * f)), max(1, round(h * f))), Image.BILINEAR)
    g = np.asarray(im)
    f2 = NCC_SIDE / max(g.shape)
    small = cv2.resize(g, (max(1, round(g.shape[1] * f2)), max(1, round(g.shape[0] * f2))),
                       interpolation=cv2.INTER_AREA)
    return g, small


_tls = threading.local()


def _features(path: str):
    """(키포인트 좌표 (n,2), 기술자 uint8 (n,128), 상관용 작은 흑백, 작은/특징 배율). 실패 시 None."""
    try:
        g, small = _load(path)
    except Exception:  # noqa: BLE001 — 깨진 파일은 건너뛴다
        return None
    if getattr(_tls, 'sift', None) is None:
        _tls.sift = cv2.SIFT_create(nfeatures=N_FEATURES)
    kp, des = _tls.sift.detectAndCompute(g, None)
    if des is None or len(kp) < MIN_GOOD:
        return None
    pts = np.float32([k.pt for k in kp])
    # SIFT 기술자는 0~255 범위 — uint8 로 들고 있어 메모리를 1/4 로(첫 전체 계산 수천 장)
    return pts, np.clip(des, 0, 255).astype(np.uint8), small, small.shape[1] / g.shape[1]


def verify(A, B) -> Dict:
    """A → B 닮음변환을 찾고 겹친 영역 NCC. 결과 dict(ok 포함)."""
    pa, da, sa, fa = A
    pb, db, sb, fb = B
    m = cv2.BFMatcher(cv2.NORM_L2).knnMatch(da.astype(np.float32), db.astype(np.float32), k=2)
    good = [x[0] for x in m if len(x) == 2 and x[0].distance < RATIO * x[1].distance]
    r = {'ok': False, 'good': len(good)}
    if len(good) < MIN_GOOD:
        return r
    src = pa[[g.queryIdx for g in good]]
    dst = pb[[g.trainIdx for g in good]]
    M, inl = cv2.estimateAffinePartial2D(src, dst, method=cv2.RANSAC, ransacReprojThreshold=4.0, maxIters=3000)
    if M is None:
        return r
    scale = float(np.hypot(M[0, 0], M[1, 0]))
    rot = float(np.degrees(np.arctan2(M[1, 0], M[0, 0])))
    r.update(inl=int(inl.sum()), scale=round(scale, 3), rot=round(rot, 1))
    if scale <= 1e-3:
        return r
    # 특징 해상도의 변환을 상관용 작은 해상도로: x_b_small = fb * M(x_a_small / fa)
    Ms = M.copy()
    Ms[:, :2] *= fb / fa
    Ms[:, 2] *= fb
    hb, wb = sb.shape
    wa = cv2.warpAffine(sa.astype(np.float32), Ms, (wb, hb), flags=cv2.INTER_LINEAR)
    mask = cv2.warpAffine(np.ones_like(sa, np.uint8), Ms, (wb, hb), flags=cv2.INTER_NEAREST)
    mask = cv2.erode(mask, np.ones((3, 3), np.uint8)) > 0
    area_a = sa.size * (scale * fb / fa) ** 2          # A 를 B 좌표로 옮겼을 때 넓이
    ov = float(mask.sum()) / max(1.0, min(area_a, float(sb.size)))
    r['ov'] = round(ov, 3)
    if mask.sum() < 200:
        return r
    x = wa[mask]
    y = sb[mask].astype(np.float32)
    x = (x - x.mean()) / (x.std() + 1e-6)
    y = (y - y.mean()) / (y.std() + 1e-6)
    ncc = float((x * y).mean())
    r['ncc'] = round(ncc, 4)
    r['ok'] = bool(ncc >= MIN_NCC and r['inl'] >= MIN_INLIERS and abs(rot) <= MAX_ROT and ov >= MIN_OVERLAP)
    return r


def candidates(names: List[str], E: np.ndarray, is_top: np.ndarray) -> Dict[Tuple[int, int], float]:
    """CLIP 상위 이웃 중 CAND_LO ≤ 유사도 < DUP_THR 쌍(i<j). 한쪽은 refine 최상위여야 한다(보관함끼리는 안 묶음 —
    중복 탭의 _stored_dup_pairs 와 같은 규칙)."""
    n = len(names)
    k = min(K_NEIGHBORS, n - 1)
    out = {}
    for s in range(0, n, 1024):
        S = E[s:s + 1024] @ E.T
        r = np.arange(S.shape[0])
        S[r, r + s] = -1.0
        top = np.argpartition(-S, k, axis=1)[:, :k]
        for a in range(S.shape[0]):
            for b in top[a]:
                v = float(S[a, b])
                i, j = (a + s, int(b)) if a + s < b else (int(b), a + s)
                if CAND_LO <= v < scoring.DUP_THR and (is_top[i] or is_top[j]):
                    out[(i, j)] = v
    return out


def main() -> None:
    utf8_stdout()
    ap = argparse.ArgumentParser()
    ap.add_argument('--dir', default=None, help='refine 경로(생략 시 설정에서 읽음)')
    ap.add_argument('--full', action='store_true', help='캐시 무시하고 전부 다시 계산')
    ap.add_argument('--workers', type=int, default=8)
    args = ap.parse_args()
    t0 = time.time()
    ref_dir = resolve_ref_dir(args.dir)
    c = load_cache()
    if c is None:
        raise SystemExit('임베딩 캐시 없음 — embed.py 먼저')
    present = {rel for rel, _s, _m in list_images_with_review(ref_dir)}
    cnames = [str(x) for x in c['names']]
    keep = [i for i, nm in enumerate(cnames) if not nm.startswith(GONE_PREFIX + '/') and nm in present]
    rels = [cnames[i] for i in keep]
    bases = [base_name(x) for x in rels]
    sig = ['%d:%d' % (int(c['sizes'][i]), int(c['mtimes'][i])) for i in keep]
    E = scoring.normalize(c['emb'][keep])
    is_top = np.array(['/' not in x for x in rels])
    cand = candidates(rels, E, is_top)
    print('이미지 %d / 후보 쌍 %d' % (len(rels), len(cand)))

    old = {}
    if not args.full and os.path.exists(CROP_PATH):
        try:
            with open(CROP_PATH, 'r', encoding='utf-8') as f:
                d = json.load(f)
            if d.get('params') == _params():
                old = d.get('pairs', {})
        except (OSError, ValueError):
            pass

    pairs, todo = {}, []
    for (i, j), v in cand.items():
        a, b = sorted((bases[i], bases[j]))
        key = a + '\t' + b
        sa, sb = (sig[i], sig[j]) if bases[i] == a else (sig[j], sig[i])
        o = old.get(key)
        if o and o.get('sa') == sa and o.get('sb') == sb:
            o['clip'] = round(v, 4)
            pairs[key] = o
        else:
            todo.append((i, j, key, sa, sb, v))
    print('재사용 %d / 새로 계산 %d' % (len(pairs), len(todo)))

    if todo:
        need = sorted({i for i, *_ in todo} | {j for _i, j, *_ in todo})
        t = time.time()
        with ThreadPoolExecutor(args.workers) as ex:
            F = dict(zip(need, ex.map(lambda i: _features(os.path.join(ref_dir, rels[i])), need)))
        print('특징 %d장 %.0f초' % (len(need), time.time() - t))

        def work(item):
            i, j, key, sa, sb, v = item
            A, B = F.get(i), F.get(j)
            if A is None or B is None:
                r = {'ok': False, 'err': 'load'}
            else:
                # 작은 쪽(자른 쪽일 가능성이 큰 쪽)을 큰 쪽으로 옮긴다 — 겹침 비율을 자른 쪽 기준으로
                r = verify(A, B) if len(A[0]) <= len(B[0]) else verify(B, A)
            r.update(sa=sa, sb=sb, clip=round(v, 4))
            return key, r

        t = time.time()
        with ThreadPoolExecutor(args.workers) as ex:
            for key, r in ex.map(work, todo):
                pairs[key] = r
        print('검증 %d쌍 %.0f초' % (len(todo), time.time() - t))

    ok = sorted(k for k, r in pairs.items() if r.get('ok'))
    os.makedirs(CACHE_DIR, exist_ok=True)
    tmp = CROP_PATH + '.tmp'
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump({'params': _params(), 'updated': time.strftime('%Y-%m-%dT%H:%M:%S'),
                   'crit': {'ncc': MIN_NCC, 'inliers': MIN_INLIERS, 'rot': MAX_ROT, 'cand_lo': CAND_LO},
                   'pairs': pairs}, f, ensure_ascii=False)
    os.replace(tmp, CROP_PATH)
    print('자른/확대 중복 %d쌍 → %s (%.0f초)' % (len(ok), CROP_PATH, time.time() - t0))


if __name__ == '__main__':
    main()
