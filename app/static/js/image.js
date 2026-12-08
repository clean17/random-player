let nextImageElement = null,
    loading_size = 8,
    initialLoadComplete = false,
    startX, startY,
    imageItems,
    lazyImages,
    selectedIndex,
    selectedOption,
    dirText = undefined;

const nextBtn = document.getElementById('next-image-button'),
      previousBtn = document.getElementById('previous-image-button'),
      shuffleBtn = document.getElementById('shuffle-button'),
      restoreOrderBtn = document.getElementById('restore-order-button'),
      delBtn = document.querySelector('.delete-button'),
      form = document.getElementById('delete-form'),
      emptyBinBtn = document.getElementById('empty-bin-button'),
      fetchImageBtn = document.getElementById('fetch-image-button'),
      TAP_THRESHOLD = 10, // 픽셀, 이 이하 이동이면 '탭'으로 간주
      slideShowBtn = document.getElementById("slideshow-btn"),
      zipBtn = document.getElementById('download-zip-btn'),
      dropdownMenu = document.getElementById('dropdown-menu'),
      $dir = document.getElementById('dir-select'),
      empty_variable = ''  // 사용안함
;


if ($dir) {
    selectedOption = $dir.options[$dir.selectedIndex];
    // console.log('selectedOption', selectedOption)
    dirText = selectedOption.text;
}

// debounce
let lastScrollTop = 0;
let lastScrollTime = Date.now();
const SCROLL_DELAY = 40;
const SCROLL_THRESHOLD = 50_000;  // px per second
const THROTTLE_NEXT_IMG_SEC = 400

// slideShow
let slideShowTimer = null;
let slideShowImgs = [];
let slideShowIdx = 0;
let slideCountdownInterval = null;
let slideStartTime = 0;
const SLIDE_DURATION_MS = 10000;
let slideDurationMs = SLIDE_DURATION_MS;   // 현재 슬라이드의 실효 지속시간 (비디오일 경우 영상 길이)

// 비디오 슬라이드 유지시간: 10초 초과면 영상 길이 그대로, 5초 미만이면 video의 loop 속성으로
// 반복 재생되는 걸 이용해 10초에 가장 가까워지는 배수로 늘린다. 5~10초는 영상 길이 그대로.
function computeVideoSlideDurationMs(durationSec) {
    if (durationSec > 10) return Math.round(durationSec * 1000);
    if (durationSec < 5) {
        const n = Math.max(1, Math.round(SLIDE_DURATION_MS / 1000 / durationSec));
        return Math.round(durationSec * n * 1000);
    }
    return Math.round(durationSec * 1000);
}
let pendingMasonryScrollY = null;
let slideRotation = 0;   // 0 / 90 / 180 / 270, rotate-modal 버튼으로 -90도씩 누적
// 원본/현재 토글 — 자른 이미지(move·refine)에 origin/ 백업이 있으면 슬라이드쇼에서 원본을 볼 수 있다(2026-10-10)
const SLIDE_ORIGIN_DIRS = ['move', 'refine'];
let slideOrigin = null;        // { filename, ov } — 지금 슬라이드에 원본 백업이 있을 때만
let slideShowingOrigin = false;
let slideOriginToken = 0;

function applyRotation() {
    const rotator = document.getElementById('slideshow-rotator');
    if (!rotator) return;
    rotator.style.transform = `rotate(${slideRotation}deg)`;
    rotator.classList.toggle('rot-swapped', slideRotation === 90 || slideRotation === 270);
}

function _preventTouchScroll(e) { e.preventDefault(); }

// 슬라이드쇼·자르기 창을 열면 F11 처럼 전체화면(Fullscreen API)으로, 닫으면 원래대로(2026-10-11).
// - 브라우저는 클릭·키 입력 직후에만 전체화면을 허락하므로 창을 여는 그 동작 안에서 부른다.
// - 이미 전체화면이면(F11 포함 아님 — F11 은 API 로 알 수 없다) 건드리지 않고, 닫을 때도 우리가 켠 것만 끈다.
// - 전체화면에선 브라우저가 Esc 를 페이지에 넘기지 않고 전체화면만 푼다 → 그때 창도 같이 닫는다(onExit).
// - 아이폰 사파리는 이미지 화면의 전체화면을 지원하지 않아 아무 일도 일어나지 않는다.
let modalFullscreen = null;   // { owner, onExit } — 지금 전체화면을 켠 창

function enterModalFullscreen(owner, onExit) {
    const el = document.documentElement;
    if (document.fullscreenElement || modalFullscreen || !el.requestFullscreen) return;
    modalFullscreen = { owner, onExit };
    el.requestFullscreen({ navigationUI: 'hide' }).catch(() => { modalFullscreen = null; });
}

function exitModalFullscreen(owner) {
    if (!modalFullscreen || modalFullscreen.owner !== owner) return;
    modalFullscreen = null;
    if (document.fullscreenElement) document.exitFullscreen().catch(() => {});
}

document.addEventListener('fullscreenchange', () => {
    if (document.fullscreenElement || !modalFullscreen) return;
    const { onExit } = modalFullscreen;
    modalFullscreen = null;
    if (onExit) onExit();
});

// masonry에 새로 렌더된 항목을 slideShowImgs에 추가 (data-index 순)
// 원래 refine 전용이라 [data-filename]만 봤다 — temp/trip 이미지는 data-filename이 없어서
// (image_list_masonry.html의 #image-data 템플릿 참고) alt 속성으로 대체한다.
function extendSlideShowImgs() {
    const msr = document.getElementById('masonry');
    if (!msr) return;
    const existing = new Set(slideShowImgs);
    const imgItems = Array.from(msr.querySelectorAll('img.thumbnail'))
        .map(el => {
            const raw = el.dataset.filename || el.getAttribute('alt') || '';
            return { fn: raw ? decodeURIComponent(raw) : '', idx: Number(el.dataset.index) };
        })
        .filter(item => item.fn);
    const vidItems = Array.from(msr.querySelectorAll('video[data-index] source[data-filename]'))
        .map(el => ({ fn: decodeURIComponent(el.dataset.filename), idx: Number(el.closest('video').dataset.index) }));
    const newItems = imgItems.concat(vidItems)
        .sort((a, b) => a.idx - b.idx)
        .map(item => item.fn)
        .filter(f => !existing.has(f));
    if (newItems.length > 0) slideShowImgs.push(...newItems);
}

