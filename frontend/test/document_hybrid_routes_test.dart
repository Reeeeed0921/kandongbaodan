import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/pages/policy_document_page.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:policy_lens/widgets/policy_evidence_sheet.dart';
import 'package:policy_lens/widgets/policy_original_page_view.dart';

final png = base64Decode(
  'iVBORw0KGgoAAAANSUhEUgAAAAQAAAAECAIAAAAmkwkpAAAAE0lEQVR4nGP8//8/AwwwwVl4OQCWbgMF7ZjH1AAAAABJRU5ErkJggg==',
);
http.Response jsonResponse(Object value) => http.Response(
  jsonEncode(value),
  200,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

void main() {
  testWidgets(
    'ordinary original entry extracts prose and notes, using an image only for the table',
    (tester) async {
      final requests = <Uri>[];
      final source = SourcePage.fromJson({
        'page_number': 33,
        'text': '正文条件。\nI期\n1\n0/x\n0\n年龄指患者标本获取日年龄。',
        'layout_kind': 'table',
        'display_blocks': [
          {'kind': 'text', 'text': '正文条件。'},
          {'kind': 'table', 'page_number': 33, 'table_index': 0},
          {'kind': 'text', 'text': '年龄指患者标本获取日年龄。'},
        ],
      });
      final api = PolicyApi(
        client: MockClient((r) async {
          if (r.url.path.endsWith('/document-text')) {
            return jsonResponse({
              'policy_id': 'p',
              'page_count': 33,
              'pages': [
                {
                  'page_number': 33,
                  'text': source.text,
                  'layout_kind': 'table',
                  'display_blocks': [
                    {'kind': 'text', 'text': '正文条件。'},
                    {'kind': 'table', 'page_number': 33, 'table_index': 0},
                    {'kind': 'text', 'text': '年龄指患者标本获取日年龄。'},
                  ],
                },
              ],
            });
          }
          requests.add(r.url);
          return http.Response.bytes(png, 200);
        }),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: PolicyDocumentPage(policyId: 'p', api: api, initialPage: 33),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.byType(PolicyOriginalPageView), findsNothing);
      expect(find.text('正文条件。'), findsOneWidget);
      expect(find.text('年龄指患者标本获取日年龄。'), findsOneWidget);
      expect(find.textContaining('0/x'), findsNothing);
      expect(find.bySemanticsLabel('保单原始图表第33页'), findsOneWidget);
      expect(requests.single.queryParameters['table_index'], '0');
      expect(source.text, contains('0/x'));
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'pure text remains default and mixed pages keep body text on both sides of the table',
    (tester) async {
      final api = PolicyApi(
        client: MockClient((r) async {
          if (r.url.path.endsWith('/document-text')) {
            return jsonResponse({
              'policy_id': 'p',
              'page_count': 2,
              'pages': [
                {
                  'page_number': 1,
                  'text': '本合同由本保险条款组成。',
                  'layout_kind': 'text',
                },
                {
                  'page_number': 2,
                  'text': '1.4.1 特别保险金\n3年交\n30%\n适用生存条件。',
                  'layout_kind': 'table',
                  'display_blocks': [
                    {'kind': 'text', 'text': '1.4.1 特别保险金'},
                    {'kind': 'table', 'page_number': 2, 'table_index': 0},
                    {'kind': 'text', 'text': '适用生存条件。'},
                  ],
                },
              ],
            });
          }
          return http.Response.bytes(png, 200);
        }),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: PolicyDocumentPage(policyId: 'p', api: api),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('本合同由本保险条款组成。'), findsOneWidget);
      expect(find.byType(PolicyOriginalPageView), findsNothing);
      await tester.tap(find.byTooltip('下一页'));
      await tester.pumpAndSettle();
      expect(find.text('1.4.1 特别保险金'), findsOneWidget);
      expect(find.text('适用生存条件。'), findsOneWidget);
      expect(find.textContaining('30%'), findsNothing);
      expect(find.bySemanticsLabel('保单原始图表第2页'), findsOneWidget);
      await tester.tap(find.byTooltip('上一页'));
      await tester.pumpAndSettle();
      expect(find.text('本合同由本保险条款组成。'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'evidence body clause keeps prose with an inline table without an appendix title',
    (tester) async {
      final api = PolicyApi(
        client: MockClient((r) async => http.Response.bytes(png, 200)),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (context) => TextButton(
                onPressed: () => showPolicyEvidenceSheet(
                  context,
                  title: '特别保险金',
                  policyId: 'p',
                  api: api,
                  citations: [
                    PolicyCitation(
                      evidenceId: 'E1',
                      chunkId: 'c',
                      pageStart: 4,
                      pageEnd: 4,
                      sourceStatus: 'located',
                      sourcePassages: [
                        PolicySourcePassage.fromJson({
                          'text': '按年交保险费乘以给付比例。\n3年交\n30%\n具体以本合同约定为准。',
                          'title': '1.4.1 特别保险金',
                          'page_start': 4,
                          'page_end': 4,
                          'original_layout': true,
                          'display_blocks': [
                            {'kind': 'text', 'text': '按年交保险费乘以给付比例。'},
                            {
                              'kind': 'table',
                              'page_number': 4,
                              'table_index': 0,
                            },
                            {'kind': 'text', 'text': '具体以本合同约定为准。'},
                          ],
                        }),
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
      expect(find.text('按年交保险费乘以给付比例。'), findsOneWidget);
      expect(find.text('具体以本合同约定为准。'), findsOneWidget);
      expect(find.textContaining('30%'), findsNothing);
      expect(find.bySemanticsLabel('保单原始图表第4页'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );
}
