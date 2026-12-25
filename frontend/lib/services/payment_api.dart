import 'dart:async';
import 'dart:convert';
import 'package:http/http.dart' as http;
import '../config/api_config.dart';
import 'auth_session.dart';

class PaymentApiException implements Exception {
  const PaymentApiException(this.message, {this.statusCode});
  final String message;
  final int? statusCode;
  @override
  String toString() => message;
}

class PaymentOrder {
  const PaymentOrder({
    required this.id,
    required this.policyId,
    required this.sku,
    required this.subject,
    required this.amount,
    required this.status,
  });
  final String id, sku, subject, amount, status;
  final String? policyId;
  factory PaymentOrder.fromJson(Map<String, dynamic> json) => PaymentOrder(
    id: _text(json, 'id'),
    policyId: json['policy_id'] == null ? null : _text(json, 'policy_id'),
    sku: _text(json, 'sku'),
    subject: _text(json, 'subject'),
    amount: _amount(json['amount'])!,
    status: _text(json, 'status'),
  );
}

class AnalysisPayment {
  const AnalysisPayment({
    required this.policyId,
    required this.paymentRequired,
    required this.paid,
    required this.available,
    required this.sku,
    required this.subject,
    this.environment,
    this.amount,
    this.order,
    this.message,
    this.membershipRemaining = 0,
  });
  final int membershipRemaining;
  final String policyId, sku, subject;
  final bool paymentRequired, paid, available;
  final String? environment, amount, message;
  final PaymentOrder? order;
  factory AnalysisPayment.fromJson(Map<String, dynamic> json) {
    final environment = json['environment'];
    if (![null, 'sandbox', 'production'].contains(environment) ||
        json['payment_required'] is! bool ||
        json['paid'] is! bool ||
        json['available'] is! bool) {
      throw const FormatException('Invalid payment state');
    }
    return AnalysisPayment(
      policyId: _text(json, 'policy_id'),
      membershipRemaining: json['membership_remaining'] is int
          ? json['membership_remaining'] as int
          : 0,
      paymentRequired: json['payment_required'] as bool,
      paid: json['paid'] as bool,
      available: json['available'] as bool,
      sku: _text(json, 'sku'),
      subject: _text(json, 'subject'),
      environment: environment as String?,
      amount: _amount(json['amount']),
      order: json['order'] == null
          ? null
          : PaymentOrder.fromJson(_object(json['order'])),
      message: json['message'] is String ? json['message'] as String : null,
    );
  }
}

class MembershipStatus {
  const MembershipStatus({
    required this.active,
    required this.expiresAt,
    required this.analysisRemaining,
    required this.analysisTotal,
    required this.radarDailyLimit,
    required this.radarUsedToday,
    required this.radarRemainingToday,
    required this.available,
    required this.sku,
    required this.subject,
    this.environment,
    this.amount,
    this.order,
    this.message,
    this.radarPreview = false,
    this.radarUnlimited = false,
  });
  final bool active, available;
  final bool radarPreview, radarUnlimited;
  final DateTime? expiresAt;
  final int analysisRemaining,
      analysisTotal,
      radarDailyLimit,
      radarUsedToday,
      radarRemainingToday;
  final String sku, subject;
  final String? environment, amount, message;
  final PaymentOrder? order;
  factory MembershipStatus.fromJson(Map<String, dynamic> json) {
    if (json['active'] is! bool ||
        json['available'] is! bool ||
        ![null, 'sandbox', 'production'].contains(json['environment'])) {
      throw const FormatException('Invalid membership state');
    }
    int count(String key) {
      final value = json[key];
      if (value is! int || value < 0) {
        throw const FormatException('Invalid quota');
      }
      return value;
    }

    final expiry = json['expires_at'];
    if (expiry != null && expiry is! String) {
      throw const FormatException('Invalid expiry');
    }
    return MembershipStatus(
      active: json['active'] as bool,
      radarPreview: json['radar_preview'] == true,
      radarUnlimited: json['radar_unlimited'] == true,
      expiresAt: expiry == null ? null : DateTime.parse(expiry as String),
      analysisRemaining: count('analysis_remaining'),
      analysisTotal: count('analysis_total'),
      radarDailyLimit: count('radar_daily_limit'),
      radarUsedToday: count('radar_used_today'),
      radarRemainingToday: count('radar_remaining_today'),
      available: json['available'] as bool,
      sku: _text(json, 'sku'),
      subject: _text(json, 'subject'),
      environment: json['environment'] as String?,
      amount: _amount(json['amount']),
      order: json['order'] == null
          ? null
          : PaymentOrder.fromJson(_object(json['order'])),
      message: json['message'] is String ? json['message'] as String : null,
    );
  }
}

