import 'dart:typed_data';
import 'package:flutter/material.dart';

/// Only a presentation layer. Cropping and color processing remain in BackgroundEngine.
class ThemePreview extends StatelessWidget {
  const ThemePreview({super.key, this.asset, this.bytes, required this.onApply})
    : assert(asset != null || bytes != null);
  final String? asset;
  final Uint8List? bytes;
  final VoidCallback onApply;

  @override
  Widget build(BuildContext context) {
    final image = bytes != null
        ? Image.memory(bytes!, fit: BoxFit.cover)
        : Image.asset(asset!, fit: BoxFit.cover);
    return Scaffold(
      backgroundColor: const Color(0xFF19191B),
      body: SafeArea(
        child: Column(
          children: [
            Padding(
              padding: const EdgeInsets.fromLTRB(20, 12, 20, 8),
              child: Row(
                children: [
                  _roundAction(
                    Icons.close_rounded,
                    () => Navigator.pop(context),
                  ),
                  const Expanded(
                    child: Text(
                      '壁纸预览',
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        fontSize: 20,
                        fontWeight: FontWeight.w800,
                        color: Colors.white,
                      ),
                    ),
                  ),
                  const SizedBox(width: 48),
                ],
              ),
            ),
            Expanded(
              child: Padding(
                padding: const EdgeInsets.symmetric(
                  horizontal: 28,
                  vertical: 20,
                ),
                child: Center(
                  child: AspectRatio(
                    aspectRatio: 393 / 852,
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(32),
                      child: Stack(
                        fit: StackFit.expand,
                        children: [
                          image,
                          const ColoredBox(color: Color(0x33000000)),
                          const Column(
                            children: [
                              SizedBox(height: 28),
                              Text(
                                '看懂保单',
                                style: TextStyle(
                                  color: Colors.white,
                                  fontWeight: FontWeight.w800,
                                ),
                              ),
                              Spacer(),
                              Text(
                                '您现在有',
                                style: TextStyle(color: Colors.white),
                              ),
                              SizedBox(height: 8),
                              Text(
                                '0 份保单',
                                style: TextStyle(
                                  color: Colors.white,
                                  fontSize: 30,
                                  fontWeight: FontWeight.w800,
                                ),
                              ),
                              Spacer(),
                              Padding(
                                padding: EdgeInsets.all(22),
                                child: Row(
                                  children: [
                                    Icon(
                                      Icons.add_rounded,
                                      color: Colors.white,
                                      size: 34,
                                    ),
                                    SizedBox(width: 14),
                                    Text(
                                      '添加保险材料',
                                      style: TextStyle(
                                        color: Colors.white,
                                        fontWeight: FontWeight.w600,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
              ),
            ),
            Padding(
              padding: const EdgeInsets.fromLTRB(24, 12, 24, 24),
              child: Row(
                children: [
                  Expanded(
                    child: FilledButton(
                      style: FilledButton.styleFrom(
                        backgroundColor: const Color(0xFF303033),
                        foregroundColor: Colors.white,
                      ),
                      onPressed: () => Navigator.pop(context),
                      child: const Text('取消'),
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: FilledButton(
                      style: FilledButton.styleFrom(
                        backgroundColor: Colors.white,
                        foregroundColor: const Color(0xFF19191B),
                      ),
                      onPressed: onApply,
                      child: const Text('应用'),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _roundAction(IconData icon, VoidCallback onTap) => SizedBox(
    width: 48,
    height: 48,
    child: IconButton(
      onPressed: onTap,
      icon: Icon(icon),
      color: Colors.white,
      style: IconButton.styleFrom(backgroundColor: const Color(0xFF3A3A3D)),
    ),
  );
}