function startSlideCountdown() {
    slideStartTime = Date.now();
    clearInterval(slideCountdownInterval);
    slideCountdownInterval = setInterval(() => {
        const el = document.getElementById('slideshow-countdown');
        if (!el) { clearInterval(slideCountdownInterval); return; }
        const remaining = Math.max(0, (slideDurationMs - (Date.now() - slideStartTime)) / 1000);
        el.textContent = remaining.toFixed(1) + 's';
    }, 100);
}

function scheduleNextSlide() {
    clearTimeout(slideShowTimer);
    slideShowTimer = null;
    const filename = slideShowImgs[slideShowIdx];
    if (!filename) return;
    const videoExts = ['mp4', 'mov', 'mkv', 'avi'];
    const isVid = videoExts.includes(filename.split('.').pop().toLowerCase());

    function advance() {
        extendSlideShowImgs();
        slideShowIdx = (slideShowIdx + 1) % slideShowImgs.length;
        setSlide(slideShowImgs[slideShowIdx]);
        scheduleNextSlide();
    }

    if (isVid) {
        const videoEl = document.getElementById('slideshow-video');
        const applyDuration = function() {
            const dur = videoEl ? videoEl.duration : NaN;
            slideDurationMs = (dur && isFinite(dur) && dur > 0)
                ? computeVideoSlideDurationMs(dur)
                : SLIDE_DURATION_MS;
            startSlideCountdown();
            slideShowTimer = setTimeout(advance, slideDurationMs);
        };
        if (videoEl && videoEl.readyState >= 1 && isFinite(videoEl.duration) && videoEl.duration > 0) {
            applyDuration();
        } else if (videoEl) {
            let applied = false;
            videoEl.addEventListener('loadedmetadata', function handler() {
                if (applied) return;
                applied = true;
                applyDuration();
            }, { once: true });
            // 3초 안에 메타데이터가 안 오면 기본값으로 진행
            setTimeout(function() {
                if (!applied) {
                    applied = true;
                    applyDuration();
                }
            }, 3000);
        } else {
            slideDurationMs = SLIDE_DURATION_MS;
            startSlideCountdown();
            slideShowTimer = setTimeout(advance, slideDurationMs);
        }
    } else {
        slideDurationMs = SLIDE_DURATION_MS;
        startSlideCountdown();
        slideShowTimer = setTimeout(advance, slideDurationMs);
    }
}

function stopSlideCountdown() {
    clearInterval(slideCountdownInterval);
    slideCountdownInterval = null;
    const el = document.getElementById('slideshow-countdown');
    if (el) el.textContent = '';
}

function slideImageUrl(filename) {
    const enc = encodeURIComponent(filename);
    const activeDir = (typeof dir !== 'undefined' && dir) ? dir : 'refine';
    const selDir = (typeof selected_dir !== 'undefined' && selected_dir && selected_dir !== 'None') ? selected_dir : '';
    return activeDir === 'refine'
        ? `https://chickchick.kr/image/images?filename=${enc}&dir=refine&original=1`
        : `/image/images?filename=${enc}&dir=${encodeURIComponent(activeDir)}&selected_dir=${encodeURIComponent(selDir)}&original=1`;
}

// 슬라이드가 바뀔 때마다 현재 보기로 되돌리고, 원본 백업이 있으면 토글 버튼을 띄운다
function updateSlideOrigin(filename, isVid, activeDir) {
    const btn = document.querySelector('#slideshow-modal .origin-toggle');
    const token = ++slideOriginToken;
    slideOrigin = null;
    slideShowingOrigin = false;
    if (btn) {
        btn.style.display = 'none';
        btn.textContent = '원본';
        btn.classList.remove('is-on');
    }
    if (isVid || !btn || !SLIDE_ORIGIN_DIRS.includes(activeDir)) return;
    fetch(`/image/crop-info?dir=${encodeURIComponent(activeDir)}&filename=${encodeURIComponent(filename)}`)
        .then(r => r.json())
        .then(d => {
            if (token !== slideOriginToken || !d.has_origin) return;   // 그사이 다른 슬라이드로 넘어갔으면 무시
            slideOrigin = { filename, ov: d.ov };
            btn.style.display = '';
        })
        .catch(() => {});
}

function toggleSlideOrigin() {
    if (!slideOrigin) return;
    const imgEl = document.getElementById('slideshow-img');
    const btn = document.querySelector('#slideshow-modal .origin-toggle');
    const labelEl = document.getElementById('slideshow-label');
    const activeDir = (typeof dir !== 'undefined' && dir) ? dir : 'refine';
    slideShowingOrigin = !slideShowingOrigin;
    imgEl.src = slideShowingOrigin
        ? `/image/images?filename=${encodeURIComponent(slideOrigin.filename)}&dir=${encodeURIComponent(activeDir)}&origin=1&v=${slideOrigin.ov}`
        : slideImageUrl(slideOrigin.filename);
    if (btn) {
        btn.textContent = slideShowingOrigin ? '현재' : '원본';   // 누르면 바뀔 보기 이름
        btn.classList.toggle('is-on', slideShowingOrigin);
    }
    if (labelEl) labelEl.textContent = (slideShowingOrigin ? '[원본] ' : '') + slideOrigin.filename;
}

// 갤럭시 모션포토(2026-10-11): 슬라이드가 열리면 내장 영상을 사진 위에 한 번 재생하고, 끝나면 사진으로
// 돌아간다(갤럭시 갤러리 뷰어와 같은 동작). '모션' 버튼이나 M 키로 다시 재생. 영상은 /image/motion(app/motion_photo.py).
let slideMotionFile = null;

function motionVideoUrl(filename) {
    const activeDir = (typeof dir !== 'undefined' && dir) ? dir : 'refine';
    const selDir = (typeof selected_dir !== 'undefined' && selected_dir && selected_dir !== 'None') ? selected_dir : '';
    // av=1: 소리 포함으로 바꾼 뒤의 영상(2026-10-11). 그 전 무음 영상이 브라우저 캐시(1일)에서 나오지 않게 주소를 바꿨다
    return `/image/motion?filename=${encodeURIComponent(filename)}&dir=${encodeURIComponent(activeDir)}&selected_dir=${encodeURIComponent(selDir)}&av=1`;
}

