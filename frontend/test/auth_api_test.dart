import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/services/auth_api.dart';
import 'package:policy_lens/services/policy_api.dart';

http.Response jsonResponse(Object value, [int status = 200]) =>
    http.Response(jsonEncode(value), status);

const credentials = {
  'access_token': 'test-token',
  'token_type': 'bearer',
  'user': {'id': 'user-1', 'phone': '13800138000'},
};

void main() {
  test(
    'SMS login, me, logout and mock login use the agreed contract',
    () async {
      final requests = <http.Request>[];
      final api = AuthApi(
        baseUrl: 'http://localhost:8000',
        client: MockClient((request) async {
          requests.add(request);
          if (request.url.path.endsWith('/me')) {
            return jsonResponse(credentials['user']!);
          }
          if (request.url.path.endsWith('/logout')) {
            return http.Response('', 204);
          }
          if (request.url.path.endsWith('/sms/request')) {
            return http.Response('', 204);
          }
          return jsonResponse(credentials);
        }),
      );

      await api.requestCode('13800138000');
      final signedIn = await api.verifyCode('13800138000', '123456');
      final user = await api.me(signedIn.accessToken);
      await api.logout(signedIn.accessToken);
      final mock = await api.mockLogin();

      expect(signedIn.user.id, 'user-1');
      expect(user.maskedPhone, '138****8000');
      expect(
        const AuthUser(id: 'mock', phone: '00000000000').maskedPhone,
        '测试账号',
      );
      expect(mock.accessToken, 'test-token');
      expect(requests.map((request) => request.url.path), [
        '/api/v1/auth/sms/request',
        '/api/v1/auth/sms/verify',
        '/api/v1/auth/me',
        '/api/v1/auth/logout',
        '/api/v1/auth/mock-login',
      ]);
      expect(jsonDecode(requests[0].body), {'phone': '13800138000'});
      expect(jsonDecode(requests[1].body), {
        'phone': '13800138000',
        'code': '123456',
      });
      expect(requests[2].headers['Authorization'], 'Bearer test-token');
      expect(requests[3].headers['Authorization'], 'Bearer test-token');
    },
  );

  test('SMS unavailable and malformed login have safe messages', () async {
    final unavailable = AuthApi(
      baseUrl: 'http://localhost:8000',
      client: MockClient((_) async => jsonResponse({'detail': 'secret'}, 503)),
    );
    await expectLater(
      unavailable.requestCode('13800138000'),
      throwsA(
        isA<AuthApiException>().having(
          (error) => error.userMessage,
          'message',
          contains('短信服务暂未开通'),
        ),
      ),
    );

    final malformed = AuthApi(
      baseUrl: 'http://localhost:8000',
      client: MockClient((_) async => jsonResponse({'access_token': 'abc'})),
    );
    await expectLater(
      malformed.verifyCode('13800138000', '123456'),
      throwsA(isA<AuthApiException>()),
    );
  });

  test(
    'policy reads, upload, PDF and delete send bearer without URL token',
    () async {
      final requests = <http.Request>[];
      final api = PolicyApi(
        baseUrl: 'http://localhost:8000',
        accessToken: () => 'test-token',
        client: MockClient((request) async {
          requests.add(request);
          if (request.url.path.endsWith('/upload-batch')) {
            return jsonResponse({
              'policy_id': 'p1',
              'original_filename': 'contract.pdf',
              'status': 'uploaded',
            });
          }
          if (request.url.path.endsWith('/document')) {
            return http.Response.bytes([37, 80, 68, 70], 200);
          }
          if (request.method == 'DELETE') return http.Response('', 204);
          return jsonResponse({'policies': <Object>[]});
        }),
      );

      await api.listPolicies();
      await api.uploadFiles([
        UploadAttachment(
          name: 'contract.pdf',
          bytes: Uint8List.fromList([37, 80, 68, 70]),
        ),
      ]);
      expect(await api.getDocumentBytes('p1'), [37, 80, 68, 70]);
      await api.deletePolicy('p1');

      expect(requests, hasLength(4));
      for (final request in requests) {
        expect(request.headers['Authorization'], 'Bearer test-token');
        expect(request.url.query, isEmpty);
      }
    },
  );

  test('policy 401 notifies the auth gate with the failed token', () async {
    String? invalidated;
    final api = PolicyApi(
      baseUrl: 'http://localhost:8000',
      accessToken: () => 'expired-token',
      onUnauthorized: (token) async => invalidated = token,
      client: MockClient((_) async => http.Response('', 401)),
    );
    await expectLater(api.listPolicies(), throwsA(isA<PolicyApiException>()));
    expect(invalidated, 'expired-token');
  });
}