class PaymentCheckout {
  const PaymentCheckout(this.order, this.html);
  final PaymentOrder order;
  final String? html;
}

/// Prices and authorization always come from the authenticated backend.
class PaymentApi {
  PaymentApi({
    http.Client? client,
    String? baseUrl,
    String? Function()? accessToken,
    Future<void> Function(String)? onUnauthorized,
    this.timeout = const Duration(seconds: 30),
  }) : _client = client ?? http.Client(),
       _ownsClient = client == null,
       _base = _baseUrl(baseUrl ?? ApiConfig.baseUrl),
       _token = accessToken ?? (() => AuthSession.instance.accessToken),
       _onUnauthorized =
           onUnauthorized ?? AuthSession.instance.invalidateIfCurrent;
  final http.Client _client;
  final bool _ownsClient;
  final String _base;
  final String? Function() _token;
  final Future<void> Function(String) _onUnauthorized;
  final Duration timeout;
  // Opaque comparison context for related requests; never render or persist it.
  Object? get sessionIdentity => _token();
  void close() {
    if (_ownsClient) _client.close();
  }

  Future<AnalysisPayment> analysisPayment(String policyId) async {
    final value = AnalysisPayment.fromJson(
      await _request('/policies/${_id(policyId)}/analysis-payment'),
    );
    if (value.policyId != policyId ||
        (value.order != null && value.order!.policyId != policyId)) {
      throw const PaymentApiException('付款信息与当前保单不一致，请返回列表重试');
    }
    return value;
  }

  Future<PaymentCheckout> createAnalysisOrder(
    String policyId,
    String idempotencyKey,
  ) async {
    final json = await _request(
      '/policies/${_id(policyId)}/analysis-payment',
      body: {'idempotency_key': idempotencyKey},
    );
    final order = PaymentOrder.fromJson(_object(json['order']));
    if (order.policyId != policyId) {
      throw const PaymentApiException('订单与当前保单不一致');
    }
    final form = json['payment_html'];
    if (form != null && form is! String) {
      throw const PaymentApiException('收银台暂时不可用');
    }
    return PaymentCheckout(order, form as String?);
  }

  Future<PaymentOrder> queryOrder(String orderId, String policyId) async {
    final order = PaymentOrder.fromJson(
      await _request('/payments/orders/${_id(orderId)}'),
    );
    if (order.id != orderId || order.policyId != policyId) {
      throw const PaymentApiException('订单与当前保单不一致');
    }
    return order;
  }

  Future<MembershipStatus> membership() async {
    final value = MembershipStatus.fromJson(await _request('/membership'));
    if (value.sku != 'membership_month' ||
        (value.order != null &&
            (value.order!.policyId != null || value.order!.sku != value.sku))) {
      throw const PaymentApiException('会员订单信息不一致，请重新打开会员页');
    }
    return value;
  }

  Future<PaymentCheckout> createMembershipOrder(String idempotencyKey) async {
    final json = await _request(
      '/membership/payment',
      body: {'idempotency_key': idempotencyKey},
    );
    final order = PaymentOrder.fromJson(_object(json['order']));
    _validateMembershipOrder(order);
    final form = json['payment_html'];
    if (form != null && form is! String) {
      throw const PaymentApiException('收银台暂时不可用');
    }
    return PaymentCheckout(order, form as String?);
  }

