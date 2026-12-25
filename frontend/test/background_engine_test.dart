import 'dart:typed_data';
import 'dart:ui' as ui;

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:policy_lens/background/background_engine.dart';
import 'package:policy_lens/background/adaptive_background.dart';

Future<Uint8List> testPhoto() async {
  final recorder = ui.PictureRecorder();
  final canvas = Canvas(recorder);
  canvas.drawRect(
    const Rect.fromLTWH(0, 0, 80, 160),
    Paint()..color = Colors.indigo,
  );
  canvas.drawRect(
    const Rect.fromLTWH(0, 80, 80, 80),
    Paint()..color = Colors.teal,
  );
  final picture = recorder.endRecording();
  final image = await picture.toImage(80, 160);
  picture.dispose();
  final png = (await image.toByteData(format: ui.ImageByteFormat.png))!;
  image.dispose();
  return png.buffer.asUint8List();
}

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test(
    'normalized crop stays inside portrait and landscape sources across sizes',
    () {
      const crop = BackgroundCrop(x: .9, y: .15, zoom: 2.4);
      for (final source in [const Size(2000, 1000), const Size(1000, 2000)]) {
        for (final screen in [
          const Size(393, 852),
          const Size(430, 932),
          const Size(852, 393),
        ]) {
          final rect = crop.sourceRect(source, screen);
          expect(rect.left, greaterThanOrEqualTo(0));
          expect(rect.top, greaterThanOrEqualTo(0));
          expect(rect.right, lessThanOrEqualTo(source.width + .001));
          expect(rect.bottom, lessThanOrEqualTo(source.height + .001));
          expect(rect.width / rect.height, closeTo(screen.aspectRatio, .00001));
        }
      }
    },
  );
  test(
    'custom image, normalized crop and theme survive restore; corrupt replacement is rejected',
    () async {
      SharedPreferences.setMockInitialValues({});
      final engine = BackgroundEngine(autoLoad: false);
      final data = await testPhoto();
      expect(
        await engine.setSource(asset: 'custom', bytes: data, save: false),
        isTrue,
      );
      engine.setCrop(const BackgroundCrop(x: .8, y: .2, zoom: 1.8));
      engine.setTheme(ThemeMode.dark);
      await engine.persist();
      final restored = BackgroundEngine();
      await restored.ready;
      expect(restored.bytes, data);
      expect(restored.crop.x, .8);
      expect(restored.crop.zoom, 1.8);
      expect(restored.themeMode, ThemeMode.dark);
      expect(restored.ambient.b, greaterThan(restored.ambient.r));
      final previous = restored.image;
      expect(
        await restored.setSource(
          asset: 'bad',
          bytes: Uint8List.fromList([1, 2, 3]),
        ),
        isFalse,
      );
      expect(restored.image, same(previous));
      restored.setTheme(ThemeMode.system);
      expect(restored.resolveBrightness(Brightness.dark), Brightness.dark);
      expect(restored.resolveBrightness(Brightness.light), Brightness.light);
      engine.dispose();
      restored.dispose();
    },
  );
  testWidgets('scroll reuses decoded image and both blur rasters', (
    tester,
  ) async {
    final engine = BackgroundEngine(persistence: false, autoLoad: false);
    engine.setPlainCanvas(false);
    await tester.runAsync(() async {
      await engine.setSource(
        asset: 'custom',
        bytes: await testPhoto(),
        save: false,
      );
    });
    final scroll = ScrollController();
    await tester.pumpWidget(
      MaterialApp(
        home: AdaptiveBackground(
          engine: engine,
          child: SingleChildScrollView(
            controller: scroll,
            child: const SizedBox(
              height: 2400,
              child: Text('independent content'),
            ),
          ),
        ),
      ),
    );
    await tester.runAsync(
      () => Future<void>.delayed(const Duration(milliseconds: 150)),
    );
    await tester.pump();
    final builds = engine.rasterBuildCount;
    final decoded = engine.decodeCount;
    expect(builds, 1);
    scroll.jumpTo(scroll.position.maxScrollExtent / 2);
    await tester.pump();
    expect(engine.scrollProgress.value, closeTo(.5, .001));
    scroll.jumpTo(scroll.position.maxScrollExtent);
    await tester.pump();
    expect(engine.scrollProgress.value, 1);
    expect(engine.rasterBuildCount, builds);
    expect(engine.decodeCount, decoded);
    engine.setTheme(ThemeMode.dark);
    await tester.pump();
    expect(engine.rasterBuildCount, builds + 1);
    await tester.runAsync(
      () => Future<void>.delayed(const Duration(milliseconds: 150)),
    );
    await tester.pump();
    await tester.pumpWidget(const SizedBox());
    scroll.dispose();
    engine.dispose();
    expect(tester.takeException(), isNull);
  });
}
