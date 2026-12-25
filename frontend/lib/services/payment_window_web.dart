import 'package:web/web.dart' as web;
import 'payment_form_web.dart';

/// Reserve a tab synchronously inside the tap. Never execute server HTML scripts.
class PaymentWindow {
  PaymentWindow() : _window = web.window.open('about:blank', '_blank') {
    _window?.opener = null;
  }
  final web.Window? _window;
  bool get opened => _window != null && !_window.closed;

  void submit(String html, String environment) {
    final window = _window;
    if (window == null || window.closed) {
      throw StateError('Checkout tab unavailable');
    }
    final payment = parsePaymentForm(html, environment);
    final form = window.document.createElement('form') as web.HTMLFormElement;
    form.method = 'POST';
    form.action = payment.action.toString();
    form.acceptCharset = 'utf-8';
    for (final field in payment.fields.entries) {
      final copy =
          window.document.createElement('input') as web.HTMLInputElement;
      copy.type = 'hidden';
      copy.name = field.key;
      copy.value = field.value;
      form.appendChild(copy);
    }
    window.document.title = '正在前往支付宝';
    window.document.body!.appendChild(form);
    form.submit();
  }

  void close() => _window?.close();
}