  Future<PaymentOrder> queryMembershipOrder(String orderId) async {
    final order = PaymentOrder.fromJson(
      await _request('/payments/orders/${_id(orderId)}'),
    );
    if (order.id != orderId) throw const PaymentApiException('会员订单信息不一致');
    _validateMembershipOrder(order);
    return order;
  }

  static void _validateMembershipOrder(PaymentOrder order) {
    if (order.policyId != null || order.sku != 'membership_month') {
      throw const PaymentApiException('会员订单信息不一致');
    }
  }

  Future<Map<String, dynamic>> _request(
    String path, {
    Map<String, String>? body,
  }) async {
    final token = _token();
    if (token == null || token.isEmpty) {
      throw const PaymentApiException('请先登录后付款', statusCode: 401);
    }
    final headers = {
      'Authorization': 'Bearer $token',
      'Accept': 'application/json',
      if (body != null) 'Content-Type': 'application/json',
    };
    try {
      final uri = Uri.parse('$_base/api/v1$path');
      final response =
          await (body == null
                  ? _client.get(uri, headers: headers)
                  : _client.post(uri, headers: headers, body: jsonEncode(body)))
              .timeout(timeout);
      if (response.statusCode == 401) await _onUnauthorized(token);
      if (_token() != token) throw const PaymentApiException('登录状态已变化，请重新打开保单');
      if (response.statusCode < 200 || response.statusCode >= 300) {
        String? safeDetail;
        try {
          final payload = jsonDecode(utf8.decode(response.bodyBytes));
          final detail = payload is Map ? payload['detail'] : null;
          if (const {
            '手机网站支付尚未开通，请使用电脑付款',
            '请先处理另一设备上的待付款订单',
          }.contains(detail)) {
            safeDetail = detail as String;
          }
        } catch (_) {
          // Only fixed server messages may be shown; do not expose internals.
        }
        throw PaymentApiException(safeDetail ?? switch (response.statusCode) {
          401 => '登录已失效，请重新登录',
          403 => '暂时没有访问权限',
          404 => '保单或订单不存在，请返回列表重试',
          409 => '订单状态已变化，请查询付款结果后重试',
          422 => '付款信息已失效，请重新打开保单',
          _ => '支付服务暂不可用，请稍后重试',
        }, statusCode: response.statusCode);
      }
      return _object(jsonDecode(utf8.decode(response.bodyBytes)));
    } on PaymentApiException {
      rethrow;
    } on TimeoutException {
      throw const PaymentApiException('查询超时，请稍后重试，暂勿重复付款');
    } on http.ClientException {
      throw const PaymentApiException('无法连接服务器，请检查网络后重试');
    } catch (_) {
      throw const PaymentApiException('付款信息暂时无法读取，请稍后重试');
    }
  }

  static String _id(String id) {
    if (!RegExp(r'^[A-Za-z0-9_-]{1,128}$').hasMatch(id)) {
      throw const PaymentApiException('保单或订单标识无效');
    }
    return id;
  }

  static String _baseUrl(String value) {
    final base = value.trim().replaceFirst(RegExp(r'/+$'), '');
    final uri = Uri.tryParse(base);
    if (uri == null ||
        !['http', 'https'].contains(uri.scheme) ||
        uri.host.isEmpty ||
        uri.userInfo.isNotEmpty ||
        uri.hasQuery ||
        uri.hasFragment) {
      throw ArgumentError('Invalid API URL');
    }
    return base.endsWith('/api/v1') ? base.substring(0, base.length - 7) : base;
  }
}

Map<String, dynamic> _object(Object? value) {
  if (value is! Map<String, dynamic>) {
    throw const FormatException('Expected object');
  }
  return value;
}

String _text(Map<String, dynamic> json, String key) {
  final value = json[key];
  if (value is! String || value.isEmpty) {
    throw const FormatException('Missing field');
  }
  return value;
}

String? _amount(Object? value) {
  if (value == null) return null;
  if (value is! String || !RegExp(r'^\d+(?:\.\d{1,2})?$').hasMatch(value)) {
    throw const FormatException('Invalid amount');
  }
  return value;
}
