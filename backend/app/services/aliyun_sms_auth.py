"""Aliyun PNVS SMS authentication: deliver our one-time code via PNVS."""
import json
import os


class SmsDeliveryError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__('短信服务未接受发送请求')


class AliyunSmsAuthentication:
    def __init__(self, client, sign, templates):
        self.client, self.sign, self.templates = client, sign, templates

    def send_code(self, phone: str, code: str, purpose: str):
        from alibabacloud_dypnsapi20170525.models import SendSmsVerifyCodeRequest
        request = SendSmsVerifyCodeRequest(phone_number=phone, sign_name=self.sign,
            template_code=self.templates[purpose],
            template_param=json.dumps({'code': code, 'min': '5'}, separators=(',', ':')),
            valid_time=300, interval=60, code_length=6, return_verify_code=False)
        response = self.client.send_sms_verify_code(request)
        if not response.body or response.body.code != 'OK':
            raise SmsDeliveryError(response.body.code if response.body else None)


def configured_sms_auth():
    if os.getenv('SMS_PROVIDER', '').strip().lower() != 'aliyun_pnvs':
        return None
    names = ('ALIYUN_SMS_ACCESS_KEY_ID','ALIYUN_SMS_ACCESS_KEY_SECRET','ALIYUN_PNVS_SIGN_NAME',
             'ALIYUN_PNVS_REGISTER_TEMPLATE','ALIYUN_PNVS_RESET_TEMPLATE','ALIYUN_PNVS_CHANGE_TEMPLATE')
    values = [os.getenv(k, '').strip() for k in names]
    if not all(values):
        return None
    try:
        from alibabacloud_dypnsapi20170525.client import Client
        from alibabacloud_tea_openapi.models import Config
        client = Client(Config(access_key_id=values[0], access_key_secret=values[1], endpoint='dypnsapi.aliyuncs.com'))
        return AliyunSmsAuthentication(client, values[2], dict(zip(('register','reset','change'), values[3:])))
    except Exception:
        return None
