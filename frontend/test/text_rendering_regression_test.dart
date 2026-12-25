import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/pages/policy_upload_confirm_page.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/testing.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:policy_lens/main.dart';
import 'package:policy_lens/services/auth_api.dart';
import 'package:policy_lens/services/auth_session.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:policy_lens/widgets/insured_home_shell.dart';
import '../tool/preview.dart' as preview;
import 'fixtures/radar_fixtures.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();

  test('default and Chinese font bytes are bundled locally', () async {
    final roboto = await rootBundle.load('assets/fonts/Roboto-Regular.ttf');
    final chinese = await rootBundle.load(
      'assets/fonts/NotoSansSC-Regular.otf',
    );
    expect(roboto.lengthInBytes, greaterThan(100000));
    expect(chinese.lengthInBytes, greaterThan(1000000));
  });

  testWidgets('preview fonts and offline Radar work across all four UI areas', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(393, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    SharedPreferences.setMockInitialValues({});
    final session = AuthSession(
      api: AuthApi(
        client: MockClient(
          (_) async => radarResponse({
            'access_token': 'local-ui-test',
            'token_type': 'bearer',
            'user': {'id': 'ui-test', 'phone': '13800138000'},
          }),
        ),
      ),
    );
    await session.loginMock();
    final radar = preview.createPreviewRadarApi(session);
    addTearDown(radar.close);
    final policies = PolicyApi(
      client: MockClient((_) async => radarResponse({'policies': []})),
    );
    await tester.pumpWidget(
      MyApp(session: session, api: policies, radarApi: radar),
    );
    await tester.pumpAndSettle();
    final homeTheme = Theme.of(tester.element(find.text('0 份保单')));
    expect(homeTheme.textTheme.bodyMedium!.fontFamily, 'Roboto');
    expect(
      homeTheme.textTheme.bodyMedium!.fontFamilyFallback,
      contains('InsuredSans'),
    );
    expect(
      homeTheme.appBarTheme.titleTextStyle!.fontFamilyFallback,
      contains('InsuredSans'),
    );
    expect(
      homeTheme.filledButtonTheme.style!.textStyle!
          .resolve({})!
          .fontFamilyFallback,
      contains('InsuredSans'),
    );
    expect(find.byType(InsuredHomeShell), findsOneWidget);

    await tester.tap(find.text('雷达'));
    await tester.pumpAndSettle();
    expect(find.text('保障雷达'), findsOneWidget);
    expect(find.text('暂无扫描记录'), findsOneWidget);
    expect(find.text('无法连接服务器，请检查网络后重试'), findsNothing);
    expect(find.text('还没有保单'), findsOneWidget);
    await tester.tap(find.text('行业动态'));
    await tester.pumpAndSettle();
    expect(find.text('暂无已发布的行业动态'), findsOneWidget);

    await tester.tap(find.text('我的'));
    await tester.pumpAndSettle();
    expect(find.text('还没有保存的保单'), findsOneWidget);
    await tester.tap(find.text('分析'));
    await tester.pumpAndSettle();
    expect(find.byTooltip('切换参保者'), findsNothing);
    Navigator.of(tester.element(find.text('看懂保单'))).push(
      MaterialPageRoute<void>(
        builder: (_) => PolicyUploadConfirmPage(
          attachments: [
            UploadAttachment(name: 'demo.pdf', bytes: Uint8List.fromList([1])),
          ],
        ),
      ),
    );
    await tester.pumpAndSettle();
    expect(find.byType(PolicyUploadConfirmPage), findsOneWidget);
    final uploadTheme = Theme.of(tester.element(find.text('被保险人姓名')));
    expect(
      uploadTheme.textTheme.bodyMedium!.fontFamilyFallback,
      contains('InsuredSans'),
    );
    expect(tester.takeException(), isNull);
  });
}
