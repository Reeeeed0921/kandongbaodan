/// Only the configured environment's official HTTPS form endpoint is accepted.
bool isAllowedPaymentAction(Uri? action, String environment) {
  final expected = switch (environment) {
    'sandbox' => 'https://openapi-sandbox.dl.alipaydev.com/gateway.do',
    'production' => 'https://openapi.alipay.com/gateway.do',
    _ => null,
  };
  return action != null &&
      expected != null &&
      action.hasAuthority &&
      action.userInfo.isEmpty &&
      !action.hasFragment &&
      action.origin + action.path == expected;
}
