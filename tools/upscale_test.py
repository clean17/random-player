"""AI 업스케일 자르기 세팅 비교 (2026-11-23 사용자 요청 — 현재 방식이 원본 질감을 너무 매끈하게 지운다).

    venv/Scripts/python.exe tools/upscale_test.py [--n 10] [--seed 7]

refine 에서 실제로 했던 자르기(logs/image_edits/crop_history.json) 중 확대였던 것(틀 < 저장 크기)을 골라,
origin/ 백업에서 같은 틀·같은 저장 크기로 세팅별 결과를 만들고 logs/upscale_test/<시각>/index.html 로 나란히 보여 준다.
서버 코드(app/image.py)는 건드리지 않는다. 2026-11-23 사용자 선택 = edge_s70d(엣지 AI 70% + 피부결 1.8배)
→ app/image.py _ai_blend 로 옮김(같은 입력에서 픽셀 동일 확인).
"""
import argparse
import html
import json
import os
import random
import subprocess
import sys
import tempfile
import time

import numpy as np
from PIL import Image, ImageFilter, ImageOps

Image.MAX_IMAGE_PIXELS = None
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EXE = os.path.join(ROOT, 'tools', 'realesrgan', 'realesrgan-ncnn-vulkan.exe')
HIST = os.path.join(ROOT, 'logs', 'image_edits', 'crop_history.json')
AI_MAX_INPUT_W = 1080          # app/image.py _AI_MAX_INPUT_W 와 같게

SETTINGS = [
    ('cur', '① 현재', 'x4plus 100% (지금 저장 방식)'),
    ('blend', '② 블렌드', 'AI 60% + 일반 확대 40%'),
    ('detail', '③ 질감 재주입', 'AI + 원본 미세 질감(고주파) 100%'),
    ('mid', '④ 절충', 'AI 80% + 일반 20% + 원본 질감 50%'),
    ('edge', '⑤ 엣지만 AI', '윤곽·머리카락은 AI, 평평한 면(피부·천)은 일반 확대'),
    ('edge_s', '⑥ 엣지 AI + 피부결', '⑤ + 평평한 면에 원본 미세 결을 1.8배로 강조(언샤프)'),
    ('edge_c', '⑦ 엣지 AI + 피부결 + 음영', '⑥ + 넓은 반경 국소 대비(클래리티)로 음영·입체감 강조'),
    ('edge80', '⑤ 엣지 AI 80%', '⑤에서 윤곽의 AI 비중 100→80% (나머지 20%는 원본 확대)'),
    ('edge_s80', '⑥ 엣지 AI 80% + 피부결', '⑥에서 윤곽의 AI 비중 100→80%, 피부결 강조는 그대로'),
    ('edge_s80b', '⑥ 엣지 AI 80% + 피부결 1.5배', '⑥에서 윤곽 AI 80%, 피부결 강조 1.8→1.5배'),
    ('edge_s90b', '⑥ 엣지 AI 90% + 피부결 1.5배', '⑥에서 윤곽 AI 80→90%, 피부결 1.5배 그대로'),
    ('edge_s70e', '⑥ 엣지 AI 70% + 피부결 1.7배', '윤곽 AI 70%, 피부결 1.7배'),
    ('edge_s70d', '⑥ 엣지 AI 70% + 피부결 1.8배', '윤곽 AI 70%, 피부결 1.8배'),
    ('edge_s75c', '⑥ 엣지 AI 75% + 피부결 1.6배', '윤곽 AI 75%, 피부결 1.5→1.6배'),
    ('edge_s70c', '⑥ 엣지 AI 70% + 피부결 1.6배', '윤곽 AI 70%, 피부결 1.5→1.6배'),
    ('edge_s75b', '⑥ 엣지 AI 75% + 피부결 1.5배', '⑥에서 윤곽 AI 80→75%, 피부결 1.5배 그대로'),
    ('edge_s70b', '⑥ 엣지 AI 70% + 피부결 1.5배', '⑥에서 윤곽 AI 80→70%, 피부결 1.5배 그대로'),
    ('edge_s85b', '⑥ 엣지 AI 85% + 피부결 1.5배', '⑥에서 윤곽 AI 80→85%, 피부결 1.5배 그대로'),
    ('bic', '원본 확대', 'AI 없음 — 지금의 일반 저장 방식(확대 BICUBIC / 축소 LANCZOS)'),
]


