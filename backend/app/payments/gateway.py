"""Official SDK adapter. Never log SDK requests, responses or credentials."""
from __future__ import annotations

import json
import logging
import os
import stat
from dataclasses import dataclass, field
from urllib.parse import urlsplit

try:
    from alipay.aop.api.AlipayClientConfig import AlipayClientConfig
    from alipay.aop.api.DefaultAlipayClient import DefaultAlipayClient
    from alipay.aop.api.request.AlipayTradePagePayRequest import AlipayTradePagePayRequest
    from alipay.aop.api.request.AlipayTradeWapPayRequest import AlipayTradeWapPayRequest
    from alipay.aop.api.request.AlipayTradeQueryRequest import AlipayTradeQueryRequest
    from alipay.aop.api.request.AlipayTradeRefundRequest import AlipayTradeRefundRequest
    from alipay.aop.api.request.AlipayTradeFastpayRefundQueryRequest import AlipayTradeFastpayRefundQueryRequest
    from alipay.aop.api.request.AlipayTradeCloseRequest import AlipayTradeCloseRequest
    from alipay.aop.api.util.SignatureUtils import get_sign_content, verify_with_rsa
    SDK_AVAILABLE = True
except ImportError:
    SDK_AVAILABLE = False


from app.config import BASE_DIR, settings

logger = logging.getLogger(__name__)

SANDBOX_GATEWAY = "https://openapi-sandbox.dl.alipaydev.com/gateway.do"
PRODUCTION_GATEWAY = "https://openapi.alipay.com/gateway.do"
RETURN_PATH = "/api/v1/payments/alipay/return"


def checkout_channel(user_agent: str) -> str:
    """Choose the Alipay product for the browser, never the price or owner."""
    agent = user_agent.lower()
    return 'mobile' if any(token in agent for token in ('mobile', 'android', 'iphone', 'ipad', 'ipod')) else 'desktop'


def require_checkout_channel(channel: str) -> None:
    if channel not in {'desktop', 'mobile'}:
        raise PaymentError('付款方式无效')
    if channel == 'mobile' and os.getenv('ALIPAY_MOBILE_WEB_ENABLED', '').strip().lower() not in {'1', 'true', 'yes', 'on'}:
        raise PaymentError('手机网站支付尚未开通，请使用电脑付款')


class PaymentError(Exception):
    """A safe error with no SDK response or sensitive values attached."""


def checked_url(value: str, *, public: bool = False) -> str:
    parsed = urlsplit(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.netloc
            or parsed.username or parsed.password or parsed.fragment
            or any(c.isspace() for c in value)):
        raise PaymentError("支付地址配置无效")
    if public:
        import ipaddress
        try:
            local = not ipaddress.ip_address(parsed.hostname or "").is_global
        except ValueError:
            local = parsed.hostname in {"localhost"} or (parsed.hostname or "").endswith(".local")
        if local:
            raise PaymentError("支付地址必须为公网 HTTP/HTTPS 地址")
    return value


@dataclass(frozen=True)
class PaymentConfig:
    environment: str
    app_id: str = field(repr=False)
    private_key: str = field(repr=False)
    public_key: str = field(repr=False)
    seller_id: str = field(repr=False)
    gateway: str
    return_url: str
    notify_url: str = ""


def load_payment_config() -> PaymentConfig:
    if not SDK_AVAILABLE:
        raise PaymentError("支付组件未安装，请先安装官方支付宝 SDK")
    mode = os.getenv("ALIPAY_ENV", "sandbox")
    if mode not in {"sandbox", "production"}:
        raise PaymentError("ALIPAY_ENV 必须明确指定 sandbox 或 production")
    if mode == "sandbox":
        # Anchor to this project, never the process working directory.
        path = BASE_DIR / ".alipay-sandbox.json"
        try:
            if path.is_symlink() or stat.S_IMODE(path.stat().st_mode) & 0o077:
                raise PaymentError("沙箱配置权限必须仅允许当前用户读取")
            raw = json.loads(path.read_text(encoding="utf-8"))
            apps = raw["appIds"]
            if not isinstance(apps, list) or len(apps) != 1:
                raise PaymentError("沙箱应用配置无法唯一确定")
            application = apps[0]
            values = [application["appId"], application["appPrivatePkcsKey"],
                      application["alipayPublicKey"], application["pid"]]
        except PaymentError:
            raise
        except Exception:
            raise PaymentError("沙箱配置缺失或无效") from None
        gateway = SANDBOX_GATEWAY
    else:
        values = [os.getenv(name, "") for name in (
            "ALIPAY_APP_ID", "ALIPAY_APP_PRIVATE_PKCS_KEY",
            "ALIPAY_PUBLIC_KEY", "ALIPAY_SELLER_ID")]
        gateway = PRODUCTION_GATEWAY
    if not all(isinstance(v, str) and v and v == v.strip() for v in values):
        raise PaymentError("支付应用配置不完整")
    if any("-----" in v or any(c.isspace() for c in v) for v in values[1:3]):
        raise PaymentError("密钥须为未经转换的原始字符串")
    # The local launcher supplies API_PORT; no guessed external domain.
    base = os.getenv("ALIPAY_PUBLIC_BASE_URL", "")
    if not base:
        if mode == "production":
            raise PaymentError("请配置已部署服务的 ALIPAY_PUBLIC_BASE_URL")
        base = f"http://{settings.api_host}:{settings.api_port}"
    base = checked_url(base.rstrip("/"), public=mode == "production")
    if mode == "production" and urlsplit(base).scheme != "https":
        raise PaymentError("生产回跳页必须使用 HTTPS")
    if urlsplit(base).path or urlsplit(base).query:
        raise PaymentError("ALIPAY_PUBLIC_BASE_URL 必须是服务来源地址")
    notify = os.getenv("ALIPAY_NOTIFY_URL", "").strip()
    if notify:
        checked_url(notify, public=True)
        if urlsplit(notify).path != "/api/v1/payments/alipay/notify":
            raise PaymentError("通知地址必须指向已实现的通知路由")
    return PaymentConfig(mode, *values, gateway, base + RETURN_PATH, notify)


