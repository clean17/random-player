// 토스트 메시지
function showDebugToast(message, duration = 3000) {
    let container = document.getElementById('debug-toast-container');
    if (!container) {
        container = document.createElement('div');
        container.id = 'debug-toast-container';
        document.body.appendChild(container);
    }

    const toast = document.createElement('div');
    toast.className = 'debug-toast';
    toast.textContent = message;

    container.appendChild(toast);

    setTimeout(() => {
        toast.remove();
    }, duration);
}

// 화면 안 확인창 (2026-11-29) — 브라우저 confirm()은 전체화면을 강제로 풀어버려서 대신 쓴다.
// 사용: if (await showConfirmDialog('지울까요?')) { ... }
// 버튼 순서는 브라우저 confirm()과 같게([확인][취소]). Enter = 확인, Esc = 취소, 바깥 클릭 = 취소.
// 열려 있는 동안 키 입력은 이 확인창만 받는다(페이지 단축키는 실행 안 됨).
// 전체화면에서 Esc 는 브라우저가 페이지보다 먼저 가로채 전체화면을 풀어버린다. 확인창에서 Esc 로
// 취소만 하려면 페이지가 enableFullscreenEscLock() 을 켜 둬야 한다(아래 참고).
let _confirmDialogPending = null;
function showConfirmDialog(message, opts = {}) {
    if (_confirmDialogPending) return _confirmDialogPending; // 이미 떠 있으면 그 결과를 같이 기다림
    const okText = opts.okText || '확인';
    const cancelText = opts.cancelText || '취소';

    _confirmDialogPending = new Promise(resolve => {
        const prevFocus = document.activeElement;
        const backdrop = document.createElement('div');
        backdrop.className = 'confirm-dialog-backdrop';
        const box = document.createElement('div');
        box.className = 'confirm-dialog';
        box.setAttribute('role', 'dialog');
        box.setAttribute('aria-modal', 'true');
        const msg = document.createElement('div');
        msg.className = 'confirm-dialog-message';
        msg.textContent = message;
        const btns = document.createElement('div');
        btns.className = 'confirm-dialog-buttons';
        const cancelBtn = document.createElement('button');
        cancelBtn.type = 'button';
        cancelBtn.textContent = cancelText;
        const okBtn = document.createElement('button');
        okBtn.type = 'button';
        okBtn.textContent = okText;
        okBtn.className = opts.danger ? 'confirm-ok danger' : 'confirm-ok';
        if (opts.alertOnly) btns.append(okBtn);   // showAlertDialog — [확인] 하나만
        else btns.append(okBtn, cancelBtn);       // 브라우저 confirm()과 같은 순서
        box.append(msg, btns);
        backdrop.appendChild(box);
        document.body.appendChild(backdrop);

        const KEY_EVENTS = ['keydown', 'keyup', 'keypress'];
        function close(result) {
            KEY_EVENTS.forEach(t => window.removeEventListener(t, onKey, true));
            backdrop.remove();
            _confirmDialogPending = null;
            try { prevFocus && prevFocus.focus && prevFocus.focus(); } catch (_) {}
            resolve(result);
        }
        function onKey(e) {
            e.stopImmediatePropagation(); // 페이지 단축키(Delete·방향키·Space 등)가 뒤에서 실행되지 않게
            if (e.type !== 'keydown') return;
            if (e.key === 'Enter') { e.preventDefault(); if (!e.repeat) close(true); }
            else if (e.key === 'Escape') { e.preventDefault(); close(false); }
            else if (e.key === 'Tab' || e.key === 'ArrowLeft' || e.key === 'ArrowRight') {
                e.preventDefault();
                (document.activeElement === okBtn && !opts.alertOnly ? cancelBtn : okBtn).focus();
            }
            else if (e.key !== ' ') e.preventDefault(); // Space 는 포커스된 버튼 누르기로 남겨둔다
        }
        KEY_EVENTS.forEach(t => window.addEventListener(t, onKey, true)); // capture — document 리스너보다 먼저
        okBtn.addEventListener('click', () => close(true));
        cancelBtn.addEventListener('click', () => close(false));
        backdrop.addEventListener('click', e => { if (e.target === backdrop) close(false); });
        okBtn.focus();
    });
    return _confirmDialogPending;
}

