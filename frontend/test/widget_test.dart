import 'dart:convert';
import 'dart:async';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:file_picker/file_picker.dart';
import 'package:image_picker/image_picker.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/pages/analysis_progress_page.dart';
import 'package:policy_lens/pages/full_report_page.dart';
import 'package:policy_lens/pages/home_page.dart';
import 'package:policy_lens/pages/my_reports_page.dart';
import 'package:policy_lens/pages/policy_document_page.dart';
import 'package:policy_lens/pages/policy_overview_page.dart';
import 'package:policy_lens/pages/policy_qa_page.dart';
import 'package:policy_lens/services/policy_api.dart';

Map<String, dynamic> fact({String status = 'not_found', String? value}) => {
  'status': status,
  'value': value,
  'explanation': '请结合原文核对',
  'citation_ids': <String>[],
  'citations': <Object>[],
};
Map<String, dynamic> summaryJson() => {
  'policy_id': 'p1',
  'summary_schema_version': 1,
  'generated_at': '2026-10-12T00:00:00Z',
  'basic_info': {
    'product_name': fact(status: 'found', value: '测试合同'),
    'insurer': fact(),
    'insurance_type': fact(status: 'unclear'),
  },
  'payment': {
    'premium': fact(),
    'payment_period': fact(),
    'payment_frequency': fact(),
  },
  'coverage_periods': {
    'insurance_period': fact(),
    'waiting_period': fact(),
    'grace_period': fact(),
    'cooling_off_period': fact(status: 'not_applicable'),
  },
  'major_coverages': <Object>[],
  'major_exclusions': <Object>[],
  'surrender': {
    'rule': fact(),
    'cash_value': fact(),
    'cooling_off_effect': fact(),
  },
  'attention_items': <Object>[],
};
const record = {
  'policy_id': 'p1',
  'original_filename': '我的合同.pdf',
  'status': 'ready',
  'stage': 'ready',
  'uploaded_at': '2026-10-12T00:00:00Z',
};
const document = {
  'policy_id': 'p1',
  'page_count': 2,
  'pages': [
    {'page_number': 1, 'text': '第一页合同原文', 'layout_kind': 'text'},
    {'page_number': 2, 'text': '第二页等待期原文', 'layout_kind': 'text'},
  ],
};
http.Response response(Object value, [int status = 200]) => http.Response(
  jsonEncode(value),
  status,
  headers: {'content-type': 'application/json; charset=utf-8'},
);
PolicyApi apiFor(http.Response Function(http.Request) handler) => PolicyApi(
  client: MockClient((request) async => handler(request)),
  baseUrl: 'http://localhost:8000',
);
http.Response standard(http.Request request) {
  if (request.url.path.endsWith('/history')) {
    return response({
      'policy_id': request.url.pathSegments[3],
      'items': [],
      'next_before_id': null,
    });
  }
  if (request.url.path.endsWith('/summary')) return response(summaryJson());
  if (request.url.path.endsWith('/document-text')) return response(document);
  if (request.url.path.endsWith('/status')) return response(record);
  if (request.url.path.endsWith('/policies')) {
    return response({
      'policies': [record],
    });
  }
  return response({'detail': 'not found'}, 404);
}

Future<void> showPage(
  WidgetTester tester,
  Widget page, {
  Size size = const Size(430, 932),
}) async {
  tester.view.physicalSize = size;
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.resetPhysicalSize);
  addTearDown(tester.view.resetDevicePixelRatio);
  await tester.pumpWidget(MaterialApp(home: page));
  await tester.pumpAndSettle();
}

base class _PickedFile extends PlatformFile {
  _PickedFile(this.name);
  @override
  final String name;
  @override
  Uri get uri => Uri.file('/tmp/$name');
  @override
  XFile get xFile => XFile.fromData(Uint8List.fromList([1, 2, 3]), name: name);
  @override
  int? lengthSync() => 3;
  @override
  Future<int?> length() async => 3;
  @override
  Future<Uint8List> readAsBytes() async => Uint8List.fromList([1, 2, 3]);
  @override
  Stream<Uint8List> readAsByteStream() =>
      Stream.value(Uint8List.fromList([1, 2, 3]));
}

