import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/pages/login_page.dart';
import 'package:policy_lens/services/auth_api.dart';
import 'package:policy_lens/services/auth_session.dart';
import 'package:shared_preferences/shared_preferences.dart';

void main() {
  testWidgets('password login does not request a text message', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final requests = <String>[];
    final session = AuthSession(
      api: AuthApi(
        baseUrl: 'http://localhost:8000',
        client: MockClient((request) async {
          requests.add(request.url.path);
          return http.Response(
            jsonEncode({
              'access_token': 'test-token',
              'token_type': 'bearer',
              'user': {'id': 'u1', 'phone': '13800138000'},
            }),
            200,
          );
        }),
      ),
    );
    await tester.pumpWidget(MaterialApp(home: LoginPage(session: session)));
    await tester.enterText(find.byType(TextField).at(0), '13800138000');
    await tester.enterText(find.byType(TextField).at(1), 'password123');
    await tester.ensureVisible(find.text('登录'));
    await tester.tap(find.text('登录'));
    await tester.pumpAndSettle();
    expect(session.isAuthenticated, isTrue);
    expect(requests, ['/api/v1/auth/password/login']);
    expect(find.text('获取验证码'), findsNothing);
  });

  testWidgets('registration requests code and sets a password', (tester) async {
    SharedPreferences.setMockInitialValues({});
    final requests = <String>[];
    final session = AuthSession(
      api: AuthApi(
        baseUrl: 'http://localhost:8000',
        client: MockClient((request) async {
          requests.add(request.url.path);
          if (request.url.path.endsWith('/code'))
            return http.Response('{}', 200);
          return http.Response(
            jsonEncode({
              'access_token': 'test-token',
              'token_type': 'bearer',
              'user': {'id': 'u1', 'phone': '13800138000'},
            }),
            200,
          );
        }),
      ),
    );
    await tester.pumpWidget(MaterialApp(home: LoginPage(session: session)));
    await tester.ensureVisible(find.text('注册账号'));
    await tester.tap(find.text('注册账号'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).at(0), '13800138000');
    await tester.ensureVisible(find.text('获取验证码'));
    await tester.tap(find.text('获取验证码'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).at(1), '123456');
    await tester.enterText(find.byType(TextField).at(2), 'password123');
    await tester.enterText(find.byType(TextField).at(3), 'password123');
    await tester.ensureVisible(find.text('注册并登录'));
    await tester.tap(find.text('注册并登录'));
    await tester.pumpAndSettle();
    expect(session.isAuthenticated, isTrue);
    expect(requests, [
      '/api/v1/auth/password/code',
      '/api/v1/auth/password/set',
    ]);
  });
}
