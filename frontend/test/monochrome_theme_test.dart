import 'dart:convert';
import 'dart:typed_data';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/pages/policy_upload_confirm_page.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:policy_lens/config/app_appearance.dart';
import 'package:policy_lens/background/adaptive_background.dart';
import 'package:policy_lens/background/background_settings.dart';
import 'package:policy_lens/main.dart';
import 'package:policy_lens/services/auth_api.dart';
import 'package:policy_lens/services/auth_session.dart';
import 'package:policy_lens/services/policy_api.dart';
import '../tool/preview.dart' as preview;
import 'fixtures/radar_fixtures.dart';

void main() {
  setUp(() {
    appThemeMode.value = ThemeMode.light;
    SharedPreferences.setMockInitialValues({});
  });
  tearDown(() {
    appThemeMode.value = ThemeMode.light;
  });

  testWidgets(
    'appearance applies both modes across tabs, upload confirmation and persisted settings',
    (tester) async {
      tester.view.physicalSize = const Size(393, 852);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final session = AuthSession(
        api: AuthApi(
          client: MockClient(
            (_) async => radarResponse({
              'access_token': 'local-test',
              'token_type': 'bearer',
              'user': {'id': 'ui-test', 'phone': '00000000000'},
            }),
          ),
        ),
      );
      await session.loginMock();
      final radar = preview.createPreviewRadarApi(session);
      addTearDown(radar.close);
      await tester.pumpWidget(
        MyApp(
          session: session,
          api: PolicyApi(
            client: MockClient((_) async => radarResponse({'policies': []})),
          ),
          radarApi: radar,
        ),
      );
      await tester.pumpAndSettle();

      for (final dark in [true, false]) {
        final membership = find.widgetWithText(TextButton, '升级会员');
        final context = tester.element(membership);
        final scope = AdaptiveBackgroundScope.maybeOf(context)!;
        showAdaptiveBackgroundSettings(context, scope.engine, () {});
        await tester.pumpAndSettle();
        await tester.tap(find.text(dark ? '黑色' : '白色'));
        await tester.pumpAndSettle();
        // A draft must not change the applied application mode.
        expect(appThemeMode.value, dark ? ThemeMode.light : ThemeMode.dark);
        await tester.tap(find.text('应用'));
        await tester.pumpAndSettle();
        final p = AppPalette(dark);
        expect(appThemeMode.value, dark ? ThemeMode.dark : ThemeMode.light);
        var theme = Theme.of(tester.element(find.text('0 份保单')));
        expect(theme.progressIndicatorTheme.color, p.ink);
        expect(theme.colorScheme.primary, p.ink);
        expect(find.byTooltip('切换参保者'), findsNothing);
        final brand = tester.widget<Text>(find.text('看懂保单'));
        expect(brand.style!.color, p.ink);
        final prefs = await SharedPreferences.getInstance();
        expect(
          jsonDecode(prefs.getString('adaptive_background_v1')!)['theme'],
          dark ? 'dark' : 'light',
        );
        // Startup reads the same saved preference, rather than a second theme key.
        appThemeMode.value = ThemeMode.system;
        await restoreAppTheme();
        expect(appThemeMode.value, dark ? ThemeMode.dark : ThemeMode.light);
        for (final pair in [
          ('雷达', '保障雷达'),
          ('我的', '还没有保存的保单'),
        ]) {
          await tester.tap(find.text(pair.$1).last);
          await tester.pumpAndSettle();
          theme = Theme.of(tester.element(find.text(pair.$2)));
          expect(theme.brightness, dark ? Brightness.dark : Brightness.light);
          expect(theme.colorScheme.primary, p.ink);
        }
        await tester.tap(find.text('分析').last);
        await tester.pumpAndSettle();
        Navigator.of(tester.element(find.text('看懂保单'))).push(
          MaterialPageRoute<void>(
            builder: (_) => PolicyUploadConfirmPage(
              attachments: [
                UploadAttachment(
                  name: 'demo.pdf',
                  bytes: Uint8List.fromList([1]),
                ),
              ],
            ),
          ),
        );
        await tester.pumpAndSettle();
        final uploadTheme = Theme.of(tester.element(find.text('确认保单信息')));
        expect(
          uploadTheme.brightness,
          dark ? Brightness.dark : Brightness.light,
        );
        await tester.tap(find.byKey(const ValueKey('relation-自定义')));
        await tester.pumpAndSettle();
        expect(
          find.byKey(const ValueKey('insured-custom-relationship')),
          findsOneWidget,
        );
        await tester.tap(find.byTooltip('返回'));
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);
      }
    },
  );
}
