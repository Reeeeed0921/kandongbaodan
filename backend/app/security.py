"""Response hardening and privacy-preserving security event logs."""
import json
import logging
import uuid

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse


logger = logging.getLogger('uvicorn.error.security')
HEADERS = {
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'strict-origin-when-cross-origin',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
    # Flutter Web and payment forms need script/worker/form capabilities.
    # These directives add protection without restricting those capabilities.
    'Content-Security-Policy': "base-uri 'self'; object-src 'none'; frame-ancestors 'none'",
}
ERRORS = {
    500: '服务处理失败，请稍后重试',
    502: '上游服务暂不可用，请稍后重试',
    503: '服务暂不可用，请稍后重试',
    504: '服务响应超时，请稍后重试',
}
SENSITIVE_ROUTES = {
    ('POST', '/api/v1/auth/password/login'): 'login',
    ('POST', '/api/v1/auth/password/set'): 'password_set',
    ('POST', '/api/v1/auth/password/code'): 'sms_request',
    ('POST', '/api/v1/auth/sms/request'): 'sms_request',
    ('POST', '/api/v1/auth/sms/verify'): 'sms_verify',
    ('POST', '/api/v1/auth/logout'): 'logout',
    ('POST', '/api/v1/payments/orders/{order_id}/refund'): 'refund',
    ('DELETE', '/api/v1/policies/{policy_id}'): 'policy_delete',
}


async def validation_error(request: Request, exc: RequestValidationError):
    # Pydantic's default validation output includes submitted values, possibly
    # passwords, codes or tokens. Return locations and fixed error types only.
    errors = [{'loc': list(error['loc']), 'type': error['type'], 'msg': '输入格式不正确'}
              for error in exc.errors()]
    return JSONResponse(status_code=422, content={'detail': errors},
                        headers={'Cache-Control': 'no-store'})


async def security_responses(request: Request, call_next):
    # Always generate our own identifier; client headers must not inject log data.
    request_id = uuid.uuid4().hex
    request.state.request_id = request_id
    error_type = None
    try:
        response = await call_next(request)
    except Exception as exc:
        error_type = type(exc).__name__
        response = JSONResponse(status_code=500, content={})
    status = response.status_code
    if status >= 500:
        response = JSONResponse(status_code=status, content={
            'detail': ERRORS.get(status, ERRORS[500]), 'request_id': request_id,
        }, headers={'Cache-Control': 'no-store'})

    route = request.scope.get('route')
    route_path = getattr(route, 'path', '<unmatched>')
    # A limiter can return before routing. Only accept exact known static paths.
    action = SENSITIVE_ROUTES.get((request.method, route_path))
    if action is None:
        action = SENSITIVE_ROUTES.get((request.method, request.url.path))
    if action is not None or status >= 500:
        event = {'event': 'security_request', 'action': action or 'server_error',
                 'request_id': request_id, 'status': status, 'route': route_path,
                 'outcome': 'success' if status < 400 else 'rejected' if status < 500 else 'error'}
        if error_type:
            event['error_type'] = error_type
        # No raw URL/query/body, account identifiers, IP, headers or exceptions.
        logger.warning(json.dumps(event, ensure_ascii=True, separators=(',', ':')))

    for name, value in HEADERS.items():
        response.headers[name] = value
    response.headers['X-Request-ID'] = request_id
    if request.url.scheme == 'https':
        response.headers['Strict-Transport-Security'] = 'max-age=86400'
    if request.url.path.startswith('/api/v1/auth'):
        response.headers['Cache-Control'] = 'no-store'
    return response
