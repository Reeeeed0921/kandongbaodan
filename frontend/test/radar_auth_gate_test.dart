import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:policy_lens/main.dart';
import 'package:policy_lens/pages/radar_event_detail_page.dart';
import 'package:policy_lens/services/auth_api.dart';
import 'package:policy_lens/services/auth_session.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:policy_lens/services/radar_api.dart';
import 'fixtures/radar_fixtures.dart';

void main() {
  testWidgets(
    'expired detail mutation clears private routes and returns to login',
    (tester) async {
      tester.view.physicalSize = const Size(393, 852);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      SharedPreferences.setMockInitialValues({});
      final session = AuthSession(
        api: AuthApi(
          client: MockClient(
            (_) async => radarResponse({
              'access_token': 'test-session',
              'token_type': 'bearer',
              'user': {'id': 'u1', 'phone': '13800138000'},
            }),
          ),
        ),
      );
      await session.loginMock();
      final radar = RadarApi(
        accessToken: () => session.accessToken,
        onUnauthorized: session.invalidateIfCurrent,
        client: MockClient((r) async {
          if (r.method == 'PATCH') {
            return radarResponse({'detail': 'expired'}, 401);
          }
          if (r.url.path.endsWith('/overview')) {
            return radarResponse(radarOverviewJson());
          }
          if (r.url.path.endsWith('/policies')) {
            return radarResponse({'policies': []});
          }
          if (r.url.path.endsWith('/feed')) {
            return radarResponse(radarFeedJson());
          }
          return radarResponse(radarEventJson(detail: true));
        }),
      );
      final policies = PolicyApi(
        client: MockClient((_) async => radarResponse({'policies': []})),
      );
      await tester.pumpWidget(
        MyApp(session: session, api: policies, radarApi: radar),
      );
      await tester.pumpAndSettle();
      await tester.tap(find.text('雷达'));
      await tester.pumpAndSettle();
      await tester.tap(find.text('行业动态'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('测试事件：核对重疾定义'));
      await tester.tap(find.text('测试事件：核对重疾定义'));
      await tester.pumpAndSettle();
      expect(session.isAuthenticated, isFalse);
      expect(find.text('密码登录'), findsOneWidget);
      expect(find.byType(RadarEventDetailPage), findsNothing);
      expect(find.textContaining('测试合同原文'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );
}