// 소리와 함께 재생한다. 브라우저는 사용자가 이 페이지를 한 번도 클릭·탭하지 않았으면 소리 있는 자동재생을 막는다
// (NotAllowedError) — 그때는 소리 없이라도 재생한다.
function playWithSound(v) {
    v.muted = false;
    return v.play().catch(err => {
        if (err && err.name === 'NotAllowedError') {
            v.muted = true;
            return v.play().catch(() => {});
        }
    });
}

// 서버가 모션포토로 판별한 이미지에만 data-motion 이 붙는다(image_list_masonry.html)
function isMotionPhoto(filename) {
    return Array.from(document.querySelectorAll('img.thumbnail[data-motion]'))
        .some(el => decodeURIComponent(el.dataset.filename || el.getAttribute('alt') || '') === filename);
}

function playSlideMotion() {
    const v = document.getElementById('slideshow-motion');
    if (!v || !slideMotionFile) return;
    const url = motionVideoUrl(slideMotionFile);
    if (v.dataset.src !== url) {
        v.dataset.src = url;
        v.src = url;
    }
    v.currentTime = 0;
    playWithSound(v);   // 첫 요청은 서버 변환(약 1초) 후 시작 — 'playing' 이벤트에서 보이게 한다
}

function stopSlideMotion() {
    const v = document.getElementById('slideshow-motion');
    if (!v) return;
    v.pause();
    v.classList.remove('is-on');
}

function updateSlideMotion(filename, isVid) {
    const btn = document.querySelector('#slideshow-modal .motion-toggle');
    stopSlideMotion();
    slideMotionFile = (!isVid && isMotionPhoto(filename)) ? filename : null;
    if (btn) btn.style.display = slideMotionFile ? '' : 'none';
    if (slideMotionFile) playSlideMotion();
}

function setSlide(filename) {
    const imgEl = document.getElementById('slideshow-img');
    const videoEl = document.getElementById('slideshow-video');
    const videoSrcEl = document.getElementById('slideshow-video-source');
    const videoExts = ['mp4', 'mov', 'mkv', 'avi'];
    const videoBase = "/video/temp-video";
    const enc = encodeURIComponent(filename);
    const isVid = videoExts.includes(filename.split('.').pop().toLowerCase());

    // 슬라이드쇼는 원래 dir==='refine' 전용이라 URL을 통째로 하드코딩했다(운영 CDN 도메인 포함).
    // refine 화면은 그대로 두고, temp 등 다른 화면에서 열릴 때는 그 페이지의 dir/selected_dir로
    // 앱 자체의 /image, /video 라우트를 쓴다(썸네일이 이미 쓰는 것과 동일한 방식).
    const activeDir = (typeof dir !== 'undefined' && dir) ? dir : 'refine';
    const selDir = (typeof selected_dir !== 'undefined' && selected_dir && selected_dir !== 'None') ? selected_dir : '';

    if (isVid) {
        imgEl.style.display = "none";
        videoEl.style.display = "block";
        videoSrcEl.src = activeDir === 'refine'
            ? `${videoBase}/${enc}?dir=refine`
            : `${videoBase}/${enc}?dir=${encodeURIComponent(activeDir)}&selected_dir=${encodeURIComponent(selDir)}`;
        videoEl.load();
        videoEl.play().catch(() => {});
    } else {
        videoEl.pause();
        videoEl.style.display = "none";
        imgEl.style.display = "block";
        imgEl.src = slideImageUrl(filename);
    }
    updateSlideOrigin(filename, isVid, activeDir);
    updateSlideMotion(filename, isVid);

    // 라벨: 파일명 전체(확장자·하위 경로 포함). 2026-10-03 사용자 요청 — 예전엔 '_img_'/'_reel_' 앞 계정명만 40자까지 보였다.
    const labelEl = document.getElementById('slideshow-label');
    if (labelEl) labelEl.textContent = filename;

    // 현재 인덱스
    const indexEl = document.getElementById('slideshow-index');
    if (indexEl) indexEl.textContent = `${slideShowIdx + 1} / ${slideShowImgs.length}`;

    // masonry에서 현재 슬라이드 아이템을 화면 가운데로 스크롤 (이미지 또는 비디오)
    // display:none 부모(#image-data)에 속한 요소는 offsetParent===null 로 제외
    const imgMatches = Array.from(document.querySelectorAll(`img.thumbnail[data-filename="${enc}"], img.thumbnail[alt="${enc}"]`));
    const vidMatches = Array.from(document.querySelectorAll(`video source[data-filename="${enc}"]`))
        .map(el => el.closest('video')).filter(Boolean);
    const masonryEl = imgMatches.concat(vidMatches).find(el => el.offsetParent !== null);
    if (masonryEl) {
        const item = masonryEl.closest('.image-item');
        if (item) {
            const rect = item.getBoundingClientRect();
            const targetY = Math.max(0, window.scrollY + rect.top - (window.innerHeight / 2) + (rect.height / 2));
            pendingMasonryScrollY = targetY;
            window.scrollTo({ top: targetY, behavior: 'instant' });
        }
        // 현재 data-index 기준으로 미리 렌더
        const dataIndex = Number(masonryEl.dataset.index || 0);
        if (dataIndex > 0 && typeof preloadAheadOfSlide === 'function') {
            preloadAheadOfSlide(dataIndex);
        }
    }
}

function decrementTotalCount() {
    // 위아래 두 군데에 있다 (masonry) — id 로 잡으면 첫 번째만 갱신된다
    const els = document.querySelectorAll('.total-count');
    if (!els.length) return;
    const n = parseInt(els[0].textContent, 10);
    if (isNaN(n) || n <= 0) return;
    els.forEach(el => { el.textContent = n - 1; });
    if (n - 1 === 0) {
        document.querySelectorAll('.pagination').forEach(p => p.remove());
        document.querySelectorAll('.delete-button').forEach(b => b.remove());
        const emptyState = document.getElementById('empty-state');
        if (emptyState) emptyState.style.display = 'flex';
    }
}

