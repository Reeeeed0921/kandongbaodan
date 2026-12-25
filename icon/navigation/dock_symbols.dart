import 'dart:math' as math;

import 'package:flutter/material.dart';

/// Filled navigation symbols based on the supplied brand references.
enum DockSymbol { analysis, radar, account }

class DockSymbolIcon extends StatelessWidget {
  const DockSymbolIcon({
    super.key,
    required this.symbol,
    required this.color,
    this.size = 24,
  });

  final DockSymbol symbol;
  final Color color;
  final double size;

  @override
  Widget build(BuildContext context) => SizedBox.square(
    dimension: size,
    child: CustomPaint(painter: _DockSymbolPainter(symbol, color)),
  );
}

class _DockSymbolPainter extends CustomPainter {
  const _DockSymbolPainter(this.symbol, this.color);

  final DockSymbol symbol;
  final Color color;

  static final _paths = <DockSymbol, Path>{
    DockSymbol.analysis: _analysis(),
    DockSymbol.account: _account(),
  };

  static Path _analysis() => Path()
    ..moveTo(1.0, 15.7)
    ..lineTo(7.3, 11.6)
    ..lineTo(11.8, 14.5)
    ..lineTo(17.1, 7.7)
    ..lineTo(15.9, 6.4)
    ..lineTo(23.0, 3.0)
    ..lineTo(21.6, 11.1)
    ..lineTo(20.2, 9.9)
    ..lineTo(12.2, 20.1)
    ..lineTo(7.7, 16.6)
    ..lineTo(2.5, 20.0)
    ..close();

  void _paintRadar(Canvas canvas) {
    const center = Offset(12, 12);
    // Isolate the ink so cleared details reveal the glass, not the page below.
    // Avoid boolean path unions to keep the filled scan stable across renderers.
    canvas.saveLayer(const Rect.fromLTWH(0, 0, 24, 24), Paint());
    canvas.drawCircle(center, 11, Paint()..color = color);
    final erase = Paint()
      ..blendMode = BlendMode.clear
      ..style = PaintingStyle.stroke
      ..strokeWidth = .34;
    for (final radius in [10.4, 7.55, 2.65]) {
      canvas.drawCircle(center, radius, erase);
    }
    erase.strokeWidth = .28;
    for (final angle in [-.12, math.pi / 2 - .12]) {
      final direction = Offset(math.cos(angle), math.sin(angle));
      canvas.drawLine(center - direction * 11, center + direction * 11, erase);
    }
    erase.style = PaintingStyle.fill;
    canvas.drawPath(
      Path()
        ..moveTo(12, 12)
        ..arcTo(Rect.fromCircle(center: center, radius: 7.4), -.94, .82, false)
        ..close(),
      erase,
    );
    for (final point in [(-.94, .46), (.5, .6)]) {
      canvas.drawCircle(
        center + Offset(math.cos(point.$1), math.sin(point.$1)) * 7.55,
        point.$2,
        erase,
      );
    }
    canvas.drawCircle(center, .42, erase);
    canvas.restore();
  }

  static Path _account() => Path()
    ..addOval(Rect.fromCircle(center: const Offset(12, 6), radius: 4))
    ..moveTo(2, 22)
    ..cubicTo(2, 16.2, 6.4, 12.4, 12, 12.4)
    ..cubicTo(17.6, 12.4, 22, 16.2, 22, 22)
    ..close();

  @override
  void paint(Canvas canvas, Size size) {
    canvas.save();
    canvas.scale(size.width / 24, size.height / 24);
    if (symbol == DockSymbol.radar) {
      _paintRadar(canvas);
    } else {
      canvas.drawPath(_paths[symbol]!, Paint()..color = color);
    }
    canvas.restore();
  }

  @override
  bool shouldRepaint(_DockSymbolPainter oldDelegate) =>
      oldDelegate.symbol != symbol || oldDelegate.color != color;
}
