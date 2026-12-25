/// Web checkout is unavailable in native/widget-test environments.
class PaymentWindow {
  bool get opened => false;
  void submit(String html, String environment) =>
      throw UnsupportedError('Web checkout only');
  void close() {}
}
