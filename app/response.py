"""서버 JSON 응답 공통 규칙 (2026-12-02 도입, 현재는 /posts 에만 적용 — 나머지는 점진 이전).

모든 JSON 응답은 같은 봉투(envelope)를 쓴다. 본문 status 는 항상 실제 HTTP 상태코드와 같다.

성공 (단건/객체)
    {"status": 200, "success": true, "timestamp": "2026-12-02T16:11:15+09:00",
     "data": {"item": {...}}}

성공 (목록, 페이지 있음)
    {"status": 200, "success": true, "timestamp": "...",
     "data": {"pagination": {"page": 1, "size": 10, "totalCount": 37}, "items": [...]}}

성공 (목록, 페이지 없음 — 상위 N개 등)
    {"status": 200, "success": true, "timestamp": "...",
     "data": {"items": [...], "meta": {...}}}

성공 (메시지만)
    {"status": 200, "success": true, "timestamp": "...", "data": null, "message": "삭제되었습니다."}

실패 — data 없이 error 만 둔다
    {"status": 404, "success": false, "timestamp": "...",
     "error": {"code": "NOT_FOUND", "message": "존재하지 않는 게시글"}}

규칙
  * 단건은 data.item, 목록은 data.items 로 구분한다.
  * timestamp 는 서버 로컬(KST) ISO8601, 오프셋(+09:00) 포함.
  * 실패에는 data 를 넣지 않고, 성공에는 error 를 넣지 않는다.
  * 화면 JS 는 res.data.success 로 성공을 판단하고, 실패 문구는 res.data.error.message 를 쓴다.
    (axios 는 4xx/5xx 에서 reject 되므로 err.response.data.error.message)

사용:  from app.response import ok, paged, fail
"""
from datetime import datetime
from typing import Any, Dict, List, Optional

from flask import jsonify

_DEFAULT_CODES = {
    400: 'BAD_REQUEST',
    401: 'UNAUTHORIZED',
    403: 'FORBIDDEN',
    404: 'NOT_FOUND',
    409: 'CONFLICT',
    413: 'PAYLOAD_TOO_LARGE',
    429: 'TOO_MANY_REQUESTS',
    500: 'INTERNAL_ERROR',
}


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec='seconds')


def _envelope(status: int, success: bool) -> Dict[str, Any]:
    return {'status': status, 'success': success, 'timestamp': _now()}


def ok(data: Any = None, message: Optional[str] = None, status: int = 200):
    """성공 응답. data 는 dict 그대로(예: {'item': {...}}) 또는 None."""
    body = _envelope(status, True)
    body['data'] = data
    if message:
        body['message'] = message
    return jsonify(body), status


def item(value: Any, message: Optional[str] = None, status: int = 200):
    """단건 성공 응답: data = {"item": value}."""
    return ok({'item': value}, message=message, status=status)


def items(values: List[Any], meta: Optional[Dict[str, Any]] = None, status: int = 200):
    """목록(페이지 없음) 성공 응답: data = {"items": [...], "meta": {...}}."""
    data = {'items': values}
    if meta is not None:
        data['meta'] = meta
    return ok(data, status=status)


def paged(values: List[Any], page: int, size: int, total: int, status: int = 200):
    """목록(페이지 있음) 성공 응답: data = {"pagination": {...}, "items": [...]}."""
    return ok({'pagination': {'page': page, 'size': size, 'totalCount': total}, 'items': values}, status=status)


def fail(message: str, status: int = 400, code: Optional[str] = None):
    """실패 응답. code 를 생략하면 HTTP 상태코드에 맞는 기본 코드(NOT_FOUND 등)."""
    body = _envelope(status, False)
    body['error'] = {'code': code or _DEFAULT_CODES.get(status, 'ERROR'), 'message': message}
    return jsonify(body), status