class AlipayGateway:
    def __init__(self, config: PaymentConfig):
        if not SDK_AVAILABLE:
            raise PaymentError("支付组件未安装，请先安装官方支付宝 SDK")
        self.config = config
        sdk = AlipayClientConfig()
        sdk.server_url = config.gateway
        sdk.app_id = config.app_id
        sdk.app_private_key = config.private_key
        sdk.alipay_public_key = config.public_key
        sdk.sign_type = "RSA2"
        sdk.charset = "utf-8"
        sdk.timeout = 10
        sdk.skip_sign = False
        self.sdk_config = sdk
        self.client = DefaultAlipayClient(alipay_client_config=sdk)

    def page_pay(self, order: dict) -> str:
        channel = order.get('checkout_channel', 'desktop')
        require_checkout_channel(channel)
        request = AlipayTradeWapPayRequest() if channel == 'mobile' else AlipayTradePagePayRequest()
        request.biz_content = {
            "out_trade_no": order["id"], "total_amount": order["amount"],
            "subject": order["subject"], "product_code": "QUICK_WAP_WAY" if channel == 'mobile' else "FAST_INSTANT_TRADE_PAY",
            "timeout_express": "30m",
        }
        request.return_url = self.config.return_url
        if self.config.notify_url:
            request.notify_url = self.config.notify_url
        try:
            return self.client.page_execute(request, http_method="POST")
        except Exception as exc:
            # The SDK exception text may contain signed parameters or key data.
            # Record only a fixed classification, never the exception itself.
            category = ('sdk_request' if type(exc).__name__ == 'RequestException'
                        else 'invalid_input' if isinstance(exc, (ValueError, TypeError)) else 'other')
            trace = exc.__traceback__
            while category == 'sdk_request' and trace is not None:
                code = trace.tb_frame.f_code
                if (code.co_filename.endswith('/alipay/aop/api/DefaultAlipayClient.py')
                        and code.co_name == '__prepare_request_params' and trace.tb_lineno == 131):
                    category = 'sdk_signing'
                    break
                trace = trace.tb_next
            # Inspect stack locations only, never exception messages or frame locals.
            # The original exception remains chained inside the SDK wrapper.
            if category == 'sdk_signing' and exc.__context__ is not None:
                trace = exc.__context__.__traceback__
                while trace is not None:
                    code = trace.tb_frame.f_code
                    if (code.co_filename.endswith('/rsa/key.py') and
                            code.co_name in {'load_pkcs1', '_load_pkcs1_pem', '_load_pkcs1_der'}):
                        category = 'sdk_key_parse'
                        break
                    trace = trace.tb_next
            logger.warning('payment_form_generation_failed category=%s', category)
            raise PaymentError("暂时无法生成支付页面") from None

    def call(self, method: str, data: dict) -> dict:
        types = {
            "query": AlipayTradeQueryRequest,
            "refund": AlipayTradeRefundRequest,
            "refund_query": AlipayTradeFastpayRefundQueryRequest,
            "close": AlipayTradeCloseRequest,
        }
        request = types[method]()
        request.biz_content = data
        try:
            # execute returns the verified response body, not an envelope.
            body = json.loads(self.client.execute(request))
            if not isinstance(body, dict):
                raise ValueError()
            return body
        except Exception:
            raise PaymentError("支付宝结果暂未确认，后台将继续核对") from None

    def verify_params(self, params: dict[str, str]) -> bool:
        if params.get("app_id") != self.config.app_id or params.get("sign_type") != "RSA2":
            return False
        try:
            # Only signature fields are excluded; all original nonempty values
            # participate. Use the installed official SDK's verifier.
            signed = {k: v for k, v in params.items()
                      if k not in {"sign", "sign_type"} and v != ""}
            return verify_with_rsa(self.config.public_key,
                                   get_sign_content(signed).encode("utf-8"), params["sign"])
        except Exception:
            return False
