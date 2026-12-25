import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:policy_lens/widgets/dock_symbols.dart';

void main() {
  for (final color in [const Color(0xFF19191B), const Color(0xFF88888E), Colors.white]) {
    testWidgets('radar retains a filled scan face for $color', (tester) async {
      const key = ValueKey('radar-ink');
      await tester.pumpWidget(Directionality(
        textDirection: TextDirection.ltr,
        child: Center(child: RepaintBoundary(
          key: key, child: DockSymbolIcon(symbol: DockSymbol.radar, color: color, size: 48),
        )),
      ));
      await tester.pumpAndSettle();
      final boundary = tester.renderObject<RenderRepaintBoundary>(find.byKey(key));
      await tester.runAsync(() async {
        final image = await boundary.toImage(pixelRatio: 2);
        final rgba = (await image.toByteData(format: ui.ImageByteFormat.rawRgba))!;
        var solid = 0;
        var clear = 0;
        for (var i = 3; i < rgba.lengthInBytes; i += 4) {
          if (rgba.getUint8(i) > 200) solid++;
          if (rgba.getUint8(i) < 20) clear++;
        }
        final pixels = image.width * image.height;
        // A broken outline contains very little ink; a scan face stays filled.
        expect(solid / pixels, greaterThan(.45));
        expect(clear / pixels, greaterThan(.12));
        image.dispose();
      });
    });
  }
}
