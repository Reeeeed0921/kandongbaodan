import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';
import '../config/app_appearance.dart';
import '../models/radar_models.dart';
import '../services/auth_session.dart';
import '../services/policy_api.dart';
import '../services/radar_api.dart';
import 'policy_document_page.dart';

/// Shows this policy's related events and their contract evidence.
class RadarPolicyPage extends StatefulWidget {
  const RadarPolicyPage({
    super.key,
    required this.policyId,
    required this.api,
    this.policyApi,
    this.session,
  });
  final String policyId;
  final RadarApi api;
  final PolicyApi? policyApi;
  final AuthSession? session;
  @override
  State<RadarPolicyPage> createState() => _RadarPolicyPageState();
}

class _RadarPolicyPageState extends State<RadarPolicyPage> {
  late final _session = widget.session ?? AuthSession.instance;
  late final PolicyApi _policyApi = widget.policyApi ?? PolicyApi.instance;
  late Object? _identity;
  String? _sessionToken, _eventType, _error;
  RadarPolicyDetail? _detail;
  int _version = 0;
  bool _loading = true;
  bool _matching = false;

  @override
  void initState() {
    super.initState();
    _identity = widget.api.payments.sessionIdentity;
    _sessionToken = _session.accessToken;
    _session.addListener(_sessionChanged);
    _load();
  }

  void _sessionChanged() {
    if (_sessionToken == _session.accessToken) return;
    _sessionToken = _session.accessToken;
    _clearPrivate();
  }

  void _clearPrivate() {
    if (!mounted) return;
    _version++;
    setState(() {
      _detail = null;
      _loading = false;
      _matching = false;
      _error = '登录状态已变化，请返回保单列表';
    });
  }

  bool _current(int version) {
    if (!mounted || version != _version) return false;
    if (_identity == widget.api.payments.sessionIdentity) return true;
    _clearPrivate();
    return false;
  }

