import 'dart:async';
import 'dart:convert';
import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:image_picker/image_picker.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/pages/analysis_progress_page.dart';
import 'package:policy_lens/pages/home_page.dart';
import 'package:policy_lens/pages/policy_upload_confirm_page.dart';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/services/policy_api.dart';

import 'widget_test.dart' as fixtures;

base class _File extends PlatformFile {
  _File(this.name, {this.size = 3, this.read});
  @override
  final String name;
  final int size;
  final Future<Uint8List> Function()? read;
  int reads = 0;
  @override
  Uri get uri => Uri.file('/test/$name');
  @override
  XFile get xFile => XFile.fromData(Uint8List(3), name: name);
  @override
  int? lengthSync() => size;
  @override
  Future<int?> length() async => size;
  @override
  Future<Uint8List> readAsBytes() async {
    reads++;
    return read == null ? Uint8List.fromList([1, 2, 3]) : await read!();
  }

  @override
  Stream<Uint8List> readAsByteStream() => Stream.fromFuture(readAsBytes());
}

class _Picker extends FilePickerPlatform {
  _Picker(this.results);
  final List<List<PlatformFile>> results;
  List<String>? extensions;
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
  }) async {
    extensions = allowedExtensions;
    return results.removeAt(0);
  }
}

Future<void> _home(
  WidgetTester tester,
  _Picker picker, {
  PolicyApi? api,
}) async {
  final original = FilePickerPlatform.instance;
  FilePickerPlatform.instance = picker;
  addTearDown(() => FilePickerPlatform.instance = original);
  tester.view.physicalSize = const Size(375, 812);
  tester.view.devicePixelRatio = 1;
  addTearDown(tester.view.reset);
  await tester.pumpWidget(
    MaterialApp(
      home: MyHomePage(
        api:
            api ??
            PolicyApi(
              client: MockClient(
                (_) async => fixtures.response({'policies': []}),
              ),
            ),
      ),
    ),
  );
  await tester.pumpAndSettle();
}

Future<void> pick(WidgetTester tester, {bool settle = true}) async {
  await Scrollable.ensureVisible(
    tester.element(find.text('文件')),
    alignment: .3,
  );
  await tester.pumpAndSettle();
  await tester.tap(find.text('文件'));
  if (settle) {
    await tester.pumpAndSettle();
  } else {
    await tester.pump(const Duration(milliseconds: 500));
  }
}

class _PopObserver extends NavigatorObserver {
  int pops = 0;
  @override
  void didPop(Route<dynamic> route, Route<dynamic>? previousRoute) {
    pops++;
  }
}