function slideShowDeleteCurrent() {
    if (!slideShowImgs.length) return;
    const filename = slideShowImgs[slideShowIdx];
    const enc = encodeURIComponent(filename);

    // DOM에서 찾아 즉시 제거 (현재 페이지에 있을 때만 적용) — temp/trip 이미지는 data-filename이
    // 없어서 alt 속성도 같이 확인한다.
    const mediaEls = document.querySelectorAll(`img[data-filename="${enc}"], img[alt="${enc}"], source[data-filename="${enc}"]`);
    const removed = [...new Set([...mediaEls].map(el => el.closest('.image-item')).filter(Boolean))];
    removed.forEach(item => item.remove());
    if (removed.length) decrementTotalCount();
    if (typeof adjustColumnsIfNeeded === 'function') adjustColumnsIfNeeded();

    // API 직접 호출 (DOM 조회 성공 여부와 무관하게 항상 실행) — 원래 refine 전용이라 imagepath를
    // 하드코딩했다. temp는 /image/move-image가 subpath(=selected_dir)까지 받아야 올바른 경로를
    // 찾으므로(app/image.py move_image 참고) 같이 보낸다 — refine에서는 백엔드가 무시하니 무해하다.
    const activeDir = (typeof dir !== 'undefined' && dir) ? dir : 'refine';
    const selDir = (typeof selected_dir !== 'undefined' && selected_dir && selected_dir !== 'None') ? selected_dir : '';
    requestMoveImage({ imagepath: activeDir, subpath: selDir, filename });

    slideShowImgs.splice(slideShowIdx, 1);
    if (!slideShowImgs.length) {
        document.getElementById('slideshow-modal')?.querySelector('.crop-x')?.click();
        return;
    }
    if (slideShowIdx >= slideShowImgs.length) slideShowIdx = slideShowImgs.length - 1;
    clearTimeout(slideShowTimer);
    stopSlideCountdown();
    setSlide(slideShowImgs[slideShowIdx]);
    scheduleNextSlide();
}


// 다음 이미지 함수 스로틀링
const throttledNextImage = throttle(() => nextImage(), THROTTLE_NEXT_IMG_SEC);
const debouncedScrollEvent = debounce(handleScroll, SCROLL_DELAY);

/******************************************  Procress  ****************************************/
// 주식 예측 진행도

function updateProgressBar(data) {
    // console.log(data)
    const fill = document.getElementById('progress-fill');
    fill.style.width = data.percent + '%';
    const fillText = document.getElementById('progress-text');
    fillText.textContent = data.done ? data.percent + '%' : data.percent + '% ' + '(' + data.count + '/' + data.total_count + ')  ' + '[ '+ data.ticker + ' ] ' + data.stock_name;
    document.getElementById('progress-status').textContent = data.done ? '완료' : '';
}

function pollProgress(stock) {
    fetch('/stocks/progress/'+stock)
        .then(resp => {
            if (!resp.ok) throw new Error('네트워크 오류 또는 인증 필요');
            return resp.json();
        })
        .then(data => {
            updateProgressBar(data);
            if (!data.done) setTimeout(()=> pollProgress(stock), 1000);
            else document.getElementById('progress-status').textContent = '완료';
        })
        .catch(err => {
            document.getElementById('progress-status').textContent = '에러 발생: ' + err.message;
        });
}
/******************************************  Procress  ****************************************/
/******************************************  Image  ****************************************/

function clickCenterImage(target) {
    let centerImage;
    if (target) {
        centerImage = target
    } else {
        centerImage = getCenterImage();
    }
    // console.log('center', centerImage)

    if (centerImage) {
        let filename;
        let index;
        const imgTag = centerImage.querySelector('img');
        if (imgTag) {
            filename = imgTag.getAttribute('alt');
            index = imgTag.getAttribute('data-index');
        } else {
            const videoTag = centerImage.querySelector('video');
            filename = videoTag.getAttribute('alt');
            index = videoTag.getAttribute('data-index');
        }
        if (filename && index) {
            moveImage(filename, index);
        }
    }
}

/**
 * /image/move-image 를 백그라운드로 보내고 실패했을 때만 알린다.
 * 서버 처리는 1초 안에 끝나는데, 갤러리가 같은 HTTP/2 연결로 큰 이미지(썸네일 없는 애니메이션 gif 등)를
 * 받는 중이면 작은 응답이 그 뒤에서 수 초~10초 대기한다(개발자도구 Content Download). 그래서 화면은 응답을
 * 기다리지 않고 먼저 지운다. 실패하면 서버 파일과 목록 캐시는 그대로라 새로고침하면 이미지가 다시 보인다.
 * 404 는 원본이 이미 없는 경우(이중 요청 등)라 실패로 보지 않는다.
 */
function requestMoveImage(body) {
    const name = String(body.filename || '').split(/[\\/]/).pop();
    return fetch('/image/move-image', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body)
    })
        .then(res => {
            if (res.status === 404) return;
            return res.json().then(
                data => {
                    if (data.status !== 'success') throw new Error(data.message || `HTTP ${res.status}`);
                },
                // JSON 이 아니면 로그인 페이지로 리다이렉트된 경우 등
                () => { throw new Error(`HTTP ${res.status}${res.redirected ? ' (로그인 만료?)' : ''}`); }
            );
        })
        .catch(err => {
            console.error('move-image 실패:', body.filename, err);
            showDebugToast(`이동 실패: ${name} (${err.message}) — 새로고침하면 다시 보입니다`, 6000);
        });
}

function moveImage(filename, index) {
    // console.log('filename', filename);
    // temp 도 이동한다 → 서버가 DEL_TEMP_IMAGE_DIR 로 옮김(2026-11-25 복구: 2026-04-13 5181088 에서 막혀 있었다)
    if (dir === 'stock') return;

    // 응답을 기다리지 않고 화면에서 먼저 지운다 (masonry 는 호출 전에 이미 지웠으므로 여기선 null)
    const imageElement = document.getElementById(`image-${index}`);
    if (imageElement) {
        nextImage(imageElement.nextElementSibling);
        imageElement.remove();
    }
    isDelRunning = false;

    requestMoveImage({ imagepath: dir, subpath: dirText, filename: filename });
}

nextBtn?.addEventListener('click', () => nextImage());
previousBtn?.addEventListener('click', () => previousImage());
delBtn?.addEventListener('click', () => {
    // 2026-11-29: confirm() → 공통 화면 안 확인창(common.js). 키보드 Delete 는 각 템플릿에서 따로 띄운다
    showConfirmDialog('Delete the file ?', {danger: true}).then(ok => { if (ok) deletePage(); });
})


