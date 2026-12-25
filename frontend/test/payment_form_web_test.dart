@TestOn('browser')
library;

import 'package:flutter_test/flutter_test.dart';
import 'support/payment_form_cases.dart';

void main() {
  for (final entry in paymentFormBrowserCases().entries) {
    test(entry.key, entry.value);
  }
}
