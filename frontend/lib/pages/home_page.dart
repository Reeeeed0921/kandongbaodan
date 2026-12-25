import 'dart:async';

import 'package:file_picker/file_picker.dart';

import 'package:flutter/material.dart';
import '../config/app_appearance.dart';

import 'package:image_picker/image_picker.dart';

import '../models/policy_models.dart';

import '../config/navigation_items.dart';

import '../services/auth_session.dart';

import '../services/policy_api.dart';
import '../services/file_selection_options.dart';
import '../services/radar_api.dart';
import 'radar_page.dart';
import 'membership_page.dart';

import '../widgets/glass_bottom_navigation.dart';
import '../widgets/upload_source_button.dart';

import '../widgets/policy_insured_person.dart';
import '../widgets/insured_home_shell.dart';
import 'policy_upload_confirm_page.dart';

import '../background/adaptive_background.dart';

import 'analysis_progress_page.dart';

import 'my_reports_page.dart';

import '../widgets/insured_person_form.dart';
import '../widgets/policy_upload_materials.dart';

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

class _MyHomePageState extends State<MyHomePage> {
  Color get _primaryInk => AppPalette.of(context).ink;

  Color get _brand => AppPalette.of(context).ink;

  static const _maxFiles = 9;

  static const _maxBytes = 30 * 1024 * 1024;

  InsuredPersonDraft _personDraft = InsuredPersonDraft();

  final List<UploadAttachment> _attachments = [];
  final Set<UploadAttachment> _uploadingFiles = {};

  List<PolicyRecord> _policies = [];

  String _tab = 'analysis';

  bool _picking = false;

  bool _loading = true;

  bool _opening = false;

  bool _listFailed = false;

  final _selectedMaterialKey = GlobalKey();
  final _selectionFeedbackKey = GlobalKey();
  final List<String> _selectionErrors = [];
  String? _selectionStatus;
  int _selectionGeneration = 0;
  int _listGeneration = 0;
  bool _revealScheduled = false;

  PolicyApi get _api => widget.api ?? PolicyApi.instance;

  @override
  void initState() {
    super.initState();
    if (Uri.base.queryParameters['tab'] == 'radar') _tab = 'radar';

    _loadPolicies();
  }

  @override
  void dispose() {
    _selectionGeneration++;
    _listGeneration++;

    super.dispose();
  }

