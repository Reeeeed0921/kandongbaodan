import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/widgets/policy_evidence_sheet.dart';

void main() {
  for (final mode in ['same', 'differentPage', 'unverified']) {
    testWidgets('identical verified source grouping: $mode', (tester) async {
      tester.view.physicalSize = const Size(360, 740);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final status = mode == 'unverified' ? 'partial' : 'located';
      PolicyCitation citation(String id, int page) => PolicyCitation(
        evidenceId: id,
        chunkId: id,
        pageStart: page,
        pageEnd: page,
        sourceStatus: status,
        sourceContext: [
          PolicySourcePassage(text: '上下文$id', pageStart: page, pageEnd: page),
        ],
        sourcePassages: [
          PolicySourcePassage(
            text: '完整等待期正文及所有例外。',
            title: '1.1.2 等待期',
            pageStart: page,
            pageEnd: page,
          ),
        ],
      );
      PolicyCitation? opened;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (context) => TextButton(
                onPressed: () => showPolicyEvidenceSheet(
                  context,
                  title: '合同依据',
                  citations: [
                    citation('E3', 2),
                    citation('E4', mode == 'differentPage' ? 3 : 2),
                  ],
                  relatedAnswers: const {'E3': '全残30日', 'E4': '重疾90日'},
                  initialEvidenceId: 'E4',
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
      if (mode == 'same') {
        expect(find.text('依据③ / 依据④'), findsOneWidget);
        expect(find.text('共 2 条引用 · 1 处合同原文，相同原文已合并'), findsOneWidget);
        expect(find.text('完整等待期正文及所有例外。'), findsOneWidget);
        expect(find.text('依据③：全残30日\n依据④：重疾90日'), findsOneWidget);
        await tester.ensureVisible(find.text('展开引用页上下文'));
        await tester.tap(find.text('展开引用页上下文'));
        await tester.pumpAndSettle();
        expect(find.text('上下文E3'), findsOneWidget);
        expect(find.text('上下文E4'), findsOneWidget);
        await tester.ensureVisible(find.text('查看原始合同'));
        await tester.tap(find.text('查看原始合同'));
        await tester.pumpAndSettle();
        expect(opened?.navigationPage, 2);
      } else {
        expect(find.text('依据③'), findsOneWidget);
        expect(find.text('依据④'), findsOneWidget);
        expect(find.text('完整等待期正文及所有例外。'), findsNWidgets(2));
      }
      expect(tester.takeException(), isNull);
    });
  }
  testWidgets('secondary footnotes stay inside their referenced chapter', (
    tester,
  ) async {
    final longText = List.filled(260, '完整疾病定义。').join();
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: Builder(
            builder: (context) => TextButton(
              onPressed: () => showPolicyEvidenceSheet(
                context,
                title: '合同依据',
                citations: [
                  PolicyCitation(
                    evidenceId: 'E1',
                    chunkId: 'c',
                    pageStart: 2,
                    pageEnd: 9,
                    sourcePassages: [
                      const PolicySourcePassage(
                        text: '完整等待期正文。',
                        pageStart: 2,
                        pageEnd: 2,
                        title: '等待期',
                      ),
                      PolicySourcePassage(
                        text: longText,
                        pageStart: 8,
                        pageEnd: 8,
                        title: '7 重大疾病释义',
                        related: true,
                      ),
                      const PolicySourcePassage(
                        text: '章节引用的完整医院定义。',
                        pageStart: 2,
                        pageEnd: 2,
                        title: '脚注1 医院',
                        related: true,
                        parentTitle: '7 重大疾病释义',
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
    expect(find.text('第 8 页 · 含补充脚注 · 展开完整关联原文'), findsOneWidget);
    expect(find.text('章节引用的完整医院定义。'), findsNothing);
    await tester.tap(find.text('关联条款 · 7 重大疾病释义'));
    await tester.pumpAndSettle();
    expect(find.text('补充定义 · 脚注1 医院'), findsOneWidget);
    expect(find.text('章节引用的完整医院定义。'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
  test('complete source fields parse without changing legacy citation ids', () {
    final c = PolicyCitation.fromJson({
      'evidence_id': 'E9',
      'chunk_id': 'c',
      'page_start': 1,
      'page_end': 4,
      'excerpt': '等待期30日。',
      'source_status': 'located',
      'source_passages': [
        {'text': '第三条 等待期\n等待期30日，但是意外不受限制。', 'page_start': 2, 'page_end': 2},
        {'text': '医院条件。', 'page_start': 1, 'page_end': 1, 'related': true},
      ],
    });
    expect(c.evidenceId, 'E9');
    expect(c.navigationPage, 2);
    expect(policyCitationPageLabel(c), '第 2 页');
    expect(c.primaryPassages.single.text, contains('但是意外'));
    expect(
      PolicyCitation.fromJson({'evidence_id': 'E1'}).sourcePassages,
      isEmpty,
    );
  });

  testWidgets(
    'full necessary text and multiple sources stay distinct; close stays visible',
    (tester) async {
      tester.view.physicalSize = const Size(360, 740);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      const longClause = '第三条 等待期\n等待期30日，但意外不受限制。\n须同时满足医院范围与责任条件。';
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (context) => TextButton(
                onPressed: () => showPolicyEvidenceSheet(
                  context,
                  title: '等待期 · 合同依据',
                  conclusion: '疾病等待30日；意外例外。',
                  citations: const [
                    PolicyCitation(
                      evidenceId: 'E3',
                      chunkId: 'c3',
                      pageStart: 1,
                      pageEnd: 3,
                      sourceStatus: 'located',
                      sourcePassages: [
                        PolicySourcePassage(
                          text: longClause,
                          pageStart: 2,
                          pageEnd: 2,
                          title: '第三条 等待期',
                        ),
                        PolicySourcePassage(
                          text: '第二条 医院\n限二级以上公立医院普通部。',
                          pageStart: 1,
                          pageEnd: 1,
                          related: true,
                          title: '第二条 医院',
                        ),
                      ],
                      sourceContext: [
                        PolicySourcePassage(
                          text: '完整页面上下文',
                          pageStart: 2,
                          pageEnd: 2,
                        ),
                      ],
                    ),
                    PolicyCitation(
                      evidenceId: 'E7',
                      chunkId: 'c7',
                      pageStart: 4,
                      pageEnd: 4,
                      text: '其他引用',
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
      expect(find.text(longClause), findsOneWidget);
      expect(find.text('疾病等待30日；意外例外。'), findsOneWidget);
      expect(find.text('依据③'), findsOneWidget);
      expect(find.text('依据⑦'), findsOneWidget);
      final before = tester.getTopLeft(find.byTooltip('关闭合同依据'));
      await tester.drag(
        find.byType(SingleChildScrollView).last,
        const Offset(0, -350),
      );
      await tester.pumpAndSettle();
      expect(tester.getTopLeft(find.byTooltip('关闭合同依据')), before);
      await tester.ensureVisible(find.text('展开引用页上下文'));
      await tester.tap(find.text('展开引用页上下文'));
      await tester.pumpAndSettle();
      expect(find.text('完整页面上下文'), findsOneWidget);
      await tester.tap(find.byTooltip('关闭合同依据'));
      await tester.pumpAndSettle();
      expect(find.text('等待期 · 合同依据'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'long referenced definitions remain complete behind a labelled expansion',
    (tester) async {
      final page8 = List.filled(100, '必须满足完整疾病定义。').join();
      final page9 = List.filled(100, '原位癌不属于重度恶性肿瘤。').join();
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Builder(
              builder: (context) => TextButton(
                onPressed: () => showPolicyEvidenceSheet(
                  context,
                  title: '等待期 · 合同依据',
                  citations: [
                    PolicyCitation(
                      evidenceId: 'E10',
                      chunkId: 'c',
                      pageStart: 1,
                      pageEnd: 9,
                      sourceStatus: 'located',
                      sourcePassages: [
                        const PolicySourcePassage(
                          text: '全残30日，重疾90日；意外发生上述情形无等待期。',
                          pageStart: 2,
                          pageEnd: 2,
                          title: '1.1.2 等待期',
                        ),
                        PolicySourcePassage(
                          text: page8,
                          pageStart: 8,
                          pageEnd: 8,
                          title: '重大疾病释义',
                          related: true,
                        ),
                        PolicySourcePassage(
                          text: page9,
                          pageStart: 9,
                          pageEnd: 9,
                          title: '重大疾病释义',
                          related: true,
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
      expect(find.text('第 2 页'), findsNWidgets(2));
      expect(find.text('第 8–9 页 · 展开完整关联原文'), findsOneWidget);
      expect(find.text(page8), findsNothing);
      await tester.tap(find.text('关联条款 · 重大疾病释义'));
      await tester.pumpAndSettle();
      expect(find.text(page8), findsOneWidget);
      expect(find.text(page9), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  test(
    'source page range uses actual minimum and maximum, excluding related pages',
    () {
      const c = PolicyCitation(
        evidenceId: 'E1',
        chunkId: 'c',
        pageStart: 1,
        pageEnd: 9,
        sourcePassages: [
          PolicySourcePassage(text: '后段', pageStart: 4, pageEnd: 4),
          PolicySourcePassage(text: '前段', pageStart: 2, pageEnd: 2),
          PolicySourcePassage(
            text: '关联',
            pageStart: 8,
            pageEnd: 8,
            related: true,
          ),
        ],
      );
      expect(policyCitationPageLabel(c), '第 2–4 页');
    },
  );
}
