import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:http/http.dart' as http;
import 'package:http_parser/http_parser.dart';

import '../config/api_config.dart';
import '../models/policy_models.dart';
import '../models/policy_history.dart';
import 'auth_session.dart';
import 'payment_api.dart';

/// Safe, user-facing API failure. Never contains raw server exceptions.
class PolicyApiException implements Exception {
  const PolicyApiException(
    this.userMessage, {
    this.statusCode,
    this.retryable = false,
  });

  final String userMessage;
  final int? statusCode;
  final bool retryable;

  @override
  String toString() => userMessage;
}

class PolicyApi {
  PolicyApi({
    http.Client? client,
    String? baseUrl,
    String? Function()? accessToken,
    Future<void> Function(String)? onUnauthorized,
    this.normalTimeout = const Duration(seconds: 30),
    this.uploadTimeout = const Duration(seconds: 120),
    this.analysisTimeout = const Duration(seconds: 180),
    this.questionTimeout = const Duration(seconds: 60),
  }) : _client = client ?? http.Client(),
       _ownsClient = client == null,
       _baseUrl = _normalizeBaseUrl(baseUrl ?? ApiConfig.baseUrl),
       _accessToken = accessToken ?? (() => AuthSession.instance.accessToken),
       _onUnauthorized =
           onUnauthorized ?? AuthSession.instance.invalidateIfCurrent;

  static final PolicyApi instance = PolicyApi();

  late final PaymentApi payments = PaymentApi(
    client: _client,
    baseUrl: _baseUrl,
    accessToken: _accessToken,
    onUnauthorized: _onUnauthorized,
  );

  final http.Client _client;
  final bool _ownsClient;
  final String _baseUrl;
  final String? Function() _accessToken;
  final Future<void> Function(String) _onUnauthorized;
  final Duration normalTimeout;
  final Duration uploadTimeout;
  final Duration analysisTimeout;
  final Duration questionTimeout;

  /// Closes only the client created by this instance.
  void close() {
    if (_ownsClient) _client.close();
  }

  Future<List<PolicyRecord>> listPolicies() async {
    final json = await _get('', timeout: normalTimeout);
    return _parse(() {
      final items = json['policies'];
      if (items is! List) throw const FormatException('Missing policies');
      return items.map((item) => PolicyRecord.fromJson(_object(item))).toList();
    });
  }

  Future<PolicyRecord> uploadFiles(
    List<UploadAttachment> attachments, {
    InsuredPersonInfo? insuredPerson,
  }) async {
    if (attachments.isEmpty || attachments.length > 9) {
      throw const PolicyApiException('请选择 1–9 个保单文件');
    }
    for (final attachment in attachments) {
      if (attachment.name.trim().isEmpty || attachment.bytes.isEmpty) {
        throw const PolicyApiException('附件名称或内容为空，请重新选择');
      }
      if (_mediaType(attachment.name) == null) {
        throw const PolicyApiException('只支持 PDF、JPG、PNG 或 WebP 文件');
      }
    }

    final token = _accessToken();
    final request = http.MultipartRequest('POST', _uri('/upload-batch'));
    request.headers['Accept'] = 'application/json';
    request.headers.addAll(_authHeader(token));
    if (insuredPerson != null) {
      request.fields['insured_name'] = insuredPerson.name;
      request.fields['insured_relationship'] = insuredPerson.relationship;
    }
    for (final attachment in attachments) {
      request.files.add(
        http.MultipartFile.fromBytes(
          'files',
          attachment.bytes,
          filename: attachment.name,
          contentType: _mediaType(attachment.name),
        ),
      );
    }

    final json = await _send(
      () async => http.Response.fromStream(await _client.send(request)),
      uploadTimeout,
      bearerToken: token,
    );
    return _parse(() => PolicyRecord.fromJson(json));
  }

  Future<PolicyStatus> getStatus(String policyId) async {
    final json = await _get('/${_id(policyId)}/status', timeout: normalTimeout);
    return _parse(() => PolicyStatus.fromJson(json));
  }

  Future<InsuredPersonInfo?> getInsuredPerson(String policyId) async {
    final json = await _get(
      '/${_id(policyId)}/insured-person',
      timeout: normalTimeout,
    );
    return _parse(
      () => json['insured_person'] == null
          ? null
          : InsuredPersonInfo.fromJson(_object(json['insured_person'])),
    );
  }

  Future<InsuredPersonInfo> updateInsuredPerson(
    String policyId,
    InsuredPersonInfo person,
  ) async {
    final token = _accessToken();
    final json = await _send(
      () => _client.patch(
        _uri('/${_id(policyId)}/insured-person'),
        headers: {'Content-Type': 'application/json', ..._authHeader(token)},
        body: jsonEncode(person.toJson()),
      ),
      normalTimeout,
      bearerToken: token,
    );
    return _parse(
      () => InsuredPersonInfo.fromJson(_object(json['insured_person'])),
    );
  }

