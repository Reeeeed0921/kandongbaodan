import 'dart:math' as math;

import 'dart:ui' as ui;

import 'package:flutter/material.dart';

import '../widgets/glass_bottom_navigation.dart';

import 'background_engine.dart';
import '../config/app_appearance.dart';

const adaptiveWhiteCanvas = Color(0xFFF8F8FA);

class AdaptiveBackgroundScope extends InheritedWidget {
  AdaptiveBackgroundScope({
    super.key,

    required this.engine,

    required this.parameters,

    required super.child,
  }) : revision = engine.revision,

       ambient = engine.ambient,

       headerAmbient = engine.headerAmbient;

  final BackgroundEngine engine;

  final BackgroundParameters parameters;

  final int revision;

  final Color ambient;

  final Color headerAmbient;

  static AdaptiveBackgroundScope? maybeOf(BuildContext context) =>
      context.dependOnInheritedWidgetOfExactType<AdaptiveBackgroundScope>();

  Color _foreground(Color sample) {
    final matrix = parameters.matrix;

    final r = sample.r * 255, g = sample.g * 255, b = sample.b * 255;

    final graded = Color.fromARGB(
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

    return graded.computeLuminance() > .30
        ? const Color(0xFF202629)
        : Colors.white;
  }

  Color get onBackground => engine.usePlainCanvas
      ? parameters.ink
      : _foreground(engine.headerAmbient);

  Color get onContentBackground =>
      engine.usePlainCanvas ? parameters.ink : _foreground(engine.ambient);

  GlassDockStyle get navigationStyle => engine.usePlainCanvas
      ? GlassDockStyle(
          silver: true,
          dark: parameters.dark,
          foreground: parameters.dark
              ? const Color(0xFFB0B0B8)
              : const Color(0xFF93939A),
          selectedForeground: parameters.ink,
          tint: parameters.dark
              ? const Color(0x99303034)
              : const Color(0x66D4D4D9),
          selectedTint: parameters.dark
              ? const Color(0x33FFFFFF)
              : const Color(0x66BDBDC5),
          highlight: parameters.dark
              ? const Color(0x40FFFFFF)
              : const Color(0xE6FFFFFF),
        )
      : GlassDockStyle(
          dark: parameters.dark,
          foreground: onContentBackground.withValues(alpha: .82),
          selectedForeground: onContentBackground,
          tint: parameters.navigationTint,
          selectedTint: parameters.dark
              ? const Color(0x26FFFFFF)
              : const Color(0x203B3B3B),
          highlight: parameters.dark
              ? const Color(0x66FFFFFF)
              : const Color(0x99FFFFFF),
        );

  @override
  bool updateShouldNotify(AdaptiveBackgroundScope oldWidget) =>
      oldWidget.parameters.brightness != parameters.brightness ||
      oldWidget.revision != revision ||
      oldWidget.ambient != ambient ||
      oldWidget.headerAmbient != headerAmbient;
}

class AdaptiveBackground extends StatefulWidget {
  const AdaptiveBackground({
    super.key,

    required this.engine,

    required this.child,

    this.fullBlur = 0,

    this.profile = false,
  });

  final BackgroundEngine engine;

  final Widget child;

  final double fullBlur;

  final bool profile;

  @override
  State<AdaptiveBackground> createState() => _AdaptiveBackgroundState();
}

class _AdaptiveBackgroundState extends State<AdaptiveBackground> {
  String? _key;

  BackgroundRaster? _raster;

  int _generation = 0;

  void _ensureRaster(Size size, BackgroundParameters params) {
    final engine = widget.engine;

    if (engine.image == null) return;

    final key =
        '${engine.revision}:${size.width}:${size.height}:${params.brightness.name}';

    if (_key == key) return;

    _key = key;

    final generation = ++_generation;

    final old = _raster;

    _raster = null;

    if (old != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) => old.dispose());
    }

