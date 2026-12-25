// Local UI review only. Production continues to use lib/main.dart.
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'package:policy_lens/main.dart';
import 'package:policy_lens/services/auth_api.dart';
import 'package:policy_lens/services/auth_session.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:policy_lens/services/radar_api.dart';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();
  // An in-memory store keeps preview credentials out of the real login store.
  // This standalone UI test harness intentionally uses the test-only store.
  // ignore: invalid_use_of_visible_for_testing_member
  SharedPreferences.setMockInitialValues({});
  final session = AuthSession(
    api: AuthApi(
      client: MockClient(
        (_) async => _json({
          'access_token': 'local-preview-only',
          'token_type': 'bearer',
          'user': {'id': 'local-preview', 'phone': '00000000000'},
        }),
      ),
    ),
  );
  await session.loginMock();
  final api = PolicyApi(
    client: MockClient((request) async {
      if (request.method == 'GET' && request.url.path == '/api/v1/policies') {
        return _json({
          'policies': const bool.fromEnvironment('KDBD_BACKGROUND_REVIEW')
              ? List.generate(
                  3,
                  (i) => {
                    'policy_id': 'background-review-$i',
                    'original_filename': i < 2
                        ? '本地背景预览样例 ${i + 1}（模拟）— 非真实保单，仅用于背景滚动校验.pdf'
                        : '本地背景预览样例 ${i + 1}（模拟）.pdf',
                    'status': 'ready',
                  },
                )
              : <Object>[],
        });
      }
      return _json({'detail': '本地界面预览未连接后端'}, 503);
    }),
  );
  runApp(
    Banner(
      message: '本地预览',
      // Banner paints its own paragraph outside MaterialApp's text theme.
      textStyle: const TextStyle(
        fontFamily: 'InsuredSans',
        color: Color(0xFFFFFFFF),
        fontSize: 12,
        fontWeight: FontWeight.w900,
        height: 1,
      ),
      location: BannerLocation.topEnd,
      textDirection: TextDirection.ltr,
      layoutDirection: TextDirection.ltr,
      child: MyApp(
        session: session,
        api: api,
        radarApi: createPreviewRadarApi(session),
      ),
    ),
  );
}

http.Response _json(Object body, [int status = 200]) => http.Response(
  jsonEncode(body),
  status,
  headers: {'content-type': 'application/json; charset=utf-8'},
);

/// Preview is offline for Radar as well as policies. No production data is seeded.
RadarApi createPreviewRadarApi(AuthSession session) => RadarApi(
  accessToken: () => session.accessToken,
  onUnauthorized: session.invalidateIfCurrent,
  client: MockClient((request) async {
    if (request.method == 'GET' && request.url.path.endsWith('/policies')) {
      return _json({'policies': <Object>[]});
    }
    if (request.method == 'GET' && request.url.path.endsWith('/overview')) {
      return _json({
        'radar_status': 'never_scanned',
        'monitored_policy_count': 0,
        'new_related_count': 0,
        'last_scanned_at': null,
      });
    }
    if (request.method == 'GET' && request.url.path.endsWith('/feed')) {
      return _json({
        'tab': request.url.queryParameters['tab'] ?? 'mine',
        'items': <Object>[],
        'next_cursor': null,
      });
    }
    return _json({'detail': '本地预览没有此事件'}, 404);
  }),
);
