import 'dart:convert';

import 'package:flutter/foundation.dart';
import 'package:shared_preferences/shared_preferences.dart';

import 'auth_api.dart';

class AuthSession extends ChangeNotifier {
  AuthSession({AuthApi? api, Future<SharedPreferences> Function()? preferences})
    : _api = api ?? AuthApi.instance,
      _preferences = preferences ?? SharedPreferences.getInstance;

  static final AuthSession instance = AuthSession();

  static const _tokenKey = 'policy_lens_auth_token_v1';
  static const _userKey = 'policy_lens_auth_user_v1';

  final AuthApi _api;
  final Future<SharedPreferences> Function() _preferences;
  SharedPreferences? _prefs;
  String? _accessToken;
  AuthUser? _user;
  bool _ready = false;

  bool get isReady => _ready;
  bool get isAuthenticated => _accessToken != null && _user != null;
  String? get accessToken => _accessToken;
  AuthUser? get user => _user;

  Future<void> restore() async {
    if (_ready) return;
    final prefs = await _preferences();
    _prefs = prefs;
    final savedToken = prefs.getString(_tokenKey);
    final savedUser = _readSavedUser(prefs.getString(_userKey));
    if (savedToken != null && savedToken.isNotEmpty) {
      try {
        _user = await _api.me(savedToken);
        _accessToken = savedToken;
        await prefs.setString(_userKey, jsonEncode(_user!.toJson()));
      } on AuthApiException catch (error) {
        if (error.statusCode == 401 || error.statusCode == 403) {
          await _clear(prefs);
        } else if (savedUser != null) {
          // A temporary network failure does not sign the user out.
          _accessToken = savedToken;
          _user = savedUser;
        }
      }
    }
    _ready = true;
    notifyListeners();
  }

  Future<void> requestCode(String phone) => _api.requestCode(phone);

  Future<void> requestPasswordCode(String phone, String purpose) =>
      _api.requestPasswordCode(
        phone,
        purpose,
        accessToken: purpose == 'change' ? _accessToken : null,
      );

  Future<void> loginWithPassword(String phone, String password) async =>
      _save(await _api.passwordLogin(phone, password));

  Future<void> setPassword(
    String phone,
    String password,
    String code,
    String purpose,
  ) async => _save(
    await _api.setPassword(
      phone,
      password,
      code,
      purpose,
      accessToken: purpose == 'change' ? _accessToken : null,
    ),
  );

  Future<void> loginWithCode(String phone, String code) async {
    await _save(await _api.verifyCode(phone, code));
  }

  Future<void> loginMock() async {
    await _save(await _api.mockLogin());
  }

  Future<void> logout() async {
    final token = _accessToken;
    try {
      final prefs = _prefs ?? await _preferences();
      await _clear(prefs);
    } on Exception {
      _accessToken = null;
      _user = null;
    }
    notifyListeners();
    if (token != null) {
      try {
        await _api.logout(token);
      } on Exception {
        // Leaving this device must work even when the network is unavailable.
      }
    }
  }

  /// An expired request cannot clear a newer session after an account switch.
  Future<void> invalidateIfCurrent(String failedToken) async {
    if (_accessToken != failedToken) return;
    try {
      final prefs = _prefs ?? await _preferences();
      if (_accessToken != failedToken) return;
      await _clear(prefs);
    } on Exception {
      if (_accessToken != failedToken) return;
      _accessToken = null;
      _user = null;
    }
    notifyListeners();
  }

  Future<void> _save(AuthCredentials credentials) async {
    final prefs = _prefs ?? await _preferences();
    _prefs = prefs;
    await prefs.setString(_tokenKey, credentials.accessToken);
    await prefs.setString(_userKey, jsonEncode(credentials.user.toJson()));
    _accessToken = credentials.accessToken;
    _user = credentials.user;
    _ready = true;
    notifyListeners();
  }

  Future<void> _clear(SharedPreferences prefs) async {
    _accessToken = null;
    _user = null;
    await prefs.remove(_tokenKey);
    await prefs.remove(_userKey);
  }

  static AuthUser? _readSavedUser(String? raw) {
    if (raw == null) return null;
    try {
      final json = jsonDecode(raw);
      return AuthUser.fromJson(json as Map<String, dynamic>);
    } on Exception {
      return null;
    }
  }
}