    engine
        .rasterize(size, params)
        .then(
          (value) {
            if (!mounted || generation != _generation) {
              value.dispose();

              return;
            }

            setState(() => _raster = value);
          },

          onError: (Object error, StackTrace stack) {
            // The sharp image remains available if an optional raster cache fails.

            if (mounted && generation == _generation) setState(() {});
          },
        );
  }

  @override
  void dispose() {
    _generation++;

    _raster?.dispose();

    super.dispose();
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: widget.engine,

    builder: (context, _) {
      final params = BackgroundParameters(
        brightness: widget.engine.resolveBrightness(
          MediaQuery.platformBrightnessOf(context),
        ),
      );

      return AdaptiveBackgroundScope(
        engine: widget.engine,

        parameters: params,

        child: Theme(
          data: monochromeTheme(params.brightness),

          child: LayoutBuilder(
            builder: (context, constraints) {
              final size = constraints.biggest;

              if (!widget.engine.usePlainCanvas) _ensureRaster(size, params);

              final source = widget.engine.image;

              return Stack(
                fit: StackFit.expand,

                children: [
                  ColoredBox(
                    color: widget.engine.usePlainCanvas
                        ? AppPalette(params.dark).canvas
                        : Color.lerp(
                            widget.engine.ambient,
                            params.dark ? Colors.black : Colors.white,
                            params.dark ? .6 : .22,
                          )!,
                  ),

                  if (!widget.engine.usePlainCanvas && source != null)
                    RepaintBoundary(
                      child: CustomPaint(
                        painter: BackgroundImagePainter(
                          source,

                          widget.engine.crop,

                          ColorFilter.matrix(params.matrix),
                        ),
                      ),
                    ),

                  if (_raster case final raster?)
                    if (!widget.engine.usePlainCanvas)
                      AnimatedBuilder(
                        animation: widget.engine.scrollProgress,

                        builder: (context, _) {
                          final p = widget.profile
                              ? 1.0
                              : widget.engine.scrollProgress.value;

                          final full = widget.profile
                              ? 1.0
                              : widget.fullBlur.clamp(0.0, 1.0);

                          final start = (.55 - .62 * p).clamp(0.0, .8);

                          Widget layer(Widget child, double from, double to) =>
                              ShaderMask(
                                blendMode: BlendMode.dstIn,

                                shaderCallback: (rect) => LinearGradient(
                                  begin: Alignment.topCenter,

                                  end: Alignment.bottomCenter,

                                  stops: [0, from, to, 1],

                                  colors: [
                                    Colors.white.withValues(alpha: full),

                                    Colors.white.withValues(alpha: full),

                                    Colors.white,

                                    Colors.white,
                                  ],
                                ).createShader(rect),

                                child: child,
                              );

                          return IgnorePointer(
                            child: Stack(
                              fit: StackFit.expand,

                              children: [
                                layer(
                                  RepaintBoundary(
                                    child: RawImage(
                                      image: raster.medium,

                                      fit: BoxFit.fill,

                                      filterQuality: FilterQuality.low,
                                    ),
                                  ),

                                  math.max(0, start - .15),

                                  math.min(1, start + .25),
                                ),

                                layer(
                                  RepaintBoundary(
                                    child: RawImage(
                                      image: raster.strong,

                                      fit: BoxFit.fill,

                                      filterQuality: FilterQuality.low,
                                    ),
                                  ),

                                  start,

                                  math.min(1, start + .4),
                                ),
                              ],
                            ),
                          );
                        },
                      ),

                  NotificationListener<ScrollNotification>(
                    onNotification: (notice) {
                      if (!widget.profile &&
                          notice.depth == 0 &&
                          notice.metrics.axis == Axis.vertical) {
                        widget.engine.updateScroll(
                          notice.metrics.pixels,

                          notice.metrics.maxScrollExtent,

                          notice.metrics.viewportDimension,
                        );
                      }

                      return false;
                    },

                    child: widget.child,
                  ),
                ],
              );
            },
          ),
        ),
      );
    },
  );
}

