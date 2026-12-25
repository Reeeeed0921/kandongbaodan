import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:policy_lens/controllers/radar_controller.dart';
import 'package:policy_lens/pages/radar_page.dart';
import 'package:policy_lens/pages/radar_policy_page.dart';
import 'package:policy_lens/services/auth_api.dart';
import 'package:policy_lens/services/auth_session.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:policy_lens/services/radar_api.dart';
import 'fixtures/radar_fixtures.dart';
import 'widget_test.dart' as fixture;

Map<String, dynamic> summary(String id) => {
  ...fixture.summaryJson(),
  'policy_id': id,
  'major_coverages': [
    {
      'title': '缓存住院保障',
      'summary': '完整报告中的保障内容',
      'conditions': [],
      'citations': [],
      'citation_ids': [],
    },
  ],
};
Future<void> show(WidgetTester tester, Widget child) async {
  tester.view.physicalSize = const Size(430, 1000);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(MaterialApp(home: Scaffold(body: child)));
  await tester.pumpAndSettle();
}

void expectNoReport() {
  for (final label in [
    '缓存住院保障',
    '完整报告中的保障内容',
    '已有保单内容',
    '查看保单分析',
    '继续分析',
    '问这份保单',
    '查看原文',
  ]) {
    expect(
      find.text(label),
      findsNothing,
      reason: 'Radar only shows related events',
    );
  }
}