void main() {
  for (final size in [const Size(320, 568), const Size(568, 320)]) {
    testWidgets(
      'nine-file confirmation validates without hidden-form failures at $size',
      (tester) async {
        tester.view.physicalSize = size;
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.reset);
        await tester.pumpWidget(
          MaterialApp(
            home: PolicyUploadConfirmPage(
              attachments: [
                for (var i = 1; i <= 9; i++)
                  UploadAttachment(name: '条款第$i份.pdf', bytes: Uint8List(1)),
              ],
            ),
          ),
        );
        await tester.pumpAndSettle();
        await tester.tap(find.byKey(const ValueKey('confirm-policy-upload')));
        await tester.pumpAndSettle();
        expect(find.textContaining('请补全上方的姓名与关系'), findsOneWidget);
        expect(find.text('请填写被保险人姓名'), findsOneWidget);
        expect(tester.takeException(), isNull);
      },
    );
  }

  testWidgets(
    'continue-adding sheet appends a second batch and retains first selection',
    (tester) async {
      await _home(
        tester,
        _Picker([
          [_File('第一批.pdf')],
          [_File('第二批.pdf')],
        ]),
      );
      await pick(tester);
      await tester.ensureVisible(
        find.byKey(const ValueKey('add-more-materials')),
      );
      await tester.tap(find.byKey(const ValueKey('add-more-materials')));
      await tester.pumpAndSettle();
      final sheet = find.byType(BottomSheet);
      await tester.tap(find.descendant(of: sheet, matching: find.text('文件')));
      await tester.pumpAndSettle();
      expect(find.text('已添加 2 个文件'), findsOneWidget);
      expect(find.byTooltip('移除 第一批.pdf'), findsOneWidget);
      expect(find.byTooltip('移除 第二批.pdf'), findsOneWidget);
      expect(find.byType(BottomSheet), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'material edits and unfinished person fields survive return and one batch uploads',
    (tester) async {
      var uploads = 0;
      String? payload;
      final api = PolicyApi(
        client: MockClient((request) async {
          if (request.url.path.endsWith('/upload-batch')) {
            uploads++;
            payload = utf8.decode(request.bodyBytes, allowMalformed: true);
            return fixtures.response({
              ...fixtures.record,
              'status': 'uploaded',
            });
          }
          return fixtures.standard(request);
        }),
      );
      await _home(
        tester,
        _Picker([
          [_File('首页.pdf'), _File('选错.pdf')],
          [_File('条款.pdf')],
        ]),
        api: api,
      );
      await pick(tester);
      expect(uploads, 0);
      await tester.ensureVisible(find.byKey(const ValueKey('materials-next')));
      await tester.tap(find.byKey(const ValueKey('materials-next')));
      await tester.pumpAndSettle();
      expect(uploads, 0);
      await tester.tap(find.byTooltip('移除 选错.pdf'));
      await tester.ensureVisible(find.byKey(const ValueKey('insured-name')));
      await tester.enterText(
        find.byKey(const ValueKey('insured-name')),
        '演示用户',
      );
      await tester.ensureVisible(find.byKey(const ValueKey('relation-自定义')));
      await tester.tap(find.byKey(const ValueKey('relation-自定义')));
      await tester.pumpAndSettle();
      await tester.ensureVisible(
        find.byKey(const ValueKey('insured-custom-relationship')),
      );
      await tester.enterText(
        find.byKey(const ValueKey('insured-custom-relationship')),
        '舅舅',
      );
      await tester.ensureVisible(
        find.byKey(const ValueKey('continue-adding-materials')),
      );
      await tester.tap(find.byKey(const ValueKey('continue-adding-materials')));
      await tester.pumpAndSettle();
      expect(find.byTooltip('移除 选错.pdf'), findsNothing);
      expect(find.text('首页.pdf'), findsOneWidget);
      await pick(tester);
      expect(find.text('已添加 2 个文件'), findsOneWidget);
      await tester.ensureVisible(find.byKey(const ValueKey('materials-next')));
      await tester.tap(find.byKey(const ValueKey('materials-next')));
      await tester.pumpAndSettle();
      expect(
        tester
            .widget<TextFormField>(find.byKey(const ValueKey('insured-name')))
            .controller!
            .text,
        '演示用户',
      );
      expect(
        tester
            .widget<TextFormField>(
              find.byKey(const ValueKey('insured-custom-relationship')),
            )
            .controller!
            .text,
        '舅舅',
      );
      expect(uploads, 0);
      final confirm = tester
          .widget<FilledButton>(
            find.byKey(const ValueKey('confirm-policy-upload')),
          )
          .onPressed!;
      confirm();
      confirm();
      await tester.pumpAndSettle();
      expect(uploads, 1);
      expect(payload, contains('首页.pdf'));
      expect(payload, contains('条款.pdf'));
      expect(payload, isNot(contains('选错.pdf')));
      expect(payload, contains('演示用户'));
      expect(payload, contains('舅舅'));
      expect(find.text('保单分析已完成'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'nine attachment cap applies across selections; removal frees one slot',
    (tester) async {
      await _home(
        tester,
        _Picker([
          [for (var i = 1; i <= 8; i++) _File('$i.pdf')],
          [_File('9.pdf'), _File('10.pdf')],
          [_File('替换.pdf')],
        ]),
      );
      await pick(tester);
      await pick(tester);
      expect(find.text('已添加 9 个文件'), findsOneWidget);
      expect(find.byTooltip('移除 10.pdf'), findsNothing);
      expect(find.textContaining('其余文件未添加'), findsOneWidget);
      await tester.ensureVisible(find.byTooltip('移除 9.pdf'));
      await tester.tap(find.byTooltip('移除 9.pdf'));
      await tester.pumpAndSettle();
      await pick(tester);
      expect(find.text('已添加 9 个文件'), findsOneWidget);
      expect(find.byTooltip('移除 替换.pdf'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'total size is cumulative and empty files are skipped before reading',
    (tester) async {
      final empty = _File('空.pdf', size: 0);
      final excess = _File('超总量.pdf', size: 11 * 1024 * 1024);
      await _home(
        tester,
        _Picker([
          [
            _File(
              '大文件.pdf',
              size: 20 * 1024 * 1024,
              read: () async => Uint8List(20 * 1024 * 1024),
            ),
          ],
          [empty, excess, _File('补充.pdf')],
        ]),
      );
      await pick(tester);
      await pick(tester);
      expect(empty.reads, 0);
      expect(excess.reads, 0);
      expect(find.textContaining('空.pdf：文件为空'), findsOneWidget);
      expect(find.textContaining('超总量.pdf 未添加'), findsOneWidget);
      expect(find.text('已添加 2 个文件'), findsOneWidget);
      expect(find.byTooltip('移除 大文件.pdf'), findsOneWidget);
      expect(find.byTooltip('移除 补充.pdf'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'removing the last file on confirmation blocks empty submit and updates home',
    (tester) async {
      await _home(
        tester,
        _Picker([
          [_File('合同.pdf')],
        ]),
      );
      await pick(tester);
      await tester.ensureVisible(find.byKey(const ValueKey('materials-next')));
      await tester.tap(find.byKey(const ValueKey('materials-next')));
      await tester.pumpAndSettle();
      await tester.tap(find.byTooltip('移除 合同.pdf'));
      await tester.pumpAndSettle();
      expect(
        tester
            .widget<FilledButton>(
              find.byKey(const ValueKey('confirm-policy-upload')),
            )
            .onPressed,
        isNull,
      );
      expect(find.text('材料清单为空，请返回继续添加。'), findsOneWidget);
      await tester.tap(find.byKey(const ValueKey('continue-adding-materials')));
      await tester.pumpAndSettle();
      expect(find.byKey(const ValueKey('materials-next')), findsNothing);
      expect(find.byTooltip('移除 合同.pdf'), findsNothing);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets('image selection shows its filename even in a compact preview', (
    tester,
  ) async {
    final png = base64Decode(
      'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jCdkAAAAASUVORK5CYII=',
    );
    await _home(
      tester,
      _Picker([
        [_File('照片.png', size: png.length, read: () async => png)],
      ]),
    );
    await pick(tester);
    expect(find.text('照片.png'), findsOneWidget);
    expect(find.byTooltip('移除 照片.png'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });
  testWidgets('one unreadable file does not hide later valid attachments', (
    tester,
  ) async {
    await _home(
      tester,
      _Picker([
        [
          _File('损坏.pdf', read: () => Future.error(StateError('unreadable'))),
          _File('正常.pdf'),
        ],
      ]),
    );
    await pick(tester);
    expect(find.text('正常.pdf'), findsOneWidget);
    expect(find.textContaining('损坏.pdf 无法读取'), findsOneWidget);
    expect(find.byTooltip('移除 正常.pdf'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'selected filename is visible during reading; cancel ignores stale completion',
    (tester) async {
      final slow = Completer<Uint8List>();
      final picker = _Picker([
        [_File('慢文件.pdf', read: () => slow.future)],
        [_File('新文件.pdf')],
      ]);
      await _home(tester, picker);
      await pick(tester, settle: false);
      expect(find.text('正在读取：慢文件.pdf'), findsOneWidget);
      await tester.ensureVisible(find.text('取消本次读取'));
      await tester.tap(find.text('取消本次读取'));
      await tester.pumpAndSettle();
      await pick(tester);
      slow.complete(Uint8List.fromList([1, 2, 3]));
      await tester.pumpAndSettle();
      expect(find.text('新文件.pdf'), findsOneWidget);
      expect(find.byTooltip('移除 慢文件.pdf'), findsNothing);
      expect(find.text('正在读取：慢文件.pdf'), findsNothing);
    },
  );

  testWidgets('cancelled picker can immediately select another file', (
    tester,
  ) async {
    await _home(
      tester,
      _Picker([
        [],
        [_File('重选.pdf')],
      ]),
    );
    await pick(tester);
    await pick(tester);
    expect(find.text('重选.pdf'), findsOneWidget);
    expect(tester.takeException(), isNull);
  });

  testWidgets(
    'oversized file is rejected before byte read and recovery remains usable',
    (tester) async {
      final huge = _File('超大.pdf', size: 31 * 1024 * 1024);
      await _home(
        tester,
        _Picker([
          [huge],
          [_File('替换.pdf')],
        ]),
      );
      await pick(tester);
      expect(huge.reads, 0);
      expect(find.textContaining('超大.pdf 未添加'), findsOneWidget);
      await pick(tester);
      expect(find.text('替换.pdf'), findsOneWidget);
      expect(find.textContaining('超大.pdf 未添加'), findsNothing);
    },
  );

  testWidgets(
    'file entry accepts images and skips unsupported files without losing PDF',
    (tester) async {
      final picker = _Picker([
        [_File('说明.txt'), _File('保单.pdf')],
      ]);
      await _home(tester, picker);
      await pick(tester);
      expect(
        picker.extensions,
        containsAll(['pdf', 'jpg', 'jpeg', 'png', 'webp']),
      );
      expect(find.textContaining('说明.txt：暂不支持此格式'), findsOneWidget);
      expect(find.text('保单.pdf'), findsOneWidget);
      expect(find.byTooltip('移除 说明.txt'), findsNothing);
    },
  );

  testWidgets(
    'file-read timeout is actionable and does not lock upload controls',
    (tester) async {
      final slow = Completer<Uint8List>();
      await _home(
        tester,
        _Picker([
          [_File('云端.pdf', read: () => slow.future)],
          [_File('本地.pdf')],
        ]),
      );
      await pick(tester, settle: false);
      await tester.pump(const Duration(seconds: 31));
      await tester.pumpAndSettle();
      expect(find.textContaining('云端.pdf 读取超时'), findsOneWidget);
      await pick(tester);
      slow.complete(Uint8List.fromList([1]));
      await tester.pumpAndSettle();
      expect(find.text('本地.pdf'), findsOneWidget);
      expect(find.byTooltip('移除 云端.pdf'), findsNothing);
    },
  );

  testWidgets('late old list response cannot overwrite current policy data', (
    tester,
  ) async {
    final old = Completer<http.Response>();
    var loads = 0;
    final api = PolicyApi(
      client: MockClient((_) async {
        if (++loads == 1) return old.future;
        return fixtures.response({
          'policies': [
            {...fixtures.record, 'original_filename': '新数据.pdf'},
          ],
        });
      }),
    );
    final picker = _Picker([]);
    final original = FilePickerPlatform.instance;
    FilePickerPlatform.instance = picker;
    addTearDown(() => FilePickerPlatform.instance = original);
    await tester.pumpWidget(MaterialApp(home: MyHomePage(api: api)));
    await tester.pump(const Duration(milliseconds: 300));
    await tester.tap(find.text('我的').last);
    await tester.pumpAndSettle();
    await tester.tap(find.text('分析').last);
    await tester.pumpAndSettle();
    old.complete(
      fixtures.response({
        'policies': [
          {...fixtures.record, 'original_filename': '旧数据.pdf'},
        ],
      }),
    );
    await tester.pumpAndSettle();
    expect(find.text('新数据.pdf'), findsOneWidget);
    expect(find.text('旧数据.pdf'), findsNothing);
  });

  testWidgets(
    'transient status error retries polling without uploading again',
    (tester) async {
      var uploads = 0, polls = 0;
      final api = PolicyApi(
        client: MockClient((request) async {
          if (request.url.path.endsWith('/upload-batch')) {
            uploads++;
            return fixtures.response({
              ...fixtures.record,
              'status': 'uploaded',
            });
          }
          if (request.url.path.endsWith('/status') && ++polls == 1) {
            return fixtures.response({'detail': 'temporary'}, 503);
          }
          return fixtures.standard(request);
        }),
      );
      await fixtures.showPage(
        tester,
        AnalysisProgressPage(
          api: api,
          pollInterval: const Duration(milliseconds: 100),
          attachments: [
            UploadAttachment(name: 'test.pdf', bytes: Uint8List.fromList([1])),
          ],
        ),
      );
      expect(uploads, 1);
      expect(polls, 2);
      expect(find.text('保单分析已完成'), findsOneWidget);
      expect(find.text('暂时未能完成分析'), findsNothing);
    },
  );

  testWidgets(
    'confirmation blocks missing info and rapid double-submit pops only once',
    (tester) async {
      tester.view.physicalSize = const Size(375, 812);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      final observer = _PopObserver();
      await tester.pumpWidget(
        MaterialApp(
          navigatorObservers: [observer],
          home: Builder(
            builder: (context) => Scaffold(
              body: TextButton(
                onPressed: () => Navigator.push(
                  context,
                  MaterialPageRoute<void>(
                    builder: (_) => PolicyUploadConfirmPage(
                      attachments: [
                        UploadAttachment(
                          name: 'test.pdf',
                          bytes: Uint8List.fromList([1]),
                        ),
                      ],
                    ),
                  ),
                ),
                child: const Text('打开'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('打开'));
      await tester.pumpAndSettle();
      await tester.ensureVisible(find.text('确认并上传'));
      await tester.tap(find.text('确认并上传'));
      await tester.pumpAndSettle();
      expect(find.textContaining('请补全上方的姓名与关系'), findsOneWidget);
      await tester.enterText(find.byKey(const ValueKey('insured-name')), '测试');
      await tester.tap(find.byKey(const ValueKey('relation-本人')));
      final submit = tester
          .widget<FilledButton>(
            find.byKey(const ValueKey('confirm-policy-upload')),
          )
          .onPressed!;
      submit();
      submit();
      await tester.pumpAndSettle();
      expect(observer.pops, 1);
    },
  );
}
