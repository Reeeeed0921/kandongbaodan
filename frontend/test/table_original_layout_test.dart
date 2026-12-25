import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:policy_lens/pages/policy_document_page.dart';
import 'package:policy_lens/widgets/policy_evidence_sheet.dart';

final png = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAQAAAAECAIAAAAmkwkpAAAAE0lEQVR4nGP8//8/AwwwwVl4OQCWbgMF7ZjH1AAAAABJRU5ErkJggg==',
);
http.Response jsonResponse(Object value) =>
    http.Response.bytes(utf8.encode(jsonEncode(value)), 200);

void main() {
  testWidgets(
    'annex is a page-specific original-layout link without flattened cells',
    (tester) async {
      PolicyCitation? opened;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (context) => TextButton(
                onPressed: () => showPolicyEvidenceSheet(
                  context,
                  title: '重疾豁免保险费 · 合同依据',
                  citations: const [
                    PolicyCitation(
                      evidenceId: 'E2',
                      chunkId: 'c',
                      pageStart: 2,
                      pageEnd: 2,
                      sourceStatus: 'located',
                      sourcePassages: [
                        PolicySourcePassage(
                          text: '完整责任条款。',
                          title: '1.1.4 重疾豁免保险费',
                          pageStart: 2,
                          pageEnd: 2,
                        ),
                        PolicySourcePassage(
                          text: 'II期\n任何\n任何\n1\n年龄≥55岁',
                          title: '附表2 甲状腺癌的TNM 分期',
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
                          text: 'I期\n1\n0/x\n0',
                          title: '附表2 甲状腺癌的TNM 分期',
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
                  onOpenCitation: (c) => opened = c,
                ),
                child: const Text('打开'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('打开'));
      await tester.pumpAndSettle();
      expect(find.text('完整责任条款。'), findsOneWidget);
      expect(find.textContaining('0/x'), findsNothing);
      expect(find.textContaining('年龄≥55岁'), findsNothing);
      expect(find.text('查看第 32 页原版'), findsOneWidget);
      await tester.ensureVisible(find.text('查看第 33 页原版'));
      await tester.tap(find.text('查看第 33 页原版'));
      await tester.pumpAndSettle();
      expect(opened?.navigationPage, 33);
      expect(opened?.preferOriginalLayout, true);
      expect(opened?.evidenceId, 'E2');
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'original layout uses authenticated image, supports zoom and cross-page reset',
    (tester) async {
      final requested = <String>[];
      final api = PolicyApi(
        accessToken: () => 'test-bearer',
        client: MockClient((request) async {
          expect(request.headers['Authorization'], 'Bearer test-bearer');
          if (request.url.path.endsWith('/document-text')) {
            return jsonResponse({
              'policy_id': 'p',
              'page_count': 33,
              'pages': [
                {'page_number': 32, 'text': 'II期 任何 0（识别文字）'},
                {'page_number': 33, 'text': 'I期 1 0/x 0（识别文字）'},
              ],
            });
          }
          requested.add(request.url.path);
          return http.Response.bytes(
            png,
            200,
            headers: {'content-type': 'image/png'},
          );
        }),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: PolicyDocumentPage(
            policyId: 'p',
            initialPage: 32,
            api: api,
            preferOriginalLayout: true,
          ),
        ),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.text('原版页面'));
      await tester.pumpAndSettle();
      expect(requested.single, endsWith('/document-pages/32/image'));
      expect(find.textContaining('II期 任何'), findsNothing);
      expect(find.bySemanticsLabel('原始PDF第32页，保留表头、行列与注释'), findsOneWidget);
      await tester.tap(find.byTooltip('放大原版页面'));
      await tester.pump();
      expect(
        tester
            .widget<InteractiveViewer>(find.byType(InteractiveViewer))
            .transformationController!
            .value
            .getMaxScaleOnAxis(),
        greaterThan(1),
      );
      await tester.tap(find.byTooltip('下一页'));
      await tester.pumpAndSettle();
      expect(requested.last, endsWith('/document-pages/33/image'));
      expect(
        tester
            .widget<InteractiveViewer>(find.byType(InteractiveViewer))
            .transformationController!
            .value
            .getMaxScaleOnAxis(),
        1,
      );
      expect(find.text('提取原文'), findsOneWidget);
      expect(find.text('I期 1 0/x 0（识别文字）'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'image failure offers retry and never silently displays flattened text',
    (tester) async {
      var requests = 0;
      final api = PolicyApi(
        client: MockClient((request) async {
          if (request.url.path.endsWith('/document-text')) {
            return jsonResponse({
              'policy_id': 'p',
              'page_count': 1,
              'pages': [
                {'page_number': 1, 'text': '不能作为表格展示的文字'},
              ],
            });
          }
          requests++;
          return requests == 1
              ? http.Response('unavailable', 503)
              : http.Response.bytes(png, 200);
        }),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: PolicyDocumentPage(
            policyId: 'p',
            api: api,
            preferOriginalLayout: true,
          ),
        ),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.text('原版页面'));
      await tester.pumpAndSettle();
      expect(find.text('不能作为表格展示的文字'), findsNothing);
      expect(find.text('重新加载原版'), findsOneWidget);
      await tester.tap(find.text('重新加载原版'));
      await tester.pumpAndSettle();
      expect(requests, 2);
      expect(find.byType(InteractiveViewer), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );
}
