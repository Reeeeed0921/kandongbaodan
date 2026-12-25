import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:policy_lens/widgets/glass_bottom_navigation.dart';
import 'package:policy_lens/widgets/mobile_viewport.dart';
import 'package:policy_lens/config/navigation_items.dart';

void main() {
  testWidgets('logical viewport and system insets stay independent of DPR', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(1179, 2556);
    tester.view.devicePixelRatio = 3;
    tester.view.padding = FakeViewPadding(top: 177, bottom: 102);
    tester.view.viewPadding = FakeViewPadding(top: 177, bottom: 102);
    addTearDown(tester.view.reset);
    late MediaQueryData measured;
    await tester.pumpWidget(
      MaterialApp(
        builder: (context, child) => MobileViewport(child: child!),
        home: Builder(
          builder: (context) {
            measured = MediaQuery.of(context);
            return Scaffold(
              body: const SafeArea(child: Text('content')),
              bottomNavigationBar: GlassBottomNavigation(
                items: appDockItems,
                selectedPageIndex: 0,
                onPageChanged: (_) {},
              ),
            );
          },
        ),
      ),
    );
    expect(measured.size, const Size(393, 852));
    expect(measured.padding.top, 59);
    expect(measured.padding.bottom, 34);
    expect(tester.getTopLeft(find.text('content')).dy, 59);
    // SafeArea consumes the system bottom once, plus 8 points of Dock spacing.
    expect(tester.getSize(find.byType(GlassBottomNavigation)).height, 100);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'compact Dock keeps all three full tap targets on a small screen',
    (tester) async {
      tester.view.physicalSize = const Size(320, 568);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final selections = <int>[];
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            bottomNavigationBar: GlassBottomNavigation(
              items: appDockItems,
              selectedPageIndex: 0,
              onPageChanged: selections.add,
            ),
          ),
        ),
      );
      for (final label in ['分析', '雷达', '我的']) {
        final item = find.byWidgetPredicate(
          (widget) => widget is Semantics && widget.properties.label == label,
        );
        expect(tester.getSize(item).height, greaterThanOrEqualTo(44));
        await tester.tap(item);
      }
      expect(selections, [0, 1, 2]);
      expect(tester.takeException(), isNull);
    },
  );
  testWidgets(
    'Dock can add, rename and remove destinations without losing taps',
    (tester) async {
      tester.view.physicalSize = const Size(393, 852);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final tapped = <int>[];
      final extra = GlassDockItem(id: 'new', icon: Icons.add, label: '新项目');
      Widget dock(List<GlassDockItem> items, int selected) => MaterialApp(
        home: Scaffold(
          extendBody: true,
          bottomNavigationBar: GlassBottomNavigation(
            items: items,
            selectedPageIndex: selected,
            onPageChanged: tapped.add,
          ),
        ),
      );
      await tester.pumpWidget(dock([...appDockItems, extra], 3));
      await tester.pumpAndSettle();
      await tester.tap(find.text('新项目'));
      expect(tapped, [3]);
      await tester.pumpWidget(
        dock([
          appDockItems.first,
          const GlassDockItem(id: 'new', icon: Icons.star, label: '收藏夹'),
          appDockItems.last,
        ], 1),
      );
      await tester.pumpAndSettle();
      expect(find.text('新项目'), findsNothing);
      expect(find.byIcon(Icons.star), findsOneWidget);
      await tester.tap(find.text('收藏夹'));
      expect(tapped, [3, 1]);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('overflowing Dock reveals selected items after window resize', (
    tester,
  ) async {
    tester.view.physicalSize = const Size(600, 852);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.reset);
    int? tapped;
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          bottomNavigationBar: GlassBottomNavigation(
            items: List.generate(
              8,
              (i) => GlassDockItem(
                id: 'tab-$i',
                icon: Icons.circle_outlined,
                label: '项目$i',
              ),
            ),
            selectedPageIndex: 7,
            onPageChanged: (index) => tapped = index,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();
    tester.view.physicalSize = const Size(320, 568);
    await tester.pumpAndSettle();
    await tester.tap(find.text('项目7'));
    expect(tapped, 7);
    expect(tester.takeException(), isNull);
  });
}
