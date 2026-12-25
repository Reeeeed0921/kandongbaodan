import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/pages/membership_page.dart';
import 'package:policy_lens/pages/radar_discovery_page.dart';
import 'package:policy_lens/services/payment_api.dart';
import 'package:policy_lens/services/payment_window_stub.dart';
import 'package:policy_lens/services/radar_api.dart';
import 'radar_discovery_test.dart' as discovery;

Map<String, dynamic> status({
  bool active = false,
  int remaining = 2,
  bool expired = false,
  bool radarPreview = false,
  bool radarUnlimited = false,
}) => {
  'active': active,
  'radar_preview': radarPreview,
  'radar_unlimited': radarUnlimited,
  'expires_at': active || expired ? '2026-12-14T00:00:00Z' : null,
  'analysis_remaining': active ? 3 : 0,
  'analysis_total': 3,
  'radar_daily_limit': radarUnlimited ? 0 : 2,
  'radar_used_today': radarUnlimited ? 0 : 2 - remaining,
  'radar_remaining_today': radarUnlimited
      ? 0
      : active || radarPreview
      ? remaining
      : 0,
  'available': true,
  'environment': 'sandbox',
  'sku': 'membership_month',
  'subject': '月度会员（沙箱测试，30天）',
  'amount': '0.02',
  'order': null,
};
Map<String, dynamic> order() => {
  'id': 'member-order',
  'policy_id': null,
  'sku': 'membership_month',
  'subject': '月度会员',
  'amount': '0.02',
  'status': 'PAID',
};
http.Response response(Object? json, [int code = 200]) => http.Response(
  jsonEncode(json),
  code,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

class Checkout implements PaymentWindow {
  bool submitted = false;
  @override
  bool get opened => true;
  @override
  void close() {}
  @override
  void submit(String html, String environment) {
    expect(environment, 'sandbox');
    submitted = true;
  }
}

void largeScreen(WidgetTester tester) {
  tester.view.physicalSize = const Size(900, 1500);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
}

void main() {
  test(
    'optional unlimited flag defaults false and does not grant membership',
    () {
      final oldResponse = status()..remove('radar_unlimited');
      expect(MembershipStatus.fromJson(oldResponse).radarUnlimited, isFalse);
      final unlimited = MembershipStatus.fromJson(
        status(radarPreview: true, radarUnlimited: true),
      );
      expect(unlimited.radarUnlimited, isTrue);
      expect(unlimited.active, isFalse);
      expect(unlimited.analysisRemaining, 0);
      expect(unlimited.radarDailyLimit, 0);
      expect(unlimited.radarRemainingToday, 0);
    },
  );

  testWidgets(
    'server authorized unlimited test account can search more than twice with zero counters',
    (tester) async {
      largeScreen(tester);
      var posts = 0;
      final api = RadarApi(
        accessToken: () => 'test-account-token',
        client: MockClient((request) async {
          if (request.url.path.endsWith('/membership')) {
            return response(status(radarPreview: true, radarUnlimited: true));
          }
          if (request.url.path.endsWith('/latest')) return response(null);
          if (request.method == 'POST') {
            posts++;
            expect(
              jsonDecode(request.body)['force_refresh'] == true,
              posts > 1,
            );
          }
          return response(discovery.job());
        }),
      );
      await tester.pumpWidget(MaterialApp(home: RadarDiscoveryPage(api: api)));
      await tester.pumpAndSettle();
      expect(find.text('测试账号 · 雷达搜索不限次数'), findsOneWidget);
      expect(
        find.text('测试账号可不限次数搜索，含重新搜索。查看已有结果不会重新发起搜索。每次最多读取3篇来源。'),
        findsOneWidget,
      );
      expect(find.text('您还不是会员，没有搜索机会'), findsNothing);
      for (var index = 0; index < 4; index++) {
        await tester.tap(find.text(index == 0 ? '搜索动态' : '重新搜索'));
        await tester.pumpAndSettle();
        expect(posts, index + 1);
        expect(find.text('测试账号 · 雷达搜索不限次数'), findsOneWidget);
        expect(find.text('今日搜索机会已用完，请明天再试'), findsNothing);
        expect(find.textContaining('0 / 0'), findsNothing);
      }
      await tester.tap(find.text('刷新测试账号状态'));
      await tester.pumpAndSettle();
      expect(posts, 4);
      expect(find.text('会员已开通'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'active member test account renders unlimited radar without changing analysis quota',
    (tester) async {
      largeScreen(tester);
      final api = PaymentApi(
        accessToken: () => 'test-account-token',
        client: MockClient(
          (request) async => response(
            status(active: true, radarPreview: true, radarUnlimited: true),
          ),
        ),
      );
      await tester.pumpWidget(MaterialApp(home: MembershipPage(api: api)));
      await tester.pumpAndSettle();
      expect(find.text('测试账号 · 雷达搜索不限次数'), findsOneWidget);
      expect(find.text('保单分析剩余 3 / 3 份'), findsOneWidget);
      expect(find.textContaining('0 / 0'), findsNothing);
      expect(find.byKey(const ValueKey('buy-membership')), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  test(
    'optional radar preview does not change membership or analysis credits',
    () {
      final legacy = status()..remove('radar_preview');
      expect(MembershipStatus.fromJson(legacy).radarPreview, isFalse);
      final preview = MembershipStatus.fromJson(status(radarPreview: true));
      expect(preview.radarPreview, isTrue);
      expect(preview.active, isFalse);
      expect(preview.analysisRemaining, 0);
      expect(preview.radarRemainingToday, 2);
    },
  );

  testWidgets(
    'nonmember local preview searches twice including fresh search without buying membership',
    (tester) async {
      largeScreen(tester);
      var remaining = 2, posts = 0;
      final api = RadarApi(
        accessToken: () => 'preview-token',
        client: MockClient((request) async {
          if (request.url.path.endsWith('/membership')) {
            return response({
              ...status(radarPreview: true, remaining: remaining),
              'available': false,
            });
          }
          if (request.url.path.endsWith('/latest')) return response(null);
          if (request.method == 'POST') {
            posts++;
            expect(
              jsonDecode(request.body)['force_refresh'] == true,
              posts > 1,
            );
            remaining--;
          }
          return response(discovery.job());
        }),
      );
      await tester.pumpWidget(MaterialApp(home: RadarDiscoveryPage(api: api)));
      await tester.pumpAndSettle();
      expect(find.text('本机体验 · 今日搜索剩余 2 / 2 次'), findsOneWidget);
      expect(
        find.textContaining('本机体验每天可搜索2次，含重新搜索，按北京时间每日重置'),
        findsOneWidget,
      );
      expect(find.text('您还不是会员，没有搜索机会'), findsNothing);
      expect(find.text('升级会员'), findsNothing);
      expect(posts, 0);
      await tester.tap(find.text('搜索动态'));
      await tester.pumpAndSettle();
      expect(posts, 1);
      expect(find.text('本机体验 · 今日搜索剩余 1 / 2 次'), findsOneWidget);
      await tester.tap(find.text('重新搜索'));
      await tester.pumpAndSettle();
      expect(posts, 2);
      expect(find.text('本机体验 · 今日搜索剩余 0 / 2 次'), findsOneWidget);
      await tester.tap(find.text('重新搜索'));
      await tester.pumpAndSettle();
      expect(posts, 2);
      expect(find.text('今日搜索机会已用完，请明天再试'), findsOneWidget);
      expect(find.text('会员已开通'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'account switch between discovery and membership drops the old result and quota',
    (tester) async {
      largeScreen(tester);
      var token = 'first';
      var membershipReads = 0;
      final api = RadarApi(
        accessToken: () => token,
        client: MockClient((request) async {
          if (request.url.path.endsWith('/membership')) {
            membershipReads++;
            if (membershipReads == 3) token = 'second';
            return response(status(radarPreview: true));
          }
          if (request.url.path.endsWith('/latest')) return response(null);
          return response(discovery.job());
        }),
      );
      await tester.pumpWidget(MaterialApp(home: RadarDiscoveryPage(api: api)));
      await tester.pumpAndSettle();
      await tester.tap(find.text('搜索动态'));
      await tester.pumpAndSettle();
      expect(membershipReads, 3);
      expect(find.text('测试网页：保险监管公告'), findsNothing);
      expect(find.byKey(const ValueKey('radar-daily-quota')), findsNothing);
      expect(find.text('登录状态已变化，请重新打开联网发现'), findsOneWidget);
      expect(find.text('正在搜索与分析'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'zero local preview quota still restores cached results without starting work',
    (tester) async {
      largeScreen(tester);
      var posts = 0, reads = 0;
      final api = RadarApi(
        accessToken: () => 'preview-token',
        client: MockClient((request) async {
          if (request.url.path.endsWith('/membership')) {
            return response(status(radarPreview: true, remaining: 0));
          }
          if (request.url.path.endsWith('/favorites')) return response({'items': []});
          if (request.method == 'POST') posts++;
          reads++;
          return response({...discovery.job(), 'cached': true});
        }),
      );
      await tester.pumpWidget(MaterialApp(home: RadarDiscoveryPage(api: api)));
      await tester.pumpAndSettle();
      expect(reads, 1);
      expect(find.text('已复用近期搜索结果'), findsOneWidget);
      expect(find.text('测试网页：保险监管公告'), findsOneWidget);
      expect(find.text('本机体验 · 今日搜索剩余 0 / 2 次'), findsOneWidget);
      await tester.tap(find.text('重新搜索'));
      await tester.pumpAndSettle();
      expect(posts, 0);
      expect(reads, 1);
    },
  );

  testWidgets('terminal preview failure refreshes the server refunded quota', (
    tester,
  ) async {
    largeScreen(tester);
    var remaining = 2, posts = 0;
    final api = RadarApi(
      accessToken: () => 'preview-token',
      client: MockClient((request) async {
        if (request.url.path.endsWith('/membership')) {
          return response(status(radarPreview: true, remaining: remaining));
        }
        if (request.url.path.endsWith('/latest')) return response(null);
        if (request.method == 'POST') {
          posts++;
          remaining = 1;
          return response(discovery.job(status: 'running'), 202);
        }
        remaining = 2;
        return response(discovery.job(status: 'failed'));
      }),
    );
    await tester.pumpWidget(MaterialApp(home: RadarDiscoveryPage(api: api)));
    await tester.pumpAndSettle();
    await tester.tap(find.text('搜索动态'));
    await tester.pump();
    expect(find.text('本机体验 · 今日搜索剩余 1 / 2 次'), findsOneWidget);
    await tester.pump(const Duration(seconds: 2));
    await tester.pumpAndSettle();
    expect(find.text('本机体验 · 今日搜索剩余 2 / 2 次'), findsOneWidget);
    expect(posts, 1);
    expect(find.text('您还不是会员，没有搜索机会'), findsNothing);
    await tester.pumpWidget(const SizedBox());
  });

  testWidgets(
    'checkout opens at 0.02 and only server membership grants rights',
    (tester) async {
      largeScreen(tester);
      var active = false, creates = 0, queries = 0;
      final checkout = Checkout();
      final api = PaymentApi(
        accessToken: () => 'member-token',
        client: MockClient((r) async {
          expect(r.headers['Authorization'], 'Bearer member-token');
          if (r.url.path.endsWith('/membership')) {
            return response(status(active: active));
          }
          if (r.url.path.endsWith('/membership/payment')) {
            creates++;
            expect((jsonDecode(r.body) as Map).keys, ['idempotency_key']);
            return response({
              'order': {...order(), 'status': 'PENDING_PAYMENT'},
              'payment_html': '<form></form>',
            });
          }
          queries++;
          return response(
            order(),
          ); // Even PAID is insufficient until membership GET confirms.
        }),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: MembershipPage(api: api, checkoutWindow: () => checkout),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('¥0.02'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('buy-membership')));
      await tester.pumpAndSettle();
      expect(creates, 1);
      expect(checkout.submitted, isTrue);
      await tester.tap(find.byKey(const ValueKey('refresh-membership')));
      await tester.pumpAndSettle();
      expect(queries, 1);
      expect(find.text('会员已开通'), findsNothing);
      active = true;
      await tester.tap(find.byKey(const ValueKey('refresh-membership')));
      await tester.pumpAndSettle();
      expect(find.text('会员已开通'), findsOneWidget);
      expect(find.text('保单分析剩余 3 / 3 份'), findsOneWidget);
      expect(find.byKey(const ValueKey('buy-membership')), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('membership checkout window failure is visible and creates no order', (tester) async {
    largeScreen(tester);
    var creates = 0;
    final api = PaymentApi(accessToken: () => 'member-token', client: MockClient((r) async {
      if (r.url.path.endsWith('/membership')) return response(status());
      creates++;
      return response({}, 500);
    }));
    await tester.pumpWidget(MaterialApp(home: MembershipPage(
      api: api, checkoutWindow: () => throw StateError('browser failure'),
    )));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const ValueKey('buy-membership')));
    await tester.pumpAndSettle();
    expect(find.textContaining('收银台窗口无法打开'), findsOneWidget);
    expect(creates, 0);
  });

  for (final expired in [false, true]) {
    testWidgets(
      'nonmember radar blocks work and offers upgrade, expired=$expired',
      (tester) async {
        largeScreen(tester);
        var work = 0;
        final api = RadarApi(
          accessToken: () => 'token',
          client: MockClient((r) async {
            if (r.url.path.endsWith('/membership')) {
              return response(status(expired: expired));
            }
            work++;
            return response({'detail': 'unexpected'}, 503);
          }),
        );
        await tester.pumpWidget(
          MaterialApp(home: RadarDiscoveryPage(api: api)),
        );
        await tester.pumpAndSettle();
        expect(find.text('您还不是会员，没有搜索机会'), findsOneWidget);
        expect(find.text('升级会员'), findsOneWidget);
        await tester.tap(find.text('搜索动态'));
        await tester.pumpAndSettle();
        expect(work, 0);
        expect(find.textContaining('联网服务暂不可用'), findsNothing);
        expect(tester.takeException(), isNull);
      },
    );
  }

  testWidgets('member with zero quota can read history and cannot start work', (
    tester,
  ) async {
    largeScreen(tester);
    var posts = 0;
    final api = RadarApi(
      accessToken: () => 'token',
      client: MockClient((r) async {
        if (r.url.path.endsWith('/membership')) {
          return response(status(active: true, remaining: 0));
        }
        if (r.method == 'POST') posts++;
        return response(discovery.job());
      }),
    );
    await tester.pumpWidget(MaterialApp(home: RadarDiscoveryPage(api: api)));
    await tester.pumpAndSettle();
    expect(find.text('今日搜索机会：剩余 0 / 2 次'), findsOneWidget);
    expect(find.text('测试网页：保险监管公告'), findsOneWidget);
    await tester.tap(find.text('重新搜索'));
    await tester.pumpAndSettle();
    expect(posts, 0);
    expect(find.text('今日搜索机会已用完，请明天再试'), findsOneWidget);
  });

  testWidgets('search again requests a fresh job and refreshes server quota', (
    tester,
  ) async {
    largeScreen(tester);
    var remaining = 2;
    final api = RadarApi(
      accessToken: () => 'token',
      client: MockClient((r) async {
        if (r.url.path.endsWith('/membership')) {
          return response(status(active: true, remaining: remaining));
        }
        if (r.method == 'POST') {
          expect(jsonDecode(r.body)['force_refresh'], true);
          remaining--;
        }
        return response(discovery.job());
      }),
    );
    await tester.pumpWidget(MaterialApp(home: RadarDiscoveryPage(api: api)));
    await tester.pumpAndSettle();
    await tester.tap(find.text('重新搜索'));
    await tester.pumpAndSettle();
    expect(find.text('今日搜索机会：剩余 1 / 2 次'), findsOneWidget);
  });
}