class _Picker extends FilePickerPlatform {
  final names = ['A.pdf', 'B.pdf'];
  @override
  Future<List<PlatformFile>> pickFiles({
    String? dialogTitle,
    String? initialDirectory,
    FileType type = FileType.any,
    List<String>? allowedExtensions,
    Function(FilePickerStatus)? onFileLoading,
    int compressionQuality = 0,
    AndroidOptions androidOptions = const AndroidOptions(),
    DarwinOptions darwinOptions = const DarwinOptions(),
    WindowsOptions windowsOptions = const WindowsOptions(),
    LinuxOptions linuxOptions = const LinuxOptions(),
    WebOptions webOptions = const WebOptions(),
  }) async => [_PickedFile(names.removeAt(0))];
}

void main() {
  testWidgets(
    'late upload completion preserves new attachments and refreshes history',
    (tester) async {
      final originalPicker = FilePickerPlatform.instance;
      FilePickerPlatform.instance = _Picker();
      addTearDown(() => FilePickerPlatform.instance = originalPicker);
      final upload = Completer<http.Response>();
      var uploaded = false;
      final api = PolicyApi(
        baseUrl: 'http://localhost:8000',
        client: MockClient((request) async {
          if (request.url.path.endsWith('/upload-batch')) return upload.future;
          if (request.url.path.endsWith('/policies')) {
            return response({
              'policies': uploaded ? [record] : [],
            });
          }
          return standard(request);
        }),
      );
      await showPage(tester, MyHomePage(api: api));
      await tester.ensureVisible(find.text('文件'));
      await tester.tap(find.text('文件'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('选齐了，下一步'));
      await tester.tap(find.text('选齐了，下一步'));
      await tester.pumpAndSettle();
      expect(find.text('确认保单信息'), findsOneWidget);
      await tester.enterText(
        find.byKey(const ValueKey('insured-name')),
        '测试被保险人',
      );
      await tester.tap(find.byKey(const ValueKey('relation-本人')));
      await tester.ensureVisible(find.text('确认并上传'));
      await tester.tap(find.text('确认并上传'));
      await tester.pump();
      await tester.pump(const Duration(milliseconds: 400));
      await tester.tap(
        find.descendant(
          of: find.byType(AnalysisProgressPage),
          matching: find.byTooltip('返回'),
        ),
      );
      await tester.pumpAndSettle();
      expect(find.text('正在提交，请稍候'), findsOneWidget);
      expect(
        tester
            .widget<FilledButton>(find.byKey(const ValueKey('materials-next')))
            .onPressed,
        isNull,
      );
      await tester.ensureVisible(find.byTooltip('移除 A.pdf'));
      await tester.tap(find.byTooltip('移除 A.pdf'));
      await tester.ensureVisible(find.text('文件'));
      await tester.tap(find.text('文件'));
      await tester.pumpAndSettle();
      uploaded = true;
      upload.complete(response({...record, 'status': 'uploaded'}, 201));
      await tester.pumpAndSettle();
      expect(find.text('B.pdf'), findsOneWidget);
      expect(find.byTooltip('移除 B.pdf'), findsOneWidget);
      await tester.scrollUntilVisible(
        find.text('我的合同.pdf'),
        100,
        scrollable: find.byType(Scrollable).last,
      );
      expect(find.text('我的合同.pdf'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('home reads backend history and opens the selected policy', (
    tester,
  ) async {
    final api = apiFor(standard);
    await showPage(tester, MyHomePage(api: api));
    expect(find.text('我的合同.pdf'), findsOneWidget);
    await tester.tap(find.text('我的合同.pdf'));
    await tester.pumpAndSettle();
    expect(find.byType(PolicyOverviewPage), findsOneWidget);
    expect(find.text('测试合同'), findsOneWidget);
    expect(find.textContaining('8,600'), findsNothing);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'upload, polling and failed summary retry keep the uploaded policy',
    (tester) async {
      var uploads = 0;
      var summaries = 0;
      var uploadedCallbacks = 0;
      final api = apiFor((request) {
        if (request.url.path.endsWith('/upload-batch')) {
          uploads++;
          return response({...record, 'status': 'uploaded'}, 201);
        }
        if (request.url.path.endsWith('/summary')) {
          summaries++;
          return summaries == 1
              ? response({'detail': 'failed'}, 502)
              : response(summaryJson());
        }
        return standard(request);
      });
      await showPage(
        tester,
        AnalysisProgressPage(
          api: api,
          attachments: [
            UploadAttachment(
              name: 'contract.pdf',
              bytes: Uint8List.fromList([1, 2, 3]),
            ),
          ],
          onUploaded: () => uploadedCallbacks++,
        ),
      );
      expect(uploads, 1);
      expect(uploadedCallbacks, 1);
      expect(find.text('重新生成摘要'), findsOneWidget);
      await tester.ensureVisible(find.text('重新生成摘要'));
      await tester.tap(find.text('重新生成摘要'));
      await tester.pumpAndSettle();
      expect(uploads, 1);
      expect(summaries, 2);
      await tester.ensureVisible(find.text('查看保单总览'));
      await tester.tap(find.text('查看保单总览'));
      await tester.pumpAndSettle();
      expect(find.byType(PolicyOverviewPage), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'question errors retry the same turn and citations open the correct page',
    (tester) async {
      var asks = 0;
      final api = apiFor((request) {
        if (request.url.path.endsWith('/ask')) {
          asks++;
          expect(jsonDecode(request.body)['query'], '等待期多久？');
          if (asks == 1) return response({'detail': 'temporary'}, 502);
          return response({
            'policy_id': 'p1',
            'query': '等待期多久？',
            'answer': '等待期为九十日。',
            'insufficient_evidence': false,
            'citations': [
              {
                'evidence_id': 'E2',
                'chunk_id': 'c2',
                'page_start': 2,
                'page_end': 2,
                'text': '第二页等待期原文',
              },
            ],
          });
        }
        return standard(request);
      });
      await showPage(
        tester,
        PolicyQaPage(policyId: 'p1', initialQuestion: '等待期多久？', api: api),
      );
      await tester.tap(find.text('重试这条问题'));
      await tester.pumpAndSettle();
      expect(asks, 2);
      expect(find.text('等待期多久？'), findsOneWidget);
      expect(find.text('等待期为九十日。'), findsOneWidget);
      await tester.tap(find.text('查看合同依据'));
      await tester.pumpAndSettle();
      expect(find.text('第 2 页'), findsOneWidget);
      await tester.tap(find.text('查看原始合同'));
      await tester.pumpAndSettle();
      expect(find.byType(PolicyDocumentPage), findsOneWidget);
      await tester.tap(find.text('提取原文'));
      await tester.pumpAndSettle();
      expect(find.text('第二页等待期原文'), findsOneWidget);
      expect(find.text('第一页合同原文'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'claim not_found is shown as missing evidence, not a contradiction',
    (tester) async {
      var claims = 0;
      final api = apiFor((request) {
        if (request.url.path.endsWith('/verify-claim')) {
          claims++;
          expect(jsonDecode(request.body)['claim'], '住院都能赔');
          return response({
            'policy_id': 'p1',
            'claim': '住院都能赔',
            'claim_type': 'coverage',
            'verdict': 'not_found',
            'explanation': '没有找到足够的条款。',
            'reason_codes': <String>[],
            'conditions': <String>[],
            'citations': <Object>[],
            'citation_ids': <String>[],
          });
        }
        return standard(request);
      });
      await showPage(tester, PolicyQaPage(policyId: 'p1', api: api));
      await tester.tap(find.text('核对说法'));
      await tester.enterText(find.byType(TextField), '住院都能赔');
      await tester.pump();
      await tester.tap(find.byTooltip('发送'));
      await tester.pumpAndSettle();
      expect(claims, 1);
      expect(find.text('未找到相关合同依据'), findsOneWidget);
      expect(find.text('与合同约定不符'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('empty My page returns to the existing Analysis tab', (
    tester,
  ) async {
    final api = apiFor((request) {
      if (request.url.path.endsWith('/policies')) {
        return response({'policies': []});
      }
      return standard(request);
    });
    await showPage(tester, MyHomePage(api: api));
    await tester.tap(find.text('我的'));
    await tester.pumpAndSettle();
    expect(find.text('我的保险资料'), findsOneWidget);
    expect(find.text('还没有保存的保单'), findsOneWidget);
    expect(find.text('雷达关注'), findsOneWidget);
    await tester.tap(find.text('去分析一份保单'));
    await tester.pumpAndSettle();
    expect(find.text('添加首份保单，发现你可能忽略的细节。'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'My page shows two recent policies and expands all without another API',
    (tester) async {
      var listCalls = 0;
      final policies = [
        {
          ...record,
          'policy_id': 'p1',
          'original_filename': '最新保单.pdf',
          'uploaded_at': '2026-10-13T12:00:00Z',
        },
        {
          ...record,
          'policy_id': 'p2',
          'original_filename': '第二份.pdf',
          'uploaded_at': '2026-10-12T12:00:00Z',
        },
        {
          ...record,
          'policy_id': 'p3',
          'original_filename': '第三份.pdf',
          'uploaded_at': '2026-10-11T12:00:00Z',
        },
      ];
      final api = apiFor((request) {
        if (request.url.path.endsWith('/policies')) {
          listCalls++;
          return response({'policies': policies});
        }
        return standard(request);
      });
      await showPage(tester, MyReportsPage(api: api));
      expect(find.text('已保存保单'), findsOneWidget);
      expect(find.text('3'), findsOneWidget);
      expect(find.text('份保单'), findsOneWidget);
      expect(find.text('最新保单.pdf'), findsOneWidget);
      expect(find.text('第二份.pdf'), findsOneWidget);
      expect(find.text('第三份.pdf'), findsNothing);
      await tester.tap(find.text('全部 >'));
      await tester.pumpAndSettle();
      await tester.scrollUntilVisible(find.text('第三份.pdf'), 150);
      expect(find.text('第三份.pdf'), findsOneWidget);
      expect(find.text('摘要信息待同步'), findsWidgets);
      expect(listCalls, 1);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'history deletion requires confirmation then refreshes the backend list',
    (tester) async {
      var deleted = false;
      final api = apiFor((request) {
        if (request.method == 'DELETE') {
          deleted = true;
          return response({'policy_id': 'p1', 'deleted': true});
        }
        if (request.url.path.endsWith('/policies')) {
          return response({
            'policies': deleted ? [] : [record],
          });
        }
        return standard(request);
      });
      await showPage(tester, MyReportsPage(api: api));
      await tester.tap(find.text('全部 >'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('删除'));
      await tester.tap(find.text('删除'));
      await tester.pumpAndSettle();
      expect(deleted, isFalse);
      await tester.tap(find.widgetWithText(FilledButton, '删除'));
      await tester.pumpAndSettle();
      expect(deleted, isTrue);
      expect(find.text('我的合同.pdf'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  for (final size in [const Size(320, 568), const Size(568, 320)]) {
    testWidgets('live pages fit ${size.width}x${size.height}', (tester) async {
      final api = apiFor(standard);
      final pages = <Widget>[
        MyHomePage(api: api),
        MyReportsPage(api: api),
        PolicyOverviewPage(policyId: 'p1', api: api),
        FullReportPage(policyId: 'p1', api: api),
        PolicyDocumentPage(policyId: 'p1', api: api),
        PolicyQaPage(policyId: 'p1', api: api),
        AnalysisProgressPage(
          existingPolicy: PolicyRecord.fromJson(record),
          api: api,
        ),
      ];
      for (final page in pages) {
        await showPage(tester, page, size: size);
        expect(
          tester.takeException(),
          isNull,
          reason: '${page.runtimeType} overflow',
        );
        await tester.pumpWidget(const SizedBox());
        await tester.pumpAndSettle();
      }
    });
  }
}
