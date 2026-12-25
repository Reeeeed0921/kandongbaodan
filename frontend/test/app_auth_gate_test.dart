import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/main.dart';
import 'package:policy_lens/services/auth_api.dart';
import 'package:policy_lens/services/auth_session.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  testWidgets('expired policy credential returns to phone login', (
    tester,
  ) async {
    SharedPreferences.setMockInitialValues({});
    final session = AuthSession(
      api: AuthApi(
        baseUrl: 'http://localhost:8000',
        client: MockClient(
          (_) async => http.Response(
            jsonEncode({
              'access_token': 'expired-token',
              'token_type': 'bearer',
              'user': {'id': 'u1', 'phone': '13800138000'},
            }),
            200,
          ),
        ),
      ),
    );
    await session.loginMock();
    final policies = PolicyApi(
      baseUrl: 'http://localhost:8000',
      accessToken: () => session.accessToken,
      onUnauthorized: session.invalidateIfCurrent,
      client: MockClient((_) async => http.Response('', 401)),
    );

    await tester.pumpWidget(MyApp(session: session, api: policies));
    await tester.pumpAndSettle();

    expect(session.isAuthenticated, isFalse);
    expect(find.text('密码登录'), findsOneWidget);
    expect(find.text('从一份保单开始'), findsNothing);
  });
}
