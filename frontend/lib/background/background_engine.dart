import 'dart:convert';

import 'dart:math' as math;

import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';

import 'package:flutter/material.dart';

import 'package:flutter/services.dart';
import '../config/app_appearance.dart';

import 'package:shared_preferences/shared_preferences.dart';

const adaptiveBackgroundEnabled = bool.fromEnvironment(
  'KDBD_ADAPTIVE_BACKGROUND',

  defaultValue: true,
);

@immutable
class BackgroundCrop {
  const BackgroundCrop({this.x = .5, this.y = .5, this.zoom = 1});

  final double x;

  final double y;

  final double zoom;

  Map<String, double> toJson() => {'x': x, 'y': y, 'zoom': zoom};

  factory BackgroundCrop.fromJson(Map<String, dynamic> json) => BackgroundCrop(
    x: ((json['x'] as num?)?.toDouble() ?? .5).clamp(0, 1),

    y: ((json['y'] as num?)?.toDouble() ?? .5).clamp(0, 1),

    zoom: ((json['zoom'] as num?)?.toDouble() ?? 1).clamp(1, 4),
  );

  /// Crop is expressed in source pixels; normalized center survives resize.

  Rect sourceRect(Size image, Size viewport) {
    final scale =
        math.max(viewport.width / image.width, viewport.height / image.height) *
        zoom.clamp(1, 4);

    final width = viewport.width / scale;

    final height = viewport.height / scale;

    return Rect.fromLTWH(
      (x.clamp(0, 1) * image.width - width / 2).clamp(0, image.width - width),

      (y.clamp(0, 1) * image.height - height / 2).clamp(
        0,

        image.height - height,
      ),

      width,

      height,
    );
  }
}

@immutable
class BackgroundParameters {
  const BackgroundParameters({required this.brightness});

  final Brightness brightness;

  bool get dark => brightness == Brightness.dark;

  double get exposure => dark ? .46 : .81;

  double get saturation => dark ? .86 : .78;

  double get lift => dark ? 3 : 13;

  Color get ink => dark ? const Color(0xFFF6F7F8) : const Color(0xFF23282A);

  Color get secondaryInk =>
      dark ? const Color(0xFFD1D5DA) : const Color(0xFF545C61);

  Color cardFill(Color ambient) => Color.lerp(
    dark ? const Color(0xFF14191F) : const Color(0xFFFAFCFD),

    ambient,

    .07,
  )!.withValues(alpha: dark ? .78 : .82);

  Color get edge => Colors.white.withValues(alpha: dark ? .16 : .58);

  Color get navigationTint => Colors.white.withValues(alpha: dark ? .08 : .14);

  List<double> get matrix {
    final s = saturation, g = exposure;

    final r = (1 - s) * .2126, green = (1 - s) * .7152, b = (1 - s) * .0722;

    return [
      g * (s + r),

      g * green,

      g * b,

      0,

      lift,

      g * r,

      g * (s + green),

      g * b,

      0,

      lift,

      g * r,

      g * green,

      g * (s + b),

      0,

      lift,

      0,

      0,

      0,

      1,

      0,
    ];
  }
}

class BackgroundRaster {
  BackgroundRaster(this.medium, this.strong);

  final ui.Image medium;

  final ui.Image strong;

  void dispose() {
    medium.dispose();

    strong.dispose();
  }
}

/// Decoding and sampling occur on source changes, never on scroll notifications.

class BackgroundEngine extends ChangeNotifier {
  BackgroundEngine({this.persistence = true, this.autoLoad = true}) {
    if (autoLoad) ready = _restore();
  }

  final bool persistence;

  final bool autoLoad;

  Future<void> ready = Future.value();

  final scrollProgress = ValueNotifier<double>(0);

  ui.Image? image;

  Color ambient = const Color(0xFF81858A);

  Color headerAmbient = const Color(0xFF41474C);

  String asset = 'assets/backgrounds/pudding.jpg';

  Uint8List? bytes;

  BackgroundCrop crop = const BackgroundCrop();

  ThemeMode themeMode = ThemeMode.light;

  // Pure Revolut-inspired canvas; saved wallpaper stays intact.
  bool usePlainCanvas = true;

  int revision = 0;

  int decodeCount = 0;

  int rasterBuildCount = 0;

  int _request = 0;

  bool _disposed = false;

  String? error;

  String? storageWarning;

  static const _storageKey = 'adaptive_background_v1';

  Brightness resolveBrightness(Brightness system) => switch (themeMode) {
    ThemeMode.light => Brightness.light,

    ThemeMode.dark => Brightness.dark,

    ThemeMode.system => system,
  };