// 화면 안 알림창 (2026-11-29) — 확인창과 같은 모양에 [확인] 버튼만. 브라우저 alert() 대신.
// 사용: await showAlertDialog('업로드 완료'); — 확인·Enter·Esc·바깥 클릭 어느 쪽으로 닫아도 끝난다.
function showAlertDialog(message, opts = {}) {
    return showConfirmDialog(message, Object.assign({}, opts, {alertOnly: true})).then(() => undefined);
}

// 전체화면 동안 Esc 키를 페이지가 받도록 잡아둔다 (Keyboard Lock API, 2026-11-29).
// 확인창이 뜬 다음에 잠그면 lock() 이 비동기라 늦거나 거부돼서 Esc 가 전체화면까지 풀었다 —
// 그래서 전체화면에 들어가는 순간 미리 잠가 둔다. 잠겨 있으면 Esc 는 브라우저가 아니라 페이지 keydown 으로
// 오므로, 이걸 켜는 페이지는 자기 Esc 처리(평소엔 exitFullscreen)를 갖고 있어야 한다.
// Esc 를 길게 누르면 브라우저가 그래도 전체화면을 푼다(Chrome 안전장치).
// Chrome/Edge + 보안 연결(HTTPS·localhost)에서만 된다 — 안 되면 이유를 토스트로 한 번 알려준다.
function enableFullscreenEscLock() {
    let warned = false;
    function warn(text) {
        console.warn('[esc-lock]', text);
        if (!warned) { warned = true; showDebugToast(text, 5000); }
    }
    function sync() {
        const kbd = navigator.keyboard;
        const fs = document.fullscreenElement || document.webkitFullscreenElement;
        if (!fs) {
            try { kbd && kbd.unlock && kbd.unlock(); } catch (_) {}
            return;
        }
        if (!kbd || !kbd.lock) {
            warn(window.isSecureContext ? 'Esc 잠금 미지원 브라우저 — Esc 는 전체화면도 같이 풀어요'
                                        : 'Esc 잠금 불가(HTTPS 아님) — Esc 는 전체화면도 같이 풀어요');
            return;
        }
        kbd.lock(['Escape']).catch(err => warn('Esc 잠금 실패: ' + ((err && err.message) || err)));
    }
    document.addEventListener('fullscreenchange', sync);
    document.addEventListener('webkitfullscreenchange', sync);
    sync();
}

// 사용안함
function showMessagePopup(text = '기본메세지', state = 'success') {
    message.textContent = text;
    message.style.display = "block";  // 메시지 표시
    if (state === 'success') {
        message.style.background = 'rgba(0, 128, 0, 0.5)';
    } else if (state === 'fail') {
        message.style.background = 'rgba(255, 0, 0, 0.6)';
    }
    setTimeout(() => {
        message.style.display = "none";  // 2초 후 메시지 숨김
    }, 2000);
}


// debounce 적용 (동일한 함수 호출이라면 마지막으로 호출한지 지정한 시간이 지났을 경우에만 실행, 중복으로 호출하면 시간은 계속 리셋)
function debounce(func, delay) {
    let debounceTimer;
    return function (...args) {
        clearTimeout(debounceTimer);
        debounceTimer = setTimeout(() => func.apply(this, args), delay);
    };
}

// throttle 적용 (의도적으로 성능을 낮춤, 주어진 시간 간격 내에 특정 함수가 최대 한 번만 실행되도록 제한하는 기술)
function throttle(fn, limit) {
    let inThrottle;
    return function(...args) {
        if (!inThrottle) {
            fn.apply(this, args);
            inThrottle = true;
            setTimeout(() => inThrottle = false, limit);
        }
    };
}

/*
    // 함수를 리턴하는 함수, 고차 함수(Higher-Order Function, HOF)
    function makeMultiplier(x) {
       return function(y) {
           return x * y;
       }
    }

const double = makeMultiplier(2);
console.log(double(5)); // 10
*/


