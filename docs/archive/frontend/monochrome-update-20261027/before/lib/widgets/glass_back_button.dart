import 'package:flutter/material.dart';

class GlassBackButton extends StatelessWidget {
  const GlassBackButton({super.key, required this.onPressed});
  final VoidCallback onPressed;

  @override
  Widget build(BuildContext context) => Container(
    width: 48,
    height: 48,
    decoration: BoxDecoration(
      shape: BoxShape.circle,
      gradient: const LinearGradient(colors: [Colors.white, Color(0xFFE6F0FF)]),
      border: Border.all(color: Colors.white, width: 1.5),
      boxShadow: [
        BoxShadow(
          color: Colors.blue.withValues(alpha: .10),
          blurRadius: 14,
          offset: const Offset(0, 4),
        ),
      ],
    ),
    child: IconButton(
      tooltip: '返回',
      onPressed: onPressed,
      icon: const Icon(
        Icons.arrow_back_ios_new_rounded,
        size: 21,
        color: Color(0xFF253858),
      ),
    ),
  );
}