void main() {
  testWidgets(
    'all zero-event policies remain selectable without report previews or status clutter',
    (tester) async {
      final seen = <String>[];
      final radar = RadarApi(
        accessToken: () => 't',
        client: MockClient((r) async {
          seen.add(r.url.path);
          if (r.url.path.endsWith('/overview')) {
            return radarResponse(radarOverviewJson());
          }
          if (r.url.path.endsWith('/policies')) {
            return radarResponse({
              'policies': [
                radarPolicyCardJson(),
                {
                  ...radarPolicyCardJson(id: 'p2', status: 'failed'),
                  'insured_person': null,
                },
              ],
            });
          }
          return radarResponse({
            'policy': radarPolicyCardJson(id: 'p2'),
            'summary': summary('p2'),
            'events': [],
          });
        }),
      );
      final policies = PolicyApi(
        client: MockClient((r) async {
          if (r.url.path.endsWith('/policies')) {
            return radarResponse({'policies': []});
          }
          fail('Radar should not request analysis: ${r.url.path}');
        }),
      );
      await show(tester, RadarPage(api: radar, policyApi: policies));
      expect(
        find.byKey(const ValueKey('radar-policy-card-p1')),
        findsOneWidget,
      );
      expect(
        find.byKey(const ValueKey('radar-policy-card-p2')),
        findsOneWidget,
      );
      expect(find.text('关联动态 0 条'), findsNWidgets(2));
      expect(find.text('查看关联动态 ›'), findsNWidgets(2));
      expect(find.textContaining('缓存合同摘要'), findsNothing);
      expect(find.text('已解析'), findsNothing);
      expect(find.text('分析未完成'), findsNothing);
      expect(find.text('被保险人暂未填写'), findsNothing);
      await tester.ensureVisible(
        find.byKey(const ValueKey('radar-policy-card-p2')),
      );
      await tester.tap(find.byKey(const ValueKey('radar-policy-card-p2')));
      await tester.pumpAndSettle();
      expect(find.text('保单关联动态'), findsOneWidget);
      expect(
        find.byKey(const ValueKey('radar-policy-title-p2')),
        findsOneWidget,
      );
      expect(find.text('这份保单的关联动态'), findsOneWidget);
      expect(find.text('暂无关联动态'), findsOneWidget);
      expect(seen, contains('/api/v1/radar/policies/p2'));
      expect(seen, isNot(contains('/api/v1/radar/policies/p1')));
      expectNoReport();
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'scoped event expands its own clauses and opens the same policy original at the cited page',
    (tester) async {
      var aggregateReads = 0;
      final documentReads = <String>[];
      final radar = RadarApi(
        accessToken: () => 't',
        client: MockClient((r) async {
          if (r.url.path.contains('/events/')) {
            aggregateReads++;
            return radarResponse({}, 500);
          }
          return radarResponse({
            'policy': radarPolicyCardJson(),
            'summary': summary('p1'),
            'events': [radarEventJson(detail: true)],
          });
        }),
      );
      final policies = PolicyApi(
        accessToken: () => 't',
        client: MockClient((r) async {
          documentReads.add(r.url.path);
          return radarResponse(fixture.document);
        }),
      );
      await show(
        tester,
        RadarPolicyPage(policyId: 'p1', api: radar, policyApi: policies),
      );
      expectNoReport();
      await tester.tap(find.text('测试事件：核对重疾定义'));
      await tester.pumpAndSettle();
      expect(find.text('测试合同原文：请核对完整疾病定义。'), findsOneWidget);
      expect(find.textContaining('其它保单条款'), findsNothing);
      expect(aggregateReads, 0);
      await tester.ensureVisible(find.text('查看原文 · 第 2–3 页'));
      await tester.tap(find.text('查看原文 · 第 2–3 页'));
      await tester.pumpAndSettle();
      expect(documentReads, ['/api/v1/policies/p1/document-text']);
      expect(find.text('第二页等待期原文'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  for (final ingestionStatus in ['ready', 'failed']) {
    testWidgets(
      'empty related events stay concise for $ingestionStatus policies',
      (tester) async {
        final calls = <String>[];
        final card = {
          ...radarPolicyCardJson(status: ingestionStatus),
          'error': '不需要在雷达展示的解析说明',
        };
        final radar = RadarApi(
          accessToken: () => 't',
          client: MockClient((r) async {
            calls.add(r.url.path);
            return radarResponse({
              'policy': card,
              'summary': summary('p1'),
              'events': [],
            });
          }),
        );
        final policies = PolicyApi(
          client: MockClient((r) async {
            fail('No report or status reads from Radar');
          }),
        );
        await show(
          tester,
          RadarPolicyPage(policyId: 'p1', api: radar, policyApi: policies),
        );
        expect(find.text('暂无关联动态'), findsOneWidget);
        expect(find.text('不需要在雷达展示的解析说明'), findsNothing);
        expect(find.text('本人 · 参保人p1'), findsNothing);
        expectNoReport();
        expect(calls, ['/api/v1/radar/policies/p1']);
        expect(tester.takeException(), isNull);
      },
    );
  }

  testWidgets(
    'filtering related events preserves the selected policy and only reads its scoped endpoint',
    (tester) async {
      final filters = <String?>[];
      final radar = RadarApi(
        accessToken: () => 't',
        client: MockClient((r) async {
          expect(r.url.path, '/api/v1/radar/policies/p1');
          final type = r.url.queryParameters['event_type'];
          filters.add(type);
          return radarResponse({
            'policy': radarPolicyCardJson(),
            'summary': summary('p1'),
            'events': type == null ? [radarEventJson(detail: true)] : [],
          });
        }),
      );
      await show(tester, RadarPolicyPage(policyId: 'p1', api: radar));
      await tester.tap(find.byTooltip('筛选这份保单的关联动态'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('监管动态'));
      await tester.pumpAndSettle();
      expect(filters, [null, 'regulation']);
      expect(
        find.byKey(const ValueKey('radar-policy-title-p1')),
        findsOneWidget,
      );
      expect(find.text('暂无关联动态'), findsOneWidget);
      expect(find.text('测试事件：核对重疾定义'), findsNothing);
      expectNoReport();
    },
  );

  test(
    'scoped endpoint refuses an event containing another policy clauses',
    () async {
      final radar = RadarApi(
        accessToken: () => 't',
        client: MockClient(
          (r) async => radarResponse({
            'policy': radarPolicyCardJson(id: 'p2'),
            'summary': null,
            'events': [radarEventJson(detail: true)],
          }),
        ),
      );
      await expectLater(radar.policy('p2'), throwsA(isA<RadarApiException>()));
    },
  );

  test('clearing a session drops late private policy lists', () async {
    final reply = Completer<http.Response>();
    final controller = RadarController(
      RadarApi(accessToken: () => 't', client: MockClient((r) => reply.future)),
    );
    addTearDown(controller.dispose);
    final read = controller.loadPolicies();
    controller.clear();
    reply.complete(
      radarResponse({
        'policies': [radarPolicyCardJson()],
      }),
    );
    await read;
    expect(controller.policies, isEmpty);
    expect(controller.policiesLoading, isFalse);
  });

  testWidgets('logout clears the selected policy and related events', (
    tester,
  ) async {
    SharedPreferences.setMockInitialValues({});
    final session = AuthSession(
      api: AuthApi(
        client: MockClient(
          (r) async => radarResponse({
            'access_token': 't',
            'token_type': 'bearer',
            'user': {'id': 'u', 'phone': '13800138000'},
          }),
        ),
      ),
    );
    await session.loginMock();
    final radar = RadarApi(
      accessToken: () => session.accessToken,
      client: MockClient(
        (r) async => radarResponse({
          'policy': radarPolicyCardJson(),
          'summary': summary('p1'),
          'events': [radarEventJson(detail: true)],
        }),
      ),
    );
    await show(
      tester,
      RadarPolicyPage(policyId: 'p1', api: radar, session: session),
    );
    expect(find.text('保障产品p1'), findsOneWidget);
    expect(find.text('测试事件：核对重疾定义'), findsOneWidget);
    await session.logout();
    await tester.pumpAndSettle();
    expect(find.text('保障产品p1'), findsNothing);
    expect(find.text('测试事件：核对重疾定义'), findsNothing);
    expect(find.text('登录状态已变化，请返回保单列表'), findsOneWidget);
  });
}
