import 'dart:async';
import 'dart:convert';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/controllers/radar_controller.dart';
import 'package:policy_lens/services/radar_api.dart';
import 'fixtures/radar_fixtures.dart';

RadarController controller(
  Future<http.Response> Function(http.Request) handler,
) => RadarController(
  RadarApi(accessToken: () => 'token', client: MockClient(handler)),
);
void main() {
  test('late previous tab response cannot overwrite current tab', () async {
    final mine = Completer<http.Response>();
    final c = controller(
      (r) async => r.url.queryParameters['tab'] == 'mine'
          ? mine.future
          : radarResponse(
              radarFeedJson(
                tab: 'industry',
                items: [radarEventJson(id: 'industry')],
              ),
            ),
    );
    addTearDown(c.dispose);
    final old = c.loadFeed();
    await c.select('industry', null);
    mine.complete(
      radarResponse(radarFeedJson(items: [radarEventJson(id: 'mine')])),
    );
    await old;
    expect(c.items.single.id, 'industry');
    expect(c.loading, isFalse);
  });
  test('pagination deduplicates; stale cursor reloads first page', () async {
    var first = 0;
    final c = controller((r) async {
      if (r.url.queryParameters['cursor'] != null) {
        return radarResponse({'detail': []}, 422);
      }
      first++;
      return radarResponse(radarFeedJson(cursor: 'next'));
    });
    addTearDown(c.dispose);
    await c.loadFeed();
    await c.loadFeed(more: true);
    expect(first, 2);
    expect(c.items.length, 1);
    expect(c.loadingMore, isFalse);
    expect(c.feedError, isNull);
  });
  test(
    'PATCH read and saved state remain independent, then refresh overview',
    () async {
      var read = false, saved = false;
      final c = controller((r) async {
        if (r.method == 'PATCH') {
          final body = jsonDecode(r.body) as Map;
          read = body['is_read'] as bool? ?? read;
          saved = body['is_saved'] as bool? ?? saved;
          return radarResponse(radarStateJson(read: read, saved: saved));
        }
        return radarResponse(radarOverviewJson());
      });
      addTearDown(c.dispose);
      await c.update('e1', isSaved: true);
      await c.update('e1', isRead: true);
      expect(c.states['e1']!.isSaved, isTrue);
      expect(c.states['e1']!.isRead, isTrue);
      expect(c.pending, isEmpty);
      expect(c.overview, isNotNull);
    },
  );
  test('clearing account discards all pending data', () async {
    final reply = Completer<http.Response>();
    final c = controller((_) => reply.future);
    addTearDown(c.dispose);
    final load = c.loadFeed();
    c.clear();
    reply.complete(radarResponse(radarFeedJson()));
    await load;
    expect(c.items, isEmpty);
    expect(c.states, isEmpty);
    expect(c.loading, isFalse);
  });
}
