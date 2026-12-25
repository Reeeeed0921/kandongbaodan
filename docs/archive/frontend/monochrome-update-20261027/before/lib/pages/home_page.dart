import 'dart:ui';

import 'package:file_picker/file_picker.dart';

import 'package:flutter/material.dart';

import 'package:image_picker/image_picker.dart';

import '../models/policy_models.dart';

import '../config/navigation_items.dart';

import '../services/auth_session.dart';

import '../services/policy_api.dart';
import '../services/radar_api.dart';
import 'radar_page.dart';

import '../widgets/glass_bottom_navigation.dart';

import '../widgets/insured_home_shell.dart';

import '../background/adaptive_background.dart';

import '../background/background_engine.dart';

import 'analysis_progress_page.dart';

import 'my_reports_page.dart';

import 'placeholder_page.dart';

import 'policy_overview_page.dart';

import 'policy_qa_page.dart';

class MyHomePage extends StatefulWidget {

  const MyHomePage({super.key, this.api, this.session, this.radarApi});

  final PolicyApi? api;

  final AuthSession? session;

  final RadarApi? radarApi;

  @override

  State<MyHomePage> createState() => _MyHomePageState();

}

class _MyHomePageState extends State<MyHomePage>
    with SingleTickerProviderStateMixin {

  static const _paperBackground = Color(0xFFF4F2EC);

  static const _paperSurface = Color(0xFFFBFAF6);

  static const _primaryInk = Color(0xFF20221F);

  static const _bodyInk = Color(0xFF41433F);

  static const _secondaryInk = Color(0xFF6B6D67);

  static const _brand = Color(0xFF3E617C);

  static const _maxFiles = 9;

  static const _maxBytes = 30 * 1024 * 1024;

  final _message = TextEditingController();

  final List<UploadAttachment> _attachments = [];

  List<PolicyRecord> _policies = [];

  String _tab = 'analysis';

  bool _picking = false;

  bool _loading = true;

  bool _opening = false;

  bool _listFailed = false;

  late final AnimationController _uploadMorph = AnimationController(
    vsync: this,
    duration: const Duration(milliseconds: 480),
    reverseDuration: const Duration(milliseconds: 360),
  );

  PolicyApi get _api => widget.api ?? PolicyApi.instance;

  @override

  void initState() {

    super.initState();

    _loadPolicies();

  }

  @override

  void dispose() {

    _uploadMorph.dispose();
    _message.dispose();

    super.dispose();

  }

  Future<void> _loadPolicies() async {

    if (mounted) setState(() => _loading = true);

    try {

      final policies = await _api.listPolicies();

      if (!mounted) return;

      setState(() {

        _policies = policies;

        _listFailed = false;

      });

    } catch (_) {

      if (mounted) setState(() => _listFailed = true);

    } finally {

      if (mounted) setState(() => _loading = false);

    }

  }

  void _notify(String text) {

    if (!mounted) return;

    ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text(text)));

  }

  Future<void> _pickFiles({bool photos = false}) async {

    if (_picking || _opening) return;

    if (_attachments.length >= _maxFiles) {

      _notify('最多添加 9 个附件，请先移除一个');

      return;

    }

    setState(() => _picking = true);

    try {

      final files = await FilePicker.pickFiles(

        type: FileType.custom,

        allowedExtensions: photos ? ['jpg', 'jpeg', 'png', 'webp'] : ['pdf'],

      );

      for (final file in files) {

        if (!mounted) return;

        if (_attachments.length >= _maxFiles) {

          _notify('最多添加 9 个附件，其余文件未添加');

          break;

        }

        final length = await file.length();

        if (!mounted) return;

        if (length != null && length > _remainingBytes) {

          _notify('${file.name} 未添加：附件合计不能超过 30 MB');

          continue;

        }

        final bytes = await file.readAsBytes();

        if (!mounted) return;

        _addAttachment(UploadAttachment(name: file.name, bytes: bytes));

      }

    } catch (_) {

      _notify('无法读取所选文件，请重新选择');

    } finally {

      if (mounted) setState(() => _picking = false);

    }

  }

  int get _remainingBytes =>

      _maxBytes -

      _attachments.fold<int>(0, (sum, file) => sum + file.bytes.length);

  void _addAttachment(UploadAttachment attachment) {

    if (attachment.bytes.isEmpty) {

      _notify('文件为空，请重新选择');

      return;

    }

    if (_attachments.length >= _maxFiles ||

        attachment.bytes.length > _remainingBytes) {

      _notify('最多 9 个附件，合计不超过 30 MB');

      return;

    }

    setState(() => _attachments.add(attachment));

  }

  Future<void> _scan() async {

    if (_picking || _opening) return;

    if (_attachments.length >= _maxFiles) {

      _notify('最多添加 9 个附件，请先移除一个');

      return;

    }

    setState(() => _picking = true);

    try {

      final photo = await ImagePicker().pickImage(

        source: ImageSource.camera,

        preferredCameraDevice: CameraDevice.rear,

        imageQuality: 85,

        maxWidth: 2400,

      );

      if (photo == null) return;

      final bytes = await photo.readAsBytes();

      if (!mounted) return;

      // 拍摄和文件选择共用同一份附件列表、数量限制和删除操作。

      _addAttachment(UploadAttachment(name: photo.name, bytes: bytes));

    } catch (_) {

      _notify('无法打开相机，请检查浏览器权限，或从相册选择照片');

    } finally {

      if (mounted) setState(() => _picking = false);

    }

  }

  Future<void> _openPolicy(PolicyRecord policy, {String? question}) async {

    await Navigator.push<void>(

      context,

      MaterialPageRoute(

        builder: (_) {

          if (question != null && policy.isReady) {

            return PolicyQaPage(

              policyId: policy.policyId,

              initialQuestion: question,

              api: _api,

            );

          }

          if (policy.isReady) {

            return PolicyOverviewPage(policyId: policy.policyId, api: _api);

          }

          return AnalysisProgressPage(existingPolicy: policy, api: _api);

        },

      ),

    );

    if (mounted) _loadPolicies();

  }

  Future<void> _send() async {

    if (_picking || _opening) return;

    final question = _message.text.trim();

    if (_attachments.isEmpty && question.isEmpty) {

      _notify('请先上传保单，或输入对已有保单的问题');

      return;

    }

    FocusScope.of(context).unfocus();

    if (_attachments.isEmpty) {

      final ready = _policies.where((policy) => policy.isReady).toList();

      if (ready.isEmpty) {

        _notify('请先上传一份保单，完成解析后就可以提问');

        return;

      }

      final chosen = await showModalBottomSheet<PolicyRecord>(

        context: context,

        constraints: const BoxConstraints(maxWidth: 430),

        isScrollControlled: true,

        builder: (context) => SafeArea(

          child: SizedBox(

            height: MediaQuery.sizeOf(context).height * .55,

            child: Column(

              children: [

                const Padding(

                  padding: EdgeInsets.all(20),

                  child: Text(

                    '这次想问哪份保单？',

                    style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold),

                  ),

                ),

                Expanded(

                  child: ListView(

                    children: [

                      for (final policy in ready)

                        ListTile(

                          title: Text(policy.originalFilename),

                          leading: const Icon(Icons.description_outlined),

                          onTap: () => Navigator.pop(context, policy),

                        ),

                    ],

                  ),

                ),

              ],

            ),

          ),

        ),

      );

      if (!mounted || chosen == null) return;

      await _openPolicy(chosen, question: question);

      return;

    }

    setState(() => _opening = true);

    final files = List<UploadAttachment>.of(_attachments);

    final submittedText = _message.text;

    await Navigator.push<void>(

      context,

      MaterialPageRoute(

        builder: (_) => AnalysisProgressPage(

          attachments: files,

          initialQuestion: question.isEmpty ? null : question,

          api: _api,

          onUploaded: () {

            if (!mounted) return;

            setState(() {

              // Returning while uploading may start a new draft. Remove only

              // the attachments that this completed request actually sent.

              _attachments.removeWhere(files.contains);

              if (_message.text == submittedText) _message.clear();

            });

            _loadPolicies();

          },

        ),

      ),

    );

    if (!mounted) return;

    setState(() => _opening = false);

    _loadPolicies();

  }

  void _changeTab(String id) {

    setState(() => _tab = id);

    if (id == 'analysis') _loadPolicies();

  }

  @override

  Widget build(BuildContext context) {

    final index = appDockItems.indexWhere((item) => item.id == _tab);

    final selectedIndex = index < 0 ? 0 : index;

    final selectedItem = appDockItems[selectedIndex];

    final tabId = selectedItem.id;

    final page = Builder(builder: (context) {
      final plain = AdaptiveBackgroundScope.maybeOf(context)?.engine.usePlainCanvas ?? true;
      return Scaffold(

      extendBody: true,

      backgroundColor: tabId == 'analysis'

          ? Colors.transparent

          : plain ? adaptiveWhiteCanvas : _paperBackground,

      appBar: tabId == 'analysis'

          ? AppBar(

              automaticallyImplyLeading: false,

              leading: const SizedBox(width: 64),

              title: Builder(

                builder: (context) => Align(

                  alignment: Alignment.centerRight,

                  child: AdaptiveContentGlass(
                    lightGlass: true,
                    radius: 24,
                    padding: EdgeInsets.zero,
                    child: TextButton(
                      onPressed: () => _notify('会员功能尚未开放。'),
                      style: TextButton.styleFrom(
                        foregroundColor: AdaptiveBackgroundScope.maybeOf(context)?.onBackground ?? _primaryInk,
                        minimumSize: const Size(96, 40),
                        padding: const EdgeInsets.symmetric(horizontal: 16),
                        shape: const StadiumBorder(),
                      ),
                      child: const Text('升级会员', style: TextStyle(fontSize: 14, fontWeight: FontWeight.w700)),
                    ),
                  ),
                ),

              ),

              backgroundColor: Colors.transparent,

              surfaceTintColor: Colors.transparent,

            )

          : null,

      body: switch (tabId) {

        'analysis' => _buildAnalysis(),

        'account' => MyReportsPage(

          embedded: true,

          bottomContentInset: const GlassDockStyle().bottomClearance(context),

          api: _api,

          session: widget.session,

          onAnalyze: () => _changeTab('analysis'),

          onRadar: () => _changeTab('radar'),

          radarApi: widget.radarApi,

        ),

        'radar' => RadarPage(
          api: widget.radarApi,
          policyApi: _api,
          session: widget.session,
          bottomContentInset: const GlassDockStyle().bottomClearance(context),
          onPolicies: () => _changeTab('account'),
        ),

        'community' => const PlaceholderPage(selectedPageIndex: 2),

        _ => Center(child: Text(selectedItem.label)),

      },

      bottomNavigationBar: MediaQuery.viewInsetsOf(context).bottom > 0

          ? null

          : Builder(

              builder: (context) => GlassBottomNavigation(

                items: appDockItems,

                selectedPageIndex: selectedIndex,

                onPageChanged: (index) => _changeTab(appDockItems[index].id),

                style:

                    AdaptiveBackgroundScope.maybeOf(context)?.navigationStyle ??

                    const GlassDockStyle(),

              ),

            ),

    );
    });

    return InsuredHomeShell(enabled: tabId == 'analysis', child: page);

  }

  Widget _buildTopScrollBlur() {

    return Positioned(

      top: 0,

      left: 0,

      right: 0,

      height: 110,

      child: IgnorePointer(

        child: ClipRect(

          child: ShaderMask(

            shaderCallback: (bounds) {

              return const LinearGradient(

                begin: Alignment.topCenter,

                end: Alignment.bottomCenter,

                colors: [Colors.white, Colors.white, Colors.transparent],

                stops: [0.0, 0.35, 1.0],

              ).createShader(bounds);

            },

            blendMode: BlendMode.dstIn,

            child: BackdropFilter(

              filter: ImageFilter.blur(sigmaX: 18, sigmaY: 18),

              child: Container(color: Colors.transparent),

            ),

          ),

        ),

      ),

    );

  }

  Widget _buildAnalysis() {

    return Builder(

      builder: (context) {

        final scope = AdaptiveBackgroundScope.maybeOf(context);

        final material =

            scope?.parameters ??

            const BackgroundParameters(brightness: Brightness.light);

        final onBackground = scope?.onBackground ?? const Color(0xFFF9F8F4);

        return Stack(

          fit: StackFit.expand,

          children: [

            RefreshIndicator(

              onRefresh: _loadPolicies,

              color: _brand,

              child: ListView(

                padding: EdgeInsets.fromLTRB(

                  20,

                  20,

                  20,

                  24 + const GlassDockStyle().bottomClearance(context),

                ),

                children: [

                  const SizedBox(height: 65),

                  Center(

                    child: Column(

                      children: [

                        Text(

                          DateTime.now().hour < 12

                              ? '早上好，您现在有'

                              : DateTime.now().hour < 18

                              ? '下午好，您现在有'

                              : '晚上好，您现在有',

                          style: TextStyle(

                            fontSize: 15,

                            fontWeight: FontWeight.w600,

                            color: onBackground,

                          ),

                        ),

                        const SizedBox(height: 12),

                        Text(

                          '0 份保单',

                          textAlign: TextAlign.center,

                          style: TextStyle(

                            fontSize: 40,

                            fontWeight: FontWeight.w700,

                            color: onBackground,

                          ),

                        ),

                        const SizedBox(height: 16),

                        Text(

                          '添加首份保单，发现你可能忽略的细节。',

                          textAlign: TextAlign.center,

                          style: TextStyle(

                            fontSize: 13,

                            fontWeight: FontWeight.w500,

                            color: onBackground.withValues(alpha: 0.85),

                          ),

                        ),

                      ],

                    ),

                  ),

                  const SizedBox(height: 50),

                  _buildComposer(),

                  Row(

                    children: [

                      Expanded(

                        child: Text(

                          '我的保单',

                          style: TextStyle(

                            fontSize: 20,

                            fontWeight: FontWeight.w600,

                            color: (scope?.onContentBackground ?? onBackground),

                          ),

                        ),

                      ),

                      TextButton(

                        onPressed: () => _changeTab('account'),

                        style: TextButton.styleFrom(

                          foregroundColor:

                              (scope?.onContentBackground ?? onBackground),

                        ),

                        child: Text('查看全部 ›'),

                      ),

                    ],

                  ),

                  if (_loading)

                    Padding(

                      padding: EdgeInsets.all(24),

                      child: Center(

                        child: CircularProgressIndicator(color: _brand),

                      ),

                    )

                  else if (_listFailed)

                    Card(

                      color: adaptiveBackgroundEnabled

                          ? material.cardFill(

                              scope?.engine.ambient ?? Colors.grey,

                            )

                          : _paperSurface,

                      child: ListTile(

                        title: Text(

                          '暂时无法连接服务',

                          style: TextStyle(color: material.ink),

                        ),

                        subtitle: Text(

                          '请确认后端已启动，然后重试。',

                          style: TextStyle(color: material.secondaryInk),

                        ),

                        trailing: IconButton(

                          tooltip: '重新加载',

                          onPressed: _loadPolicies,

                          icon: Icon(Icons.refresh, color: _brand),

                        ),

                      ),

                    )

                  else if (_policies.isEmpty)

                    Padding(

                      padding: EdgeInsets.symmetric(vertical: 24),

                      child: Text(

                        '还没有保单，上传后会保存在这里。',

                        style: TextStyle(

                          color: (scope?.onContentBackground ?? onBackground)

                              .withValues(alpha: .86),

                        ),

                      ),

                    )

                  else

                    ..._policies

                        .take(3)

                        .map(

                          (policy) => Card(

                            elevation: 0,

                            color: adaptiveBackgroundEnabled

                                ? material.cardFill(

                                    scope?.engine.ambient ?? Colors.grey,

                                  )

                                : _paperSurface,

                            margin: const EdgeInsets.only(top: 10),

                            child: ListTile(

                              contentPadding: const EdgeInsets.all(16),

                              leading: Icon(

                                Icons.description_outlined,

                                color: material.dark

                                    ? material.secondaryInk

                                    : _brand,

                              ),

                              title: Text(

                                policy.originalFilename,

                                style: TextStyle(color: material.ink),

                              ),

                              subtitle: Text(

                                policy.isReady

                                    ? '已解析 · 可查看和提问'

                                    : policy.isFailed

                                    ? '处理失败 · 点击重试'

                                    : '处理中 · 点击查看',

                                style: TextStyle(color: material.secondaryInk),

                              ),

                              trailing: Icon(

                                Icons.chevron_right,

                                color: material.secondaryInk,

                              ),

                              onTap: () => _openPolicy(policy),

                            ),

                          ),

                        ),

                ],

              ),

            ),

            _buildTopScrollBlur(),

          ],

        );

      },

    );

  }

  Future<void> _showUploadMenu() async {

    if (_picking || _opening) return;

    final choice = await showModalBottomSheet<String>(

      context: context,

      backgroundColor: Colors.transparent,

      builder: (sheetContext) => SafeArea(

        child: Container(

          margin: const EdgeInsets.all(12),

          decoration: BoxDecoration(

            color: Theme.of(sheetContext).colorScheme.surface,

            borderRadius: BorderRadius.circular(24),

          ),

          child: Column(

            mainAxisSize: MainAxisSize.min,

            children: [

              ListTile(

                leading: const Icon(Icons.attach_file),

                title: const Text('从文件上传'),

                onTap: () => Navigator.pop(sheetContext, 'file'),

              ),

              ListTile(

                leading: const Icon(Icons.photo_library_outlined),

                title: const Text('从相册上传'),

                onTap: () => Navigator.pop(sheetContext, 'photo'),

              ),

              ListTile(

                leading: const Icon(Icons.camera_alt_outlined),

                title: const Text('拍照上传'),

                onTap: () => Navigator.pop(sheetContext, 'camera'),

              ),

            ],

          ),

        ),

      ),

    );

    if (!mounted || choice == null) return;

    switch (choice) {

      case 'file':

        await _pickFiles();

        break;

      case 'photo':

        await _pickFiles(photos: true);

        break;

      case 'camera':

        await _scan();

        break;

    }

  }

  void _toggleUploadMenu() {
    if (_picking || _opening) return;
    if (_uploadMorph.status == AnimationStatus.dismissed ||
        _uploadMorph.status == AnimationStatus.reverse) {
      _uploadMorph.forward();
    } else {
      _uploadMorph.reverse();
    }
  }

  void _closeUploadMenu() {
    if (_uploadMorph.value > 0) _uploadMorph.reverse();
  }

  Widget _buildCompactInput(BackgroundParameters material) {
    final enabled = !_picking && !_opening && _attachments.length < _maxFiles;
    final scope = AdaptiveBackgroundScope.maybeOf(context);
    final ambient = scope?.engine.ambient ?? const Color(0xFF888888);

    Widget option(IconData icon, String label, VoidCallback action) {
      return Expanded(
        child: Semantics(
          button: true,
          label: label,
          child: InkWell(
            borderRadius: BorderRadius.circular(28),
            onTap: enabled
                ? () {
                    _closeUploadMenu();
                    action();
                  }
                : null,
            child: Padding(
              padding: const EdgeInsets.symmetric(vertical: 10),
              child: Column(
                mainAxisAlignment: MainAxisAlignment.center,
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(icon, color: material.ink, size: 23),
                  const SizedBox(height: 5),
                  Text(label, style: TextStyle(
                    color: material.ink, fontSize: 11,
                    fontWeight: FontWeight.w600,
                  )),
                ],
              ),
            ),
          ),
        ),
      );
    }

    return LayoutBuilder(
      builder: (context, limits) => Center(
        child: AnimatedBuilder(
          animation: _uploadMorph,
          builder: (context, _) {
            final t = Curves.easeInOutCubicEmphasized.transform(
              _uploadMorph.value.clamp(0.0, 1.0).toDouble(),
            );
            final openOpacity = ((t - .38) / .50).clamp(0.0, 1.0);
            final plusOpacity = (1.0 - t * 3).clamp(0.0, 1.0);
            final width = lerpDouble(
              108, limits.maxWidth.clamp(108.0, 332.0).toDouble(), t,
            )!;
            final height = lerpDouble(104, 94, t)!;
            final radius = lerpDouble(28, 42, t)!;

            return SizedBox(
              height: 108,
              child: Center(
                child: SizedBox(
                  width: width,
                  height: height,
                  child: ClipRRect(
                    borderRadius: BorderRadius.circular(radius),
                    child: BackdropFilter(
                      filter: ImageFilter.blur(sigmaX: 18, sigmaY: 18),
                      child: DecoratedBox(
                        decoration: BoxDecoration(
                          color: material.cardFill(ambient).withValues(
                            alpha: material.dark ? .46 : .55,
                          ),
                          borderRadius: BorderRadius.circular(radius),
                          border: Border.all(
                            color: material.edge.withValues(alpha: .68),
                            width: .8,
                          ),
                        ),
                        child: Material(
                          color: Colors.transparent,
                          child: Stack(
                            fit: StackFit.expand,
                            children: [
                              IgnorePointer(
                                ignoring: t > .25 || !enabled,
                                child: Opacity(
                                  opacity: plusOpacity,
                                  child: InkWell(
                                    onTap: enabled ? _toggleUploadMenu : null,
                                    child: Center(
                                      child: Icon(Icons.add_rounded,
                                        size: 39, color: material.ink),
                                    ),
                                  ),
                                ),
                              ),
                              IgnorePointer(
                                ignoring: t < .75,
                                child: Opacity(
                                  opacity: openOpacity,
                                  child: Padding(
                                    padding: const EdgeInsets.symmetric(horizontal: 14),
                                    child: Row(
                                      children: [
                                        option(Icons.attach_file_rounded, '文件',
                                            () => _pickFiles()),
                                        option(Icons.photo_library_outlined, '相册',
                                            () => _pickFiles(photos: true)),
                                        option(Icons.document_scanner_outlined, '扫描', _scan),
                                        IconButton(
                                          tooltip: '收起',
                                          onPressed: _closeUploadMenu,
                                          icon: Icon(Icons.close_rounded,
                                            size: 18, color: material.secondaryInk),
                                        ),
                                      ],
                                    ),
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
            );
          },
        ),
      ),
    );
  }

  Widget _buildComposer() {
    if (!adaptiveBackgroundEnabled) return _buildLegacyComposer();

    return Builder(
      builder: (context) {
        final material = AdaptiveBackgroundScope.maybeOf(context)?.parameters ??
            const BackgroundParameters(brightness: Brightness.light);
        final ready = _attachments.isNotEmpty && !_picking && !_opening;

        return Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            _buildCompactInput(material),
            AnimatedSize(
              duration: const Duration(milliseconds: 400),
              curve: Curves.easeInOutCubicEmphasized,
              alignment: Alignment.topCenter,
              child: _attachments.isEmpty
                  ? const SizedBox(width: double.infinity)
                  : Padding(
                      padding: const EdgeInsets.only(top: 16),
                      child: AdaptiveContentGlass(
                        lightGlass: true,
                        radius: 28,
                        padding: const EdgeInsets.all(14),
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Row(
                              mainAxisAlignment: MainAxisAlignment.spaceBetween,
                              children: [
                                Text('待分析材料', style: TextStyle(
                                  color: material.ink,
                                  fontWeight: FontWeight.w600,
                                  fontSize: 13,
                                )),
                                Text('${_attachments.length}/9', style: TextStyle(
                                  color: material.secondaryInk,
                                  fontSize: 12,
                                )),
                              ],
                            ),
                            const SizedBox(height: 12),
                            _buildAnimatedAttachmentGrid(),
                            const SizedBox(height: 14),
                            SizedBox(
                              width: double.infinity,
                              child: FilledButton.icon(
                                onPressed: ready ? _send : null,
                                icon: const Icon(Icons.arrow_upward_rounded),
                                label: const Text('发送并分析'),
                                style: FilledButton.styleFrom(
                                  backgroundColor: material.ink,
                                  foregroundColor: material.dark
                                      ? Colors.black : Colors.white,
                                  minimumSize: const Size.fromHeight(46),
                                  shape: const StadiumBorder(),
                                ),
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
            ),
            if (_picking)
              const Padding(
                padding: EdgeInsets.only(top: 12),
                child: LinearProgressIndicator(),
              ),
          ],
        );
      },
    );
  }

  /// Keeps individual attachments mounted while their grid positions change.
  /// Each row is centered: one, two or three thumbnails per row.
  Widget _buildAnimatedAttachmentGrid() {
    const gap = 8.0;
    return LayoutBuilder(
      builder: (context, constraints) {
        final width = constraints.maxWidth;
        final tile = (width - gap * 2) / 3;
        final rows = (_attachments.length / 3).ceil();
        final gridHeight = rows * tile + (rows - 1) * gap;

        return AnimatedSize(
          duration: const Duration(milliseconds: 380),
          curve: Curves.easeInOutCubic,
          alignment: Alignment.topCenter,
          child: SizedBox(
            width: width,
            height: gridHeight,
            child: Stack(
              clipBehavior: Clip.none,
              children: [
                for (var index = 0; index < _attachments.length; index++)
                  _buildAnimatedAttachmentAt(
                    index, width, tile, gap,
                  ),
              ],
            ),
          ),
        );
      },
    );
  }

  Widget _buildAnimatedAttachmentAt(
    int index, double width, double tile, double gap,
  ) {
    final row = index ~/ 3;
    final column = index % 3;
    final remaining = _attachments.length - row * 3;
    final rowCount = remaining.clamp(1, 3).toInt();
    final rowWidth = rowCount * tile + (rowCount - 1) * gap;
    final left = (width - rowWidth) / 2 + column * (tile + gap);
    final top = row * (tile + gap);
    final attachment = _attachments[index];

    return AnimatedPositioned(
      key: ObjectKey(attachment),
      left: left,
      top: top,
      width: tile,
      height: tile,
      duration: const Duration(milliseconds: 420),
      curve: Curves.easeInOutCubicEmphasized,
      child: TweenAnimationBuilder<double>(
        tween: Tween(begin: 0, end: 1),
        duration: const Duration(milliseconds: 360),
        curve: Curves.easeOutBack,
        builder: (context, value, child) => Opacity(
          opacity: value.clamp(0.0, 1.0).toDouble(),
          child: Transform.scale(
            scale: .80 + .20 * value,
            child: child,
          ),
        ),
        child: _attachmentTile(index),
      ),
    );
  }

  Widget _buildLegacyComposer() {

    return ClipRRect(

      borderRadius: BorderRadius.circular(24),

      child: BackdropFilter(

        filter: ImageFilter.blur(sigmaX: 18, sigmaY: 18),

        child: Container(

          padding: const EdgeInsets.all(18),

          decoration: BoxDecoration(

            color: _paperSurface.withValues(alpha: .84),

            borderRadius: BorderRadius.circular(24),

            border: Border.all(color: _primaryInk.withValues(alpha: 0.08)),

            boxShadow: [

              BoxShadow(

                color: _primaryInk.withValues(alpha: 0.025),

                blurRadius: 10,

                offset: const Offset(0, 2),

              ),

            ],

          ),

          child: Column(

            crossAxisAlignment: CrossAxisAlignment.start,

            children: [

              TextField(

                controller: _message,

                minLines: 3,

                maxLines: 6,

                maxLength: 2000,

                style: const TextStyle(color: _bodyInk),

                cursorColor: _brand,

                decoration: const InputDecoration(

                  hintText: '有什么想了解的？例如：这份保险哪些情况不赔？',

                  hintStyle: TextStyle(color: _secondaryInk),

                  border: InputBorder.none,

                  counterText: '',

                ),

              ),

              if (_attachments.isNotEmpty) ...[

                Text(

                  '已添加 ${_attachments.length}/9 个附件',

                  style: const TextStyle(fontSize: 13, color: _secondaryInk),

                ),

                const SizedBox(height: 8),

                for (var i = 0; i < _attachments.length; i++)

                  _attachmentTile(i),

                const SizedBox(height: 8),

                const Text(

                  '附件会按上方顺序合并为同一份保单。不同保单请分次上传。',

                  style: TextStyle(

                    fontSize: 12,

                    height: 1.5,

                    color: _secondaryInk,

                  ),

                ),

              ],

              const SizedBox(height: 12),

              Wrap(

                spacing: 4,

                runSpacing: 4,

                children: [

                  TextButton.icon(

                    onPressed: _picking || _opening ? null : () => _pickFiles(),

                    style: TextButton.styleFrom(

                      foregroundColor: _bodyInk,

                      iconColor: _brand,

                      disabledIconColor: _secondaryInk.withValues(alpha: 0.5),

                    ),

                    icon: const Icon(Icons.attach_file),

                    label: const Text('PDF'),

                  ),

                  TextButton.icon(

                    onPressed: _picking || _opening

                        ? null

                        : () => _pickFiles(photos: true),

                    style: TextButton.styleFrom(

                      foregroundColor: _bodyInk,

                      iconColor: _brand,

                      disabledIconColor: _secondaryInk.withValues(alpha: 0.5),

                    ),

                    icon: const Icon(Icons.photo_library_outlined),

                    label: const Text('相册'),

                  ),

                  TextButton.icon(

                    onPressed: _picking || _opening ? null : _scan,

                    style: TextButton.styleFrom(

                      foregroundColor: _bodyInk,

                      iconColor: _brand,

                      disabledIconColor: _secondaryInk.withValues(alpha: 0.5),

                    ),

                    icon: const Icon(Icons.document_scanner_outlined),

                    label: const Text('扫描'),

                  ),

                ],

              ),

              const SizedBox(height: 8),

              if (_picking)

                const Padding(

                  padding: EdgeInsets.only(bottom: 12),

                  child: LinearProgressIndicator(color: _brand),

                ),

              SizedBox(

                width: double.infinity,

                child: FilledButton.icon(

                  onPressed: _picking || _opening ? null : _send,

                  icon: const Icon(Icons.arrow_upward),

                  label: Text(_attachments.isEmpty ? '开始提问 / 分析' : '上传并分析'),

                  style: FilledButton.styleFrom(

                    backgroundColor: _brand,

                    foregroundColor: _paperSurface,

                    disabledBackgroundColor: _brand.withValues(alpha: 0.38),

                    overlayColor: _paperSurface.withValues(alpha: 0.08),

                    minimumSize: const Size.fromHeight(48),

                  ),

                ),

              ),

              const SizedBox(height: 10),

              const Text(

                '支持 PDF、JPG、PNG、WebP；最多 9 个，合计 30 MB。',

                style: TextStyle(fontSize: 12, color: _secondaryInk),

              ),

            ],

          ),

        ),

      ),

    );

  }

  Widget _attachmentTile(int index) {

    final file = _attachments[index];

    final isPdf = file.name.toLowerCase().endsWith('.pdf');

    return Stack(

      fit: StackFit.expand,

      clipBehavior: Clip.hardEdge,

      children: [

        // 完全透明的预览区域

        Padding(

          padding: const EdgeInsets.all(4),

          child: isPdf

              ? Column(

                  mainAxisAlignment: MainAxisAlignment.center,

                  children: [

                    const Icon(

                      Icons.picture_as_pdf_outlined,

                      size: 32,

                      color: _bodyInk,

                    ),

                    const SizedBox(height: 4),

                    Text(

                      file.name,

                      maxLines: 2,

                      overflow: TextOverflow.ellipsis,

                      textAlign: TextAlign.center,

                      style: const TextStyle(fontSize: 10, color: _bodyInk),

                    ),

                  ],

                )

              : Image.memory(

                  file.bytes,

                  fit: BoxFit.contain,

                  cacheWidth: 400,

                  errorBuilder: (_, _, _) =>

                      const Center(child: Icon(Icons.broken_image_outlined)),

                ),

        ),

        // 删除按钮

        Positioned(

          top: 2,

          right: 2,

          child: IconButton(

            tooltip: '移除 ${file.name}',

            onPressed: _picking || _opening

                ? null

                : () => setState(() => _attachments.removeAt(index)),

            icon: const Icon(Icons.close, size: 13),

            color: Colors.white,

            style: IconButton.styleFrom(

              backgroundColor: Colors.black.withValues(alpha: 0.35),

              minimumSize: const Size(24, 24),

              maximumSize: const Size(24, 24),

              padding: EdgeInsets.zero,

              tapTargetSize: MaterialTapTargetSize.shrinkWrap,

            ),

          ),

        ),

      ],

    );

  }

}