  Color statusBarForeground(Brightness systemBrightness) {
    if (usePlainCanvas) return const Color(0xFF171719);

    final params = BackgroundParameters(
      brightness: resolveBrightness(systemBrightness),
    );

    final matrix = params.matrix;

    final color = headerAmbient;

    final r = color.r * 255;

    final g = color.g * 255;

    final b = color.b * 255;

    final transformed = Color.fromARGB(
      255,

      (matrix[0] * r + matrix[1] * g + matrix[2] * b + matrix[4]).round().clamp(
        0,
        255,
      ),

      (matrix[5] * r + matrix[6] * g + matrix[7] * b + matrix[9]).round().clamp(
        0,
        255,
      ),

      (matrix[10] * r + matrix[11] * g + matrix[12] * b + matrix[14])
          .round()
          .clamp(0, 255),
    );

    return transformed.computeLuminance() < 0.45 ? Colors.white : Colors.black;
  }

  Future<void> _restore() async {
    if (persistence) {
      try {
        final raw = (await SharedPreferences.getInstance()).getString(
          _storageKey,
        );

        if (_disposed || _request != 0) return;

        if (raw != null) {
          final json = jsonDecode(raw) as Map<String, dynamic>;

          asset = json['asset'] as String? ?? asset;

          if (json['bytes'] case final String encoded) {
            bytes = base64Decode(encoded);
          }

          crop = BackgroundCrop.fromJson(
            Map<String, dynamic>.from(json['crop'] ?? {}),
          );

          usePlainCanvas = json['plainCanvas'] is bool
              ? json['plainCanvas'] as bool
              : true;
          themeMode = ThemeMode.values.firstWhere(
            (v) => v.name == json['theme'],

            orElse: () => ThemeMode.light,
          );
        }
      } catch (_) {
        storageWarning = '本地设置无法读取，已使用默认背景';
      }
    }

    if (!_disposed) {
      await setSource(asset: asset, bytes: bytes, crop: crop, save: false);
    }
  }

  Future<bool> setSource({
    required String asset,

    Uint8List? bytes,

    BackgroundCrop crop = const BackgroundCrop(),

    bool save = true,
  }) async {
    final ticket = ++_request;

    ui.Codec? codec;

    try {
      final data = bytes ?? (await rootBundle.load(asset)).buffer.asUint8List();

      final encoded = await ui.ImmutableBuffer.fromUint8List(data);

      // This API owns the buffer and supports intrinsic sizing on Flutter Web.

      codec = await ui.instantiateImageCodecWithSize(
        encoded,

        getTargetSize: (width, height) {
          final ratio = math.min(1.0, 3072 / math.max(width, height));

          return ui.TargetImageSize(
            width: math.max(1, (width * ratio).round()),

            height: math.max(1, (height * ratio).round()),
          );
        },
      );

      final decoded = (await codec.getNextFrame()).image;

      final sampled = await _sample(decoded, crop);

      if (_disposed || ticket != _request) {
        decoded.dispose();

        return false;
      }

      final old = image;

      image = decoded;

      this.asset = asset;

      this.bytes = bytes;

      this.crop = crop;

      ambient = sampled.ambient;

      headerAmbient = sampled.header;

      decodeCount++;

      revision++;

      error = null;

      notifyListeners();

      _retire(old);

      if (save) await persist();

      return true;
    } catch (failure) {
      if (kDebugMode) debugPrint("Background image load: $failure");

      if (!_disposed && ticket == _request) {
        error = '图片无法解码，请选择 JPEG、PNG 或 WebP 图片';

        notifyListeners();
      }

      return false;
    } finally {
      codec?.dispose();
    }
  }

  Future<({Color ambient, Color header})> _sample(
    ui.Image source,

    BackgroundCrop selectedCrop,
  ) async {
    final recorder = ui.PictureRecorder();

    final canvas = Canvas(recorder);

    canvas.drawImageRect(
      source,

      selectedCrop.sourceRect(
        Size(source.width.toDouble(), source.height.toDouble()),

        const Size(393, 852),
      ),

      const Rect.fromLTWH(0, 0, 32, 32),

      Paint(),
    );

    final picture = recorder.endRecording();

    final thumbnail = await picture.toImage(32, 32);

    picture.dispose();

    final data = await thumbnail.toByteData();

    thumbnail.dispose();

    if (data == null) {
      return (
        ambient: const Color(0xFF81858A),

        header: const Color(0xFF41474C),
      );
    }

    final values = data.buffer.asUint8List();

    var r = 0, g = 0, b = 0, n = 0;

    var hr = 0, hg = 0, hb = 0, hn = 0;

    for (var i = 0; i < values.length; i += 4) {
      if (values[i + 3] < 128) continue;

      r += values[i];

      g += values[i + 1];

      b += values[i + 2];

      n++;

      if (i < 32 * 10 * 4) {
        hr += values[i];

        hg += values[i + 1];

        hb += values[i + 2];

        hn++;
      }
    }

    return (
      ambient: n == 0
          ? const Color(0xFF81858A)
          : Color.fromARGB(255, r ~/ n, g ~/ n, b ~/ n),

      header: hn == 0
          ? const Color(0xFF41474C)
          : Color.fromARGB(255, hr ~/ hn, hg ~/ hn, hb ~/ hn),
    );
  }