// 현재 시간 19:52 반환
function getCurrentTimeStr() {
    const now = new Date();

    const hour = now.getHours().toString().padStart(2, "0");
    const minute = now.getMinutes().toString().padStart(2, "0");

    return `${hour}:${minute}`;
}

function getNowTimestamp() {
    const now = new Date();
    const yyyy = now.getFullYear();
    const mm = String(now.getMonth() + 1).padStart(2, '0');
    const dd = String(now.getDate()).padStart(2, '0');
    const hh = String(now.getHours()).padStart(2, '0');
    const mi = String(now.getMinutes()).padStart(2, '0');
    const ss = String(now.getSeconds()).padStart(2, '0');

    return `${yyyy}-${mm}-${dd}_${hh}${mi}${ss}`;
}

// "250622194841" → "2025-06-22 19:48:41"
// YYMMDDHHmmss
function parseTimestamp(ts) {
    const year = 2000 + parseInt(ts.slice(0, 2), 10);
    const month = parseInt(ts.slice(2, 4), 10) - 1; // JS는 0~11월
    const day = parseInt(ts.slice(4, 6), 10);
    const hour = parseInt(ts.slice(6, 8), 10);
    const min = parseInt(ts.slice(8, 10), 10);
    const sec = parseInt(ts.slice(10, 12), 10);
    return new Date(year, month, day, hour, min, sec);
}

function renderLoadingOverlay() {
    if (!document.getElementById('overlay')) {
        const overlay = document.createElement('div');
        overlay.id = 'overlay';
        overlay.style.display = 'none';
        // overlay.innerHTML = '<img src="/static/svg/loading2.svg" alt="Loading...">';  // dots
        // overlay.innerHTML = '<img src="/static/svg/loading4.svg" alt="Loading...">';  // spinner
        overlay.innerHTML = '<img src="/static/svg/loading6.svg" alt="Loading...">';  // dots
        document.body.appendChild(overlay);
    }
    document.getElementById('overlay').style.display = 'block';
    document.body.style.pointerEvents = "none"; // 화면 이벤트 제거
}

function removeLoadingOverlay() {
    const overlay = document.getElementById('overlay');
    if (overlay) overlay.style.display = 'none';
    document.body.style.pointerEvents = "auto"; // 화면 이벤트 복원
}

// bfcache 복원 시(뒤로가기) 오버레이 잔류 제거
window.addEventListener('pageshow', (e) => {
    if (e.persisted) removeLoadingOverlay();
});

// 휴지통 비우기 요청
async function emptyTrash() {
    const userConfirmed = confirm("휴지통을 비우시겠습니까?");
    if (!userConfirmed) return;

    try {
        renderLoadingOverlay();

        const response = await fetch("/func/empty-trash-bin", { method: "POST" });
        const result = await response.json();

        alert(result.message);
        removeLoadingOverlay();
    } catch (error) {
        alert("오류가 발생했습니다: " + error);
        removeLoadingOverlay();
    }
}

// 헬퍼: 한 번만 듣는 리스너
function once(el, type, fn) {
    el.addEventListener(type, fn, { once: true });
}

/**
 *  HTML 문자열 안에 있는 엔티티(entity) 를 실제 문자로
 *    &nbsp; → (유니코드) 공백 문자(NBSP, \u00A0)
 *    &lt; → <
 *    &gt; → >
 *    &amp; → &
 *    &quot; → "
 * */
function decodeHtmlEntities(str) {
    const ta = document.createElement('textarea');
    ta.innerHTML = str;
    return ta.value;
}

/**
 * NBSP 같은 유니코드 공백들을 전부 일반 스페이스(ASCII 0x20) 로
 * */
function forceAsciiSpaces(str) {
    return str.replace(/[\u00A0\u1680\u2000-\u200A\u202F\u205F\u3000\uFEFF]/g, ' ');
}

function preventAll(e) {
    e?.preventDefault();
    e?.stopPropagation();
}