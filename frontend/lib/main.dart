import 'package:flutter/material.dart';
import 'widgets/mobile_viewport.dart';
import 'pages/home_page.dart';
import 'pages/login_page.dart';
import 'services/auth_session.dart';
import 'services/policy_api.dart';
import 'services/radar_api.dart';
import 'config/app_appearance.dart';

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
    restoreAppTheme();
  }

  @override
  Widget build(BuildContext context) {
    return ListenableBuilder(
      listenable: Listenable.merge([_session, appThemeMode]),
      builder: (context, _) => MaterialApp(
        title: '看懂保单',
        debugShowCheckedModeBanner: false,
        builder: (context, child) => MobileViewport(child: child!),
        themeMode: appThemeMode.value,
        theme: monochromeTheme(Brightness.light),
        darkTheme: monochromeTheme(Brightness.dark),
        home: !_session.isReady
            ? const Scaffold(body: Center(child: CircularProgressIndicator()))
            : _session.isAuthenticated
            ? Center(
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 430),
                  child: MyHomePage(
                    session: _session,
                    api: widget.api,
                    radarApi: widget.radarApi,
                  ),
                ),
              )
            : LoginPage(session: _session),
      ),
    );
  }
}
