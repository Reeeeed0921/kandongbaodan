import 'package:flutter/material.dart';
import '../background/adaptive_background.dart';
import 'package:url_launcher/url_launcher.dart';
import '../controllers/radar_controller.dart';
import '../models/radar_models.dart';
import '../services/policy_api.dart';
import '../services/radar_api.dart';
import 'policy_document_page.dart';
import 'radar_page.dart';

class RadarEventDetailPage extends StatefulWidget {
  const RadarEventDetailPage({
    super.key,
    required this.eventId,
    required this.controller,
    this.policyNames = const {},
    this.policyApi,
  });
  final String eventId;
  final RadarController controller;
  final Map<String, String> policyNames;
  final PolicyApi? policyApi;
  @override
  State<RadarEventDetailPage> createState() => _RadarEventDetailPageState();
}

class _RadarEventDetailPageState extends State<RadarEventDetailPage> {
  RadarEvent? _event;
  String? _error, _readError;
  bool _loading = true;
  int _request = 0;
  late final int _epoch = widget.controller.epoch;
  RadarController get _c => widget.controller;
  Color get _canvas =>
      AdaptiveBackgroundScope.maybeOf(context)?.engine.usePlainCanvas == false
      ? const Color(0xFFF4F2EC)
      : adaptiveWhiteCanvas;
  bool get _current => mounted && _c.current(_epoch);
  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    final request = ++_request;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final result = await _c.api.detail(widget.eventId);
      if (!_current || request != _request) return;
      setState(() {
        _event = result;
        _loading = false;
      });
      // A rendered, successfully loaded detail is the read boundary.
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (_current && request == _request) _markRead();
      });
    } catch (error) {
      if (!_current || request != _request) return;
      if (error is RadarApiException && error.statusCode == 404) {
        _c.remove(widget.eventId);
      }
      setState(() {
        _error = '$error';
        _loading = false;
      });
    }
  }

  Future<void> _markRead() async {
    if (_event == null || _c.stateOf(_event!).isRead) return;
    if (_c.pending.contains(widget.eventId)) return;
    try {
      await _c.update(widget.eventId, isRead: true);
      if (_current) setState(() => _readError = null);
    } catch (_) {
      if (_current) setState(() => _readError = '已读状态未保存，请重试');
    }
  }

  Future<void> _save() async {
    final event = _event;
    if (event == null) return;
    try {
      await _c.update(event.id, isSaved: !_c.stateOf(event).isSaved);
      // A concurrent save may have held the per-event lock when read was attempted.
      if (_current) await _markRead();
    } catch (error) {
      if (mounted && _c.current(_epoch)) radarNotice(context, '$error');
    }
  }

  Future<void> _source(RadarSource source) async {
    final uri = Uri.tryParse(source.url);
    if (uri == null ||
        !['http', 'https'].contains(uri.scheme) ||
        uri.host.isEmpty) {
      radarNotice(context, '该来源链接暂不可打开');
      return;
    }
    try {
      if (!await launchUrl(
            uri,
            mode: LaunchMode.externalApplication,
            webOnlyWindowName: '_blank',
          ) &&
          mounted) {
        radarNotice(context, '无法打开来源链接，请稍后重试');
      }
    } catch (_) {
      if (mounted) radarNotice(context, '无法打开来源链接，请稍后重试');
    }
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: _c,
    builder: (context, _) => Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 430),
        child: Scaffold(
          backgroundColor: _canvas,
          appBar: AppBar(
            backgroundColor: _canvas,
            title: const Text('事件详情'),
            actions: [
              if (_event != null && _c.current(_epoch))
                IconButton(
                  tooltip: _c.stateOf(_event!).isSaved ? '取消收藏' : '收藏事件',
                  onPressed: _c.pending.contains(widget.eventId) ? null : _save,
                  icon: Icon(
                    _c.stateOf(_event!).isSaved
                        ? Icons.bookmark_rounded
                        : Icons.bookmark_border_rounded,
                  ),
                ),
            ],
          ),
          body: !_c.current(_epoch)
              ? const SizedBox.shrink()
              : _loading
              ? const Center(
                  child: CircularProgressIndicator(color: radarBrand),
                )
              : _error != null
              ? Padding(
                  padding: const EdgeInsets.all(24),
                  child: RadarMessage(message: _error!, onRetry: _load),
                )
              : _content(_event!),
        ),
      ),
    ),
  );
  Widget _content(RadarEvent event) => ListView(
    padding: const EdgeInsets.fromLTRB(20, 12, 20, 40),
    children: [
      Text(
        '${radarEventTypes[event.type] ?? '行业事件'} · ${radarTime(event.publishedAt)}',
        style: const TextStyle(fontSize: 12, color: radarMuted),
      ),
      const SizedBox(height: 14),
      SelectableText(
        event.title,
        style: const TextStyle(
          fontSize: 25,
          height: 1.5,
          fontWeight: FontWeight.w800,
          color: radarInk,
        ),
      ),
      const SizedBox(height: 18),
      SelectableText(
        event.summary,
        style: const TextStyle(fontSize: 15, height: 1.9, color: radarInk),
      ),
      if (_readError != null)
        RadarMessage(message: _readError!, onRetry: _markRead),
      _heading('来源与事实状态'),
      RadarPanel(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              radarSourceLabel(event.verification.sourceStatus),
              style: const TextStyle(
                fontWeight: FontWeight.w700,
                color: radarBrand,
              ),
            ),
            const SizedBox(height: 8),
            Text(
              radarAllegationLabel(event.verification.allegationStatus),
              style: const TextStyle(color: radarMuted),
            ),
            const SizedBox(height: 8),
            const Text(
              '来源核验不代表投诉属实或违法成立。',
              style: TextStyle(fontSize: 12, height: 1.6, color: radarMuted),
            ),
            for (final source in event.sources)
              Padding(
                padding: const EdgeInsets.only(top: 12),
                child: OutlinedButton(
                  onPressed: () => _source(source),
                  child: Padding(
                    padding: const EdgeInsets.symmetric(vertical: 10),
                    child: Row(
                      children: [
                        const Icon(Icons.open_in_new, size: 16),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                '${source.isPrimary ? '主要来源 · ' : ''}${source.name}',
                              ),
                              Text(
                                radarSourceLabel(source.verificationStatus),
                                style: const TextStyle(fontSize: 11),
                              ),
                            ],
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            if (event.sources.isEmpty)
              const Text('暂未提供来源链接', style: TextStyle(color: radarMuted)),
          ],
        ),
      ),
      _heading('与我的保单关联'),
      if (event.policies.isEmpty)
        const RadarPanel(
          child: Text(
            '暂无可展示的保单关联。是否有关联取决于合同证据及后台扫描进度。',
            style: TextStyle(height: 1.8, color: radarMuted),
          ),
        ),
      for (final policy in event.policies)
        Padding(
          padding: const EdgeInsets.only(bottom: 14),
          child: _policy(policy),
        ),
      _heading(switch (event.actionLevel) {
        'check' => '建议核对',
        'attention' => '建议关注',
        _ => '阅读建议',
      }),
      RadarPanel(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            for (final text in event.guidance)
              Padding(
                padding: const EdgeInsets.only(bottom: 10),
                child: Text(
                  text,
                  style: const TextStyle(
                    fontSize: 14,
                    height: 1.8,
                    color: radarInk,
                  ),
                ),
              ),
            for (final text in event.relevance.limitations)
              Padding(
                padding: const EdgeInsets.only(bottom: 8),
                child: Text(
                  text,
                  style: const TextStyle(
                    fontSize: 12,
                    height: 1.8,
                    color: radarMuted,
                  ),
                ),
              ),
            const Text(
              '合同条款关联不代表理赔结论、违法认定或风险概率。',
              style: TextStyle(fontSize: 12, height: 1.8, color: radarMuted),
            ),
          ],
        ),
      ),
    ],
  );
  Widget _heading(String text) => Padding(
    padding: const EdgeInsets.only(top: 28, bottom: 12),
    child: Text(
      text,
      style: const TextStyle(
        fontSize: 18,
        fontWeight: FontWeight.w700,
        color: radarInk,
      ),
    ),
  );
  Widget _policy(RadarPolicy policy) => RadarPanel(
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          widget.policyNames[policy.id]?.trim().isNotEmpty == true
              ? widget.policyNames[policy.id]!
              : '保单 ${policy.id}',
          style: const TextStyle(
            fontSize: 16,
            fontWeight: FontWeight.w700,
            color: radarInk,
          ),
        ),
        if (policy.topics.isNotEmpty)
          Padding(
            padding: const EdgeInsets.only(top: 10),
            child: Text(
              policy.topics.join(' · '),
              style: const TextStyle(fontSize: 12, color: radarBrand),
            ),
          ),
        if (policy.explanationStatus != 'available')
          const Padding(
            padding: EdgeInsets.only(top: 12),
            child: Text(
              '关联解释暂未生成，可先查看合同原文与匹配说明。',
              style: TextStyle(fontSize: 13, height: 1.7, color: radarMuted),
            ),
          ),
        if (policy.explanation?.isNotEmpty == true)
          Padding(
            padding: const EdgeInsets.only(top: 12),
            child: Text(
              policy.explanation!,
              style: const TextStyle(
                fontSize: 14,
                height: 1.8,
                color: radarInk,
              ),
            ),
          ),
        for (final clause in policy.clauses)
          Container(
            margin: const EdgeInsets.only(top: 16),
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: _canvas == adaptiveWhiteCanvas
                  ? const Color(0xFFECEEF3)
                  : const Color(0xFFF0EFE8),
              borderRadius: BorderRadius.circular(16),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  clause.sectionTitle ?? '合同条款',
                  style: const TextStyle(
                    fontWeight: FontWeight.w700,
                    color: radarInk,
                  ),
                ),
                const SizedBox(height: 8),
                SelectableText(
                  clause.excerpt,
                  style: const TextStyle(
                    fontSize: 13,
                    height: 1.9,
                    color: radarInk,
                  ),
                ),
                if (clause.matchReason?.isNotEmpty == true)
                  Padding(
                    padding: const EdgeInsets.only(top: 10),
                    child: Text(
                      '匹配说明：${clause.matchReason}',
                      style: const TextStyle(
                        fontSize: 12,
                        height: 1.8,
                        color: radarMuted,
                      ),
                    ),
                  ),
                if (clause.relevanceReason?.isNotEmpty == true)
                  Padding(
                    padding: const EdgeInsets.only(top: 8),
                    child: Text(
                      clause.relevanceReason!,
                      style: const TextStyle(
                        fontSize: 12,
                        height: 1.8,
                        color: radarMuted,
                      ),
                    ),
                  ),
                TextButton(
                  onPressed: () => Navigator.of(context).push<void>(
                    MaterialPageRoute(
                      builder: (_) => PolicyDocumentPage(
                        policyId: policy.id,
                        initialPage: clause.pageStart,
                        api: widget.policyApi,
                      ),
                    ),
                  ),
                  child: Text('${clause.pageLabel} · 查看合同原文'),
                ),
              ],
            ),
          ),
        for (final text in policy.limitations)
          Padding(
            padding: const EdgeInsets.only(top: 10),
            child: Text(
              text,
              style: const TextStyle(
                fontSize: 12,
                height: 1.8,
                color: radarMuted,
              ),
            ),
          ),
      ],
    ),
  );
}
