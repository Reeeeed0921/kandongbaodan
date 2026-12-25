import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:policy_lens/widgets/policy_chart_card.dart';
import 'package:policy_lens/widgets/policy_evidence_sheet.dart';
import 'package:policy_lens/models/policy_models.dart';

final png = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAQAAAAECAIAAAAmkwkpAAAAE0lEQVR4nGP8//8/AwwwwVl4OQCWbgMF7ZjH1AAAAABJRU5ErkJggg==',
);
void main() {
  testWidgets(
    'source sheet embeds the original chart before any page link; enlarges the same pixels',
    (tester) async {
      final requests = <int>[];
      final api = PolicyApi(
        accessToken: () => 'test-token',
        client: MockClient((r) async {
          expect(r.headers['Authorization'], 'Bearer test-token');
          expect(r.url.queryParameters['table_index'], '0');
          requests.add(int.parse(r.url.path.split('/').reversed.elementAt(1)));
          return http.Response.bytes(png, 200);
        }),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (context) => TextButton(
                onPressed: () => showPolicyEvidenceSheet(
                  context,
                  title: '合同依据',
                  policyId: 'p',
                  api: api,
                  citations: const [
                    PolicyCitation(
                      evidenceId: 'E1',
                      chunkId: 'c',
                      pageStart: 2,
                      pageEnd: 2,
                      sourceStatus: 'located',
                      sourcePassages: [
                        PolicySourcePassage(
                          text: '正文条件及例外完整保留。',
                          title: '重疾豁免',
                          pageStart: 2,
                          pageEnd: 2,
                        ),
                        PolicySourcePassage(
                          text: '任何\n0/x\n1',
                          title: '附表2 TNM分期',
                          pageStart: 32,
                          pageEnd: 32,
                          related: true,
                          displayBlocks: [
                            PolicyDisplayBlock(
                              kind: 'table',
                              pageNumber: 32,
                              tableIndex: 0,
                            ),
                          ],
                        ),
                        PolicySourcePassage(
                          text: 'III期\n4a\n任何\n0',
                          title: '附表2 TNM分期',
                          pageStart: 33,
                          pageEnd: 33,
                          related: true,
                          displayBlocks: [
                            PolicyDisplayBlock(
                              kind: 'table',
                              pageNumber: 33,
                              tableIndex: 0,
                            ),
                          ],
                        ),
                      ],
                    ),
                  ],
                ),
                child: const Text('打开'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('打开'));
      await tester.pumpAndSettle();
      expect(find.text('正文条件及例外完整保留。'), findsOneWidget);
      expect(find.bySemanticsLabel('保单原始图表第32页'), findsOneWidget);
      expect(find.textContaining('0/x'), findsNothing);
      expect(find.text('查看第 32 页原版'), findsNothing);
      expect(find.bySemanticsLabel('保单原始图表第33页'), findsOneWidget);
      await tester.ensureVisible(find.bySemanticsLabel('保单原始图表第33页'));
      await tester.pumpAndSettle();
      await tester.tap(find.bySemanticsLabel('保单原始图表第33页'));
      await tester.pumpAndSettle();
      expect(find.byType(PolicyChartViewer), findsOneWidget);
      expect(find.text('识别文字'), findsNothing);
      expect(find.text('1 / 1'), findsOneWidget);
      expect(requests, [32, 33]);
      await tester.tap(find.byTooltip('放大图表'));
      await tester.pump();
      expect(find.text('150%'), findsOneWidget);
      await tester.tap(find.byTooltip('关闭图表'));
      await tester.pumpAndSettle();
      expect(find.byType(PolicyChartViewer), findsNothing);
      expect(find.bySemanticsLabel('保单原始图表第33页'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'late chart from previous page cannot overwrite the selected continuation',
    (tester) async {
      final pending = <int, Completer<http.Response>>{};
      final api = PolicyApi(
        client: MockClient((r) {
          final page = int.parse(r.url.path.split('/').reversed.elementAt(1));
          return (pending[page] ??= Completer<http.Response>()).future;
        }),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: SingleChildScrollView(
              child: PolicyChartCard(
                policyId: 'p',
                api: api,
                title: '附表2',
                pages: const [32, 33],
              ),
            ),
          ),
        ),
      );
      await tester.pump();
      await tester.tap(find.text('第33页'));
      await tester.pump();
      pending[33]!.complete(http.Response.bytes(png, 200));
      await tester.pumpAndSettle();
      pending[32]!.complete(http.Response.bytes(png, 200));
      await tester.pumpAndSettle();
      expect(find.bySemanticsLabel('保单原始图表第33页'), findsOneWidget);
      expect(find.bySemanticsLabel('保单原始图表第32页'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('inline failure retries without leaking flattened cells', (
    tester,
  ) async {
    var calls = 0;
    final api = PolicyApi(
      client: MockClient(
        (_) async => ++calls == 1
            ? http.Response('error', 503)
            : http.Response.bytes(png, 200),
      ),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: PolicyChartCard(
              policyId: 'p',
              api: api,
              title: '附表2',
              pages: const [33],
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.text('图表暂时无法加载'), findsOneWidget);
    await tester.tap(find.text('重新加载图表'));
    await tester.pumpAndSettle();
    expect(find.bySemanticsLabel('保单原始图表第33页'), findsOneWidget);
    expect(calls, 2);
    expect(tester.takeException(), isNull);
  });

  testWidgets('expand action never covers table cells', (tester) async {
    final api = PolicyApi(
      client: MockClient((r) async => http.Response.bytes(png, 200)),
    );
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: PolicyChartCard(
              policyId: 'p',
              api: api,
              title: '比例表',
              pages: const [4],
              tableIndex: 0,
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    final imageBounds = tester.getRect(find.byType(Image).first);
    final actionBounds = tester.getRect(find.byTooltip('放大此表格'));
    expect(imageBounds.overlaps(actionBounds), isFalse);
    expect(tester.takeException(), isNull);
  });

  for (final width in [320.0, 430.0]) {
    testWidgets('chart viewer toolbar fits $width', (tester) async {
      tester.view.physicalSize = Size(width, 568);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      await tester.pumpWidget(
        MaterialApp(
          home: PolicyChartViewer(
            policyId: 'p',
            api: PolicyApi(),
            title: '甲状腺癌 TNM 分期',
            pages: const [32, 33],
            initialIndex: 0,
            imageLoader: (_) => Future.value(png),
          ),
        ),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('下一张图表'));
      await tester.pumpAndSettle();
      expect(find.text('2 / 2'), findsOneWidget);
      expect(find.text('识别文字'), findsNothing);
      expect(tester.takeException(), isNull);
    });
  }
}
