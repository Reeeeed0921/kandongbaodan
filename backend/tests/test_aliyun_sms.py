import json
from types import SimpleNamespace

import pytest

from app.services.aliyun_sms import AliyunSmsSender, configured_sender


class Client:
    def __init__(self, code):
        self.code = code
        self.request = None

    def send_sms(self, request):
        self.request = request
        return SimpleNamespace(body=SimpleNamespace(code=self.code))


def test_sends_code_using_approved_sign_and_template():
    client = Client("OK")
    AliyunSmsSender(client, "测试签名", "SMS_123").send_code("13800138000", "012345")
    assert client.request.phone_numbers == "13800138000"
    assert client.request.sign_name == "测试签名"
    assert client.request.template_code == "SMS_123"
    assert json.loads(client.request.template_param) == {"code": "012345"}


def test_provider_rejection_is_failure():
    with pytest.raises(RuntimeError):
        AliyunSmsSender(Client("isv.BUSINESS_LIMIT_CONTROL"), "签名", "SMS_123").send_code(
            "13800138000", "123456"
        )


def test_provider_requires_explicit_complete_configuration(monkeypatch):
    for name in ("SMS_PROVIDER", "ALIYUN_SMS_ACCESS_KEY_ID", "ALIYUN_SMS_ACCESS_KEY_SECRET",
                 "ALIYUN_SMS_SIGN_NAME", "ALIYUN_SMS_TEMPLATE_CODE"):
        monkeypatch.delenv(name, raising=False)
    assert configured_sender() is None
    monkeypatch.setenv("SMS_PROVIDER", "aliyun")
    assert configured_sender() is None
    for name in ("ALIYUN_SMS_ACCESS_KEY_ID", "ALIYUN_SMS_ACCESS_KEY_SECRET",
                 "ALIYUN_SMS_SIGN_NAME", "ALIYUN_SMS_TEMPLATE_CODE"):
        monkeypatch.setenv(name, "example")
    assert isinstance(configured_sender(), AliyunSmsSender)
