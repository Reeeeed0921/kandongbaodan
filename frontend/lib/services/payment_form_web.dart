import 'dart:js_interop';
import 'package:web/web.dart' as web;
import 'payment_gateway.dart';

class PaymentFormData {
  PaymentFormData(this.action, Map<String, String> fields)
    : fields = Map.unmodifiable(fields);
  final Uri action;
  final Map<String, String> fields;
}

/// Parse inert SDK HTML; recreate only validated hidden fields, never its script.
PaymentFormData parsePaymentForm(String html, String environment) {
  final document = web.DOMParser().parseFromString(html.toJS, 'text/html');
  final forms = document.querySelectorAll('form');
  if (forms.length != 1) {
    throw const FormatException('Expected one payment form');
  }
  final source = forms.item(0)! as web.HTMLFormElement;
  final action = Uri.tryParse(source.getAttribute('action') ?? '');
  if (!isAllowedPaymentAction(action, environment) ||
      source.method.toLowerCase() != 'post') {
    throw const FormatException('Unexpected payment gateway');
  }
  final inputs = source.querySelectorAll('input');
  if (inputs.length == 0 || inputs.length > 65) {
    throw const FormatException('Invalid payment parameters');
  }
  final fields = <String, String>{};
  for (var i = 0; i < inputs.length; i++) {
    final input = inputs.item(i)! as web.HTMLInputElement;
    final name = input.name;
    // The official Python SDK appends an unnamed submit control. It carries
    // no signed parameter and must not be copied to the submitted form.
    if (input.type == 'submit' && name.isEmpty) continue;
    if (input.type != 'hidden' ||
        name.isEmpty ||
        fields.containsKey(name) ||
        !RegExp(r'^[A-Za-z0-9_]+$').hasMatch(name)) {
      throw const FormatException('Invalid payment parameter');
    }
    fields[name] = input.value;
  }
  if (fields.isEmpty || fields.length > 64) {
    throw const FormatException('Missing signed payment parameters');
  }
  return PaymentFormData(action!, fields);
}