  Future<PolicySummary> getSummary(String policyId) async {
    try {
      final json = await _get(
        '/${_id(policyId)}/summary',
        timeout: analysisTimeout,
      );
      return _parse<PolicySummary>(() => PolicySummary.fromJson(json));
    } on PolicyApiException catch (error) {
      if (error.statusCode == 502) {
        throw const PolicyApiException(
          '文件已解析，但摘要生成未完成。请重新生成摘要，也可直接询问这份保单。',
          statusCode: 502,
          retryable: true,
        );
      }
      rethrow;
    }
  }

  Future<PolicyAnswer> ask(String policyId, String query) async {
    final cleanQuery = query.trim();
    if (cleanQuery.isEmpty) {
      throw const PolicyApiException('请输入要咨询的问题');
    }
    final json = await _postJson('/${_id(policyId)}/ask', {
      'query': cleanQuery,
    }, timeout: questionTimeout);
    return _parse(() => PolicyAnswer.fromJson(json));
  }

  Future<PolicyHistoryPage> getHistory(
    String policyId, {
    int limit = 50,
    int? beforeId,
  }) async {
    if (limit < 1 || limit > 100 || (beforeId != null && beforeId <= 0)) {
      throw const PolicyApiException('历史记录分页参数无效');
    }
    final query = Uri(
      queryParameters: {
        'limit': '$limit',
        if (beforeId != null) 'before_id': '$beforeId',
      },
    ).query;
    final json = await _get(
      '/${_id(policyId)}/history?$query',
      timeout: normalTimeout,
    );
    return _parse(() {
      final page = PolicyHistoryPage.fromJson(json);
      if (page.policyId != policyId ||
          (beforeId != null && page.items.any((item) => item.id >= beforeId))) {
        throw const FormatException('History page does not match request');
      }
      return page;
    });
  }

  Future<PolicyClaimResult> verifyClaim(String policyId, String claim) async {
    final cleanClaim = claim.trim();
    if (cleanClaim.isEmpty || cleanClaim.length > 500) {
      throw const PolicyApiException('请输入 1–500 字的待核查说法');
    }
    final json = await _postJson('/${_id(policyId)}/verify-claim', {
      'claim': cleanClaim,
    }, timeout: questionTimeout);
    return _parse(() => PolicyClaimResult.fromJson(json));
  }

  Future<SourceDocument> getDocumentText(String policyId) async {
    final json = await _get(
      '/${_id(policyId)}/document-text',
      timeout: normalTimeout,
    );
    return _parse(() => SourceDocument.fromJson(json));
  }

  /// Original PDF endpoint; browser callers must use [getDocumentBytes] to send bearer auth.
  Uri documentUri(String policyId) => _uri('/${_id(policyId)}/document');

  /// Fetches the original PDF with the user's bearer credential.
  Future<Uint8List> getDocumentBytes(String policyId) async {
    final token = _accessToken();
    final response = await _sendResponse(
      () => _client.get(documentUri(policyId), headers: _authHeader(token)),
      uploadTimeout,
      bearerToken: token,
    );
    if (response.bodyBytes.isEmpty) {
      throw const PolicyApiException('原始 PDF 暂时无法打开，请稍后重试');
    }
    return response.bodyBytes;
  }

