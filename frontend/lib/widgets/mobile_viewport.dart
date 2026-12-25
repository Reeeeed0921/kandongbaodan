import 'dart:math' as math;

import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';

/// Opt-in full-device Web comparison. Regular Web and native keep host insets.
/// Dimensions are logical points, independent of devicePixelRatio.
class MobileViewport extends StatelessWidget {
  const MobileViewport({super.key, required this.child});
  final Widget child;
  static const preview =
      kIsWeb &&
      bool.fromEnvironment('KDBD_IPHONE_PREVIEW', defaultValue: false);
  static const logicalSize = Size(393, 852);
  static const previewInsets = EdgeInsets.only(top: 59, bottom: 34);

  @override
  Widget build(BuildContext context) {
    final host = MediaQuery.of(context);
    final content = LayoutBuilder(
      builder: (context, constraints) {
        final safe = preview
            ? host.viewPadding.copyWith(
                top: math.max(host.viewPadding.top, previewInsets.top),
                bottom: math.max(host.viewPadding.bottom, previewInsets.bottom),
              )
            : host.viewPadding;
        return MediaQuery(
          data: host.copyWith(
            size: constraints.biggest,
            viewPadding: safe,
            padding: preview
                ? EdgeInsets.fromLTRB(
                    math.max(0, safe.left - host.viewInsets.left),
                    math.max(0, safe.top - host.viewInsets.top),
                    math.max(0, safe.right - host.viewInsets.right),
                    math.max(0, safe.bottom - host.viewInsets.bottom),
                  )
                : host.padding,
          ),
          child: child,
        );
      },
    );
    return Center(
  child: preview
      ? FittedBox(
          fit: BoxFit.scaleDown,
          child: SizedBox.fromSize(
            size: logicalSize,
            child: Stack(
              children: [
                content,
                const Positioned(
                  top: 0,
                  left: 0,
                  right: 0,
                  child: MockIPhoneStatusBar(),
                ),
              ],
            ),
          ),
        )
      : content,
);
  }
}


class MockIPhoneStatusBar extends StatelessWidget {
  const MockIPhoneStatusBar({super.key});

  @override
  Widget build(BuildContext context) {
    const color = Colors.white;

    return SizedBox(
      height: 59,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 28),
        child: Stack(
          alignment: Alignment.center,
          children: [
            // 左边：模拟时间
            const Positioned(
              left: 0,
              child: Text(
                '6:00',
                style: TextStyle(
                  color: color,
                  fontSize: 16,
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),

            // 中间：黑色灵动岛
            Container(
              width: 112,
              height: 34,
              decoration: BoxDecoration(
                color: Colors.black,
                borderRadius: BorderRadius.circular(24),
              ),
            ),

            // 右边：信号、Wi-Fi、电池
            const Positioned(
              right: 0,
              child: Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.signal_cellular_4_bar,
                      color: color, size: 16),
                  SizedBox(width: 5),
                  Icon(Icons.wifi, color: color, size: 18),
                  SizedBox(width: 5),
                  Icon(Icons.battery_full, color: color, size: 23),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }
}