class BackgroundImagePainter extends CustomPainter {
  const BackgroundImagePainter(this.image, this.crop, this.filter);

  final ui.Image image;

  final BackgroundCrop crop;

  final ColorFilter filter;

  @override
  void paint(Canvas canvas, Size size) {
    final src = crop.sourceRect(
      Size(image.width.toDouble(), image.height.toDouble()),

      size,
    );

    canvas.drawImageRect(
      image,

      src,

      Offset.zero & size,

      Paint()
        ..filterQuality = FilterQuality.high
        ..colorFilter = filter,
    );
  }

  @override
  bool shouldRepaint(BackgroundImagePainter oldDelegate) =>
      oldDelegate.image != image ||
      oldDelegate.crop != crop ||
      oldDelegate.filter != filter;
}

/// Content material is intentionally more legible than the navigation material.

class AdaptiveContentGlass extends StatelessWidget {
  const AdaptiveContentGlass({
    super.key,
    required this.child,
    this.padding = const EdgeInsets.all(18),
    this.radius = 24,
    this.lightGlass = false,
  });

  final Widget child;
  final EdgeInsets padding;
  final double radius;
  final bool lightGlass;

  @override
  Widget build(BuildContext context) {
    final scope = AdaptiveBackgroundScope.maybeOf(context);
    final params =
        scope?.parameters ??
        const BackgroundParameters(brightness: Brightness.light);
    final silver = lightGlass && (scope?.engine.usePlainCanvas ?? true);
    final corners = BorderRadius.circular(radius);
    return DecoratedBox(
      decoration: BoxDecoration(
        borderRadius: corners,
        boxShadow: silver
            ? const [
                BoxShadow(
                  color: Color(0x14758091),
                  blurRadius: 18,
                  offset: Offset(0, 5),
                ),
              ]
            : null,
      ),
      child: ClipRRect(
        borderRadius: corners,
        child: BackdropFilter(
          filter: ui.ImageFilter.blur(
            sigmaX: lightGlass ? 14 : 0,
            sigmaY: lightGlass ? 14 : 0,
          ),
          child: DecoratedBox(
            decoration: BoxDecoration(
              color: silver
                  ? (params.dark
                        ? const Color(0x6637373C)
                        : const Color(0x59D4D4D9))
                  : lightGlass
                  ? (params.dark
                        ? const Color(0xFFFFFFFF).withValues(alpha: .10)
                        : const Color(0xFFFFFFFF).withValues(alpha: .22))
                  : params.cardFill(
                      scope?.engine.usePlainCanvas == true
                          ? adaptiveWhiteCanvas
                          : scope?.engine.ambient ?? Colors.grey,
                    ),
              gradient: silver
                  ? LinearGradient(
                      begin: Alignment.topLeft,
                      end: Alignment.bottomRight,
                      stops: [0, .45, 1],
                      colors: params.dark
                          ? const [
                              Color(0x18FFFFFF),
                              Color(0x04FFFFFF),
                              Color(0x33000000),
                            ]
                          : const [
                              Color(0xD9FFFFFF),
                              Color(0x24FFFFFF),
                              Color(0x33A0A0A6),
                            ],
                    )
                  : null,
              borderRadius: corners,
              border: Border.all(
                color: silver
                    ? (params.dark
                          ? const Color(0x33FFFFFF)
                          : const Color(0xE6FFFFFF))
                    : lightGlass
                    ? Colors.white.withValues(alpha: .30)
                    : params.edge,
                width: .8,
              ),
            ),
            child: Padding(
              padding: padding,
              child: DefaultTextStyle.merge(
                style: TextStyle(color: params.ink),
                child: child,
              ),
            ),
          ),
        ),
      ),
    );
  }
}