// 화면 중앙의 이미지 Element, Index
function getCenterImage(index= '') {
    const centerY = window.innerHeight / 2; // 화면 뷰포트의 중앙(y 좌표
    let closestImage = null;
    let closestIndex = -1;
    let minDistance = Infinity;

    imageItems?.forEach((img, index) => {
        const rect = img.getBoundingClientRect(); // 뷰포트 기준
        const itemCenterY = rect.top + rect.height / 2; // 뷰포트 내 이미지 중앙
        const distance = Math.abs(centerY - itemCenterY);

        if (distance < minDistance) {
            minDistance = distance;
            closestImage = img;
            closestIndex = index;
        }
    });

    if (index === 'index') return closestIndex;
    else return closestImage;
}


function nextImage(nextImg) {
    const centerImage = getCenterImage();
    if (nextImg == null && centerImage) {
        let nextImgEl = centerImage.nextElementSibling;
        // masonry: 아직 안 그린 이미지가 남아 있으면(스크롤해야만 그려지던 경우) 그려서 이어간다
        while (!nextImgEl && typeof renderMoreItems === 'function' && renderMoreItems()) {
            nextImgEl = centerImage.nextElementSibling;
        }
        if (nextImgEl && nextImgEl.classList.contains('image-item')) {
            nextImgEl.scrollIntoView({ behavior: 'auto', block: 'center' });
            if (nextImgEl.querySelector('video') && (dir === 'refine' || dir === 'image2' || dir === 'image' || dir === 'move')) {
                const videoEl = nextImgEl.querySelector('video');
                videoEl.currentTime = 0;
            }
        } else {
            showDebugToast("마지막입니다.");
        }
    }
    if (nextImg) {
        if (nextImg && nextImg.classList.contains('image-item')) {
            nextImg.scrollIntoView({ behavior: 'auto', block: 'center' });
            if (nextImg.querySelector('video') && (dir === 'refine' || dir === 'image2' || dir === 'image' || dir === 'move')) {
                const videoEl = nextImg.querySelector('video');
                videoEl.currentTime = 0;
            }
        } else {
            showDebugToast("마지막입니다.");
        }
    }
}

function previousImage() {
    const centerImage = getCenterImage();
    if (centerImage) {
        const previousEL = centerImage.previousElementSibling;
        if (previousEL && previousEL.classList.contains('image-item')) {
            previousEL.scrollIntoView({ behavior: 'auto', block: 'center' });
            if (previousEL.querySelector('video') && (dir === 'refine' || dir === 'image2' || dir === 'image' || dir === 'move')) {
                const videoEl = previousEL.querySelector('video');
                videoEl.currentTime = 0;
            }
        } else {
            showDebugToast("처음입니다.");
        }
    }
}

// data-src: 원본 이미지 경로
// 처음에는 스켈레톤 이미지만 보여준다
function preloadImage(img) {
    // console.log('isConnected:', img.isConnected, 'index:', img.dataset.index);
    const src = img.getAttribute('data-src');
    const cur = img.getAttribute('src'); // 속성값 기준
    if (src && cur !== src) {
        img.setAttribute('src', src);
        img.removeAttribute('data-src'); // 이미 로드된 이미지는 data-src 속성 제거
    }
}

// 주어진 인덱스 기준으로 위 아래 이미지 로드
function loadImagesAroundIndex(index) {
    let minIndex = Math.max(index - loading_size, 0);
    let maxIndex = Math.min(index + loading_size, lazyImages.length - 1);
    for (let i = minIndex; i <= maxIndex; i++) {
        if (lazyImages[i] && lazyImages[i].hasAttribute('data-src')) {
            preloadImage(lazyImages[i]);
        }
    }
}

// 페이지 로드 직후 중앙 이미지 인덱스 찾기 및 해당 범위 이미지 로드
function initialImageLoad() {
    if (!initialLoadComplete) {
        let centerIndex = getCenterImage('index');
        loadImagesAroundIndex(centerIndex);
        initialLoadComplete = true;
    }
}

function moveImageToPreviousStep(imageItem) {
    const media = imageItem.querySelector('img[data-filename], source[data-filename]');
    let filename = media?.dataset.filename;
    if (!filename) {
        filename = imageItem.querySelector('.thumbnail')?.alt;
    }
    if (!imageItem || !filename) return;

    let idx = 0;
    if (imageItem.hasAttribute("id")) {
        idx = imageItem.id.split('-')[1];
    }

    // 응답을 기다리지 않고 화면에서 먼저 지운다 (실패 알림은 requestMoveImage)
    const nextImageElement = imageItem.nextElementSibling;
    imageItem.remove();
    // masonry 는 숨김 #image-data 의 원본을 복제해 그린다. 원본(안의 images[] 입력)도 지워야 이동이 실패한
    // 이미지가 '페이지 삭제'(/delete-images) 목록에 들어가 삭제되지 않고, 열 재배치 때 되살아나지도 않는다.
    if (imageItem.id) {
        document.querySelectorAll(`#image-data > [id="${imageItem.id}"]`).forEach(el => el.remove());
    }
    nextImage(nextImageElement);
    decrementTotalCount();
    if (typeof adjustColumnsIfNeeded === 'function') adjustColumnsIfNeeded();

    requestMoveImage({ imagepath: 'refine', filename: decodeURIComponent(filename) });

    isDelRunning = false;
}


function handelDelBtn() {
    const imageItem = getCenterImage();
    moveImageToPreviousStep(imageItem);
}


function deletePage(e) {
    preventAll(e);

    // 삭제 시점 기준으로 남아있는(아직 이동/삭제 안 된) 이미지만 다시 조회
    const delImages = [...document.querySelectorAll('input[name="images[]"]')].map(el => el.value);

    // 이중요청 방지 + 화면 이벤트 차단 + 로딩 애니메이션
    renderLoadingOverlay();
    delBtn.disabled = true;
    delBtn.style.background = 'gray';

    axios.post("/image/delete-images?dir="+dir, {
        images: delImages,
        page: page,
        search: (typeof currentSearch !== 'undefined' && currentSearch) ? currentSearch : ''
    })
        .then(res => {
            // 응답 JSON의 redirect 사용 (절대 URL로 보장)
            const url = new URL(res.data?.redirect, window.location.origin).href;
            window.location.replace(url); // 또는 window.location.href = url
        })
        .catch(err => console.error("삭제 실패", err))
        .finally(()=>{
            isDelRunning = false;
            removeLoadingOverlay();
        });

}

