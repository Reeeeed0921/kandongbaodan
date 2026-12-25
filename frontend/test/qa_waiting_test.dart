import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/pages/policy_qa_page.dart';
import 'package:policy_lens/services/policy_api.dart';

http.Response response(Object value) =>
    http.Response.bytes(utf8.encode(jsonEncode(value)), 200);

http.Response history() =>
    response({'policy_id': 'p1', 'items': [], 'next_before_id': null});

http.Response answer(String question, String text) => response({
  'policy_id': 'p1',
  'query': question,
  'answer': text,
  'insufficient_evidence': false,
  'citations': [],
});

void main() {
  testWidgets('stop waiting releases controls and ignores a late response', (
    tester,
  ) async {
    final pending = Completer<http.Response>();
    var posts = 0;
    final api = PolicyApi(
      client: MockClient((request) async {
        if (request.method == 'GET') return history();
        posts++;
        return pending.future;
      }),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: PolicyQaPage(policyId: 'p1', api: api),
      ),
    );
    await tester.pumpAndSettle();
    expect(
      tester
          .widget<IconButton>(
            find.widgetWithIcon(IconButton, Icons.arrow_upward),
          )
          .onPressed,
      isNull,
    );
    await tester.enterText(find.byType(TextField), '等待期多久？');
    await tester.pump();
    await tester.tap(find.byTooltip('发送'));
    await tester.pump();
    await tester.pump(const Duration(seconds: 11));
    expect(find.textContaining('11 秒'), findsOneWidget);
    expect(find.text('停止等待'), findsOneWidget);
    expect(posts, 1);
    await tester.tap(find.text('停止等待'));
    await tester.pumpAndSettle();
    expect(find.textContaining('已停止等待'), findsOneWidget);
    expect(find.text('停止等待'), findsNothing);
    await tester.enterText(find.byType(TextField), '换一个问题');
    await tester.pump();
    expect(
      tester
          .widget<IconButton>(
            find.widgetWithIcon(IconButton, Icons.arrow_upward),
          )
          .onPressed,
      isNotNull,
    );
    pending.complete(answer('等待期多久？', '迟到的旧回答'));
    await tester.pumpAndSettle();
    expect(find.text('迟到的旧回答'), findsNothing);
    expect(find.textContaining('已停止等待'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets('timed out request leaves loading and can be retried', (
    tester,
  ) async {
    final pending = Completer<http.Response>();
    final api = PolicyApi(
      questionTimeout: const Duration(seconds: 2),
      client: MockClient(
        (request) async => request.method == 'GET' ? history() : pending.future,
      ),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: PolicyQaPage(policyId: 'p1', api: api),
      ),
    );
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField), '保障什么？');
    await tester.pump();
    await tester.tap(find.byTooltip('发送'));
    await tester.pump();
    await tester.pump(const Duration(seconds: 3));
    await tester.pumpAndSettle();
    expect(find.text('停止等待'), findsNothing);
    expect(find.text('重试这条问题'), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsNothing);
    pending.complete(answer('保障什么？', '超时后的旧回答'));
    await tester.pumpAndSettle();
    expect(find.text('超时后的旧回答'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'an earlier stopped request cannot unlock a newer pending request',
    (tester) async {
      final first = Completer<http.Response>();
      final second = Completer<http.Response>();
      var posts = 0;
      final api = PolicyApi(
        client: MockClient((request) async {
          if (request.method == 'GET') return history();
          return ++posts == 1 ? first.future : second.future;
        }),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: PolicyQaPage(policyId: 'p1', api: api),
        ),
      );
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), '旧问题');
      await tester.pump();
      await tester.tap(find.byTooltip('发送'));
      await tester.pump();
      await tester.tap(find.text('停止等待'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), '新问题');
      await tester.pump();
      await tester.tap(find.byTooltip('发送'));
      await tester.pump();
      first.complete(answer('旧问题', '旧回答'));
      await tester.pump();
      expect(find.text('停止等待'), findsOneWidget);
      expect(find.text('旧回答'), findsNothing);
      expect(
        tester
            .widget<IconButton>(
              find.widgetWithIcon(IconButton, Icons.arrow_upward),
            )
            .onPressed,
        isNull,
      );
      second.complete(answer('新问题', '新回答'));
      await tester.pumpAndSettle();
      expect(find.text('新回答'), findsOneWidget);
      expect(find.text('停止等待'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  test('claim verification uses the same bounded question timeout', () async {
    final pending = Completer<http.Response>();
    final api = PolicyApi(
      questionTimeout: const Duration(milliseconds: 10),
      client: MockClient((_) => pending.future),
    );
    await expectLater(
      api.verifyClaim('p1', '任何情况都能赔'),
      throwsA(isA<PolicyApiException>()),
    );
    pending.complete(response({}));
  });
}
