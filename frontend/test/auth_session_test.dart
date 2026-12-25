import 'dart:convert';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/services/auth_api.dart';
import 'package:policy_lens/services/auth_session.dart';
import 'package:shared_preferences/shared_preferences.dart';

http.Response jsonResponse(Object value, [int status = 200]) =>
    http.Response(jsonEncode(value), status);

void main() {
  test(
    'session persists, restores, invalidates, and logs out locally',
    () async {
      SharedPreferences.setMockInitialValues({});
      var unauthorized = false;
      final api = AuthApi(
        baseUrl: 'http://localhost:8000',
        client: MockClient((request) async {
          if (request.url.path.endsWith('/sms/verify')) {
            return jsonResponse({
              'access_token': 'token-1',
              'token_type': 'bearer',
              'user': {'id': 'u1', 'phone': '13800138000'},
            });
          }
          if (request.url.path.endsWith('/me')) {
            return unauthorized
                ? http.Response('', 401)
                : jsonResponse({'id': 'u1', 'phone': '13800138000'});
          }
          return http.Response('', 204);
        }),
      );

      final session = AuthSession(api: api);
      await session.restore();
      expect(session.isAuthenticated, isFalse);
      await session.loginWithCode('13800138000', '123456');
      expect(session.user?.maskedPhone, '138****8000');

      final restored = AuthSession(api: api);
      await restored.restore();
      expect(restored.isAuthenticated, isTrue);
      await restored.invalidateIfCurrent('other-token');
      expect(restored.isAuthenticated, isTrue);
      await restored.invalidateIfCurrent('token-1');
      expect(restored.isAuthenticated, isFalse);

      await session.logout();
      expect(session.isAuthenticated, isFalse);

      await session.loginWithCode('13800138000', '123456');
      unauthorized = true;
      final expired = AuthSession(api: api);
      await expired.restore();
      expect(expired.isAuthenticated, isFalse);
    },
  );
}
