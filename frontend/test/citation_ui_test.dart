import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/config/app_appearance.dart';
import 'package:policy_lens/models/policy_answer_presentation.dart';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/pages/policy_document_page.dart';
import 'package:policy_lens/pages/policy_qa_page.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:policy_lens/widgets/policy_answer_body.dart';
import 'package:policy_lens/widgets/policy_evidence_sheet.dart';

const first = PolicyCitation(
  evidenceId: 'E1',
  chunkId: 'c1',
  pageStart: 1,
  pageEnd: 3,
);
const second = PolicyCitation(
  evidenceId: 'E2',
  chunkId: 'c2',
  pageStart: 3,
  pageEnd: 3,
  text: '第三页真实原文',
);

http.Response response(Object value) =>
    http.Response.bytes(utf8.encode(jsonEncode(value)), 200);

void main() {
  testWidgets(
    'missing personal facts retain rule citations and their complete source',
    (tester) async {
      final api = PolicyApi(
        client: MockClient(
          (_) async => response({
            'policy_id': 'p1',
            'items': [
              {
                'id': 1,
                'kind': 'ask',
                'question': '我交多少钱？',
                'created_at': '2026-11-08T08:00:00Z',
                'response': {
                  'policy_id': 'p1',
                  'query': '我交多少钱？',
                  'answer': '交费期间在保险单上载明[E1]，具体金额需补充材料。',
                  'insufficient_evidence': true,
                  'citations': [
                    {
                      'evidence_id': 'E1',
                      'chunk_id': 'c',
                      'page_start': 1,
                      'page_end': 3,
                      'source_status': 'located',
                      'source_passages': [
                        {
                          'title': '3.1 保险费的支付',
                          'page_start': 2,
                          'page_end': 2,
                          'text': '保险费的交费期间由您与我们约定，并在保险单上载明。',
                        },
                      ],
                    },
                  ],
                },
              },
            ],
            'next_before_id': null,
          }),
        ),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: PolicyQaPage(policyId: 'p1', api: api),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('部分信息仍无法确定'), findsOneWidget);
      expect(find.text('合同依据不足'), findsNothing);
      await tester.tap(find.byKey(const ValueKey('inline-evidence-E1')));
      await tester.pumpAndSettle();
      expect(find.text('保险费的交费期间由您与我们约定，并在保险单上载明。'), findsOneWidget);
      expect(find.text('部分引用仅提供页码，打开合同可核对原文。'), findsNothing);
      expect(find.text('第 2 页'), findsNWidgets(2));
      expect(tester.takeException(), isNull);
    },
  );
  test(
    'keeps backend ids, repeated/shared references and explicit headings',
    () {
      final content = PolicyAnswerPresentation(
        '缴费：年缴1800元[E1]。等待期：90日[E1]。退保：按现金价值退还[E1][E2]。',
        [second, first],
      );
      expect(content.label('E1'), '依据①');
      expect(content.label('E2'), '依据②');
      expect(content.relatedAnswers['E1'], '缴费：年缴1800元、等待期：90日、退保：按现金价值退还');
      expect(content.relatedAnswers['E2'], '退保：按现金价值退还');
      expect(content.blocks.map((b) => b.heading), ['缴费', '等待期', '退保']);
      expect(content.blocks.map((b) => b.text).join(), contains('1800'));
      expect(content.missingIds, isEmpty);
      expect(policyEvidenceLabel('E21'), '依据 21');
    },
  );

  test(
    'supports grouped and prefix-style references without inventing sources',
    () {
      final grouped = PolicyAnswerPresentation('退还现金价值。[E1，E2]', [
        first,
        second,
      ]);
      expect(grouped.relatedAnswers['E1'], '退还现金价值');
      expect(grouped.relatedAnswers['E2'], '退还现金价值');
      final prefix = PolicyAnswerPresentation('证据E2第七条规定退还现金价值。', [second]);
      expect(prefix.relatedAnswers['E2'], '第七条规定退还现金价值');
      final missing = PolicyAnswerPresentation('未找到具体金额[E1]。', []);
      expect(missing.missingIds, {'E1'});
      expect(missing.citations, isEmpty);
      expect(missing.relatedAnswers, isEmpty);
      expect(
        PolicyAnswerPresentation('没有编号的回答', [first]).relatedAnswers,
        isEmpty,
      );
    },
  );

  test('semicolon-separated claims keep their own source descriptions', () {
    final content = PolicyAnswerPresentation(
      '保险公司为星河公司[E1][E3]；险种为医疗保险[E1][E3]；年保险费1280元[E2][E3]；等待期30日[E3][E4]。',
      [
        first,
        second,
        const PolicyCitation(
          evidenceId: 'E3',
          chunkId: 'c3',
          pageStart: 3,
          pageEnd: 4,
        ),
        const PolicyCitation(
          evidenceId: 'E4',
          chunkId: 'c4',
          pageStart: 2,
          pageEnd: 3,
        ),
      ],
    );
    expect(content.relatedAnswers['E4'], '等待期30日');
    expect(content.relatedAnswers['E2'], '年保险费1280元');
    expect(content.relatedAnswers['E1'], '保险公司为星河公司、险种为医疗保险');
    expect(content.relatedAnswers['E3'], '保险公司为星河公司、险种为医疗保险、年保险费1280元、等待期30日');
    expect(
      PolicyAnswerPresentation('证据E2第七条规定退还现金价值；不得全额返还。', [
        second,
      ]).relatedAnswers['E2'],
      '第七条规定退还现金价值',
    );
  });

  test(
    'inline headings map payment and period to their own literal answer',
    () {
      final content = PolicyAnswerPresentation(
        '关于交费：交费期间由您与我们约定并在保险单上载明[E1]；关于保险期间：本合同的保险期间与主险合同相同，保险期间在保险单上载明[E2]。',
        [first, second],
      );
      expect(content.relatedAnswers['E1'], '关于交费：交费期间由您与我们约定并在保险单上载明');
      expect(
        content.relatedAnswers['E2'],
        '关于保险期间：本合同的保险期间与主险合同相同，保险期间在保险单上载明',
      );
      expect(content.blocks.map((b) => b.heading), ['关于交费', '关于保险期间']);
    },
  );

  testWidgets('a missing citation is a noninteractive Chinese notice', (
    tester,
  ) async {
    var taps = 0;
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: PolicyAnswerBody(
            presentation: PolicyAnswerPresentation('无法确认[E9]。', []),
            onOpenEvidence: (_) => taps++,
          ),
        ),
      ),
    );
    expect(find.text('依据待核对'), findsOneWidget);
    expect(find.textContaining('[E9]'), findsNothing);
    await tester.tap(find.text('依据待核对'));
    expect(taps, 0);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'history citations link to their real page and preserve excerpts',
    (tester) async {
      var posts = 0;
      final api = PolicyApi(
        client: MockClient((request) async {
          if (request.method == 'POST') posts++;
          if (request.url.path.endsWith('/history')) {
            return response({
              'policy_id': 'p1',
              'next_before_id': null,
              'items': [
                {
                  'id': 1,
                  'kind': 'ask',
                  'question': '如何退保？',
                  'created_at': '2026-11-07T10:00:00Z',
                  'response': {
                    'policy_id': 'p1',
                    'query': '如何退保？',
                    'answer': '缴费：年缴1800元[E1]。退保：按现金价值退还[E2]。',
                    'insufficient_evidence': false,
                    'citations': [
                      {
                        'evidence_id': 'E2',
                        'chunk_id': 'c2',
                        'page_start': 3,
                        'page_end': 3,
                        'text': '第三页真实原文',
                      },
                      {
                        'evidence_id': 'E1',
                        'chunk_id': 'c1',
                        'page_start': 1,
                        'page_end': 3,
                      },
                    ],
                  },
                },
              ],
            });
          }
          if (request.url.path.endsWith('/document-text')) {
            return response({
              'policy_id': 'p1',
              'page_count': 3,
              'pages': [
                {'page_number': 1, 'text': '第一页原文', 'layout_kind': 'text'},
                {'page_number': 3, 'text': '第三页真实原文', 'layout_kind': 'text'},
              ],
            });
          }
          throw StateError('Unexpected request ${request.url.path}');
        }),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: PolicyQaPage(policyId: 'p1', api: api),
        ),
      );
      await tester.pumpAndSettle();
      expect(posts, 0);
      expect(find.textContaining('[E1]'), findsNothing);
      final reference = find.byKey(const ValueKey('inline-evidence-E2'));
      await tester.ensureVisible(reference);
      await tester.tap(reference);
      await tester.pumpAndSettle();
      expect(find.text('合同依据'), findsOneWidget);
      expect(find.text('第 3 页'), findsOneWidget);
      expect(find.text('第三页真实原文'), findsNothing);
      await tester.tap(find.text('合同原文摘录'));
      await tester.pumpAndSettle();
      expect(find.text('第三页真实原文'), findsOneWidget);
      await tester.tap(find.text('合同原文摘录'));
      await tester.pumpAndSettle();
      expect(find.text('部分引用仅提供页码，打开合同可核对原文。'), findsOneWidget);
      final sourceCard = find
          .ancestor(of: find.text('第 3 页'), matching: find.byType(Container))
          .last;
      // Both sources stay in the sheet; the first action belongs to E2 despite
      // list order differing from its numeric label.
      expect(sourceCard, findsOneWidget);
      await tester.tap(find.text('查看原始合同').first);
      await tester.pumpAndSettle();
      expect(find.byType(PolicyDocumentPage), findsOneWidget);
      expect(
        tester
            .widget<PolicyDocumentPage>(find.byType(PolicyDocumentPage))
            .initialPage,
        3,
      );
      await tester.tap(find.text('提取原文'));
      await tester.pumpAndSettle();
      expect(find.text('第三页真实原文'), findsOneWidget);
      expect(find.text('第一页原文'), findsNothing);
      expect(posts, 0);
      expect(tester.takeException(), isNull);
    },
  );

  for (final scale in [1.0, 1.5, 2.0]) {
    testWidgets('mode labels remain on one line at 320px, text scale $scale', (
      tester,
    ) async {
      tester.view.physicalSize = const Size(320, 740);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final api = PolicyApi(
        client: MockClient(
          (_) async => response({
            'policy_id': 'p1',
            'items': [],
            'next_before_id': null,
          }),
        ),
      );
      await tester.pumpWidget(
        MaterialApp(
          builder: (context, child) => MediaQuery(
            data: MediaQuery.of(
              context,
            ).copyWith(textScaler: TextScaler.linear(scale)),
            child: child!,
          ),
          home: PolicyQaPage(policyId: 'p1', api: api),
        ),
      );
      await tester.pumpAndSettle();
      expect(tester.getSize(find.text('合同问答')).height, lessThan(35));
      expect(tester.getSize(find.text('核对说法')).height, lessThan(35));
      await tester.tap(find.text('核对说法'));
      await tester.pumpAndSettle();
      expect(find.text('输入需要核对的说法'), findsOneWidget);
      expect(tester.takeException(), isNull);
    });
  }

  for (final dark in [false, true]) {
    testWidgets(
      'evidence sheet fits a 320px screen with large text, dark=$dark',
      (tester) async {
        tester.view.physicalSize = const Size(320, 740);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.reset);
        await tester.pumpWidget(
          MaterialApp(
            theme: monochromeTheme(dark ? Brightness.dark : Brightness.light),
            builder: (context, child) => MediaQuery(
              data: MediaQuery.of(
                context,
              ).copyWith(textScaler: TextScaler.linear(1.5)),
              child: child!,
            ),
            home: Scaffold(
              body: Builder(
                builder: (context) => TextButton(
                  onPressed: () => showPolicyEvidenceSheet(
                    context,
                    title: '合同依据',
                    citations: [first, second],
                    initialEvidenceId: 'E2',
                    isAnswer: true,
                    relatedAnswers: const {
                      'E1': '缴费与保额、等待期、退保约定',
                      'E2': '现金价值、缴费期满返还',
                    },
                    onOpenCitation: (_) {},
                  ),
                  child: const Text('打开'),
                ),
              ),
            ),
          ),
        );
        await tester.tap(find.text('打开'));
        await tester.pumpAndSettle();
        expect(find.text('依据②'), findsOneWidget);
        expect(tester.takeException(), isNull);
        await tester.ensureVisible(find.byTooltip('关闭合同依据'));
        await tester.tap(find.byTooltip('关闭合同依据'));
        await tester.pumpAndSettle();
        expect(find.text('合同依据'), findsNothing);
        expect(tester.takeException(), isNull);
      },
    );
  }
}