  Future<void> _loadPolicies() async {
    final generation = ++_listGeneration;
    if (mounted) setState(() => _loading = true);

    try {
      final policies = await _api.listPolicies();

      if (!mounted || generation != _listGeneration) return;

      setState(() {
        _policies = policies;

        _listFailed = false;
      });
    } catch (_) {
      if (mounted && generation == _listGeneration) {
        setState(() => _listFailed = true);
      }
    } finally {
      if (mounted && generation == _listGeneration) {
        setState(() => _loading = false);
      }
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

    final generation = ++_selectionGeneration;
    bool active() => mounted && generation == _selectionGeneration;
    setState(() {
      _picking = true;
      _selectionErrors.clear();
      _selectionStatus = '请选择 PDF 或图片，选好后会显示在这里';
    });

    try {
      final files = await FilePicker.pickFiles(
        type: FileType.custom,

        allowedExtensions: photos
            ? ['jpg', 'jpeg', 'png', 'webp']
            : ['pdf', 'jpg', 'jpeg', 'png', 'webp'],
        webOptions: fileSelectionWebOptions(),
      );

      for (final file in files) {
        if (!active()) return;

        if (_attachments.length >= _maxFiles) {
          _selectionError('最多添加 9 个附件，其余文件未添加');

          break;
        }

        final extension = file.name.split('.').last.toLowerCase();
        if (!{'pdf', 'jpg', 'jpeg', 'png', 'webp'}.contains(extension)) {
          _selectionError('${file.name}：暂不支持此格式，请选择 PDF、JPG、PNG 或 WebP');
          continue;
        }
        setState(() => _selectionStatus = '正在读取：${file.name}');
        _revealSelection();
        try {
          final length =
              file.lengthSync() ??
              await file.length().timeout(const Duration(seconds: 30));
          if (!active()) return;
          if (length == 0) {
            _selectionError('${file.name}：文件为空，请重新选择');
            continue;
          }
          if (length != null && length > _remainingBytes) {
            _selectionError('${file.name} 未添加：附件合计不能超过 30 MB');
            continue;
          }
          final bytes = await file.readAsBytes().timeout(
            const Duration(seconds: 30),
          );
          if (!active()) return;
          _addAttachment(UploadAttachment(name: file.name, bytes: bytes));
        } on TimeoutException {
          if (!active()) return;
          _selectionError('${file.name} 读取超时。请先将文件下载到本机，再重新选择。');
        } catch (_) {
          if (!active()) return;
          _selectionError('${file.name} 无法读取，请确认文件已下载且能在本机打开，再重新选择。');
        }
      }
    } catch (_) {
      if (active()) _selectionError('无法打开文件选择器，请重新选择。已选材料已保留。');
    } finally {
      if (active()) {
        setState(() {
          _picking = false;
          _selectionStatus = null;
        });
        _revealSelection();
      }
    }
  }

  void _selectionError(String text) {
    if (!mounted) return;
    setState(() => _selectionErrors.add(text));
    _revealSelection();
  }

  void _revealSelection() {
    if (_revealScheduled) return;
    _revealScheduled = true;
    WidgetsBinding.instance.addPostFrameCallback((_) {
      _revealScheduled = false;
      if (!mounted) return;
      final target = (_picking || _selectionErrors.isNotEmpty)
          ? _selectionFeedbackKey.currentContext ??
                _selectedMaterialKey.currentContext
          : _selectedMaterialKey.currentContext ??
                _selectionFeedbackKey.currentContext;
      if (target != null) {
        Scrollable.ensureVisible(
          target,
          alignment: .12,
          duration: const Duration(milliseconds: 250),
        );
      }
    });
  }

  void _cancelSelection() {
    _selectionGeneration++;
    setState(() {
      _picking = false;
      _selectionStatus = null;
    });
  }

  int get _remainingBytes =>
      _maxBytes -
      _attachments.fold<int>(0, (sum, file) => sum + file.bytes.length);

  void _addAttachment(UploadAttachment attachment) {
    if (attachment.bytes.isEmpty) {
      _selectionError('${attachment.name}：文件为空，请重新选择');

      return;
    }

    if (_attachments.length >= _maxFiles ||
        attachment.bytes.length > _remainingBytes) {
      _selectionError('${attachment.name} 未添加：最多 9 个附件，合计不超过 30 MB');

      return;
    }

    setState(() => _attachments.add(attachment));
    _revealSelection();
  }

  Future<void> _takePhoto() async {
    if (_picking || _opening) return;

    if (_attachments.length >= _maxFiles) {
      _notify('最多添加 9 个附件，请先移除一个');

      return;
    }

    final generation = ++_selectionGeneration;
    bool active() => mounted && generation == _selectionGeneration;
    setState(() {
      _picking = true;
      _selectionErrors.clear();
      _selectionStatus = '正在打开相机…';
    });

    try {
      final photo = await ImagePicker().pickImage(
        source: ImageSource.camera,

        preferredCameraDevice: CameraDevice.rear,

        imageQuality: 85,

        maxWidth: 2400,
      );

      if (photo == null) return;

      if (!active()) return;
      setState(() => _selectionStatus = '正在读取：${photo.name}');
      _revealSelection();

      final bytes = await photo.readAsBytes().timeout(
        const Duration(seconds: 30),
      );

      if (!active()) return;

      // 拍摄和文件选择共用同一份附件列表、数量限制和删除操作。

      _addAttachment(UploadAttachment(name: photo.name, bytes: bytes));
    } catch (_) {
      if (active()) _selectionError('无法读取相机照片，请从相册重新选择照片');
    } finally {
      if (active()) {
        setState(() {
          _picking = false;
          _selectionStatus = null;
        });
        _revealSelection();
      }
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
    if (_attachments.any(_uploadingFiles.contains)) return;

    if (_attachments.isEmpty) return;
    FocusScope.of(context).unfocus();
    final personDraft = _personDraft;

    setState(() => _opening = true);

    final confirmation = await Navigator.push<ConfirmedPolicyUpload>(
      context,
      MaterialPageRoute(
        builder: (_) => PolicyUploadConfirmPage(
          attachments: List.of(_attachments),
          savedPeople: savedInsuredPeople(_policies),
          personDraft: personDraft,
          onAttachmentsChanged: (files) {
            if (!mounted) return;
            setState(() {
              _attachments
                ..clear()
                ..addAll(files);
              if (_attachments.isEmpty) _personDraft = InsuredPersonDraft();
            });
          },
        ),
      ),
    );
    if (!mounted) return;
    if (confirmation == null) {
      setState(() => _opening = false);
      return;
    }
    final files = confirmation.attachments;
    setState(() {
      _attachments
        ..clear()
        ..addAll(files);
      _uploadingFiles.addAll(files);
    });

    await Navigator.push<void>(
      context,

      MaterialPageRoute(
        builder: (_) => AnalysisProgressPage(
          attachments: files,

          insuredPerson: confirmation.insuredPerson,

          api: _api,

          onUploadFinished: () {
            if (mounted) setState(() => _uploadingFiles.removeAll(files));
          },

          onUploaded: () {
            if (!mounted) return;

            setState(() {
              // Returning while uploading may start a new draft. Remove only

              // the attachments that this completed request actually sent.

              _attachments.removeWhere(files.contains);

              if (_attachments.isEmpty &&
                  identical(_personDraft, personDraft)) {
                _personDraft = InsuredPersonDraft();
              }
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

    final page = Builder(
      builder: (context) {
        return Scaffold(
          extendBody: true,

          backgroundColor: tabId == 'analysis'
              ? Colors.transparent
              : AppPalette.of(context).canvas,

          appBar: tabId == 'analysis'
              ? AppBar(
                  automaticallyImplyLeading: false,

                  leadingWidth: 132,
                  leading: Padding(
                    padding: const EdgeInsets.only(left: 20),
                    child: Align(
                      alignment: Alignment.centerLeft,
                      child: Text(
                        '看懂保单',
                        style: TextStyle(
                          color: _primaryInk,
                          fontSize: 19,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                  ),

                  title: Builder(
                    builder: (context) => Align(
                      alignment: Alignment.centerRight,

                      child: AdaptiveContentGlass(
                        lightGlass: true,
                        radius: 24,
                        padding: EdgeInsets.zero,
                        child: TextButton(
                          onPressed: () => Navigator.push(
                            context,
                            MaterialPageRoute<void>(
                              builder: (_) =>
                                  MembershipPage(session: widget.session),
                            ),
                          ),
                          style: TextButton.styleFrom(
                            foregroundColor:
                                AdaptiveBackgroundScope.maybeOf(
                                  context,
                                )?.onBackground ??
                                _primaryInk,
                            minimumSize: const Size(96, 40),
                            padding: const EdgeInsets.symmetric(horizontal: 16),
                            shape: const StadiumBorder(),
                          ),
                          child: const Text(
                            '升级会员',
                            style: TextStyle(
                              fontSize: 14,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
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

              bottomContentInset: const GlassDockStyle().bottomClearance(
                context,
              ),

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
              bottomContentInset: const GlassDockStyle().bottomClearance(
                context,
              ),
              onPolicies: () => _changeTab('account'),
              onUpload: () => _changeTab('analysis'),
            ),

            _ => Center(child: Text(selectedItem.label)),
          },

          bottomNavigationBar: MediaQuery.viewInsetsOf(context).bottom > 0
              ? null
              : Builder(
                  builder: (context) => GlassBottomNavigation(
                    items: appDockItems,

                    selectedPageIndex: selectedIndex,

                    onPageChanged: (index) =>
                        _changeTab(appDockItems[index].id),

                    style:
                        AdaptiveBackgroundScope.maybeOf(
                          context,
                        )?.navigationStyle ??
                        const GlassDockStyle(),
                  ),
                ),
        );
      },
    );

    return InsuredHomeShell(enabled: false, child: page);
  }

  Widget _buildAnalysis() {
    final p = AppPalette.of(context);
    final scope = AdaptiveBackgroundScope.maybeOf(context);
    final ink = scope?.onBackground ?? p.ink;
    return RefreshIndicator(
      onRefresh: _loadPolicies,
      color: _brand,
      child: ListView(
        key: const PageStorageKey('analysis-home-scroll'),
        physics: const AlwaysScrollableScrollPhysics(),
        padding: EdgeInsets.fromLTRB(
          20,
          28,
          20,
          24 + const GlassDockStyle.revolutLight().bottomClearance(context),
        ),
        children: [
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
                    color: ink,
                  ),
                ),
                const SizedBox(height: 12),
                Text(
                  _loading || _listFailed ? '— 份保单' : '${_policies.length} 份保单',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: 36,
                    fontWeight: FontWeight.w700,
                    color: ink,
                  ),
                ),
                const SizedBox(height: 10),
                Text(
                  _loading
                      ? '正在读取你的保单。'
                      : _listFailed
                      ? '暂时无法获取保单数量，请重试。'
                      : _policies.isEmpty
                      ? '添加首份保单，发现你可能忽略的细节。'
                      : '看清保障，安心管理',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: 13,
                    height: 1.5,
                    color: ink.withValues(alpha: .65),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 26),
          _buildComposer(),
          const SizedBox(height: 22),
          Row(
            children: [
              Expanded(
                child: Text(
                  '我的保单',
                  style: TextStyle(
                    fontSize: 20,
                    fontWeight: FontWeight.w700,
                    color: ink,
                  ),
                ),
              ),
              TextButton(
                onPressed: () => _changeTab('account'),
                style: TextButton.styleFrom(
                  foregroundColor: ink.withValues(alpha: .7),
                ),
                child: const Text('查看全部 ›'),
              ),
            ],
          ),
          if (_loading)
            const Padding(
              padding: EdgeInsets.all(24),
              child: Center(child: CircularProgressIndicator()),
            )
          else if (_listFailed)
            Card(
              color: p.surface,
              child: ListTile(
                title: const Text('暂时无法连接服务'),
                subtitle: const Text('请稍后重试，已选材料会保留在当前页面。'),
                trailing: IconButton(
                  tooltip: '重新加载',
                  onPressed: _loadPolicies,
                  icon: const Icon(Icons.refresh),
                ),
              ),
            )
          else if (_policies.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 20),
              child: Text(
                '还没有保单，上传后会保存在这里。',
                style: TextStyle(color: ink.withValues(alpha: .65)),
              ),
            )
          else
            for (final policy in _policies.take(3)) _policyCard(policy),
        ],
      ),
    );
  }

  Widget _policyCard(PolicyRecord policy) {
    final p = AppPalette.of(context);
    return Card(
      elevation: 0,
      color: p.surface,
      margin: const EdgeInsets.only(top: 10),
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(24),
        side: BorderSide(color: p.stroke.withValues(alpha: .6)),
      ),
      clipBehavior: Clip.antiAlias,
      child: ListTile(
        contentPadding: const EdgeInsets.symmetric(
          horizontal: 16,
          vertical: 10,
        ),
        leading: Icon(Icons.description_outlined, color: p.ink),
        title: Text(
          policy.originalFilename,
          maxLines: 2,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            color: p.ink,
            fontSize: 15,
            fontWeight: FontWeight.w500,
          ),
        ),
        subtitle: Padding(
          padding: const EdgeInsets.only(top: 8),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              PolicyInsuredPersonTag(
                person: policy.insuredPerson,
                onPressed: () async {
                  final saved = await editPolicyInsuredPerson(
                    context,
                    policyId: policy.policyId,
                    api: _api,
                    initialValue: policy.insuredPerson,
                  );
                  if (saved != null && mounted) _loadPolicies();
                },
              ),
              const SizedBox(height: 6),
              Text(
                policy.isReady
                    ? '已解析 · 可查看和提问'
                    : policy.isAwaitingPayment
                    ? '待付款 · 点击继续'
                    : policy.isFailed
                    ? '处理失败 · 点击重试'
                    : '处理中 · 点击查看',
                style: TextStyle(color: p.muted, fontSize: 12),
              ),
            ],
          ),
        ),
        trailing: Icon(Icons.chevron_right, color: p.muted),
        onTap: () => _openPolicy(policy),
      ),
    );
  }

  void _removeAttachment(int index) {
    setState(() {
      _attachments.removeAt(index);
      if (_attachments.isEmpty) _personDraft = InsuredPersonDraft();
    });
  }

  Widget _uploadOption(
    UploadSourceArtwork artwork,
    String label,
    VoidCallback action,
  ) {
    final enabled = !_picking && !_opening && _attachments.length < _maxFiles;
    return Expanded(
      child: UploadSourceButton(
        artwork: artwork,
        label: label,
        onTap: action,
        enabled: enabled,
      ),
    );
  }

  void _continueAdding() {
    if (_picking || _opening || _attachments.length >= _maxFiles) return;
    showModalBottomSheet<void>(
      context: context,
      constraints: const BoxConstraints(maxWidth: 430),
      showDragHandle: true,
      useSafeArea: true,
      builder: (sheetContext) => Padding(
        padding: const EdgeInsets.fromLTRB(20, 0, 20, 24),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            const Text(
              '继续添加材料',
              style: TextStyle(fontSize: 20, fontWeight: FontWeight.w700),
            ),
            const SizedBox(height: 18),
            Row(
              children: [
                _uploadOption(UploadSourceArtwork.file, '文件', () {
                  Navigator.pop(sheetContext);
                  _pickFiles();
                }),
                const SizedBox(width: 8),
                _uploadOption(UploadSourceArtwork.album, '相册', () {
                  Navigator.pop(sheetContext);
                  _pickFiles(photos: true);
                }),
                const SizedBox(width: 8),
                _uploadOption(UploadSourceArtwork.camera, '拍照', () {
                  Navigator.pop(sheetContext);
                  _takePhoto();
                }),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildComposer() {
    final p = AppPalette.of(context);
    final totalBytes = _maxBytes - _remainingBytes;
    final uploading = _attachments.any(_uploadingFiles.contains);
    final ready =
        _attachments.isNotEmpty && !_picking && !_opening && !uploading;
    return Container(
      key: const ValueKey('policy-upload-card'),
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: p.surface,
        borderRadius: BorderRadius.circular(24),
        border: Border.all(color: p.stroke.withValues(alpha: .65)),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: .025),
            blurRadius: 20,
            offset: const Offset(0, 4),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            '添加保单',
            style: TextStyle(
              color: p.ink,
              fontSize: 22,
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 6),
          Text('文件或照片，都可以上传', style: TextStyle(color: p.muted, fontSize: 14)),
          const SizedBox(height: 18),
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              _uploadOption(UploadSourceArtwork.file, '文件', () => _pickFiles()),
              const SizedBox(width: 8),
              _uploadOption(
                UploadSourceArtwork.album,
                '相册',
                () => _pickFiles(photos: true),
              ),
              const SizedBox(width: 8),
              _uploadOption(UploadSourceArtwork.camera, '拍照', _takePhoto),
            ],
          ),
          const SizedBox(height: 18),
          Divider(height: 1, color: p.stroke.withValues(alpha: .65)),
          const SizedBox(height: 12),
          Text(
            '同一份保单可分次添加，选齐后，再开始分析。',
            style: TextStyle(color: p.muted, fontSize: 13, height: 1.6),
          ),
          const SizedBox(height: 6),
          Text(
            '支持 PDF、JPG、PNG、WebP；最多 9 个附件，合计 30 MB。完整 PDF 可含多页。',
            style: TextStyle(color: p.muted, fontSize: 12, height: 1.6),
          ),
          if (_attachments.isNotEmpty) ...[
            const SizedBox(height: 18),
            KeyedSubtree(
              key: _selectedMaterialKey,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const PolicyUploadSteps(current: 0),
                  const SizedBox(height: 14),
                  Semantics(
                    liveRegion: true,
                    child: Text(
                      '已添加 ${_attachments.length} 个文件',
                      style: TextStyle(
                        color: p.ink,
                        fontSize: 16,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    '${_attachments.length}/9 · ${materialSize(totalBytes)} / 30 MB · 尚未上传',
                    style: TextStyle(color: p.muted, fontSize: 12),
                  ),
                  const SizedBox(height: 12),
                  PolicyUploadMaterials(
                    attachments: _attachments,
                    onRemove: _picking || _opening ? null : _removeAttachment,
                  ),
                  Align(
                    alignment: Alignment.centerRight,
                    child: TextButton.icon(
                      key: const ValueKey('add-more-materials'),
                      onPressed:
                          _picking ||
                              _opening ||
                              _attachments.length >= _maxFiles
                          ? null
                          : _continueAdding,
                      icon: const Icon(Icons.add_rounded, size: 18),
                      label: const Text('继续添加材料'),
                    ),
                  ),
                  const SizedBox(height: 12),
                  Text(
                    uploading
                        ? '材料正在上传，请等待结果。你也可以在“我的保单”查看后续进度。'
                        : '请确认本次材料属于同一份保单，选齐后再继续。不同保单请分别上传。',
                    style: TextStyle(color: p.muted, fontSize: 12, height: 1.6),
                  ),
                  const SizedBox(height: 14),
                  FilledButton.icon(
                    key: const ValueKey('materials-next'),
                    onPressed: ready ? _send : null,
                    icon: const Icon(Icons.arrow_forward_rounded, size: 20),
                    label: Text(uploading ? '正在提交，请稍候' : '选齐了，下一步'),
                    style: FilledButton.styleFrom(
                      minimumSize: const Size.fromHeight(50),
                      backgroundColor: p.ink,
                      foregroundColor: p.inverse,
                      shape: const StadiumBorder(),
                    ),
                  ),
                  const SizedBox(height: 10),
                  Text(
                    '下一步确认被保险人。未提交材料仅保留在当前页面，刷新或关闭页面可能丢失。',
                    style: TextStyle(color: p.muted, fontSize: 12, height: 1.6),
                  ),
                ],
              ),
            ),
          ],
          if (_picking || _selectionErrors.isNotEmpty) ...[
            const SizedBox(height: 14),
            Container(
              key: _selectionFeedbackKey,
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: p.soft.withValues(alpha: .6),
                borderRadius: BorderRadius.circular(14),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (_picking) ...[
                    const LinearProgressIndicator(),
                    const SizedBox(height: 10),
                    Semantics(
                      liveRegion: true,
                      child: Text(
                        _selectionStatus ?? '正在读取所选材料…',
                        style: TextStyle(
                          color: p.ink,
                          fontSize: 13,
                          height: 1.5,
                        ),
                      ),
                    ),
                    Align(
                      alignment: Alignment.centerRight,
                      child: TextButton(
                        onPressed: _cancelSelection,
                        child: const Text('取消本次读取'),
                      ),
                    ),
                  ],
                  for (final error in _selectionErrors)
                    Padding(
                      padding: const EdgeInsets.only(bottom: 6),
                      child: Text(
                        error,
                        style: TextStyle(
                          color: p.ink,
                          fontSize: 13,
                          height: 1.5,
                        ),
                      ),
                    ),
                  if (!_picking)
                    TextButton(
                      onPressed: () => setState(_selectionErrors.clear),
                      child: const Text('关闭文件提示'),
                    ),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }
}