  Future<Uint8List> getDocumentPageImage(
    String policyId,
    int page, {
    bool focusVisual = false,
    int? tableIndex,
  }) async {
    final token = _accessToken();
    final response = await _sendResponse(
      () => _client.get(
        _uri(
          '/${_id(policyId)}/document-pages/$page/image${tableIndex != null
              ? '?table_index=$tableIndex'
              : focusVisual
              ? '?focus_visual=true'
              : ''}',
        ),
        headers: _authHeader(token),
      ),
      normalTimeout,
      bearerToken: token,
    );
    final bytes = response.bodyBytes;
    if (bytes.length < 8 ||
        bytes[0] != 137 ||
        bytes[1] != 80 ||
        bytes[2] != 78 ||
        bytes[3] != 71) {
      throw const PolicyApiException('原版页面暂时无法显示，请稍后重试');
    }
    return bytes;
  }

  Future<PolicyStatus> analyze(String policyId) async {
    final json = await _postJson(
      '/${_id(policyId)}/analyze',
      const {},
      timeout: normalTimeout,
    );
    return _parse(() => PolicyStatus.fromJson(json));
  }

  Future<PolicyStatus> retry(String policyId) async {
    final json = await _postJson(
      '/${_id(policyId)}/retry',
      const {},
      timeout: normalTimeout,
    );
    return _parse(() => PolicyStatus.fromJson(json));
  }

  Future<void> deletePolicy(String policyId) async {
    final token = _accessToken();
    await _send(
      () => _client.delete(
        _uri('/${_id(policyId)}'),
        headers: _authHeader(token),
      ),
      normalTimeout,
      bearerToken: token,
    );
  }

  Future<Map<String, dynamic>> _get(String path, {required Duration timeout}) {
    final token = _accessToken();
    return _send(
      () => _client.get(_uri(path), headers: _authHeader(token)),
      timeout,
      bearerToken: token,
    );
  }

  Future<Map<String, dynamic>> _postJson(
    String path,
    Map<String, Object?> body, {
    required Duration timeout,
  }) {
    final token = _accessToken();
    return _send(
      () => _client.post(
        _uri(path),
        headers: {'Content-Type': 'application/json', ..._authHeader(token)},
        body: jsonEncode(body),
      ),
      timeout,
      bearerToken: token,
    );
  }

  Future<Map<String, dynamic>> _send(
    Future<http.Response> Function() request,
    Duration timeout, {
    String? bearerToken,
  }) async {
    final response = await _sendResponse(
      request,
      timeout,
      bearerToken: bearerToken,
    );
    try {
      if (response.bodyBytes.isEmpty) return <String, dynamic>{};
      return _object(jsonDecode(utf8.decode(response.bodyBytes)));
    } on Exception {
      throw const PolicyApiException('服务器返回的数据格式异常，请稍后重试');
    }
  }

  Future<http.Response> _sendResponse(
    Future<http.Response> Function() request,
    Duration timeout, {
    String? bearerToken,
  }) async {
    try {
      final response = await request().timeout(timeout);
      if (response.statusCode < 200 || response.statusCode >= 300) {
        if (response.statusCode == 401 && bearerToken != null) {
          try {
            await _onUnauthorized(bearerToken);
          } on Exception {
            // Preserve the server error if local storage is unavailable.
          }
        }
        throw PolicyApiException(
          _statusMessage(response.statusCode),
          statusCode: response.statusCode,
          retryable: response.statusCode >= 500,
        );
      }
      return response;
    } on PolicyApiException {
      rethrow;
    } on TimeoutException {
      throw const PolicyApiException('请求超时，请稍后重试', retryable: true);
    } on FormatException {
      throw const PolicyApiException('服务器返回的数据格式异常，请稍后重试');
    } on http.ClientException {
      throw const PolicyApiException('无法连接服务器，请检查网络后重试', retryable: true);
    } on Exception {
      throw const PolicyApiException('请求失败，请稍后重试');
    }
  }

  static Map<String, String> _authHeader(String? token) =>
      token == null || token.isEmpty
      ? const {}
      : {'Authorization': 'Bearer $token'};

  T _parse<T>(T Function() parse) {
    try {
      return parse();
    } on PolicyApiException {
      rethrow;
    } on Exception {
      throw const PolicyApiException('服务器返回的数据格式异常，请稍后重试');
    }
  }

  Uri _uri(String suffix) => Uri.parse('$_baseUrl/api/v1/policies$suffix');

  static String _id(String policyId) {
    if (!RegExp(r'^[A-Za-z0-9_-]{1,128}$').hasMatch(policyId)) {
      throw const PolicyApiException('保单标识无效，请返回列表重试');
    }
    return policyId;
  }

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

  static MediaType? _mediaType(String name) {
    final extension = name.split('.').last.toLowerCase();
    switch (extension) {
      case 'pdf':
        return MediaType('application', 'pdf');
      case 'jpg':
      case 'jpeg':
        return MediaType('image', 'jpeg');
      case 'png':
        return MediaType('image', 'png');
      case 'webp':
        return MediaType('image', 'webp');
      default:
        return null;
    }
  }

  static String _statusMessage(int statusCode) {
    switch (statusCode) {
      case 400:
        return '请求内容不符合要求，请检查后重试';
      case 402:
        return '请先完成这份保单的分析付款';
      case 401:
      case 403:
        return '当前没有访问权限，请重新登录';
      case 404:
        return '保单不存在或已删除';
      case 409:
        return '保单仍在处理中，请稍后重试';
      case 413:
        return '附件过大，请压缩或减少文件后重试';
      case 422:
        return '提交的信息不符合要求，请检查后重试';
      case 429:
        return '请求过于频繁，请稍后重试';
      case 502:
      case 503:
      case 504:
        return '分析服务暂时不可用，请稍后重试';
      default:
        return statusCode >= 500 ? '服务器暂时不可用，请稍后重试' : '请求失败，请稍后重试';
    }
  }
}

Map<String, dynamic> _object(Object? value) {
  if (value is! Map) throw const FormatException('Expected object');
  return Map<String, dynamic>.from(value);
}
