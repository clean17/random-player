"""간이 Swagger UI (2026-11-25).

라이브러리(flasgger 등)를 추가하지 않고, 등록된 Flask 라우트(app.url_map)에서 OpenAPI 3.0 스펙을
그 자리에서 만들어 Swagger UI(CDN)로 보여준다. 라우트 목록 + 경로 파라미터 + 메서드 + 뷰 함수
docstring 첫 줄(summary)만 담는다 — 요청/응답 스키마는 없다(필요하면 뷰 docstring을 쓰거나 별도 확장).

- /swagger        : Swagger UI 페이지
- /swagger/spec   : 생성된 OpenAPI JSON
- 로그인 없이 누구나 접근 가능(2026-11-27 공개). 단 스펙에는 PUBLIC_BLUEPRINTS 의 블루프린트
  (main, posts, audio) 라우트만 담는다 — 나머지(admin/rds/func/video/image 등)는 존재도 노출하지 않는다.
  블루프린트를 더 공개하려면 PUBLIC_BLUEPRINTS 에 추가한다.
- 화면(HTML)을 내려주는 라우트는 제외한다(2026-11-27) — 뷰 함수 소스에 render_template 이 있으면 화면으로 본다.
  JSON/파일 API 만 남는다.
- JSON_ONLY_BLUEPRINTS(현재 posts, 2026-12-02)는 더 좁혀서 '응답이 JSON 인 라우트'만 남긴다 — 뷰 소스에
  jsonify(/공통 응답 헬퍼(app/response.py: ok/item/items/paged/fail)가 있어야 하고, 파일 다운로드(get_post_file 등)는 뺀다.
- 의존성 추가 없음 → pip install 불필요. 앱 재시작 필요(app/__init__.py 에 블루프린트 등록).
- Try it out 은 같은 오리진·세션 쿠키로 동작한다(before_request CSRF Origin 검사도 통과).
  ⚠️ POST/DELETE 를 실제로 실행하므로 /func/empty-trash-bin 같은 파괴적 엔드포인트 주의.
"""
import inspect
import re
from typing import Any, Dict

from flask import Blueprint, current_app, jsonify, render_template_string

swagger_bp = Blueprint('swagger', __name__)

# 문서에 공개할 블루프린트 이름(= 엔드포인트 접두사). app 에 직접 붙은 라우트(download 등)는 제외된다.
PUBLIC_BLUEPRINTS = {'main', 'posts', 'audio'}
# 이 블루프린트는 JSON 을 돌려주는 라우트만 문서에 남긴다(파일 내려주기·화면·리다이렉트 제외)
JSON_ONLY_BLUEPRINTS = {'posts'}
_JSON_MARKERS = ('jsonify(', 'return ok(', 'return item(', 'return items(', 'return paged(', 'return fail(')
_SKIP_PREFIXES = ('/static', '/swagger')
_PAGE_MARKERS = ('render_template(', 'render_template_string(')
_CONVERTER_TYPES = {'int': 'integer', 'float': 'number'}
_ARG_RE = re.compile(r'<(?:([a-zA-Z_]+)(?:\([^)]*\))?:)?([a-zA-Z_][a-zA-Z0-9_]*)>')

_UI_HTML = """<!doctype html>
<html lang="ko">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>API Docs</title>
  <link rel="stylesheet" href="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.17.14/swagger-ui.css">
</head>
<body>
  <div id="swagger-ui"></div>
  <script src="https://cdn.jsdelivr.net/npm/swagger-ui-dist@5.17.14/swagger-ui-bundle.js"></script>
  <script>
    window.ui = SwaggerUIBundle({
      url: "{{ spec_url }}",
      dom_id: "#swagger-ui",
      docExpansion: "none",
      filter: true,
      tryItOutEnabled: false
    });
  </script>
</body>
</html>"""


def _is_page_view(view) -> bool:
    """뷰 함수가 템플릿(화면)을 렌더링하는지 — 소스를 못 읽으면 화면이 아닌 것으로 본다(API 취급)."""
    try:
        src = inspect.getsource(inspect.unwrap(view))
    except (OSError, TypeError):
        return False
    return any(m in src for m in _PAGE_MARKERS)


def _is_json_view(view) -> bool:
    """뷰 함수 소스에 JSON 응답(jsonify/공통 응답 헬퍼)이 있는지 — 소스를 못 읽으면 JSON 이 아닌 것으로 본다."""
    try:
        src = inspect.getsource(inspect.unwrap(view))
    except (OSError, TypeError):
        return False
    return any(m in src for m in _JSON_MARKERS)


def _build_spec() -> Dict[str, Any]:
    paths = {}  # type: Dict[str, Dict[str, Any]]
    for rule in current_app.url_map.iter_rules():
        if rule.rule.startswith(_SKIP_PREFIXES):
            continue
        if rule.endpoint.split('.', 1)[0] not in PUBLIC_BLUEPRINTS or '.' not in rule.endpoint:
            continue
        view = current_app.view_functions.get(rule.endpoint)
        if view is not None and _is_page_view(view):
            continue
        if rule.endpoint.split('.', 1)[0] in JSON_ONLY_BLUEPRINTS and (view is None or not _is_json_view(view)):
            continue
        doc = (view.__doc__ or '').strip().splitlines() if view else []
        summary = doc[0].strip() if doc else rule.endpoint

        params = []
        converters = {}
        for m in _ARG_RE.finditer(rule.rule):
            converters[m.group(2)] = m.group(1) or 'string'
        for arg in sorted(rule.arguments):
            params.append({
                'name': arg, 'in': 'path', 'required': True,
                'schema': {'type': _CONVERTER_TYPES.get(converters.get(arg, 'string'), 'string')},
            })

        path = _ARG_RE.sub(lambda m: '{%s}' % m.group(2), rule.rule)
        tag = rule.endpoint.split('.', 1)[0] if '.' in rule.endpoint else 'app'
        item = paths.setdefault(path, {})
        for method in sorted((rule.methods or set()) - {'HEAD', 'OPTIONS'}):
            item[method.lower()] = {
                'tags': [tag],
                'summary': summary,
                'operationId': '%s.%s' % (rule.endpoint, method.lower()),
                'parameters': params,
                'responses': {'200': {'description': 'OK'}},
            }
    return {
        'openapi': '3.0.3',
        'info': {'title': 'random-player API', 'version': '1.0',
                 'description': '등록된 Flask 라우트에서 자동 생성 (스키마 없음). '
                                 'JSON 응답 공통 규칙: 성공 {status, success, timestamp, data{item|items|pagination|meta}, message?}, '
                                 '실패 {status, success:false, timestamp, error{code,message}} — 상세는 app/response.py'},
        'paths': dict(sorted(paths.items())),
    }


@swagger_bp.route('/')
def swagger_ui():
    return render_template_string(_UI_HTML, spec_url='/swagger/spec')


@swagger_bp.route('/spec')
def swagger_spec():
    return jsonify(_build_spec())