  void setCrop(BackgroundCrop value) {
    crop = value;

    revision++;

    notifyListeners();

    final handle = image?.clone();

    final ticket = revision;

    if (handle != null) {
      _sample(handle, value).then((sample) {
        handle.dispose();

        if (_disposed || ticket != revision) return;

        ambient = sample.ambient;

        headerAmbient = sample.header;

        notifyListeners();
      }, onError: (Object error) => handle.dispose());
    }
  }

  void setPlainCanvas(bool value) {
    if (usePlainCanvas == value) return;
    usePlainCanvas = value;
    revision++;
    notifyListeners();
  }

  void setTheme(ThemeMode value) {
    themeMode = value;
    if (persistence) appThemeMode.value = value;

    notifyListeners();
  }

  void updateScroll(double pixels, double extent, double viewport) {
    final value = extent <= 0 ? 0.0 : (pixels / extent).clamp(0.0, 1.0);

    if ((value - scrollProgress.value).abs() > .001) {
      scrollProgress.value = value;
    }
  }

  Future<void> persist() async {
    if (!persistence || _disposed) return;

    try {
      final value = jsonEncode({
        'version': 1,

        'asset': asset,

        'crop': crop.toJson(),

        'theme': themeMode.name,
        'plainCanvas': usePlainCanvas,

        if (bytes != null) 'bytes': base64Encode(bytes!),
      });

      final saved = await (await SharedPreferences.getInstance()).setString(
        _storageKey,

        value,
      );

      if (!saved) throw StateError('storage');

      storageWarning = null;
    } catch (_) {
      storageWarning = '已应用；本地存储空间不足，此次设置可能无法在重启后保留';
    }

    if (!_disposed) notifyListeners();
  }

  Future<BackgroundRaster> rasterize(
    Size viewport,

    BackgroundParameters params,
  ) async {
    final source = image!;

    // Retain a handle while asynchronous rasterization is in flight.

    final handle = source.clone();

    final selectedCrop = crop;

    rasterBuildCount++;

    try {
      final width = math.min(384, viewport.width).round().clamp(1, 384);

      final height = math.max(
        1,

        (width * viewport.height / viewport.width).round(),
      );

      final scale = width / viewport.width;

      Future<ui.Image> blur(double sigma) async {
        final bleed = (sigma * scale * 3).ceil();

        final recorder = ui.PictureRecorder();

        final canvas = Canvas(recorder);

        final rect = Rect.fromLTWH(
          0,

          0,

          width + bleed * 2.0,

          height + bleed * 2.0,
        );

        canvas.saveLayer(
          rect,

          Paint()
            ..imageFilter = ui.ImageFilter.blur(
              sigmaX: sigma * scale,

              sigmaY: sigma * scale,

              tileMode: TileMode.clamp,
            ),
        );

        canvas.drawColor(
          Color.lerp(
            ambient,

            params.dark ? Colors.black : Colors.white,

            params.dark ? .55 : .18,
          )!,

          BlendMode.src,
        );

        canvas.translate(bleed.toDouble(), bleed.toDouble());

        final src = selectedCrop.sourceRect(
          Size(handle.width.toDouble(), handle.height.toDouble()),

          viewport,
        );

        final factor = width / src.width;

        final dst = Rect.fromLTWH(
          -src.left * factor,

          -src.top * factor,

          handle.width * factor,

          handle.height * factor,
        );

        canvas.drawImageRect(
          handle,

          Rect.fromLTWH(
            0,

            0,

            handle.width.toDouble(),

            handle.height.toDouble(),
          ),

          dst,

          Paint()
            ..colorFilter = ColorFilter.matrix(params.matrix)
            ..filterQuality = FilterQuality.medium,
        );

        canvas.restore();

        final picture = recorder.endRecording();

        final big = await picture.toImage(
          width + bleed * 2,

          height + bleed * 2,
        );

        picture.dispose();

        final cropRecorder = ui.PictureRecorder();

        Canvas(cropRecorder).drawImageRect(
          big,

          Rect.fromLTWH(
            bleed.toDouble(),

            bleed.toDouble(),

            width.toDouble(),

            height.toDouble(),
          ),

          Rect.fromLTWH(0, 0, width.toDouble(), height.toDouble()),

          Paint(),
        );

        final cropPicture = cropRecorder.endRecording();

        final result = await cropPicture.toImage(width, height);

        cropPicture.dispose();

        big.dispose();

        return result;
      }

      final medium = await blur(12);

      try {
        return BackgroundRaster(medium, await blur(32));
      } catch (_) {
        medium.dispose();

        rethrow;
      }
    } finally {
      handle.dispose();
    }
  }

  void _retire(ui.Image? old) {
    if (old != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) => old.dispose());
    }
  }

  @override
  void dispose() {
    _disposed = true;

    _request++;

    image?.dispose();

    scrollProgress.dispose();

    super.dispose();
  }
}
