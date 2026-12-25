import 'package:web/web.dart' as web;
import 'package:policy_lens/services/payment_form_web.dart';

const _gateway = 'https://openapi-sandbox.dl.alipaydev.com/gateway.do';
// Mirrors DefaultAlipayClient.__build_form: common signed parameters are in
// action's query; business parameters are hidden inputs; an unnamed submit and
// an auto-submit script are appended. All values below are synthetic.
const sdkFormFixture =
    '''<form name="punchout_form" method="post" action="$_gateway?app_id=synthetic-test&amp;charset=utf-8&amp;sign=synthetic-signature">
<input type="hidden" name="biz_content" value="{&quot;out_trade_no&quot;:&quot;synthetic-order&quot;,&quot;total_amount&quot;:&quot;0.01&quot;}">
<input type="submit" value="立即支付" style="display:none" >
</form>
<script>document.body.setAttribute('data-kdbd-sdk-script-executed','yes');document.forms[0].submit();</script>''';

String _form(String inputs, {String action = _gateway}) =>
    '<form method="post" action="$action">$inputs</form>';
void _check(bool value, String message) {
  if (!value) throw StateError(message);
}

void _reject(String html, [String environment = 'sandbox']) {
  try {
    parsePaymentForm(html, environment);
  } on FormatException {
    return;
  }
  throw StateError('Invalid checkout form was accepted');
}

Map<String, void Function()> paymentFormBrowserCases() => {
  'Official SDK form accepts unnamed submit and preserves signed data': () {
    web.document.body!.removeAttribute('data-kdbd-sdk-script-executed');
    final parsed = parsePaymentForm(sdkFormFixture, 'sandbox');
    _check(
      parsed.action.queryParameters['sign'] == 'synthetic-signature',
      'Gateway signature changed',
    );
    _check(
      parsed.fields.length == 1 && parsed.fields.keys.single == 'biz_content',
      'Unexpected form control copied',
    );
    _check(
      parsed.fields['biz_content'] ==
          '{"out_trade_no":"synthetic-order","total_amount":"0.01"}',
      'Business JSON changed',
    );
    _check(
      !web.document.body!.hasAttribute('data-kdbd-sdk-script-executed'),
      'SDK script executed',
    );
  },
  'Named submit controls remain rejected': () {
    _reject(
      _form(
        '<input type="hidden" name="biz_content" value="test"><input type="submit" name="amount" value="100">',
      ),
    );
  },
  'Unknown input types remain rejected': () {
    _reject(_form('<input type="text" name="biz_content" value="test">'));
  },
  'Duplicate hidden names remain rejected': () {
    _reject(
      _form(
        '<input type="hidden" name="biz_content" value="one"><input type="hidden" name="biz_content" value="two">',
      ),
    );
  },
  'Nonofficial gateways and environment changes remain rejected': () {
    _reject(
      _form(
        '<input type="hidden" name="biz_content" value="test">',
        action: 'https://example.com/gateway.do',
      ),
    );
    _reject(sdkFormFixture, 'production');
  },
  'An unnamed submit alone cannot replace signed fields': () {
    _reject(_form('<input type="submit" value="立即支付" style="display:none">'));
  },
  'Multiple forms remain rejected': () {
    _reject(
      sdkFormFixture + _form('<input type="hidden" name="extra" value="test">'),
    );
  },
};
