import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/pages/home_page.dart';
import 'package:policy_lens/pages/insured_people_page.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:policy_lens/services/radar_api.dart';
import 'fixtures/radar_fixtures.dart';
import 'package:policy_lens/widgets/insured_home_shell.dart';

Future<void> launch(
  WidgetTester tester, {
  List<Map<String, Object?>> policies = const [],
}) async {
  tester.view.physicalSize = const Size(430, 932);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  await tester.pumpWidget(
    MaterialApp(
      home: MyHomePage(
        radarApi: RadarApi(
          accessToken: () => 'test-token',
          client: MockClient(
            (r) async => radarResponse(
              r.url.path.endsWith('/overview')
                  ? radarOverviewJson()
                  : radarFeedJson(items: []),
            ),
          ),
        ),
        api: PolicyApi(
          client: MockClient(
            (_) async => http.Response(
              jsonEncode({'policies': policies}),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            ),
          ),
        ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

void main() {
  testWidgets(
    'floating Dock keeps the three destinations and removes community',
    (tester) async {
      await launch(tester);
      Finder tab(String label) => find.byWidgetPredicate(
        (widget) => widget is Semantics && widget.properties.label == label,
      );
      await tester.tap(tab('雷达'));
      await tester.pumpAndSettle();
      expect(find.text('保障雷达'), findsOneWidget);
      expect(tab('社区'), findsNothing);
      await tester.tap(tab('我的'));
      await tester.pumpAndSettle();
      expect(find.text('我的保险资料'), findsOneWidget);
      await tester.tap(tab('分析'));
      await tester.pumpAndSettle();
      expect(find.text('添加首份保单，发现你可能忽略的细节。'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('home removes global insured-person selector', (tester) async {
    await launch(tester);
    expect(find.byTooltip('切换参保者'), findsNothing);
    expect(find.byType(InsuredPeoplePage), findsNothing);
    expect(find.text('看懂保单'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'home distinguishes policy labels and unassigned legacy policies',
    (tester) async {
      await launch(
        tester,
        policies: [
          {
            'policy_id': 'p1',
            'original_filename': '同名合同.pdf',
            'status': 'ready',
            'insured_person': {'name': '张建国', 'relationship': '父亲'},
          },
          {
            'policy_id': 'p2',
            'original_filename': '同名合同.pdf',
            'status': 'ready',
          },
        ],
      );
      expect(find.text('父亲 · 张建国'), findsOneWidget);
      expect(find.text('待补充归属'), findsOneWidget);
      expect(find.text('同名合同.pdf'), findsNWidgets(2));
      expect(find.byTooltip('切换参保者'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );
  testWidgets(
    'add a person with blank relationship; layout scrolls on small screens',
    (tester) async {
      tester.view.physicalSize = const Size(320, 568);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      final state = InsuredUiState();
      addTearDown(state.dispose);
      await tester.pumpWidget(
        MaterialApp(home: InsuredPeoplePage(state: state)),
      );
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('添加参保者'));
      await tester.tap(find.text('添加参保者'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byType(TextField), '新成员');
      await tester.tap(find.widgetWithText(FilledButton, '添加'));
      await tester.pumpAndSettle();
      expect(state.people.last.name, '新成员');
      expect(state.people.last.relation, isEmpty);
      expect(tester.takeException(), isNull);
      tester.view.physicalSize = const Size(568, 320);
      await tester.pumpAndSettle();
      expect(tester.takeException(), isNull);
    },
  );
}
