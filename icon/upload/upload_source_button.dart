import 'package:flutter/material.dart';

import '../config/app_appearance.dart';

enum UploadSourceArtwork { file, album, camera }

class UploadSourceIcon extends StatelessWidget {
  const UploadSourceIcon({super.key, required this.artwork, this.size = 42});

  final UploadSourceArtwork artwork;
  final double size;

  @override
  Widget build(BuildContext context) => Image.asset(
    'assets/icons/upload/${artwork.name}.png',
    width: size,
    height: size,
    fit: BoxFit.contain,
    filterQuality: FilterQuality.high,
    excludeFromSemantics: true,
  );
}

/// Shared by the initial upload card and the add-more attachment sheet.
class UploadSourceButton extends StatelessWidget {
  const UploadSourceButton({
    super.key,
    required this.artwork,
    required this.label,
    required this.onTap,
    this.enabled = true,
  });

  final UploadSourceArtwork artwork;
  final String label;
  final VoidCallback onTap;
  final bool enabled;

  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    return Semantics(
      button: true,
      label: label,
      container: true,
      excludeSemantics: true,
      enabled: enabled,
      onTap: enabled ? onTap : null,
      child: Material(
        color: p.soft.withValues(alpha: .55),
        borderRadius: BorderRadius.circular(18),
        child: InkWell(
          onTap: enabled ? onTap : null,
          borderRadius: BorderRadius.circular(18),
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 12, horizontal: 4),
            child: Opacity(
              opacity: enabled ? 1 : .45,
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  UploadSourceIcon(artwork: artwork),
                  const SizedBox(height: 8),
                  Text(
                    label,
                    style: TextStyle(
                      color: p.ink,
                      fontSize: 14,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
