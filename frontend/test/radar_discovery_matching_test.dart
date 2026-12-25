import 'package:flutter_test/flutter_test.dart';
import 'package:http/testing.dart';
import 'package:policy_lens/pages/radar_policy_page.dart';
import 'package:policy_lens/services/radar_api.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'fixtures/radar_fixtures.dart';
import 'radar_policy_test.dart' as policy;
import 'widget_test.dart' as fixture;

Map<String, dynamic> privateEvent({String id = 'p1'}) => {
  'policy_id': id,
  'source_id': 'source1',
  'title': '公开资讯：疾病定义争议',
  'url': 'https://example.com/source',
  'site_name': 'example.com',
  'published_on': null,
  'date_basis': '日期未提供',
  'event_type': 'claim_dispute',
  'source_status': 'unverified',
  'evidence_quote': '资讯中的疾病定义争议原文，尚未作真实性核实。',
  'match_reason': '具体事件要素与本合同条款对应。',
  'matched_topics': ['疾病定义'],
  'clauses': [
    {
      'evidence_id': 'E1',
      'chunk_id': 'p1-c1',
      'page_start': 2,
      'page_end': 3,
      'section_title': null,
      'excerpt': '当前保单的恶性肿瘤定义条款。',
      'match_reason': null,
      'relevance_reason': null,
    },
  ],
};

Map<String, dynamic> result({bool matched = true, String eventPolicy = 'p1'}) =>
    {
      'policy': {
        ...radarPolicyCardJson(count: matched ? 1 : 0),
        'discovery_check': {
          'status': matched ? 'matched' : 'no_evidence',
          'source_count': 3,
          'checked_count': 3,
          'matched_count': matched ? 1 : 0,
          'insufficient_count': matched ? 2 : 3,
          'failed_count': 0,
          'last_checked_at': null,
        },
      },
      'summary': policy.summary('p1'),
      'events': [],
      'discovery_events': matched ? [privateEvent(id: eventPolicy)] : [],
    };

void main() {
  testWidgets(
    'private matches show unverified provenance and scoped clauses without the full report',
    (tester) async {
      final paths = <String>[];
      final api = RadarApi(
        accessToken: () => 't',
        client: MockClient((r) async => radarResponse(result())),
      );
      final documents = PolicyApi(
        accessToken: () => 't',
        client: MockClient((r) async {
          paths.add(r.url.path);
          return radarResponse(fixture.document);
        }),
      );
      await policy.show(
        tester,
        RadarPolicyPage(policyId: 'p1', api: api, policyApi: documents),
      );
      expect(find.text('暂无关联动态'), findsNothing);
      expect(find.textContaining('来源未核实'), findsOneWidget);
      policy.expectNoReport();
      await tester.tap(find.text('公开资讯：疾病定义争议'));
      await tester.pumpAndSettle();
      expect(find.text('资讯中的疾病定义争议原文，尚未作真实性核实。'), findsOneWidget);
      expect(find.text('当前保单的恶性肿瘤定义条款。'), findsOneWidget);
      await tester.tap(find.text('查看原文 · 第 2–3 页'));
      await tester.pumpAndSettle();
      expect(paths, ['/api/v1/policies/p1/document-text']);
      expect(find.text('第二页等待期原文'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  test('private evidence from another policy is rejected', () async {
    final api = RadarApi(
      accessToken: () => 't',
      client: MockClient((r) async => radarResponse(result(eventPolicy: 'p2'))),
    );
    await expectLater(api.policy('p1'), throwsA(isA<RadarApiException>()));
  });

  testWidgets(
    'local comparison reads new results without calling search or generation',
    (tester) async {
      var matched = false;
      final calls = <String>[];
      final api = RadarApi(
        accessToken: () => 't',
        client: MockClient((r) async {
          calls.add('${r.method} ${r.url.path}');
          if (r.method == 'POST') {
            expect(r.url.path, '/api/v1/radar/discovery/match-policies');
            matched = true;
            return radarResponse({'status': 'completed'});
          }
          return radarResponse(result(matched: matched));
        }),
      );
      await policy.show(tester, RadarPolicyPage(policyId: 'p1', api: api));
      expect(find.text('已比对 3 条，暂未找到合同依据'), findsOneWidget);
      await tester.tap(find.text('比对已有资讯'));
      await tester.pumpAndSettle();
      expect(find.text('公开资讯：疾病定义争议'), findsOneWidget);
      expect(calls, [
        'GET /api/v1/radar/policies/p1',
        'POST /api/v1/radar/discovery/match-policies',
        'GET /api/v1/radar/policies/p1',
      ]);
      policy.expectNoReport();
    },
  );
}
