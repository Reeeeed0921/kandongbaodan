import 'dart:async';
import 'dart:convert';
import 'package:http/http.dart' as http;
import '../config/api_config.dart';
import '../models/radar_models.dart';
import 'auth_session.dart';
import 'payment_api.dart';

class RadarApiException implements Exception {
  const RadarApiException(this.message, {this.statusCode});
  final String message;
  final int? statusCode;
  @override
  String toString() => message;
}

class RadarApi {
  RadarApi({
    http.Client? client,
    String? baseUrl,
    String? Function()? accessToken,
    Future<void> Function(String)? onUnauthorized,
    this.timeout = const Duration(seconds: 30),
  }) : _client = client ?? http.Client(),
       _ownsClient = client == null,
       _base = _normalize(baseUrl ?? ApiConfig.baseUrl),
       _token = accessToken ?? (() => AuthSession.instance.accessToken),
       _onUnauthorized =
           onUnauthorized ?? AuthSession.instance.invalidateIfCurrent;
  final http.Client _client;
  final bool _ownsClient;
  final String _base;
  final String? Function() _token;
  final Future<void> Function(String) _onUnauthorized;
  final Duration timeout;
  late final PaymentApi payments = PaymentApi(
    client: _client,
    baseUrl: _base,
    accessToken: _token,
    onUnauthorized: _onUnauthorized,
  );

  void close() {
    if (_ownsClient) _client.close();
  }

  Future<List<RadarPolicyCard>> policies() async {
    final result = await _request('/policies');
    return _parse(result, (json) {
      if (json['policies'] is! List) {
        throw const FormatException('Missing policies');
      }
      return radarObjects(json['policies'], RadarPolicyCard.fromJson);
    });
  }

  Future<RadarPolicyDetail> policy(String id, {String? eventType}) async {
    final result = _parse(
      await _request('/policies/${_id(id)}', query: {'event_type': ?eventType}),
      RadarPolicyDetail.fromJson,
    );
    if (result.discoveryEvents.any(
          (event) =>
              event.policyId != id ||
              event.sourceStatus != 'unverified' ||
              event.clauses.isEmpty ||
              event.clauses.any(
                (clause) =>
                    clause.excerpt.trim().isEmpty ||
                    clause.pageStart < 1 ||
                    clause.pageEnd < clause.pageStart,
              ),
        ) ||
        result.policy.id != id ||
        (result.summary != null && result.summary!.policyId != id) ||
        result.events.any(
          (event) =>
              event.policies.isEmpty ||
              event.policies.any((policy) => policy.id != id),
        )) {
      throw const RadarApiException('保单内容与当前页面不一致，请返回列表重试');
    }
    return result;
  }

  Future<void> matchDiscoveredPolicies() async {
    await _request('/discovery/match-policies', method: 'POST', body: const {});
  }

  Future<List<RadarWebArticle>> favorites() async => _parse(
    await _request('/favorites'),
    (json) => radarObjects(json['items'], RadarWebArticle.fromJson),
  );

  Future<void> setFavorite(String jobId, String url, bool saved) async {
    await _request(
      '/favorites',
      method: 'POST',
      body: {'job_id': jobId, 'url': url, 'saved': saved},
    );
  }

  Future<RadarOverview> overview() async =>
      _parse(await _request('/overview'), RadarOverview.fromJson);
  Future<RadarFeed> feed({
    String tab = 'mine',
    String? eventType,
    String? cursor,
    int limit = 20,
  }) async => _parse(
    await _request(
      '/feed',
      query: {
        'tab': tab,
        'limit': '$limit',
        'event_type': ?eventType,
        'cursor': ?cursor,
      },
    ),
    RadarFeed.fromJson,
  );
  Future<RadarEvent> detail(String id) async =>
      _parse(await _request('/events/${_id(id)}'), RadarEvent.fromJson);
  Future<RadarWebJob> discover({
    required String category,
    int days = 90,
    bool forceRefresh = false,
  }) async => _parse(
    await _request(
      '/discovery',
      method: 'POST',
      body: {
        'category': category,
        'lookback_days': days,
        if (forceRefresh) 'force_refresh': true,
      },
    ),
    RadarWebJob.fromJson,
  );
  Future<RadarWebJob> discovery(String id) async =>
      _parse(await _request('/discovery/${_id(id)}'), RadarWebJob.fromJson);
  Future<RadarWebJob?> latestDiscovery({
    required String category,
    int days = 90,
  }) async {
    final result = await _request(
      '/discovery/latest',
      query: {'category': category, 'lookback_days': '$days'},
      allowNull: true,
    );
    return result.isEmpty ? null : _parse(result, RadarWebJob.fromJson);
  }

