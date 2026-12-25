import 'package:flutter/material.dart';
import '../config/app_appearance.dart';

class GlassBackButton extends StatelessWidget {
  const GlassBackButton({super.key, required this.onPressed});
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) => Container(
    width: 48,
    height: 48,
    decoration: BoxDecoration(
      shape: BoxShape.circle,
      gradient: LinearGradient(colors: [AppPalette.current.surface, AppPalette.current.soft]),
      border: Border.all(color: AppPalette.current.surface, width: 1.5),
      boxShadow: [
        BoxShadow(
          color: AppPalette.current.ink.withValues(alpha: .10),
          blurRadius: 14,
          offset: const Offset(0, 4),
        ),
      ],
    ),
    child: IconButton(
      tooltip: '返回',
      onPressed: onPressed,
      icon: Icon(
        Icons.arrow_back_ios_new_rounded,
        size: 21,
        color: AppPalette.current.ink,
      ),
    ),
  );
}
