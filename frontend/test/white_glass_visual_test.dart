import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:policy_lens/background/adaptive_background.dart';
import 'package:policy_lens/pages/home_page.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:policy_lens/services/radar_api.dart';
import 'package:policy_lens/widgets/glass_bottom_navigation.dart';
import 'fixtures/radar_fixtures.dart';

void main() {
  testWidgets(
    'white tabs share canvas; membership and Radar retain translucent glass',
    (tester) async {
      SharedPreferences.setMockInitialValues({});
      tester.view.physicalSize = const Size(393, 852);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final policies = PolicyApi(
        client: MockClient((_) async => radarResponse({'policies': []})),
      );
      final radar = RadarApi(
        accessToken: () => 'local-ui-test',
        client: MockClient(
          (r) async => radarResponse(
            r.url.path.endsWith('/overview')
                ? radarOverviewJson()
                : radarFeedJson(items: []),
          ),
        ),
      );
      await tester.pumpWidget(
        MaterialApp(
          home: MyHomePage(api: policies, radarApi: radar),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('看懂保单'), findsOneWidget);
      expect(find.byTooltip('切换参保者'), findsNothing);
      final membership = find.widgetWithText(TextButton, '升级会员');
      expect(membership, findsOneWidget);
      final surface = find
          .ancestor(of: membership, matching: find.byType(AdaptiveContentGlass))
          .first;
      expect(tester.widget<AdaptiveContentGlass>(surface).lightGlass, isTrue);
      expect(tester.getTopRight(membership).dx, greaterThan(340));
      final scope = AdaptiveBackgroundScope.maybeOf(
        tester.element(membership),
      )!;
      expect(scope.engine.usePlainCanvas, isTrue);
      expect(scope.navigationStyle.silver, isTrue);
      expect(scope.navigationStyle.tint.a, lessThan(1));
      expect(scope.navigationStyle.selectedTint.a, lessThan(1));

      for (final entry in [
        ('雷达', '保障雷达'),
        ('我的', '还没有保存的保单'),
      ]) {
        await tester.tap(find.text(entry.$1).last);
        await tester.pumpAndSettle();
        final scaffold = tester.widget<Scaffold>(
          find
              .ancestor(
                of: find.text(entry.$2),
                matching: find.byType(Scaffold),
              )
              .first,
        );
        expect(scaffold.backgroundColor, adaptiveWhiteCanvas);
        expect(
          tester
              .widget<GlassBottomNavigation>(find.byType(GlassBottomNavigation))
              .style
              .silver,
          isTrue,
        );
      }
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('switching to a wallpaper keeps the adaptive material path', (
    tester,
  ) async {
    SharedPreferences.setMockInitialValues({});
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    final policies = PolicyApi(
      client: MockClient((_) async => radarResponse({'policies': []})),
    );
    await tester.pumpWidget(MaterialApp(home: MyHomePage(api: policies)));
    await tester.pumpAndSettle();
    final membership = find.widgetWithText(TextButton, '升级会员');
    final scope = AdaptiveBackgroundScope.maybeOf(tester.element(membership))!;
    final asset = scope.engine.asset;
    final crop = scope.engine.crop;
    scope.engine.setPlainCanvas(false);
    await tester.pumpAndSettle();
    final updated = AdaptiveBackgroundScope.maybeOf(
      tester.element(membership),
    )!;
    expect(updated.engine.usePlainCanvas, isFalse);
    expect(updated.navigationStyle.silver, isFalse);
    expect(updated.engine.asset, asset);
    expect(updated.engine.crop, crop);
    expect(find.widgetWithText(TextButton, '升级会员'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
}
