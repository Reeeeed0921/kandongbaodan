import 'package:flutter/material.dart';
import 'widgets/mobile_viewport.dart';
import 'pages/home_page.dart';
import 'pages/login_page.dart';
import 'services/auth_session.dart';
import 'services/policy_api.dart';
import 'services/radar_api.dart';

void main() => runApp(const MyApp());

class MyApp extends StatefulWidget {
  const MyApp({super.key, this.session, this.api, this.radarApi});
  final AuthSession? session;
  final PolicyApi? api;
  final RadarApi? radarApi;
  @override
  State<MyApp> createState() => _MyAppState();
}

class _MyAppState extends State<MyApp> {
  AuthSession get _session => widget.session ?? AuthSession.instance;
  @override
  void initState() {
    super.initState();
    _session.restore();
  }

  @override
  Widget build(BuildContext context) {
    const ink = Color(0xFF19191B);
    const canvas = Color(0xFFF8F8FA);
    final scheme = ColorScheme.fromSeed(
      seedColor: ink,
      brightness: Brightness.light,
      surface: Colors.white,
    );
    return ListenableBuilder(
      listenable: _session,
      builder: (context, _) => MaterialApp(
        title: '看懂保单',
        debugShowCheckedModeBanner: false,
        builder: (context, child) => MobileViewport(child: child!),
        themeMode: ThemeMode.light,
        theme: ThemeData(
          useMaterial3: true,
          // Keep the existing Latin face; resolve Chinese from our local asset.
          fontFamily: 'Roboto',
          fontFamilyFallback: const ['InsuredSans'],
          brightness: Brightness.light,
          colorScheme: scheme,
          scaffoldBackgroundColor: canvas,
          cardColor: Colors.white,
          appBarTheme: const AppBarTheme(
            backgroundColor: canvas,
            foregroundColor: ink,
            surfaceTintColor: Colors.transparent,
            titleTextStyle: TextStyle(
              fontSize: 20,
              fontFamily: 'Roboto',
              fontFamilyFallback: ['InsuredSans'],
              fontWeight: FontWeight.w800,
              color: ink,
            ),
          ),
          textTheme: const TextTheme(
            titleLarge: TextStyle(color: ink, fontWeight: FontWeight.w800),
            titleMedium: TextStyle(color: ink, fontWeight: FontWeight.w700),
            bodyMedium: TextStyle(color: ink),
            bodySmall: TextStyle(color: Color(0xFF929298)),
          ),
          filledButtonTheme: FilledButtonThemeData(
            style: FilledButton.styleFrom(
              backgroundColor: ink,
              foregroundColor: Colors.white,
              shape: const StadiumBorder(),
              textStyle: const TextStyle(
                fontFamily: 'Roboto',
                fontFamilyFallback: ['InsuredSans'],
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
        ),
        home: !_session.isReady
            ? const Scaffold(
                backgroundColor: canvas,
                body: Center(child: CircularProgressIndicator(color: ink)),
              )
            : _session.isAuthenticated
            ? Center(
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 430),
                  child: MyHomePage(session: _session, api: widget.api, radarApi: widget.radarApi),
                ),
              )
            : LoginPage(session: _session),
      ),
    );
  }
}
