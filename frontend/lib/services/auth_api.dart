import 'dart:async';
import 'dart:convert';

import 'package:http/http.dart' as http;

import '../config/api_config.dart';

class AuthApiException implements Exception {
  const AuthApiException(this.userMessage, {this.statusCode});

  final String userMessage;
  final int? statusCode;

  @override
  String toString() => userMessage;
}

class AuthUser {
  const AuthUser({required this.id, required this.phone});

  final String id;
  final String phone;

  bool get isMock => phone == '00000000000';

  String get maskedPhone {
    if (isMock) return '测试账号';
    if (phone.length != 11) return phone;
    return '${phone.substring(0, 3)}****${phone.substring(7)}';
  }

  Map<String, String> toJson() => {'id': id, 'phone': phone};

  factory AuthUser.fromJson(Map<String, dynamic> json) {
    final id = json['id']?.toString();
    final phone = json['phone'];
    if (id == null || id.isEmpty || phone is! String || phone.isEmpty) {
      throw const FormatException('Invalid user');
    }
    return AuthUser(id: id, phone: phone);
  }
}

class AuthCredentials {
  const AuthCredentials({required this.accessToken, required this.user});

  final String accessToken;
  final AuthUser user;

  factory AuthCredentials.fromJson(Map<String, dynamic> json) {
    final token = json['access_token'];
    final type = json['token_type'];
    final user = json['user'];
    if (token is! String ||
        token.isEmpty ||
        type is! String ||
        type.toLowerCase() != 'bearer' ||
        user is! Map<String, dynamic>) {
      throw const FormatException('Invalid credentials');
    }
    return AuthCredentials(accessToken: token, user: AuthUser.fromJson(user));
  }
}

class AuthApi {
  AuthApi({
    http.Client? client,
    String? baseUrl,
    this.timeout = const Duration(seconds: 15),
  }) : _client = client ?? http.Client(),
       _ownsClient = client == null,
       _baseUrl = _normalizeBaseUrl(baseUrl ?? ApiConfig.baseUrl);

  static final AuthApi instance = AuthApi();

  final http.Client _client;
  final bool _ownsClient;
  final String _baseUrl;
  final Duration timeout;

  void close() {
    if (_ownsClient) _client.close();
  }

  Future<void> requestCode(String phone) async {
    try {
      await _post('/sms/request', {'phone': phone});
    } on AuthApiException catch (error) {
      if (error.statusCode != 503) rethrow;
      const mockEnabled = bool.fromEnvironment('AUTH_MOCK_ENABLED');
      throw AuthApiException(
        mockEnabled ? '短信服务暂未开通，请先使用测试账号' : '短信服务暂未开通，请稍后重试',
        statusCode: 503,
      );
    }
  }

  Future<AuthCredentials> verifyCode(String phone, String code) async {
    final json = await _post('/sms/verify', {'phone': phone, 'code': code});
    return _parse(() => AuthCredentials.fromJson(json));
  }

  Future<void> requestPasswordCode(
    String phone,
    String purpose, {
    String? accessToken,
  }) async {
    await _post('/password/code', {
      'phone': phone,
      'purpose': purpose,
    }, accessToken: accessToken);
  }

  Future<AuthCredentials> passwordLogin(String phone, String password) async {
    final json = await _post('/password/login', {
      'phone': phone,
      'password': password,
    });
    return _parse(() => AuthCredentials.fromJson(json));
  }

  Future<AuthCredentials> setPassword(
    String phone,
    String password,
    String code,
    String purpose, {
    String? accessToken,
  }) async {
    final json = await _post('/password/set', {
      'phone': phone,
      'password': password,
      'code': code,
      'purpose': purpose,
    }, accessToken: accessToken);
    return _parse(() => AuthCredentials.fromJson(json));
  }

  Future<AuthUser> me(String accessToken) async {
    final json = await _send(
      () => _client.get(_uri('/me'), headers: _bearer(accessToken)),
    );
    return _parse(() {
      final user = json['user'];
      return AuthUser.fromJson(user is Map<String, dynamic> ? user : json);
    });
  }

  Future<void> logout(String accessToken) async {
    await _post('/logout', const {}, accessToken: accessToken);
  }

  /// The server rejects this endpoint outside its explicit test environment.
  Future<AuthCredentials> mockLogin() async {
    final json = await _post('/mock-login', const {});
    return _parse(() => AuthCredentials.fromJson(json));
  }

  Future<Map<String, dynamic>> _post(
    String path,
    Map<String, Object?> body, {
    String? accessToken,
  }) => _send(
    () => _client.post(
      _uri(path),
      headers: {
        'Content-Type': 'application/json',
        if (accessToken != null) ..._bearer(accessToken),
      },
      body: jsonEncode(body),
    ),
  );

  Future<Map<String, dynamic>> _send(
    Future<http.Response> Function() request,
  ) async {
    try {
      final response = await request().timeout(timeout);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        throw AuthApiException(
          _statusMessage(response.statusCode),
          statusCode: response.statusCode,
        );
      }
      if (response.bodyBytes.isEmpty) return <String, dynamic>{};
      final decoded = jsonDecode(utf8.decode(response.bodyBytes));
      if (decoded is! Map<String, dynamic>) {
        throw const FormatException('Invalid JSON object');
      }
      return decoded;
    } on AuthApiException {
      rethrow;
    } on TimeoutException {
      throw const AuthApiException('连接超时，请稍后重试');
    } on FormatException {
      throw const AuthApiException('服务器返回的数据格式异常，请稍后重试');
    } on http.ClientException {
      throw const AuthApiException('无法连接服务器，请检查网络后重试');
    } on Exception {
      throw const AuthApiException('请求失败，请稍后重试');
    }
  }

  T _parse<T>(T Function() parse) {
    try {
      return parse();
    } on Exception {
      throw const AuthApiException('服务器返回的数据格式异常，请稍后重试');
    }
  }

  Uri _uri(String path) => Uri.parse('$_baseUrl/api/v1/auth$path');

  static Map<String, String> _bearer(String token) => {
    'Authorization': 'Bearer $token',
  };

  static String _normalizeBaseUrl(String baseUrl) {
    final trimmed = baseUrl.trim().replaceFirst(RegExp(r'/+$'), '');
    final uri = Uri.tryParse(trimmed);
    if (uri == null ||
        !{'http', 'https'}.contains(uri.scheme) ||
        uri.host.isEmpty ||
        uri.userInfo.isNotEmpty ||
        uri.hasQuery ||
        uri.hasFragment) {
      throw ArgumentError.value(baseUrl, 'baseUrl', 'Expected an HTTP(S) URL');
    }
    return trimmed.endsWith('/api/v1')
        ? trimmed.substring(0, trimmed.length - '/api/v1'.length)
        : trimmed;
  }

  static String _statusMessage(int code) => switch (code) {
    400 || 422 => '信息有误、验证码已过期或账号状态不符合要求',
    401 || 403 => '手机号、密码或登录状态有误，请检查后重试',
    404 => '登录服务暂不可用，请稍后重试',
    429 => '操作太频繁，请稍后再试',
    >= 500 => '服务暂时不可用，请稍后重试',
    _ => '请求失败，请稍后重试',
  };
}
