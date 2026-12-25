import 'dart:convert';
import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/pages/analysis_progress_page.dart';
import 'package:policy_lens/pages/payment_page.dart';
import 'package:policy_lens/services/payment_api.dart';
import 'package:policy_lens/services/payment_gateway.dart';
import 'package:policy_lens/services/payment_window_stub.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'widget_test.dart' as fixtures;

class _Checkout implements PaymentWindow {
  bool closed = false;
  bool submitted = false;
  @override
  bool get opened => true;
  @override
  void close() => closed = true;
  @override
  void submit(String html, String environment) {
    expect(html, contains('<form'));
    expect(environment, 'sandbox');
    submitted = true;
  }
}

class _Flow {
  bool paid = false;
  bool member = false;
  bool preview = false;
  bool legacy = false;
  bool denyStart = false;
  bool staleAccessAfterDenial = false;
  bool available = true;
  bool failStart = false;
  bool failPaymentRead = false;
  bool hasOrder = false;
  bool gatewaySaysPaid = false;
  int paymentReads = 0,
      uploads = 0,
      starts = 0,
      retries = 0,
      summaries = 0,
      creates = 0,
      queries = 0;
  final List<Map<String, dynamic>> orderBodies = [];
  late final PolicyApi api = PolicyApi(
    client: MockClient(handle),
    accessToken: () => 'test-token',
  );
  Map<String, dynamic> get record => {
    ...fixtures.record,
    'status': 'uploaded',
    if (!legacy) 'payment_required': !paid && !member && !preview,
  };
  Map<String, dynamic> get order => {
    'id': 'o1',
    'policy_id': 'p1',
    'sku': 'analysis',
    'subject': '保单分析沙箱测试',
    'amount': '0.01',
    'status': paid || gatewaySaysPaid ? 'PAID' : 'PENDING_PAYMENT',
  };
  Map<String, dynamic> get access => {
    'policy_id': 'p1',
    'payment_required': !paid && !member && !preview,
    'paid': paid,
    'membership_remaining': member ? 3 : 0,
    'available': available,
    'environment': 'sandbox',
    'sku': 'analysis',
    'subject': '保单分析沙箱测试',
    'amount': available ? '0.01' : null,
    'order': hasOrder ? order : null,
    'message': null,
  };
  Future<http.Response> handle(http.Request request) async {
    final path = request.url.path;
    if (path.endsWith('/upload-batch')) {
      uploads++;
      return fixtures.response(record, 201);
    }
    if (path.endsWith('/analysis-payment')) {
      expect(request.headers['Authorization'], 'Bearer test-token');
      if (request.method == 'POST') {
        creates++;
        hasOrder = true;
        orderBodies.add(jsonDecode(request.body) as Map<String, dynamic>);
        return fixtures.response({
          'order': order,
          'payment_html': '<form></form>',
        });
      }
      paymentReads++;
      if (failPaymentRead) {
        return fixtures.response({'detail': 'unavailable'}, 404);
      }
      return fixtures.response(access);
    }
    if (path.endsWith('/payments/orders/o1')) {
      queries++;
      return fixtures.response(order);
    }
    if (path.endsWith('/analyze')) {
      starts++;
      expect(request.headers['Authorization'], 'Bearer test-token');
      if (denyStart) {
        if (!staleAccessAfterDenial) {
          preview = false;
          member = false;
          paid = false;
        }
        return fixtures.response({'detail': 'payment required'}, 402);
      }
      if (failStart) return fixtures.response({'detail': 'temporary'}, 503);
      return fixtures.response({
        ...fixtures.record,
        'status': 'processing',
        'payment_required': false,
      });
    }
    if (path.endsWith('/retry')) {
      retries++;
      return fixtures.response({...fixtures.record, 'status': 'processing'});
    }
    if (path.endsWith('/summary')) summaries++;
    return fixtures.standard(request);
  }

  Widget page({bool resume = false}) => AnalysisProgressPage(
    api: api,
    existingPolicy: resume ? PolicyRecord.fromJson(record) : null,
    attachments: resume
        ? const []
        : [
            UploadAttachment(name: '保单.pdf', bytes: Uint8List.fromList([1])),
          ],
  );
}