  Future<RadarUserState> updateState(
    String id, {
    bool? isRead,
    bool? isSaved,
  }) async {
    if (isRead == null && isSaved == null) {
      throw const RadarApiException('请选择要更新的状态');
    }
    return _parse(
      await _request(
        '/events/${_id(id)}/user-state',
        body: {'is_read': ?isRead, 'is_saved': ?isSaved},
      ),
      RadarUserState.fromJson,
    );
  }

  Future<Map<String, dynamic>> _request(
    String path, {
    Map<String, String>? query,
    Map<String, dynamic>? body,
    String? method,
    bool allowNull = false,
  }) async {
    final token = _token();
    if (token == null || token.isEmpty) {
      throw const RadarApiException('请先登录后查看雷达', statusCode: 401);
    }
    final uri = Uri.parse(
      '$_base/api/v1/radar$path',
    ).replace(queryParameters: query);
    final headers = {
      'Authorization': 'Bearer $token',
      'Accept': 'application/json',
      if (body != null) 'Content-Type': 'application/json',
    };
    try {
      final response =
          await (body == null
                  ? _client.get(uri, headers: headers)
                  : method == 'POST'
                  ? _client.post(uri, headers: headers, body: jsonEncode(body))
                  : _client.patch(
                      uri,
                      headers: headers,
                      body: jsonEncode(body),
                    ))
              .timeout(timeout);
      if (response.statusCode == 401) {
        try {
          await _onUnauthorized(token);
        } catch (_) {
          /* Keep the HTTP error. */
        }
      }
      if (response.statusCode < 200 || response.statusCode >= 300) {
        // Do not expose server internals; detail may be a string or validation array.
        throw RadarApiException(switch (response.statusCode) {
          401 => '登录已失效，请重新登录',
          403 => path == '/discovery' ? '您还不是会员，没有搜索机会' : '暂时没有访问权限',
          404 => '该事件暂不可查看',
          422 => '列表条件或提交的信息已失效，请刷新重试',
          429 => _rateLimitMessage(response),
          _ => '雷达服务暂时不可用，请稍后重试',
        }, statusCode: response.statusCode);
      }
      // A successful request from an old login must never enter the new account UI.
      if (_token() != token) throw const RadarApiException('登录状态已变化，请重新打开雷达');
      final decoded = jsonDecode(utf8.decode(response.bodyBytes));
      if (allowNull && decoded == null) return {};
      return radarObject(decoded);
    } on RadarApiException {
      rethrow;
    } on TimeoutException {
      throw const RadarApiException('请求超时，请稍后重试');
    } on http.ClientException {
      throw const RadarApiException('无法连接服务器，请检查网络后重试');
    } catch (_) {
      throw const RadarApiException('服务器返回的数据格式异常，请稍后重试');
    }
  }

  T _parse<T>(
    Map<String, dynamic> json,
    T Function(Map<String, dynamic>) parse,
  ) {
    try {
      return parse(json);
    } catch (_) {
      throw const RadarApiException('服务器返回的数据格式异常，请稍后重试');
    }
  }

  static String _id(String id) {
    if (id.isEmpty || id.length > 128) throw const RadarApiException('事件标识无效');
    return Uri.encodeComponent(id);
  }

  static String _normalize(String value) {
    final base = value.trim().replaceFirst(RegExp(r'/+$'), '');
    final uri = Uri.tryParse(base);
    if (uri == null ||
        !['http', 'https'].contains(uri.scheme) ||
        uri.host.isEmpty ||
        uri.userInfo.isNotEmpty ||
        uri.hasQuery ||
        uri.hasFragment) {
      throw ArgumentError.value(value, 'baseUrl', 'Expected HTTP(S) URL');
    }
    return base.endsWith('/api/v1') ? base.substring(0, base.length - 7) : base;
  }
}

String _rateLimitMessage(http.Response response) {
  try {
    final detail =
        (jsonDecode(utf8.decode(response.bodyBytes)) as Map)['detail'];
    if (const ['今日搜索机会已用完，请明天再试', '请稍后再搜索', '搜索服务繁忙，请稍后重试'].contains(detail)) {
      return detail as String;
    }
  } catch (_) {
    /* Use a safe generic message. */
  }
  return '请求过于频繁，请稍后重试';
}