// 페이지 로드 직후 중앙 이미지 인덱스 찾기 및 해당 범위 이미지 로드
window.onload = initialImageLoad;

/******************************************  Image  ****************************************/
/******************************************  Video  ****************************************/

function playCenterVideo() {
    const centerImage = getCenterImage();
    const video = centerImage.querySelector('video');
    if (video) {
        if (video.paused) {
            video.play();
        } else {
            video.pause();
        }
        video.blur();
    }
}

// video태그 중 마지막으로 재생한 video만 재생되도록 함
function playSingleVideo(targetVideo, init= '') {
    const videos = document.querySelectorAll('video');

    videos.forEach(video => {
        if (video !== targetVideo) {
            safePause(video);
        }
    });

    if (targetVideo.paused) {
        if (init === 'init') targetVideo.currentTime = 0;
        targetVideo.play().catch(() => {/* 무시 */});
    }
}

// 탭/클릭 vs 드래그 구분
function attachTapEventOnly(video, options = {}) {
    let startX, startY, mouseStartX, mouseStartY;

    video.addEventListener('click', preventAll, true); // capture=true

    video.addEventListener('touchstart', e => {
        if (e.touches.length === 1) {   // 화면에 손가락이 정확히 하나만 닿아 있는 상태
            startX = e.touches[0].clientX;
            startY = e.touches[0].clientY;
        }
    });
    video.addEventListener('touchend', e => {
        if (e.changedTouches.length === 1) {
            const dx = Math.abs(e.changedTouches[0].clientX - startX);
            const dy = Math.abs(e.changedTouches[0].clientY - startY);
            if (dx < TAP_THRESHOLD && dy < TAP_THRESHOLD) {
                togglePlayPauseVideo(video, options);
            }
        }
    });

    video.addEventListener('mousedown', e => {
        mouseStartX = e.clientX; mouseStartY = e.clientY;
    });
    video.addEventListener('mouseup', e => {
        const dx = Math.abs(e.clientX - mouseStartX);
        const dy = Math.abs(e.clientY - mouseStartY);
        if (dx < TAP_THRESHOLD && dy < TAP_THRESHOLD) {
            togglePlayPauseVideo(video, options);
        }
    });
}

// 토글: 현재 상태에 따라 재생/일시정지
function togglePlayPauseVideo(video, options = {}) {
    if (!video) return;

    if (video.paused || video.ended) {
        safePlay(video, options);
    } else {
        safePause(video);
    }
}

function safePause(video) {
    if (video instanceof HTMLMediaElement && typeof video.pause === 'function' && !video.paused) {
        video.pause();
    }
}

// 사용자 상호작용
function safePlay(video, { autoPlay = false, fromStart= false } = {}) {
    if (!(video instanceof HTMLMediaElement)) return;

    video.controls = true;
    // 자동재생 안정화(모바일)
    video.muted = true;
    video.playsInline = true;

    // 소스가 없으면 종료
    const hasSrc = video.src || video.querySelector('source[src]') || video.querySelector('source[data-src]');
    if (!hasSrc) return;

    // 중복 호출/경합 방지 플래그
    if (video._pendingPlay) return;
    video._pendingPlay = true;

    const start = () => {
        video._pendingPlay = false;
        if (autoPlay) {
            // 0초부터 원하면 활성화
            if (fromStart) video.currentTime = 0;
            video.play().catch(() => { /* 정책/경합 실패는 조용히 무시 */ });
        }
    };

    if (video.readyState >= 2) {
        start();
    } else {
        // canplay/loadeddata 중 먼저 오는 쪽에서 1회만 재생 시도
        once(video, 'loadeddata', start);
        once(video, 'canplay', start);

        // load()는 요소 상태를 리셋하며 내부적으로 pause를 유발할 수 있으므로
        // '대기 이벤트를 건 다음' 호출해야 경합을 줄임
        video.load();
    }
}

// IntersectionObserver를 통해 화면에 video태그가 보이면 실행
function lazyLoadVideos() {
    const videos = document.querySelectorAll("video.thumbnail");

    // 옵저버 정의
    /**
     * IntersectionObserver
     * 브라우저에서 어떤 요소가 뷰포트(화면) 안에 들어왔는지 자동으로 감지하는 API
     * >> 스크롤을 감지해서 이미지 로딩, 애니메이션 트리거, 광고 노출 등을 실행
     *
     * observe(element); 관찰 대상 등록
     * unobserve(element); 관찰 대상 해제
     * disconnect(); 모든 관찰 중단
     */
    const observer = new IntersectionObserver((entries, observer) => {
        entries.forEach(entry => {
            const video = entry.target;
            const source = video.querySelector("source");

            if (entry.isIntersecting) { // 화면에 보이면 실행
                if (source && source.dataset.src && !source.src) {
                    source.src = source.dataset.src;     // 실제 src 할당
                    source.removeAttribute('data-src');
                    if (video.dataset.poster) video.poster = video.dataset.poster; // 썸네일 이미지 세팅
                    attachTapEventOnly(video, { autoPlay: true });
                }
                safePlay(video, { autoPlay: true, fromStart: true });

                // observer.unobserve(video); // 한 번 로딩되면 더 이상 감시 안 함, 주석 처리하여 다시 뷰포트로 들어오면 이벤트 동작하도록 함
            } else { // 화면 이탈
                safePause(video);
            }
        });
    }, {
        rootMargin: "0px 0px 1500px 0px",  // 약간 미리 로드 (실제 화면에 들어오기 전에 미리 감지 → 미리 로드 가능)
        // threshold: 0.1 // 요소가 10% 보일 때 트리거
    });

    videos.forEach(video => observer.observe(video));
}


/******************************************  Video  ****************************************/
/******************************************  Pagenation  ****************************************/
function goPage(page) {
    renderLoadingOverlay();
    const url = new URL("/image/pages", window.location.origin);
    url.searchParams.set("market", stock_name);
    url.searchParams.set("selected_dir", selected_dir);
    if (dir !== null && dir !== undefined && dir !== "") {
        url.searchParams.set("dir", dir);
    }
    url.searchParams.set("page", page);
    if (typeof currentSearch !== 'undefined' && currentSearch) {
        url.searchParams.set("search", currentSearch);
    }

    window.location.href = url.toString(); // 그냥 링크 이동
}