def ai_x4(region: Image.Image, model: str = 'realesrgan-x4plus') -> Image.Image:
    with tempfile.TemporaryDirectory(prefix='upt_') as td:
        ip, op = os.path.join(td, 'in.png'), os.path.join(td, 'out.png')
        region.convert('RGB').save(ip, compress_level=1)
        r = subprocess.run([EXE, '-i', ip, '-o', op, '-n', model], cwd=os.path.dirname(EXE),
                           capture_output=True, timeout=120, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
        if r.returncode != 0 or not os.path.isfile(op):
            raise RuntimeError('realesrgan 실패 %s' % r.returncode)
        with Image.open(op) as up:
            return up.convert('RGB')


def f32(im: Image.Image) -> np.ndarray:
    return np.asarray(im, dtype=np.float32)


def to_im(a: np.ndarray) -> Image.Image:
    return Image.fromarray(np.clip(a + 0.5, 0, 255).astype(np.uint8))


def highpass(bic: Image.Image, sigma: float) -> np.ndarray:
    """일반 확대본의 고주파(원본 질감·결). sigma 는 원본 1픽셀이 확대본에서 차지하는 크기 정도."""
    return f32(bic) - f32(bic.filter(ImageFilter.GaussianBlur(sigma)))


def edge_mask(bic: Image.Image, scale: float) -> np.ndarray:
    """윤곽이 강한 곳 1, 평평한 곳 0 (부드럽게). 피부·천의 잔결은 0 쪽에 남도록 임계를 높게."""
    g = bic.convert('L').filter(ImageFilter.GaussianBlur(max(1.0, scale * 0.5)))
    a = f32(g)
    gx = np.zeros_like(a); gy = np.zeros_like(a)
    gx[:, 1:-1] = a[:, 2:] - a[:, :-2]
    gy[1:-1, :] = a[2:, :] - a[:-2, :]
    mag = np.hypot(gx, gy)
    lo, hi = np.percentile(mag, 70), np.percentile(mag, 95)
    m = np.clip((mag - lo) / max(hi - lo, 1e-3), 0, 1)
    m = f32(Image.fromarray((m * 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(max(2.0, scale)))) / 255.0
    return m[..., None]


def render(region: Image.Image, out_w: int, out_h: int) -> dict:
    scale = out_w / float(region.width)
    ai_in = region
    max_in_w = min(out_w, AI_MAX_INPUT_W)
    if region.width > max_in_w:
        ai_in = region.resize((max_in_w, max(1, round(region.height * max_in_w / region.width))), Image.LANCZOS)
    t = time.time()
    ai = ai_x4(ai_in).resize((out_w, out_h), Image.LANCZOS)
    t_ai = time.time() - t
    # AI 없을 때 서버 방식과 같게: 확대 BICUBIC, 축소 LANCZOS
    bic = region.convert('RGB').resize((out_w, out_h), Image.BICUBIC if out_w > region.width else Image.LANCZOS)
    A, B = f32(ai), f32(bic)
    hp = highpass(bic, max(1.0, scale * 0.8))
    m = edge_mask(bic, scale)
    # 피부결: 원본 1픽셀 크기의 미세 고주파(언샤프), 음영: 출력폭 1/60 반경 국소 대비
    hp_f = highpass(bic, max(0.8, scale * 0.6))
    clar = f32(bic) - f32(bic.filter(ImageFilter.GaussianBlur(max(6.0, out_w / 60.0))))
    return {
        'cur': ai,
        'blend': to_im(0.6 * A + 0.4 * B),
        'detail': to_im(A + 1.0 * hp),
        'mid': to_im(0.8 * A + 0.2 * B + 0.5 * hp),
        'edge': to_im(m * A + (1 - m) * B),
        'edge_s': to_im(m * A + (1 - m) * (B + 0.8 * hp_f)),
        'edge_c': to_im(m * (A + 0.3 * hp_f) + (1 - m) * (B + 0.8 * hp_f) + 0.35 * clar),
        'edge80': to_im(0.8 * m * A + (1 - 0.8 * m) * B),
        'edge_s80': to_im(0.8 * m * A + (1 - 0.8 * m) * B + (1 - m) * 0.8 * hp_f),
        'edge_s80b': to_im(0.8 * m * A + (1 - 0.8 * m) * B + (1 - m) * 0.5 * hp_f),
        'edge_s70e': to_im(0.7 * m * A + (1 - 0.7 * m) * B + (1 - m) * 0.7 * hp_f),
        'edge_s70d': to_im(0.7 * m * A + (1 - 0.7 * m) * B + (1 - m) * 0.8 * hp_f),
        'edge_s75c': to_im(0.75 * m * A + (1 - 0.75 * m) * B + (1 - m) * 0.6 * hp_f),
        'edge_s70c': to_im(0.7 * m * A + (1 - 0.7 * m) * B + (1 - m) * 0.6 * hp_f),
        'edge_s75b': to_im(0.75 * m * A + (1 - 0.75 * m) * B + (1 - m) * 0.5 * hp_f),
        'edge_s70b': to_im(0.7 * m * A + (1 - 0.7 * m) * B + (1 - m) * 0.5 * hp_f),
        'edge_s85b': to_im(0.85 * m * A + (1 - 0.85 * m) * B + (1 - m) * 0.5 * hp_f),
        'edge_s90b': to_im(0.9 * m * A + (1 - 0.9 * m) * B + (1 - m) * 0.5 * hp_f),
        'bic': bic,
        '_t_ai': t_ai, '_scale': scale,
    }


def sharpness(path: str, box, side: int = 540):
    """선명도 = 가로 side 로 맞춘 흑백의 라플라시안 분산(낮을수록 흐림). box 가 있으면 그 영역(이미지 밖이면 None),
    None 이면 이미지 전체."""
    try:
        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)
            if box is None:
                g = im.convert('L')
            else:
                x, y, w, h = [int(round(v)) for v in box]
                if x < 0 or y < 0 or x + w > im.width or y + h > im.height:
                    return None
                g = im.crop((x, y, x + w, y + h)).convert('L')
        g = g.resize((side, max(1, round(g.height * side / g.width))), Image.BILINEAR)
        a = f32(g)
        lap = a[1:-1, 1:-1] * 4 - a[:-2, 1:-1] - a[2:, 1:-1] - a[1:-1, :-2] - a[1:-1, 2:]
        return float(lap.var())
    except Exception:  # noqa: BLE001
        return None


def detail_box(im: Image.Image, size: int = 520):
    """확대 비교용 1:1 영역 — 가운데 위쪽(인물 상반신이 오는 자리)."""
    w, h = im.size
    s = min(size, w, h)
    cx, cy = w // 2, int(h * 0.42)
    x0 = max(0, min(w - s, cx - s // 2)); y0 = max(0, min(h - s, cy - s // 2))
    return (x0, y0, x0 + s, y0 + s)


def main():
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument('--n', type=int, default=10)
    ap.add_argument('--seed', type=int, default=7)
    ap.add_argument('--settings', default=None, help='보여 줄 세팅 키(쉼표) 예: blend,detail,edge,bic')
    ap.add_argument('--blurry', action='store_true',
                    help='흐린 순으로 고른다(틀 영역 라플라시안 분산 최저 n장, 확대·축소 무관 — AI 를 흐림 정리용으로도 쓰므로)')
    args = ap.parse_args()
    global SETTINGS
    if args.settings:
        keys = args.settings.split(',')
        SETTINGS = [s for k in keys for s in SETTINGS if s[0] == k]
    sys.path.insert(0, ROOT)
    from config.config import settings
    ref = settings['REF_IMAGE_DIR']

    with open(HIST, 'r', encoding='utf-8') as f:
        hist = json.load(f)
    cands = []
    for k, v in hist.items():
        if not k.startswith('refine/') or '/' in k[7:]:
            continue
        name = k[7:]
        x, y, w, h = v['box']
        out_w, out_h = v['out']
        if w <= 0 or (not args.blurry and out_w / float(w) < 1.3):          # 확대였던 자르기만
            continue
        org = os.path.join(ref, 'origin', name)
        if os.path.isfile(org):
            cands.append((name, (x, y, w, h), out_w, out_h, out_w / float(w)))
    print('자르기 후보', len(cands))
    shp = {}   # 파일명 → 선명도(--blurry 때만)
    if args.blurry:
        from concurrent.futures import ThreadPoolExecutor
        t = time.time()
        with ThreadPoolExecutor(8) as ex:
            # 원본 수천 장을 WSL 공유로 읽으면 VM 메모리가 조각나 DB 연결이 끊긴다(2026-11-23) — 자른 결과의 썸네일(작다)로 잰다.
            # 틀이 이미지 밖인지는 렌더할 때 다시 걸러진다.
            from utils.image_thumbs import thumb_path
            sh = list(ex.map(lambda c: sharpness(thumb_path(ref, c[0]), None), cands))
        scored = sorted((s, c) for s, c in zip(sh, cands) if s is not None)
        print('흐림 측정 %d장 %.0f초 — 하위 %d장 선명도 %.1f ~ %.1f (전체 중앙값 %.1f)' % (
            len(scored), time.time() - t, args.n, scored[0][0], scored[min(args.n, len(scored)) - 1][0],
            scored[len(scored) // 2][0]))
        picks = [c for _s, c in scored]
        shp.update((c[0], s) for s, c in scored)
    else:
        random.Random(args.seed).shuffle(cands)
        # 확대 배율이 고르게 섞이도록 배율 순으로 정렬해 등간격으로 뽑는다
        pool = sorted(cands[:max(args.n * 6, args.n)], key=lambda c: c[4])
        step = max(1, len(pool) // args.n)
        picks = pool[::step][:args.n]
        picks += [c for c in pool if c not in picks]      # 틀이 이미지 밖이라 건너뛴 만큼 채울 예비

    out_dir = os.path.join(ROOT, 'logs', 'upscale_test', time.strftime('%Y%m%d_%H%M%S'))
    os.makedirs(out_dir)
    rows = []
    i = 0
    for name, box, out_w, out_h, sc in picks:
        if len(rows) >= args.n:
            break
        i = len(rows) + 1
        with Image.open(os.path.join(ref, 'origin', name)) as im:
            im = ImageOps.exif_transpose(im).convert('RGB')
            x, y, w, h = [int(round(v)) for v in box]
            if x < 0 or y < 0 or x + w > im.width or y + h > im.height:
                print('  건너뜀(틀이 이미지 밖):', name)
                continue
            region = im.crop((x, y, x + w, y + h))
        r = render(region, out_w, out_h)
        db = detail_box(r['cur'])
        files = {}
        for key, _lab, _d in SETTINGS:
            fn = '%02d_%s.jpg' % (i, key)
            r[key].save(os.path.join(out_dir, fn), quality=95, subsampling=0)
            dn = '%02d_%s_z.png' % (i, key)
            r[key].crop(db).save(os.path.join(out_dir, dn))
            files[key] = (fn, dn)
        rows.append((i, name, w, out_w, r['_scale'], r['_t_ai'], files))
        print('%2d %s  틀 %d → %d (x%.2f)  AI %.1f초' % (i, name, w, out_w, r['_scale'], r['_t_ai']))

    e = html.escape
    parts = ['<!doctype html><meta charset="utf-8"><title>업스케일 세팅 비교</title><style>',
             'body{background:#111;color:#ddd;font:14px sans-serif;margin:16px}h2{margin:28px 0 6px}',
             '.g{display:grid;grid-template-columns:repeat(%d,1fr);gap:6px}' % len(SETTINGS),
             '.g div{text-align:center}.g img{width:100%;display:block;cursor:zoom-in}.lab{font-weight:bold;margin:4px 0}',
             '.z img{image-rendering:auto}.leg td{padding:2px 10px}small{color:#999}</style>',
             '<h1>AI 업스케일 자르기 — 세팅 비교</h1><table class="leg">']
    for _k, lab, d in SETTINGS:
        parts.append('<tr><td><b>%s</b></td><td>%s</td></tr>' % (e(lab), e(d)))
    parts.append('</table><p><small>윗줄 = 1:1 확대(질감 비교용, 같은 위치) · 아랫줄 = 전체. 이미지를 누르면 원래 크기로 열립니다.</small></p>')
    for i, name, w, out_w, sc, tai, files in rows:
        parts.append('<h2>%d. %s <small>틀 %dpx → %dpx (x%.2f)%s</small></h2>' % (i, e(name), w, out_w, sc,
                     ' · 선명도 %.1f' % shp.get(name) if name in shp else ''))
        for row_kind in (1, 0):
            parts.append('<div class="g%s">' % (' z' if row_kind else ''))
            for key, lab, _d in SETTINGS:
                parts.append('<div><div class="lab">%s</div><a href="%s" target="_blank"><img src="%s" loading="lazy"></a></div>'
                             % (e(lab), files[key][0], files[key][row_kind]))
            parts.append('</div>')
    with open(os.path.join(out_dir, 'index.html'), 'w', encoding='utf-8') as f:
        f.write(''.join(parts))
    print('완료 →', os.path.join(out_dir, 'index.html'))


if __name__ == '__main__':
    main()
