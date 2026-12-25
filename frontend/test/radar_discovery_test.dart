import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/pages/radar_discovery_page.dart';
import 'package:policy_lens/services/radar_api.dart';

Map<String, dynamic> job({String status = 'completed'}) => {
  'id': 'job-1',
  'category': 'regulation',
  'lookback_days': 90,
  'status': status,
  'stage': status == 'running' ? 'reading' : 'finished',
  'message': status == 'running' ? '正在读取来源正文' : '已完成联网发现',
  'checked_count': 1,
  'cached': false,
  'items': status == 'running'
      ? []
      : [
          {
            'title': '测试网页：保险监管公告',
            'url': 'https://example.org/source',
            'site_name': 'example.org',
            'published_on': '2026-11-09',
            'date_basis': '原文标注',
            'content': '完整来源正文和末尾限定条件。',
            'evidence_quote': '末尾限定条件。',
            'event_type': 'regulation',
            'analysis_status': 'completed',
          },
        ],
};
http.Response response(Object? data, [int status = 200]) => http.Response(
  jsonEncode(data),
  status,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

MockClient memberClient(Future<http.Response> Function(http.Request) handler) =>
    MockClient((request) async {
      if (request.url.path.endsWith('/membership')) {
        return response({
          'active': true,
          'expires_at': '2026-12-14T00:00:00Z',
          'analysis_remaining': 3,
          'analysis_total': 3,
          'radar_daily_limit': 2,
          'radar_used_today': 0,
          'radar_remaining_today': 2,
          'available': true,
          'environment': 'sandbox',
          'sku': 'membership_month',
          'subject': '月度会员',
          'amount': '0.02',
          'order': null,
        });
      }
      return handler(request);
    });

void main() {
  test(
    'explicit POST sends category with bearer; restoring latest never starts search',
    () async {
      final seen = <http.Request>[];
      final api = RadarApi(
        accessToken: () => 'token',
        client: memberClient((r) async {
          seen.add(r);
          return response(r.url.path.endsWith('/latest') ? null : job());
        }),
      );
      expect(await api.latestDiscovery(category: 'regulation'), isNull);
      final result = await api.discover(category: 'regulation');
      expect(result.items.single.content, contains('限定条件'));
      expect(seen.map((r) => r.method), ['GET', 'POST']);
      expect(jsonDecode(seen.last.body), {
        'category': 'regulation',
        'lookback_days': 90,
      });
      expect(seen.last.headers['Authorization'], 'Bearer token');
    },
  );

  testWidgets(
    '320px entry needs a click, prevents double submits and polls results',
    (tester) async {
      tester.view.physicalSize = const Size(320, 1100);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      var posts = 0, reads = 0;
      final api = RadarApi(
        accessToken: () => 'token',
        client: memberClient((r) async {
          if (r.method == 'POST') {
            posts++;
            return response(job(status: 'running'), 202);
          }
          if (r.url.path.endsWith('/latest')) return response(null);
          if (r.url.path.endsWith('/favorites')) return response({'items': []});
          reads++;
          return response(job());
        }),
      );
      await tester.pumpWidget(MaterialApp(home: RadarDiscoveryPage(api: api)));
      await tester.pumpAndSettle();
      expect(posts, 0);
      await tester.tap(find.text('搜索动态'));
      await tester.pump();
      expect(posts, 1);
      expect(find.text('正在搜索与分析'), findsOneWidget);
      expect(
        tester.widget<FilledButton>(find.byType(FilledButton)).onPressed,
        isNull,
      );
      await tester.pump(const Duration(seconds: 2));
      await tester.pumpAndSettle();
      expect(reads, 1);
      await tester.scrollUntilVisible(
        find.text('查看原文'),
        150,
        scrollable: find
            .descendant(
              of: find.byType(ListView).first,
              matching: find.byType(Scrollable),
            )
            .first,
      );
      await tester.tap(find.text('查看原文'));
      await tester.pumpAndSettle();
      expect(find.text('完整来源正文和末尾限定条件。'), findsOneWidget);
      expect(posts, 1);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'restores finished results without paid requests and marks review state',
    (tester) async {
      var posts = 0;
      final api = RadarApi(
        accessToken: () => 'token',
        client: memberClient((r) async {
          if (r.method == 'POST') posts++;
          return response(job());
        }),
      );
      await tester.pumpWidget(MaterialApp(home: RadarDiscoveryPage(api: api)));
      await tester.pumpAndSettle();
      expect(posts, 0);
      expect(find.textContaining('尚未人工核实'), findsOneWidget);
      await tester.scrollUntilVisible(
        find.text('测试网页：保险监管公告'),
        150,
        scrollable: find
            .descendant(
              of: find.byType(ListView).first,
              matching: find.byType(Scrollable),
            )
            .first,
      );
      expect(find.text('测试网页：保险监管公告'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('failed status read offers retry instead of endless polling', (
    tester,
  ) async {
    final api = RadarApi(
      accessToken: () => 'token',
      client: memberClient((r) async {
        if (r.url.path.endsWith('/latest')) {
          return response(job(status: 'running'));
        }
        return response({'detail': 'private failure'}, 503);
      }),
    );
    await tester.pumpWidget(MaterialApp(home: RadarDiscoveryPage(api: api)));
    await tester.pump();
    await tester.pump(const Duration(seconds: 2));
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('重新读取状态'), findsOneWidget);
    expect(find.textContaining('private failure'), findsNothing);
    await tester.pumpWidget(const SizedBox());
    await tester.pump(const Duration(seconds: 10));
    expect(tester.takeException(), isNull);
  });

  test(
    'late response from previous account is rejected for paid discovery too',
    () async {
      var token = 'first';
      final pending = Completer<http.Response>();
      final api = RadarApi(
        accessToken: () => token,
        client: memberClient((_) => pending.future),
      );
      final future = api.discover(category: 'regulation');
      token = 'second';
      pending.complete(response(job()));
      await expectLater(future, throwsA(isA<RadarApiException>()));
    },
  );
}
