import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/testing.dart';
import 'package:policy_lens/pages/home_page.dart';
import 'package:policy_lens/pages/radar_page.dart';
import 'package:policy_lens/pages/radar_event_detail_page.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:policy_lens/services/radar_api.dart';
import 'fixtures/radar_fixtures.dart';
import 'radar_discovery_test.dart' as discovery;

void main() {
  PolicyApi policies() => PolicyApi(
    client: MockClient((_) async => radarResponse({'policies': []})),
  );
  Future<void> show(
    WidgetTester tester,
    Widget page, {
    double width = 393,
  }) async {
    tester.view.physicalSize = Size(width, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    await tester.pumpWidget(MaterialApp(home: Scaffold(body: page)));
    await tester.pumpAndSettle();
  }

  testWidgets(
    'returning from discovery reads the latest main radar data without another search',
    (tester) async {
      var policyReads = 0, related = 0, searches = 0;
      final api = RadarApi(
        accessToken: () => 'first',
        client: discovery.memberClient((r) async {
          if (r.method == 'POST') searches++;
          if (r.url.path.endsWith('/overview')) {
            return radarResponse(radarOverviewJson());
          }
          if (r.url.path.endsWith('/policies')) {
            policyReads++;
            return radarResponse({
              'policies': [radarPolicyCardJson(count: related)],
            });
          }
          return discovery.response(null);
        }),
      );
      await show(tester, RadarPage(api: api, policyApi: policies()));
      expect(policyReads, 1);
      await tester.tap(find.text('联网发现'));
      await tester.pumpAndSettle();
      related =
          1; // The server may have completed matching while this route was open.
      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(policyReads, 2);
      expect(searches, 0);
      await tester.ensureVisible(
        find.byKey(const ValueKey('radar-policy-card-p1')),
      );
      expect(find.text('关联动态 1 条'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'a discovery opened by an old account cannot trigger a new-account refresh',
    (tester) async {
      var token = 'first', policyReads = 0;
      final api = RadarApi(
        accessToken: () => token,
        client: discovery.memberClient((r) async {
          if (r.url.path.endsWith('/overview')) {
            return radarResponse(radarOverviewJson());
          }
          if (r.url.path.endsWith('/policies')) {
            policyReads++;
            return radarResponse({'policies': []});
          }
          return discovery.response(null);
        }),
      );
      await show(tester, RadarPage(api: api, policyApi: policies()));
      await tester.tap(find.text('联网发现'));
      await tester.pumpAndSettle();
      token = 'second';
      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(policyReads, 1);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'compact screen displays truthful empty and never scanned states',
    (tester) async {
      final api = RadarApi(
        accessToken: () => 't',
        client: MockClient(
          (r) async => radarResponse(
            r.url.path.endsWith('/policies')
                ? {'policies': []}
                : r.url.path.endsWith('/overview')
                ? {
                    ...radarOverviewJson(status: 'never_scanned'),
                    'monitored_policy_count': 0,
                    'last_scanned_at': null,
                  }
                : radarFeedJson(items: []),
          ),
        ),
      );
      await show(
        tester,
        RadarPage(api: api, policyApi: policies()),
        width: 320,
      );
      expect(find.text('暂无扫描记录'), findsOneWidget);
      expect(find.text('还没有保单'), findsOneWidget);
      expect(find.text('立即扫描'), findsNothing);
      expect(find.textContaining('未发现风险'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );
  testWidgets(
    'detail preserves clauses without AI and marks read; save propagates',
    (tester) async {
      final mutations = <Map>[];
      var read = false, saved = false;
      final api = RadarApi(
        accessToken: () => 't',
        client: MockClient((r) async {
          if (r.url.path.endsWith('/overview')) {
            return radarResponse(radarOverviewJson());
          }
          if (r.url.path.endsWith('/policies')) {
            return radarResponse({'policies': []});
          }
          if (r.url.path.endsWith('/feed')) {
            return radarResponse(radarFeedJson());
          }
          if (r.method == 'PATCH') {
            final body = jsonDecode(r.body) as Map;
            mutations.add(body);
            read = body['is_read'] as bool? ?? read;
            saved = body['is_saved'] as bool? ?? saved;
            return radarResponse(radarStateJson(read: read, saved: saved));
          }
          return radarResponse(radarEventJson(detail: true));
        }),
      );
      await show(tester, RadarPage(api: api, policyApi: policies()));
      expect(mutations, isEmpty);
      await tester.tap(find.text('行业动态'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('测试事件：核对重疾定义'));
      await tester.tap(find.text('测试事件：核对重疾定义'));
      await tester.pumpAndSettle();
      expect(mutations, [
        {'is_read': true},
      ]);
      await tester.scrollUntilVisible(
        find.text('合同匹配规则说明'),
        200,
        scrollable: find
            .descendant(
              of: find.byType(RadarEventDetailPage),
              matching: find.byType(Scrollable),
            )
            .first,
      );
      expect(find.text('关联解释暂未生成，可先查看合同原文与匹配说明。'), findsOneWidget);
      expect(find.text('测试合同原文：请核对完整疾病定义。'), findsOneWidget);
      await tester.tap(find.byTooltip('收藏事件'));
      await tester.pumpAndSettle();
      expect(mutations.last, {'is_saved': true});
      await tester.pageBack();
      await tester.pumpAndSettle();
      expect(find.byTooltip('取消收藏'), findsOneWidget);
      expect(find.text('未读'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );
  testWidgets('bottom dock radar destination opens actual feature', (
    tester,
  ) async {
    final api = RadarApi(
      accessToken: () => 't',
      client: MockClient(
        (r) async => radarResponse(
          r.url.path.endsWith('/overview')
              ? radarOverviewJson()
              : radarFeedJson(items: []),
        ),
      ),
    );
    await show(tester, MyHomePage(api: policies(), radarApi: api));
    await tester.tap(find.text('雷达'));
    await tester.pumpAndSettle();
    expect(find.text('保障雷达'), findsOneWidget);
    expect(find.text('页面正在开发中'), findsNothing);
    expect(tester.takeException(), isNull);
  });
}
