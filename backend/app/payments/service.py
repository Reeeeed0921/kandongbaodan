"""Payment business rules shared by sandbox and production."""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from decimal import Decimal, InvalidOperation

from app.payments.gateway import AlipayGateway, PaymentError, require_checkout_channel
from app.payments.store import PaymentStore
from app.payments.membership_store import MembershipAnalysisAvailable

STATES = {"TRADE_SUCCESS": "PAID", "TRADE_FINISHED": "PAID",
          "WAIT_BUYER_PAY": "PENDING_PAYMENT", "TRADE_CLOSED": "CLOSED"}


def money(value) -> str:
    text = str(value)
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", text):
        raise PaymentError("金额必须是最多两位小数的正数")
    try:
        amount = Decimal(text)
        if not Decimal("0.01") <= amount <= Decimal("100000000"):
            raise InvalidOperation()
        return format(amount, ".2f")
    except InvalidOperation:
        raise PaymentError("金额超出支持范围") from None


class PaymentService:
    def __init__(self, gateway: AlipayGateway, store: PaymentStore):
        self.gateway = gateway
        self.store = store

    @property
    def config(self):
        return self.gateway.config

    def catalog(self) -> dict:
        try:
            catalog = json.loads(os.getenv("ALIPAY_PRODUCTS_JSON", "{}"))
            if not isinstance(catalog, dict):
                raise ValueError()
            result = {}
            for sku, item in catalog.items():
                if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sku):
                    raise ValueError()
                if not isinstance(item["subject"], str) or not 1 <= len(item["subject"]) <= 128:
                    raise ValueError()
                result[sku] = {"subject": item["subject"], "amount": money(item["amount"])}
            return result
        except Exception:
            raise PaymentError("服务端商品配置无效") from None

    def analysis_sku(self) -> str:
        return os.getenv("ALIPAY_ANALYSIS_SKU", "policy_analysis")

    def analysis_product(self) -> dict:
        sku = self.analysis_sku()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sku):
            raise PaymentError("保单分析商品编号无效")
        item = self.catalog().get(sku)
        if item is None and self.config.environment == "sandbox":
            item = {"subject": "保单分析（沙箱测试）", "amount": "0.01"}
        if item is None:
            raise PaymentError("保单分析商品尚未配置，暂时无法付款")
        return {"sku": sku, **item}

    def membership_sku(self) -> str:
        return os.getenv("ALIPAY_MEMBERSHIP_SKU", "membership_month")

    def membership_product(self) -> dict:
        sku = self.membership_sku()
        if (not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sku)
                or sku in {self.analysis_sku(), "sandbox_experience"}):
            raise PaymentError("会员商品编号无效")
        item = self.catalog().get(sku)
        if item is None and self.config.environment == "sandbox":
            item = {"subject": "月度会员（沙箱测试，30天）", "amount": "0.02"}
        if item is None:
            raise PaymentError("会员商品尚未配置，暂时无法付款")
        return {"sku": sku, **item}

    def create(self, owner: str, sku: str, key: str, *, demo: bool = False,
               policy_id: str | None = None, checkout_channel: str = 'desktop'):
        require_checkout_channel(checkout_channel)
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", key):
            raise PaymentError("请提供 8 至 64 位订单请求编号")
        if demo:
            if self.config.environment != "sandbox" or sku != "sandbox_experience":
                raise PaymentError("沙箱体验不可用于生产付款")
            item = {"subject": "看懂保单沙箱收款体验", "amount": "0.01"}
        elif policy_id:
            if demo or sku != self.analysis_sku() or sku == "sandbox_experience":
                raise PaymentError("保单付款必须使用分析商品")
            if (not self.store.analysis_authorized(owner, policy_id, self.config.app_id, self.config.environment)
                    and self.store.analysis_access(owner, policy_id, self.config.app_id, self.config.environment)):
                raise MembershipAnalysisAvailable()
            item = self.analysis_product()
        elif sku == self.membership_sku():
            if self.store.membership_state(owner, self.config.app_id, self.config.environment)["active"]:
                raise PaymentError("您已是会员，暂不支持重复购买")
            item = self.membership_product()
        else:
            if sku == self.analysis_sku():
                raise PaymentError("请先上传保单，再为该保单付款")
            item = self.catalog().get(sku)
            if item is None:
                raise PaymentError("商品尚未配置，请联系管理员")
        with self.store.connect() as db:
            existing = db.execute("SELECT * FROM payment_orders WHERE owner=? AND idempotency_key=?", (owner,key)).fetchone()
            if existing and (existing["policy_id"], existing["sku"], existing["app_id"], existing["environment"], existing["amount"]) != (
                    policy_id,sku,self.config.app_id,self.config.environment,item["amount"]):
                raise PaymentError("同一请求编号不能用于不同订单内容")
        previous = self.store.open_for_owner(owner, sku, self.config.app_id, self.config.environment, policy_id)
        if previous:
            try:
                previous = self.query(previous)
            except PaymentError:
                pass
            if previous["status"] != "CLOSED":
                if previous['status'] != 'PAID' and previous['checkout_channel'] != checkout_channel:
                    raise PaymentError('请先处理另一设备上的待付款订单')
                # Reuse the original payable order until its result is known.
                # A just-discovered paid result also returns the original order.
                return previous, None
        return self.store.create(owner, self.config.app_id, self.config.environment,
                                 sku, item["subject"], item["amount"], key, policy_id,
                                 analysis_purchase=bool(policy_id and not demo),
                                 membership_purchase=bool(not policy_id and not demo and sku == self.membership_sku()),
                                 checkout_channel=checkout_channel)

    def owned_context(self, order: dict) -> None:
        if (order["app_id"] != self.config.app_id
                or order["environment"] != self.config.environment):
            raise PaymentError("订单不属于当前支付应用")

    def validate_result(self, order: dict, result: dict, *, notify=False) -> None:
        self.owned_context(order)
        if result.get("out_trade_no") != order["id"]:
            raise PaymentError("订单归属校验失败")
        if money(result.get("total_amount", "")) != order["amount"]:
            raise PaymentError("订单金额校验失败")
        if not result.get("trade_no"):
            raise PaymentError("支付交易号缺失")
        if order.get("trade_no") and result["trade_no"] != order["trade_no"]:
            raise PaymentError("支付交易号不一致")
        if notify and (result.get("app_id") != self.config.app_id
                       or result.get("seller_id") != self.config.seller_id):
            raise PaymentError("收款应用或商家归属校验失败")
        # Query responses are verified by the configured app's SDK public key,
        # obtained using this app's signed request for the persisted order.
        # When Alipay includes a seller field, it must match as well.
        if result.get("seller_id") and result["seller_id"] != self.config.seller_id:
            raise PaymentError("收款商家归属校验失败")

    def query(self, order: dict) -> dict:
        self.owned_context(order)
        response = self.gateway.call("query", {"out_trade_no": order["id"]})
        if response.get("code") != "10000":
            # Not-yet-created and remote errors stay pending; no false failure.
            return self.store.get(order["id"])
        self.validate_result(order, response)
        state = STATES.get(response.get("trade_status"), "UNKNOWN")
        event = f"query:{order['id']}:{response['trade_no']}:{state}:{time.time_ns()}"
        self.store.apply(order["id"], response["trade_no"], state, event)
        return self.store.get(order["id"])

    def notify(self, params: dict[str, str]) -> bool:
        if not self.gateway.verify_params(params):
            return False
        order = self.store.get(params.get("out_trade_no", ""))
        if not order:
            return False
        self.validate_result(order, params, notify=True)
        if not params.get("notify_id") or params.get("notify_type") != "trade_status_sync":
            return False
        non_payment = any(params.get(k) for k in ("out_biz_no", "gmt_refund", "refund_fee"))
        event_type = params.get("trade_status", "UNKNOWN")
        state = "NON_PAYMENT_EVENT" if non_payment else STATES.get(event_type, "UNKNOWN")
        key = hashlib.sha256(json.dumps([
            params["notify_id"], order["id"], params["trade_no"], event_type,
            params.get("out_biz_no", ""), non_payment
        ], ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        self.store.apply(order["id"], params["trade_no"], state, "notify:" + key)
        return True

    def refund(self, order: dict, refund_id: str, amount: str, reason: str) -> dict:
        self.owned_context(order)
        amount = money(amount)
        if not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", refund_id):
            raise PaymentError("退款请求编号无效")
        record = self.store.reserve_refund(order["id"], refund_id, amount, reason)
        if record["status"] == "SUCCESS":
            return record
        response = self.gateway.call("refund", {
            "out_trade_no": order["id"], "refund_amount": amount,
            "refund_reason": reason, "out_request_no": refund_id,
        })
        if response.get("code") == "10000":
            if response.get("out_trade_no") != order["id"] or response.get("trade_no") != order["trade_no"]:
                raise PaymentError("退款交易归属校验失败")
            if response.get("fund_change") == "Y" and money(response.get("refund_fee", "")) == amount:
                self.store.finish_refund(refund_id)
        # fund_change=N, absent, business error or network ambiguity remain
        # reserved, preventing a second refund from exceeding the paid amount.
        return self.store.get_refund(refund_id)

    def refund_query(self, refund: dict) -> dict:
        order = self.store.get(refund["order_id"])
        self.owned_context(order)
        if refund["status"] == "SUCCESS" or time.time() - refund["created_at"] < 10:
            return refund
        response = self.gateway.call("refund_query", {
            "out_trade_no": order["id"], "out_request_no": refund["id"],
        })
        if response.get("code") == "10000":
            if (response.get("out_trade_no") != order["id"]
                    or response.get("out_request_no") != refund["id"]
                    or response.get("trade_no") != order["trade_no"]
                    or money(response.get("refund_amount", "")) != refund["amount"]):
                raise PaymentError("退款查询归属或金额校验失败")
            if response.get("refund_status") == "REFUND_SUCCESS":
                self.store.finish_refund(refund["id"])
        return self.store.get_refund(refund["id"])

    def close(self, order: dict) -> dict:
        # Always query first so a paid order cannot be closed or replaced.
        order = self.query(order)
        if order["status"] == "PAID":
            raise PaymentError("已付款订单不能关闭")
        if order["status"] == "CLOSED":
            return order
        response = self.gateway.call("close", {"out_trade_no": order["id"]})
        if response.get("code") == "10000":
            if response.get("out_trade_no") != order["id"] or not response.get("trade_no"):
                raise PaymentError("关闭交易归属校验失败")
            self.store.apply(order["id"], response["trade_no"], "CLOSED", f"close:{order['id']}")
        return self.store.get(order["id"])

    def reconcile(self) -> None:
        for order in self.store.pending():
            try:
                self.query(order)
            except PaymentError:
                # Persisted backoff was reserved before the call. Restarting the
                # server or closing the browser does not lose pending orders.
                continue
        for refund in self.store.pending_refunds():
            try:
                self.refund_query(refund)
            except PaymentError:
                continue
