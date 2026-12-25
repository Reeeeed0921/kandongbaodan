import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/models/policy_history.dart';
import 'package:policy_lens/pages/policy_qa_page.dart';
import 'package:policy_lens/services/policy_api.dart';

Map<String, Object?> historyPage() => {
  'policy_id': 'p1',
  'items': [
    {
      'id': 2,
      'kind': 'ask',
      'question': '以前的问题',
      'created_at': '2026-10-28T10:00:00Z',
      'response': {
        'policy_id': 'p1',
        'query': '以前的问题',
        'answer': '已保存的合同回答',
        'insufficient_evidence': false,
        'citations': [],
      },
    },
  ],
  'next_before_id': null,
};
http.Response jsonResponse(Object value, [int status = 200]) =>
    http.Response.bytes(utf8.encode(jsonEncode(value)), status);

void main() {
  test('history rejects another policy and invalid cursor', () {
    final other = historyPage();
    other['policy_id'] = 'p2';
    expect(() => PolicyHistoryPage.fromJson(other), throwsFormatException);
    final cursor = historyPage();
    cursor['next_before_id'] = 3;
    expect(() => PolicyHistoryPage.fromJson(cursor), throwsFormatException);
  });
  test(
    'history uses bearer and before_id and checks requested policy',
    () async {
      final api = PolicyApi(
        baseUrl: 'http://localhost:8001',
        accessToken: () => 'test-token',
        client: MockClient((request) async {
          expect(request.headers['Authorization'], 'Bearer test-token');
          expect(request.url.path, '/api/v1/policies/p1/history');
          expect(request.url.queryParameters, {
            'limit': '10',
            'before_id': '5',
          });
          return jsonResponse(historyPage());
        }),
      );
      final result = await api.getHistory('p1', limit: 10, beforeId: 5);
      expect(result.items.single.answer!.answer, '已保存的合同回答');
    },
  );
  testWidgets('opening QA restores saved answer without generating it again', (
    tester,
  ) async {
    var posts = 0;
    final api = PolicyApi(
      client: MockClient((request) async {
        if (request.method == 'POST') posts++;
        return jsonResponse(historyPage());
      }),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: PolicyQaPage(policyId: 'p1', api: api),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('以前的问题'), findsOneWidget);
    expect(find.text('已保存的合同回答'), findsOneWidget);
    expect(posts, 0);
    expect(tester.takeException(), isNull);
  });
  testWidgets('failed history read retries without losing the conversation', (
    tester,
  ) async {
    var reads = 0;
    final api = PolicyApi(
      client: MockClient((_) async {
        reads++;
        return reads == 1
            ? jsonResponse({'detail': 'internal'}, 503)
            : jsonResponse(historyPage());
      }),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: PolicyQaPage(policyId: 'p1', api: api),
      ),
    );
    await tester.pumpAndSettle();
    final retry = find.text('重新加载历史记录');
    expect(retry, findsOneWidget);
    await tester.tap(retry);
    await tester.pumpAndSettle();
    expect(find.text('已保存的合同回答'), findsOneWidget);
    expect(reads, 2);
    expect(tester.takeException(), isNull);
  });
}
