"""Alibaba Cloud domestic SMS adapter; credentials stay on the server."""

import json
import os


class AliyunSmsSender:
    def __init__(self, client, sign_name: str, template_code: str):
        self.client = client
        self.sign_name = sign_name
        self.template_code = template_code

    def send_code(self, phone: str, code: str) -> None:
        from alibabacloud_dysmsapi20170525.models import SendSmsRequest

        request = SendSmsRequest(
            phone_numbers=phone,
            sign_name=self.sign_name,
            template_code=self.template_code,
            template_param=json.dumps({"code": code}, separators=(",", ":")),
        )
        response = self.client.send_sms(request)
        if not response.body or response.body.code != "OK":
            raise RuntimeError("短信服务未接受发送请求")


def configured_sender() -> AliyunSmsSender | None:
    """Enable only when every required setting is present."""
    if os.getenv("SMS_PROVIDER", "").strip().lower() != "aliyun":
        return None
    names = ("ALIYUN_SMS_ACCESS_KEY_ID", "ALIYUN_SMS_ACCESS_KEY_SECRET",
             "ALIYUN_SMS_SIGN_NAME", "ALIYUN_SMS_TEMPLATE_CODE")
    values = [os.getenv(name, "").strip() for name in names]
    if not all(values):
        return None
    try:
        from alibabacloud_dysmsapi20170525.client import Client
        from alibabacloud_tea_openapi.models import Config

        config = Config(access_key_id=values[0], access_key_secret=values[1],
                        endpoint="dysmsapi.aliyuncs.com")
        return AliyunSmsSender(Client(config), values[2], values[3])
    except Exception:
        return None
