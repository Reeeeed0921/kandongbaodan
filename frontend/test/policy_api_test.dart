import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/services/policy_api.dart';

http.Response jsonResponse(Object body, [int status = 200]) =>
    http.Response.bytes(
      utf8.encode(jsonEncode(body)),
      status,
      headers: {'content-type': 'application/json; charset=utf-8'},
    );

void main() {
  test('listPolicies reads the backend policies key', () async {
    final client = MockClient((request) async {
      expect(request.method, 'GET');
      expect(request.url.toString(), 'http://localhost:8000/api/v1/policies');
      return jsonResponse({
        'policies': [
          {
            'policy_id': 'p1',
            'original_filename': '保险合同.pdf',
            'uploaded_at': '2026-10-12T10:00:00Z',
            'status': 'processing',
            'stage': 'parse',
            'error': null,
          },
        ],
      });
    });
    final api = PolicyApi(client: client, baseUrl: 'http://localhost:8000');

    final records = await api.listPolicies();
    expect(records, hasLength(1));
    expect(records.single.originalFilename, '保险合同.pdf');
    expect(records.single.stage, 'parse');
  });

  test('uploadFiles sends ordered files with appropriate MIME types', () async {
    String? requestMethod;
    String? requestUrl;
    String? multipartBody;
    final client = MockClient((request) async {
      requestMethod = request.method;
      requestUrl = request.url.toString();
      multipartBody = latin1.decode(request.bodyBytes);
      return jsonResponse({
        'policy_id': 'p2',
        'original_filename': 'part-1.pdf',
        'status': 'uploaded',
        'attachment_count': 2,
      });
    });
    final api = PolicyApi(client: client, baseUrl: 'http://localhost:8000');

    final record = await api.uploadFiles([
      UploadAttachment(
        name: 'part-1.pdf',
        bytes: Uint8List.fromList([37, 80, 68, 70]),
      ),
      UploadAttachment(name: 'part-2.png', bytes: Uint8List.fromList([1, 2])),
    ]);
    expect(record.policyId, 'p2');
    expect(record.attachmentCount, 2);
    expect(requestMethod, 'POST');
    expect(requestUrl, 'http://localhost:8000/api/v1/policies/upload-batch');
    final body = multipartBody!;
    final first = body.indexOf('filename="part-1.pdf"');
    final second = body.indexOf('filename="part-2.png"');
    expect(first, greaterThanOrEqualTo(0));
    expect(second, greaterThan(first));
    expect(body.toLowerCase(), contains('content-type: application/pdf'));
    expect(body.toLowerCase(), contains('content-type: image/png'));
  });

  test(
    'status, retry, document text, and document URL use policy scope',
    () async {
      final paths = <String>[];
      final client = MockClient((request) async {
        paths.add('${request.method} ${request.url.path}');
        if (request.url.path.endsWith('/document-text')) {
          return jsonResponse({
            'policy_id': 'p3',
            'page_count': 1,
            'pages': [
              {'page_number': 1, 'text': '第一页'},
            ],
          });
        }
        return jsonResponse({
          'policy_id': 'p3',
          'status': request.method == 'POST' ? 'processing' : 'failed',
          'stage': 'parse',
        });
      });
      final api = PolicyApi(client: client, baseUrl: 'http://localhost:8000');

      expect((await api.getStatus('p3')).isFailed, isTrue);
      expect((await api.retry('p3')).status, 'processing');
      expect((await api.getDocumentText('p3')).pages.single.text, '第一页');
      expect(
        api.documentUri('p3').toString(),
        'http://localhost:8000/api/v1/policies/p3/document',
      );
      expect(paths, [
        'GET /api/v1/policies/p3/status',
        'POST /api/v1/policies/p3/retry',
        'GET /api/v1/policies/p3/document-text',
      ]);
    },
  );

  test('ask sends only query and parses backend citations', () async {
    final client = MockClient((request) async {
      expect(request.url.path, '/api/v1/policies/p4/ask');
      expect(jsonDecode(request.body), {'query': '等待期多久？'});
      return jsonResponse({
        'policy_id': 'p4',
        'query': '等待期多久？',
        'answer': '合同第 3 页写明 90 天。',
        'insufficient_evidence': false,
        'citations': [
          {
            'evidence_id': 'E1',
            'chunk_id': 'c1',
            'page_start': 3,
            'page_end': 3,
          },
        ],
      });
    });
    final api = PolicyApi(client: client, baseUrl: 'http://localhost:8000');

    final answer = await api.ask('p4', ' 等待期多久？ ');
    expect(answer.citations.single.pageLabel, '第 3 页');
    expect(answer.insufficientEvidence, isFalse);
  });

  test('common HTTP errors have safe, actionable messages', () async {
    for (final code in [404, 409, 413, 422, 502]) {
      final client = MockClient(
        (_) async => jsonResponse({'detail': 'DEEPSEEK_API_KEY=secret'}, code),
      );
      final api = PolicyApi(client: client, baseUrl: 'http://localhost:8000');

      try {
        await api.getStatus('p5');
        fail('Expected failure for $code');
      } on PolicyApiException catch (error) {
        expect(error.statusCode, code);
        expect(error.userMessage, isNotEmpty);
        expect(error.userMessage, isNot(contains('secret')));
      }
    }
  });

  test(
    'summary failure keeps parsed-document access clear without exposing diagnostics',
    () async {
      final client = MockClient(
        (_) async => jsonResponse({'detail': 'private-provider-error'}, 502),
      );
      final api = PolicyApi(client: client, baseUrl: 'http://localhost:8000');
      await expectLater(
        api.getSummary('p5'),
        throwsA(
          isA<PolicyApiException>()
              .having((error) => error.statusCode, 'statusCode', 502)
              .having(
                (error) => error.userMessage,
                'userMessage',
                contains('文件已解析'),
              )
              .having(
                (error) => error.userMessage,
                'userMessage',
                contains('直接询问'),
              )
              .having(
                (error) => error.userMessage,
                'userMessage',
                isNot(contains('private-provider-error')),
              ),
        ),
      );
    },
  );

  test('timeout and malformed responses do not expose raw errors', () async {
    final timeoutClient = MockClient((_) => Completer<http.Response>().future);
    final timeoutApi = PolicyApi(
      client: timeoutClient,
      baseUrl: 'http://localhost:8000',
      normalTimeout: const Duration(milliseconds: 5),
    );
    expect(
      () => timeoutApi.getStatus('p6'),
      throwsA(isA<PolicyApiException>()),
    );

    final malformedClient = MockClient((_) async => http.Response('oops', 200));
    final malformedApi = PolicyApi(
      client: malformedClient,
      baseUrl: 'http://localhost:8000',
    );
    await expectLater(
      malformedApi.listPolicies(),
      throwsA(
        isA<PolicyApiException>().having(
          (error) => error.userMessage,
          'userMessage',
          contains('数据格式异常'),
        ),
      ),
    );
  });

  test(
    'upload timeout and invalid upload response are handled safely',
    () async {
      final attachment = UploadAttachment(
        name: 'contract.pdf',
        bytes: Uint8List.fromList([37, 80, 68, 70]),
      );
      final hangingClient = MockClient(
        (_) => Completer<http.Response>().future,
      );
      final timeoutApi = PolicyApi(
        client: hangingClient,
        baseUrl: 'http://localhost:8000',
        uploadTimeout: const Duration(milliseconds: 5),
      );
      await expectLater(
        timeoutApi.uploadFiles([attachment]),
        throwsA(
          isA<PolicyApiException>().having(
            (error) => error.userMessage,
            'userMessage',
            contains('超时'),
          ),
        ),
      );

      final invalidResponseClient = MockClient(
        (_) async => jsonResponse({'status': 'uploaded'}),
      );
      final invalidResponseApi = PolicyApi(
        client: invalidResponseClient,
        baseUrl: 'http://localhost:8000',
      );
      await expectLater(
        invalidResponseApi.uploadFiles([attachment]),
        throwsA(
          isA<PolicyApiException>().having(
            (error) => error.userMessage,
            'userMessage',
            contains('数据格式异常'),
          ),
        ),
      );
    },
  );

  test(
    'upload and policy id validation stop invalid requests locally',
    () async {
      var requests = 0;
      final client = MockClient((_) async {
        requests++;
        return jsonResponse({});
      });
      final api = PolicyApi(client: client, baseUrl: 'http://localhost:8000');

      await expectLater(
        api.uploadFiles([]),
        throwsA(isA<PolicyApiException>()),
      );
      await expectLater(
        api.uploadFiles([
          UploadAttachment(name: 'file.exe', bytes: Uint8List.fromList([1])),
        ]),
        throwsA(isA<PolicyApiException>()),
      );
      await expectLater(
        api.getStatus('../x'),
        throwsA(isA<PolicyApiException>()),
      );
      expect(requests, 0);
    },
  );
}
