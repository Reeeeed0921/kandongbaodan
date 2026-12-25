import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/pages/policy_overview_page.dart';
import 'package:policy_lens/pages/policy_document_page.dart';
import 'package:policy_lens/services/policy_api.dart';

void main() {
  testWidgets(
    'slow summary keeps contract accessible and failure stops spinner',
    (tester) async {
      final pending = Completer<http.Response>();
      final api = PolicyApi(
        client: MockClient((request) async {
          if (request.url.path.endsWith('/document-text')) {
            return http.Response(
              jsonEncode({
                'policy_id': 'p1',
                'page_count': 1,
                'pages': [
                  {'page_number': 1, 'text': '可读取的原始合同'},
                ],
              }),
              200,
            );
          }
          return pending.future;
        }),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: PolicyOverviewPage(policyId: 'p1', api: api),
        ),
      );
      await tester.pump(const Duration(seconds: 16));
      expect(find.textContaining('本次整理耗时较长'), findsOneWidget);
      expect(find.text('查看合同原文'), findsOneWidget);
      pending.complete(http.Response('{}', 502));
      await tester.pumpAndSettle();
      expect(find.byType(CircularProgressIndicator), findsNothing);
      expect(find.text('重新加载'), findsOneWidget);
      await tester.tap(find.text('查看合同原文'));
      await tester.pumpAndSettle();
      expect(find.byType(PolicyDocumentPage), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  final probePath = Platform.environment['SUMMARY_RESPONSE_PATH'];
  testWidgets('verified runtime summary response renders overview', (
    tester,
  ) async {
    final body = File(probePath!).readAsStringSync().replaceFirst('\uFEFF', '');
    final value = jsonDecode(body) as Map<String, dynamic>;
    final summary = PolicySummary.fromJson(value);
    final api = PolicyApi(
      client: MockClient(
        (_) async => http.Response.bytes(utf8.encode(body), 200),
      ),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: PolicyOverviewPage(policyId: summary.policyId, api: api),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('保单总览'), findsOneWidget);
    expect(find.text(summary.basicInfo.productName.value!), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(tester.takeException(), isNull);
  }, skip: probePath == null);
}
