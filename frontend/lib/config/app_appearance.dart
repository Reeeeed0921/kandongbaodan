import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

/// The existing background settings remain the persisted source of appearance.
final appThemeMode = ValueNotifier<ThemeMode>(ThemeMode.light);

Future<void> restoreAppTheme() async {
  try {
    final prefs = await SharedPreferences.getInstance();
    final raw = prefs.getString('adaptive_background_v1');
    if (raw == null) return;
    final value = jsonDecode(raw) as Map<String, dynamic>;
    appThemeMode.value = value['theme'] == 'dark'
        ? ThemeMode.dark
        : ThemeMode.light;
  } catch (_) {
    /* The existing background settings handle corrupt preferences. */
  }
}

class AppPalette {
  const AppPalette(this.dark);
  final bool dark;
  static AppPalette get current =>
      AppPalette(appThemeMode.value == ThemeMode.dark);
  static AppPalette of(BuildContext context) =>
      AppPalette(Theme.of(context).brightness == Brightness.dark);
  Color get canvas => dark ? const Color(0xFF111113) : const Color(0xFFF8F8FA);
  Color get surface => dark ? const Color(0xFF202023) : Colors.white;
  Color get soft => dark ? const Color(0xFF2D2D31) : const Color(0xFFEDEDF0);
  Color get ink => dark ? const Color(0xFFF5F5F7) : const Color(0xFF19191B);
  Color get muted => dark ? const Color(0xFFB5B5BD) : const Color(0xFF74747C);
  Color get stroke => dark ? const Color(0xFF46464D) : const Color(0xFFDCDCE1);
  Color get inverse => dark ? const Color(0xFF161618) : Colors.white;
}

ThemeData monochromeTheme(Brightness brightness) {
  final p = AppPalette(brightness == Brightness.dark);
  final scheme = ColorScheme(
    brightness: brightness,
    primary: p.ink,
    onPrimary: p.inverse,
    secondary: p.ink,
    onSecondary: p.inverse,
    surface: p.surface,
    onSurface: p.ink,
    error: p.ink,
    onError: p.inverse,
    primaryContainer: p.soft,
    onPrimaryContainer: p.ink,
    secondaryContainer: p.soft,
    onSecondaryContainer: p.ink,
    surfaceContainerHighest: p.soft,
    outline: p.stroke,
    onSurfaceVariant: p.muted,
  );
  return ThemeData(
    useMaterial3: true,
    brightness: brightness,
    colorScheme: scheme,
    fontFamily: 'Roboto',
    fontFamilyFallback: const ['InsuredSans'],
    scaffoldBackgroundColor: p.canvas,
    cardColor: p.surface,
    appBarTheme: AppBarTheme(
      backgroundColor: p.canvas,
      foregroundColor: p.ink,
      surfaceTintColor: Colors.transparent,
      titleTextStyle: TextStyle(
        fontFamily: 'Roboto',
        fontFamilyFallback: const ['InsuredSans'],
        fontSize: 20,
        fontWeight: FontWeight.w800,
        color: p.ink,
      ),
    ),
    textTheme: TextTheme(
      titleLarge: TextStyle(color: p.ink, fontWeight: FontWeight.w800),
      titleMedium: TextStyle(color: p.ink, fontWeight: FontWeight.w700),
      bodyMedium: TextStyle(color: p.ink),
      bodySmall: TextStyle(color: p.muted),
    ),
    progressIndicatorTheme: ProgressIndicatorThemeData(
      color: p.ink,
      linearTrackColor: p.soft,
      circularTrackColor: p.soft,
    ),
    textSelectionTheme: TextSelectionThemeData(
      cursorColor: p.ink,
      selectionColor: p.ink.withValues(alpha: .2),
      selectionHandleColor: p.ink,
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        backgroundColor: p.ink,
        foregroundColor: p.inverse,
        shape: const StadiumBorder(),
        textStyle: const TextStyle(
          fontFamily: 'Roboto',
          fontFamilyFallback: ['InsuredSans'],
          fontWeight: FontWeight.w700,
        ),
      ),
    ),
  );
}
