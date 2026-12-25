import 'dart:async';
import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/services/radar_api.dart';
import 'fixtures/radar_fixtures.dart';

void main() {
  test(
    'four contracts use bearer, exact filters and partial PATCH booleans',
    () async {
      final requests = <http.Request>[];
      final api = RadarApi(
        baseUrl: 'http://localhost:8000/api/v1/',
        accessToken: () => 'token',
        client: MockClient((request) async {
          requests.add(request);
          if (request.url.path.endsWith('/overview')) {
            return radarResponse(radarOverviewJson());
          }
          if (request.url.path.endsWith('/feed')) {
            return radarResponse(radarFeedJson(tab: 'industry'));
          }
          if (request.method == 'PATCH') {
            return radarResponse(radarStateJson(saved: true));
          }
          return radarResponse(radarEventJson(detail: true));
        }),
      );
      final overview = await api.overview();
      expect(overview.lastScannedAt!.isUtc, isTrue);
      final feed = await api.feed(
        tab: 'industry',
        eventType: 'regulation',
        cursor: 'a+/=',
        limit: 10,
      );
      expect(feed.items.single.relevance.level, isNull);
      final detail = await api.detail('e1');
      expect(detail.policies.single.clauses.single.pageLabel, '第 2–3 页');
      expect(detail.policies.single.explanationStatus, 'pending');
      await api.updateState('e1', isSaved: true);
      expect(
        requests.every((r) => r.headers['Authorization'] == 'Bearer token'),
        isTrue,
      );
      expect(requests[1].url.queryParameters, {
        'tab': 'industry',
        'event_type': 'regulation',
        'cursor': 'a+/=',
        'limit': '10',
      });
      expect(requests.last.url.path, '/api/v1/radar/events/e1/user-state');
      expect(jsonDecode(requests.last.body), {'is_saved': true});
    },
  );
  test(
    '401 invalidates only request credential; validation arrays are safe',
    () async {
      String? invalidated;
      final api = RadarApi(
        accessToken: () => 'old',
        onUnauthorized: (token) async => invalidated = token,
        client: MockClient(
          (_) async => radarResponse({
            'detail': [
              {'msg': 'private raw error'},
            ],
          }, 401),
        ),
      );
      await expectLater(
        api.overview(),
        throwsA(
          isA<RadarApiException>().having((e) => e.statusCode, 'status', 401),
        ),
      );
      expect(invalidated, 'old');
    },
  );
  test('late success from previous account is rejected', () async {
    var token = 'old';
    final reply = Completer<http.Response>();
    final api = RadarApi(
      accessToken: () => token,
      client: MockClient((_) => reply.future),
    );
    final result = api.overview();
    token = 'new';
    reply.complete(radarResponse(radarOverviewJson()));
    await expectLater(result, throwsA(isA<RadarApiException>()));
  });
  test(
    'timeout and malformed successful JSON become recoverable errors',
    () async {
      final slow = RadarApi(
        accessToken: () => 't',
        timeout: const Duration(milliseconds: 2),
        client: MockClient((_) => Completer<http.Response>().future),
      );
      await expectLater(slow.overview(), throwsA(isA<RadarApiException>()));
      final broken = RadarApi(
        accessToken: () => 't',
        client: MockClient((_) async => http.Response('[]', 200)),
      );
      await expectLater(broken.overview(), throwsA(isA<RadarApiException>()));
    },
  );
}