// 페이지 네이션
document.addEventListener('click', (e) => {
    const a = e.target.closest('.pagination a[data-page]');
    if (!a) return;

    e.preventDefault();
    const page = Number(a.dataset.page);
    goPage(page);
});

function goPrevPage () {
    if (page > 1) {
        const currentPageBtn = document.querySelector('.pagination .active')
        const previousBtn = currentPageBtn.previousElementSibling;
        previousBtn?.click();
    }
}

function goNextPage () {
    const currentPageBtn = document.querySelector('.pagination .active')
    const nextBtn = currentPageBtn.nextElementSibling;
    nextBtn?.click();
}

document.getElementById("prevButton")?.addEventListener("click", goPrevPage);
document.getElementById("nextButton")?.addEventListener("click", goNextPage);
/******************************************  Pagenation  ****************************************/


// 스크롤 이벤트 디바운스 적용
function handleScroll() {
    const currentScrollTop = window.scrollY;
    const currentTime = Date.now();
    const scrollDelta = Math.abs(currentScrollTop - lastScrollTop);
    const timeDelta = currentTime - lastScrollTime;
    const scrollSpeed = scrollDelta / (timeDelta / 1000);
    // console.log('scrollSpeed', scrollSpeed);

    // if (scrollSpeed < SCROLL_THRESHOLD) {
        let centerImageIndex = getCenterImage('index');
        loadImagesAroundIndex(centerImageIndex);
    // }

    lastScrollTop = currentScrollTop;
    lastScrollTime = currentTime;
}

window.addEventListener('scroll', () => {
    if (!initialLoadComplete) return; // 초기 로드가 완료되지 않았으면 실행하지 않음
    debouncedScrollEvent();
});



function moveStockImage(event) {
    const imgElement = event.target;
    const filename = imgElement.getAttribute('alt');
    const market = document.querySelector('#market-select');
    const marketName = market.options[market.selectedIndex].text.toLowerCase();

    fetch(`/image/move-stock-image/${encodeURIComponent(marketName)}/${encodeURIComponent(filename)}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
    })
        .then(response => response.json())
        .then(data => {
            if (data.status === 'success') {
                const imageElement = imgElement.closest('.image-item');
                if (imageElement) {
                    const nextImageElement = imageElement.nextElementSibling;
                    imageElement.remove();
                    if (nextImageElement) {
                        nextImageElement.scrollIntoView({ behavior: 'smooth', block: 'center' });
                    }
                }
            }
        })
        .catch(error => {
            console.error('Error:', error);
        }).finally(()=>{
            isDelRunning = false;
        });
}

function fetchImage() {
    renderLoadingOverlay();
    const url = new URL("/image/fetch", window.location.origin);
    if (dir) url.searchParams.set("dir", dir);
    window.location.href = url.toString(); // Flask가 스캔 후 /pages로 리다이렉트
}





function downloadThisPage() {
    const today = new Date();
    const formattedDate = `${today.getFullYear().toString().slice(-2)}${(today.getMonth() + 1).toString().padStart(2, '0')}${today.getDate().toString().padStart(2, '0')}`;
    const dirName = $dir.options[$dir.selectedIndex].textContent.trim();

   renderLoadingOverlay();

    // ZIP 파일 요청
    // fetch(`/func/download-zip?dir=${encodeURIComponent(dir)}`, {
    fetch(`/func/download-zip/page?dir=${encodeURIComponent(dir)}&page=${page}&dir=${encodeURIComponent(dirName)}`, {
        method: 'GET'
    })
        .then(response => {
            if (!response.ok) {
                throw new Error(response.status);
            }

            // 다운로드 처리
            return response.blob();
        })
        .then(blob => {
            removeLoadingOverlay();

            const url = window.URL.createObjectURL(blob);
            const a = document.createElement('a');
            a.style.display = 'none';
            a.href = url;
            a.download = `${formattedDate}_page-${page}_files.zip`; // 파일 이름: 오늘 날짜 + _files.zip
            document.body.appendChild(a);
            a.click();
            window.URL.revokeObjectURL(url);
        })
        .catch(error => {
            removeLoadingOverlay();
            alert('다운로드 중 문제가 발생했습니다: ' + error.message);
        });

    dropdownMenu.style.display = dropdownMenu.style.display === 'block' ? 'none' : 'block';
}

function downloadAllFiles() {
    const today = new Date();
    const formattedDate = `${today.getFullYear().toString().slice(-2)}${(today.getMonth() + 1).toString().padStart(2, '0')}${today.getDate().toString().padStart(2, '0')}`;
    const dirName = $dir.options[$dir.selectedIndex].textContent.trim();

    const url = `/func/download-zip/all?dir=${encodeURIComponent(dir)}&dir=${encodeURIComponent(dirName)}`;
    const a = document.createElement('a');
    a.style.display = 'none';
    a.href = url;
    a.download = `${formattedDate}_all_files.zip`; // 파일 이름: 오늘 날짜 + _files.zip
    document.body.appendChild(a);
    a.click();
    window.URL.revokeObjectURL(url);
}



/******************************************  Slide Show  ****************************************/

function showSlideshowModal(fileList, startIdx = 0) {
    let modal = document.getElementById('slideshow-modal');
    if (!modal) {
        modal = document.createElement('div');
        modal.id = "slideshow-modal";
        modal.style.display = "flex";
        modal.innerHTML = `
            <div id="slideshow-rotator">
                <video id="slideshow-motion" muted playsinline preload="none"></video>
                <button type="button" class="crop-x" title="닫기 (Esc)"><i class="fas fa-times"></i></button>
                <button class="rotate-modal" title="회전"><i class="fas fa-rotate-left" style="color:white"></i></button>
                <button class="origin-toggle" title="원본/현재 전환 (O)" style="display:none">원본</button>
                <button class="motion-toggle" title="모션 다시 재생 (M)" style="display:none">모션 ▶</button>
                <button class="slide-prev" title="이전"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M15.5 5L8.5 12L15.5 19"/></svg></button>
                <img src="" alt="슬라이드" id="slideshow-img" style="display:none;">
                <video id="slideshow-video" class="slideshow-video" style="display:none;"
                       muted playsinline controls loop>
                  <source id="slideshow-video-source" src="" type="video/mp4">
                </video>
                <button class="slide-next" title="다음"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M8.5 5L15.5 12L8.5 19"/></svg></button>
                <div id="slideshow-countdown"></div>
                <div id="slideshow-label"></div>
                <div id="slideshow-index"></div>
            </div>
        `;
        document.body.appendChild(modal);

        modal.querySelector('.crop-x').onclick = () => {
            clearTimeout(slideShowTimer);
            stopSlideCountdown();
            const v = modal.querySelector("#slideshow-video");
            v.pause();
            v.currentTime = 0;
            stopSlideMotion();
            exitModalFullscreen('slideshow');
            modal.style.display = "none";
            document.removeEventListener('touchmove', _preventTouchScroll);
            document.body.classList.remove('slideshow-active');
            if (pendingMasonryScrollY !== null) {
                window.scrollTo({ top: pendingMasonryScrollY, behavior: 'instant' });
                pendingMasonryScrollY = null;
            }
        };

        modal.querySelector('.rotate-modal').onclick = () => {
            slideRotation = (slideRotation - 90 + 360) % 360;
            applyRotation();
        };

        modal.querySelector('.origin-toggle').onclick = toggleSlideOrigin;
        modal.querySelector('.motion-toggle').onclick = playSlideMotion;

        // 모션 영상은 실제로 재생이 시작돼야 보이게(변환 대기 중 검은 화면 방지), 끝나면 사진으로 되돌린다
        const motionEl = modal.querySelector('#slideshow-motion');
        motionEl.addEventListener('playing', () => { if (slideMotionFile) motionEl.classList.add('is-on'); });
        motionEl.addEventListener('ended', () => motionEl.classList.remove('is-on'));
        motionEl.addEventListener('error', () => motionEl.classList.remove('is-on'));

        modal.querySelector('.slide-prev').onclick = () => {
            slideShowIdx = (slideShowIdx - 1 + slideShowImgs.length) % slideShowImgs.length;
            clearTimeout(slideShowTimer);
            setSlide(slideShowImgs[slideShowIdx]);
            scheduleNextSlide();
        };

        modal.querySelector('.slide-next').onclick = () => {
            extendSlideShowImgs();
            slideShowIdx = (slideShowIdx + 1) % slideShowImgs.length;
            clearTimeout(slideShowTimer);
            setSlide(slideShowImgs[slideShowIdx]);
            scheduleNextSlide();
        };

        // 슬라이드쇼 열려 있을 때 키보드 이벤트 전점 점유 (capture phase)
        document.addEventListener('keydown', (e) => {
            if (modal.style.display === 'none' || !modal.style.display) return;
            e.preventDefault();
            e.stopPropagation();
            switch (e.key) {
                case 'ArrowLeft':
                case 'ArrowUp':
                    modal.querySelector('.slide-prev').click();
                    break;
                case 'ArrowRight':
                case 'ArrowDown':
                    modal.querySelector('.slide-next').click();
                    break;
                case 'Escape':
                    modal.querySelector('.crop-x').click();
                    break;
                case 'Delete':
                case '`':
                    slideShowDeleteCurrent();
                    break;
                case 'o':
                case 'O':
                case 'ㅐ':   // 한글 자판 상태의 o
                    toggleSlideOrigin();
                    break;
                case 'm':
                case 'M':
                case 'ㅡ':   // 한글 자판 상태의 m
                    playSlideMotion();
                    break;
            }
        }, true); // capture: true → 기존 bubble 핸들러보다 먼저 실행
    }
    modal.style.display = "flex";
    enterModalFullscreen('slideshow', () => {
        if (modal.style.display !== 'none') modal.querySelector('.crop-x').click();
    });
    document.addEventListener('touchmove', _preventTouchScroll, { passive: false });
    document.body.classList.add('slideshow-active');

    // 슬라이드 쇼 상태 초기화
    slideShowIdx = Math.max(0, Math.min(startIdx, fileList.length - 1));
    slideShowImgs = fileList;

    // 첫 장 세팅
    setSlide(slideShowImgs[slideShowIdx]);

    // 기존 타이머 종료 후 다음 슬라이드 예약 (비디오면 영상 길이만큼 대기)
    if (slideShowTimer) clearTimeout(slideShowTimer);
    scheduleNextSlide();
}