void main() {
  test('checkout rejects a different environment or a lookalike gateway', () {
    expect(
      isAllowedPaymentAction(
        Uri.parse(
          'https://openapi-sandbox.dl.alipaydev.com/gateway.do?charset=utf-8',
        ),
        'sandbox',
      ),
      isTrue,
    );
    expect(
      isAllowedPaymentAction(
        Uri.parse('https://openapi.alipay.com/gateway.do'),
        'production',
      ),
      isTrue,
    );
    for (final url in [
      'https://openapi.alipay.com/gateway.do',
      'http://openapi-sandbox.dl.alipaydev.com/gateway.do',
      'https://openapi-sandbox.dl.alipaydev.com.evil.example/gateway.do',
      'https://openapi-sandbox.dl.alipaydev.com:8443/gateway.do',
      'https://user@openapi-sandbox.dl.alipaydev.com/gateway.do',
      'https://openapi-sandbox.dl.alipaydev.com/other',
      'https://openapi-sandbox.dl.alipaydev.com/gateway.do#fragment',
      'javascript:alert(1)',
    ]) {
      expect(
        isAllowedPaymentAction(Uri.parse(url), 'sandbox'),
        isFalse,
        reason: url,
      );
    }
  });

  testWidgets(
    'unpaid upload stops before analysis; cancelling keeps the saved policy',
    (tester) async {
      final flow = _Flow();
      await fixtures.showPage(
        tester,
        Builder(
          builder: (context) => Scaffold(
            body: TextButton(
              onPressed: () => Navigator.push(
                context,
                MaterialPageRoute<void>(builder: (_) => flow.page()),
              ),
              child: const Text('上传'),
            ),
          ),
        ),
      );
      await tester.tap(find.text('上传'));
      await tester.pumpAndSettle();
      expect(find.text('保单已上传'), findsOneWidget);
      expect(find.textContaining('不会真实扣款'), findsOneWidget);
      expect(flow.uploads, 1);
      expect(flow.starts + flow.retries + flow.summaries, 0);
      await tester.ensureVisible(find.byKey(const ValueKey('pay-later')));
      await tester.tap(find.byKey(const ValueKey('pay-later')));
      await tester.pumpAndSettle();
      expect(find.byType(PaymentPage), findsNothing);
      expect(flow.starts + flow.retries + flow.summaries, 0);
      expect(flow.uploads, 1);
    },
  );

  testWidgets(
    'member credit starts analysis after upload without creating payment',
    (tester) async {
      final flow = _Flow()..member = true;
      await fixtures.showPage(tester, flow.page());
      expect(flow.uploads, 1);
      expect(flow.starts, 1);
      expect(flow.creates, 0);
      expect(find.byType(PaymentPage), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('explicit free preview starts once without mounting payment UI', (
    tester,
  ) async {
    final flow = _Flow()..preview = true;
    await fixtures.showPage(tester, flow.page());
    expect(flow.uploads, 1);
    expect(flow.starts, 1);
    expect(flow.paymentReads + flow.creates + flow.queries + flow.retries, 0);
    expect(flow.summaries, 1);
    expect(find.byType(PaymentPage), findsNothing);
    expect(find.text('保单分析已完成'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('a start 402 overrides stale false and returns to payment gate', (
    tester,
  ) async {
    final flow = _Flow()
      ..preview = true
      ..denyStart = true;
    await fixtures.showPage(tester, flow.page());
    expect(flow.starts, 1);
    expect(flow.paymentReads, 1);
    expect(find.byType(PaymentPage), findsOneWidget);
    expect(flow.summaries + flow.creates + flow.retries, 0);
    await tester.pump(const Duration(seconds: 5));
    await tester.pumpAndSettle();
    expect(flow.starts, 1);
    expect(flow.uploads, 1);
  });

  testWidgets(
    'a stale exempt read after 402 never automatically retries analysis',
    (tester) async {
      final flow = _Flow()
        ..preview = true
        ..denyStart = true
        ..staleAccessAfterDenial = true;
      await fixtures.showPage(tester, flow.page());
      expect(flow.starts, 1);
      expect(flow.paymentReads, 1);
      expect(find.text('重试开始分析'), findsOneWidget);
      expect(flow.summaries + flow.creates + flow.retries, 0);
      await tester.pump(const Duration(seconds: 5));
      await tester.pumpAndSettle();
      expect(flow.starts, 1);
      await tester.ensureVisible(find.text('重试开始分析'));
      await tester.tap(find.text('重试开始分析'));
      await tester.pumpAndSettle();
      expect(flow.starts, 2);
      expect(flow.summaries + flow.creates + flow.retries, 0);
      expect(find.text('重试开始分析'), findsOneWidget);
    },
  );

  testWidgets('legacy missing payment state keeps the existing recovery path', (
    tester,
  ) async {
    final flow = _Flow()..legacy = true;
    await fixtures.showPage(tester, flow.page());
    expect(flow.uploads, 1);
    expect(flow.starts + flow.paymentReads + flow.creates + flow.queries, 0);
    expect(flow.summaries, 1);
    expect(find.byType(PaymentPage), findsNothing);
  });

  testWidgets('payment read failure never bypasses the gate', (tester) async {
    final flow = _Flow()..failPaymentRead = true;
    await fixtures.showPage(tester, flow.page());
    expect(find.byType(PaymentPage), findsOneWidget);
    expect(find.text('保单或订单不存在，请返回列表重试'), findsOneWidget);
    expect(flow.starts + flow.retries + flow.summaries, 0);
    expect(
      tester
          .widget<FilledButton>(find.byKey(const ValueKey('pay-for-analysis')))
          .onPressed,
      isNull,
    );
  });

  testWidgets(
    'order PAID alone cannot authorize analysis without server policy access',
    (tester) async {
      final flow = _Flow()
        ..hasOrder = true
        ..gatewaySaysPaid = true;
      await fixtures.showPage(tester, flow.page(resume: true));
      await tester.ensureVisible(
        find.byKey(const ValueKey('check-analysis-payment')),
      );
      await tester.tap(find.byKey(const ValueKey('check-analysis-payment')));
      await tester.pumpAndSettle();
      expect(flow.queries, 1);
      expect(flow.starts + flow.retries + flow.summaries, 0);
      expect(flow.uploads, 0);
    },
  );

  testWidgets('confirmed payment starts once and resumes without uploading', (
    tester,
  ) async {
    final flow = _Flow()..hasOrder = true;
    await fixtures.showPage(tester, flow.page(resume: true));
    flow.paid = true;
    await tester.ensureVisible(
      find.byKey(const ValueKey('check-analysis-payment')),
    );
    await tester.tap(find.byKey(const ValueKey('check-analysis-payment')));
    await tester.pumpAndSettle();
    expect(flow.uploads, 0);
    expect(flow.starts, 1);
    expect(flow.creates, 0);
    expect(find.text('保单分析已完成'), findsOneWidget);
  });

  testWidgets('paid start failure retries analysis without charging again', (
    tester,
  ) async {
    final flow = _Flow()
      ..paid = true
      ..available = false
      ..failStart = true;
    await fixtures.showPage(tester, flow.page(resume: true));
    expect(flow.starts, 1);
    expect(find.text('重试开始分析'), findsOneWidget);
    flow.failStart = false;
    await tester.ensureVisible(find.text('重试开始分析'));
    await tester.tap(find.text('重试开始分析'));
    await tester.pumpAndSettle();
    expect(flow.starts, 2);
    expect(flow.uploads + flow.creates + flow.retries, 0);
    expect(find.text('保单分析已完成'), findsOneWidget);
  });

  testWidgets(
    'checkout uses server amount and only submits an idempotency key',
    (tester) async {
      final flow = _Flow();
      final window = _Checkout();
      var authorized = 0;
      await fixtures.showPage(
        tester,
        PaymentPage(
          policyId: 'p1',
          api: flow.api.payments,
          checkoutWindow: () => window,
          onAuthorized: () => authorized++,
        ),
      );
      await tester.ensureVisible(
        find.byKey(const ValueKey('pay-for-analysis')),
      );
      await tester.tap(find.byKey(const ValueKey('pay-for-analysis')));
      await tester.pumpAndSettle();
      expect(window.submitted, isTrue);
      expect(window.closed, isFalse);
      expect(flow.creates, 1);
      expect(flow.orderBodies.single.keys, ['idempotency_key']);
      expect(authorized, 0);
      expect(flow.starts, 0);
    },
  );

  testWidgets('checkout window failure is visible and creates no order', (tester) async {
    final flow = _Flow();
    await fixtures.showPage(tester, PaymentPage(
      policyId: 'p1', api: flow.api.payments,
      checkoutWindow: () => throw StateError('browser failure'),
      onAuthorized: () {},
    ));
    await tester.ensureVisible(find.byKey(const ValueKey('pay-for-analysis')));
    await tester.tap(find.byKey(const ValueKey('pay-for-analysis')));
    await tester.pumpAndSettle();
    expect(find.textContaining('收银台窗口无法打开'), findsOneWidget);
    expect(flow.creates, 0);
  });

  testWidgets(
    'unconfigured payment has no fabricated price and cannot open checkout',
    (tester) async {
      final flow = _Flow()..available = false;
      await fixtures.showPage(tester, flow.page());
      expect(find.textContaining('¥'), findsNothing);
      expect(
        tester
            .widget<FilledButton>(
              find.byKey(const ValueKey('pay-for-analysis')),
            )
            .onPressed,
        isNull,
      );
      expect(flow.starts + flow.creates, 0);
    },
  );

  test(
    'payment API rejects a different policy order and sends bearer only in header',
    () async {
      final api = PaymentApi(
        accessToken: () => 'private-test-token',
        client: MockClient((request) async {
          expect(request.url.toString(), isNot(contains('private-test-token')));
          expect(request.headers['Authorization'], 'Bearer private-test-token');
          return fixtures.response({
            'id': 'o1',
            'policy_id': 'other',
            'sku': 'analysis',
            'subject': '测试',
            'amount': '0.01',
            'status': 'PAID',
          });
        }),
      );
      await expectLater(
        api.queryOrder('o1', 'p1'),
        throwsA(isA<PaymentApiException>()),
      );
    },
  );

  test('mobile availability message is shown without exposing arbitrary server errors', () async {
    var detail = '手机网站支付尚未开通，请使用电脑付款';
    final api = PaymentApi(accessToken: () => 'token', client: MockClient((_) async =>
      fixtures.response({'detail': detail}, 503)));
    await expectLater(api.createAnalysisOrder('p1', 'request_1234'),
      throwsA(isA<PaymentApiException>().having((e) => e.message, 'message', detail)));
    detail = 'sensitive diagnostic';
    await expectLater(api.createAnalysisOrder('p1', 'request_1234'),
      throwsA(isA<PaymentApiException>().having((e) => e.message, 'message', '支付服务暂不可用，请稍后重试')));
  });
}