  Future<void> _load() async {
    final version = ++_version;
    if (!_current(version)) return;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final detail = await widget.api.policy(
        widget.policyId,
        eventType: _eventType,
      );
      if (!_current(version)) return;
      setState(() => _detail = detail);
    } catch (error) {
      if (_current(version)) setState(() => _error = '$error');
    } finally {
      if (_current(version)) setState(() => _loading = false);
    }
  }

  void _document(int page) {
    if (!_current(_version)) return;
    Navigator.push(
      context,
      MaterialPageRoute<void>(
        builder: (_) => PolicyDocumentPage(
          policyId: widget.policyId,
          api: _policyApi,
          initialPage: page,
        ),
      ),
    );
  }

  Future<void> _matchExisting() async {
    if (_matching || _loading || !_current(_version)) return;
    final version = _version;
    setState(() => _matching = true);
    try {
      await widget.api.matchDiscoveredPolicies();
      if (!_current(version)) return;
      setState(() => _matching = false);
      await _load();
    } catch (error) {
      if (_current(version)) {
        setState(() {
          _matching = false;
          _error = '$error';
        });
      }
    }
  }

  Future<void> _source(RadarPrivateEvent event) async {
    if (!_current(_version)) return;
    final uri = Uri.tryParse(event.url);
    if (uri == null || !{'https', 'http'}.contains(uri.scheme)) return;
    await launchUrl(uri, mode: LaunchMode.externalApplication);
  }

  Widget _privateEvent(RadarPrivateEvent event) => _panel(
    ExpansionTile(
      tilePadding: EdgeInsets.zero,
      childrenPadding: const EdgeInsets.only(bottom: 12),
      title: Text(
        event.title,
        style: const TextStyle(fontWeight: FontWeight.w600),
      ),
      subtitle: Text(
        '联网发现 · 来源未核实\n${event.publishedOn ?? '日期未提供'} · ${event.dateBasis}',
      ),
      children: [
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(event.matchReason, style: const TextStyle(height: 1.6)),
            const SizedBox(height: 12),
            Text(
              '资讯原文依据',
              style: TextStyle(color: AppPalette.of(context).muted),
            ),
            SelectableText(event.quote, style: const TextStyle(height: 1.7)),
            TextButton(
              onPressed: () => _source(event),
              child: Text('查看资讯来源 · ${event.siteName}'),
            ),
            for (final clause in event.clauses) ...[
              const Divider(height: 26),
              const Text(
                '关联合同条款',
                style: TextStyle(fontWeight: FontWeight.w600),
              ),
              const SizedBox(height: 8),
              SelectableText(
                clause.excerpt,
                style: const TextStyle(height: 1.7),
              ),
              TextButton.icon(
                onPressed: () => _document(clause.pageStart),
                icon: const Icon(Icons.menu_book_outlined, size: 17),
                label: Text('查看原文 · ${clause.pageLabel}'),
              ),
            ],
            Text(
              '条款对应仅供核对，不代表理赔结果或风险结论。',
              style: TextStyle(
                color: AppPalette.of(context).muted,
                height: 1.6,
              ),
            ),
          ],
        ),
      ],
    ),
  );

  @override
  void dispose() {
    _version++;
    _session.removeListener(_sessionChanged);
    super.dispose();
  }

  Widget _panel(Widget child) => Container(
    width: double.infinity,
    padding: const EdgeInsets.all(18),
    margin: const EdgeInsets.only(top: 16),
    decoration: BoxDecoration(
      color: AppPalette.of(context).surface,
      borderRadius: BorderRadius.circular(22),
      border: Border.all(color: AppPalette.of(context).stroke),
    ),
    child: Material(type: MaterialType.transparency, child: child),
  );

  Widget _event(RadarEvent event) {
    final matches = event.policies.where(
      (policy) => policy.id == widget.policyId,
    );
    return _panel(
      ExpansionTile(
        tilePadding: EdgeInsets.zero,
        childrenPadding: const EdgeInsets.only(bottom: 12),
        title: Text(
          event.title,
          style: const TextStyle(fontWeight: FontWeight.w600),
        ),
        subtitle: Text(
          '${radarEventTypes[event.type] ?? '保险动态'} · ${radarTime(event.publishedAt)}',
        ),
        children: [
          Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(event.summary, style: const TextStyle(height: 1.7)),
              const SizedBox(height: 12),
              Text(
                '${radarSourceLabel(event.verification.sourceStatus)} · ${radarInformationBasisLabel(event.verification.informationBasis)}',
                style: TextStyle(
                  fontSize: 12,
                  color: AppPalette.of(context).muted,
                ),
              ),
              for (final match in matches) ...[
                const SizedBox(height: 12),
                Text(radarRelevanceLabel(match.level)),
                if (match.explanation?.isNotEmpty == true)
                  Text(match.explanation!, style: const TextStyle(height: 1.6)),
                for (final clause in match.clauses) ...[
                  const Divider(height: 26),
                  Text(
                    clause.sectionTitle ?? '关联合同条款',
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
                  const SizedBox(height: 8),
                  SelectableText(
                    clause.excerpt,
                    style: const TextStyle(height: 1.7),
                  ),
                  TextButton.icon(
                    onPressed: () => _document(clause.pageStart),
                    icon: const Icon(Icons.menu_book_outlined, size: 17),
                    label: Text('查看原文 · ${clause.pageLabel}'),
                  ),
                ],
              ],
            ],
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context), detail = _detail;
    final policy = detail?.policy;
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 430),
        child: Scaffold(
          backgroundColor: p.canvas,
          appBar: AppBar(
            title: const Text('保单关联动态'),
            backgroundColor: p.canvas,
            actions: [
              IconButton(
                tooltip: '刷新关联动态',
                onPressed: _loading || _matching ? null : _load,
                icon: const Icon(Icons.refresh),
              ),
            ],
          ),
          body: ListView(
            padding: const EdgeInsets.fromLTRB(20, 12, 20, 32),
            children: [
              if (_loading) const LinearProgressIndicator(),
              if (_error != null)
                _panel(
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(_error!, style: const TextStyle(height: 1.6)),
                      TextButton(
                        onPressed: _loading ? null : _load,
                        child: const Text('重新读取关联动态'),
                      ),
                    ],
                  ),
                ),
              if (detail != null && policy != null) ...[
                const SizedBox(height: 14),
                Text(
                  policy.displayName,
                  key: ValueKey('radar-policy-title-${policy.id}'),
                  style: const TextStyle(
                    fontSize: 25,
                    fontWeight: FontWeight.w700,
                    height: 1.4,
                  ),
                ),
                const SizedBox(height: 24),
                Row(
                  children: [
                    const Expanded(
                      child: Text(
                        '这份保单的关联动态',
                        style: TextStyle(
                          fontSize: 19,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                    PopupMenuButton<String>(
                      tooltip: '筛选这份保单的关联动态',
                      initialValue: _eventType ?? 'all',
                      onSelected: (type) {
                        setState(
                          () => _eventType = type == 'all' ? null : type,
                        );
                        _load();
                      },
                      itemBuilder: (_) => [
                        const PopupMenuItem(value: 'all', child: Text('全部类型')),
                        for (final type in radarEventTypes.entries)
                          PopupMenuItem(
                            value: type.key,
                            child: Text(type.value),
                          ),
                      ],
                    ),
                  ],
                ),
                Text(
                  policy.discoveryCheck.label,
                  style: TextStyle(color: p.muted, height: 1.6),
                ),
                Align(
                  alignment: Alignment.centerLeft,
                  child: TextButton(
                    onPressed: _matching || _loading ? null : _matchExisting,
                    child: Text(_matching ? '正在比对…' : '比对已有资讯'),
                  ),
                ),
                if (!_loading &&
                    detail.events.isEmpty &&
                    detail.discoveryEvents.isEmpty)
                  const Padding(
                    padding: EdgeInsets.symmetric(vertical: 16),
                    child: Text('暂无关联动态'),
                  ),
                if (!_loading)
                  for (final event in detail.events) _event(event),
                if (!_loading)
                  for (final event in detail.discoveryEvents)
                    _privateEvent(event),
              ],
            ],
          ),
        ),
      ),
    );
  }
}