async function slideShow() {
    try {
        console.log('$1')
        const resp = await fetch("/image/pages?slide=y&dir=refine");
        const imgList = await resp.json();  // 서버에서 JSON 배열로 이미지 URL 목록 반환한다고 가정
        console.log('imgList', imgList);

        if (!Array.isArray(imgList['slide_show_images']) || imgList['slide_show_images'].length === 0) {
            alert("이미지가 없습니다.");
            return;
        }
        showSlideshowModal(imgList['slide_show_images']);
    } catch (e) {
        console.error(e)
        alert("이미지 목록을 가져오는 데 실패했습니다.");
    }
}

// 슬라이드쇼 버튼 클릭 이벤트
slideShowBtn?.removeEventListener('click', slideShow)
slideShowBtn?.addEventListener('click', slideShow)


function shuffleImage(restore) {
    renderLoadingOverlay()
    const api = restore === true ? '/image/shuffle/ref-images/restore' : '/image/shuffle/ref-images'
    fetch(`${api}?dir=`+dir, { method: 'POST' })
        .then(response => response.json())
        .then(data => {
            console.log(data)
            /*if (data.status === 'success') {
                window.location.href = "{{ url_for('image.image_list', dir=dir) }}";
            }*/
            // 응답 JSON의 redirect 사용 (절대 URL로 보장)
            const url = new URL(data?.redirect, window.location.origin).href;
            window.location.replace(url); // 또는 window.location.href = url
        })
        .catch(error => {
            console.error('Error:', error);
        });
}

function restoreImageOrder() {
    shuffleImage(true)
}


document.addEventListener("touchstart", (e) => {
    startX = e.touches[0].clientX;
    startY = e.touches[0].clientY;
});

document.addEventListener("touchend", (e) => {
    let endX = e.changedTouches[0].clientX;
    let endY = e.changedTouches[0].clientY;
    let diffX = endX - startX;
    let diffY = endY - startY;

    if (diffX > 50 && Math.abs(diffY) < 20) {
        previousImage();
    } else if (diffX < -50 && Math.abs(diffY) < 20) {
        throttledNextImage();
    }
});


