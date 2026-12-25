import 'package:flutter/material.dart';
import '../config/app_appearance.dart';
import '../background/adaptive_background.dart';
import '../controllers/radar_controller.dart';
import '../models/radar_models.dart';
import '../services/auth_session.dart';
import '../services/policy_api.dart';
import '../services/radar_api.dart';
import 'radar_event_detail_page.dart';
import 'radar_discovery_page.dart';
import 'radar_policy_page.dart';

Color get radarInk => AppPalette.current.ink;
Color get radarMuted => AppPalette.current.muted;
Color get radarBrand => AppPalette.current.ink;

class RadarPage extends StatefulWidget {
  const RadarPage({
    super.key,
    this.api,
    this.policyApi,
    this.session,
    this.bottomContentInset = 100,
    this.onPolicies,
    this.onUpload,
  });
  final RadarApi? api;
  final PolicyApi? policyApi;
  final AuthSession? session;
  final double bottomContentInset;
  final VoidCallback? onPolicies;
  final VoidCallback? onUpload;
  @override
  State<RadarPage> createState() => _RadarPageState();
}

class _RadarPageState extends State<RadarPage> with WidgetsBindingObserver {
  late final _session = widget.session ?? AuthSession.instance;
  late final _api =
      widget.api ??
      RadarApi(
        accessToken: () => _session.accessToken,
        onUnauthorized: _session.invalidateIfCurrent,
      );
  late final _controller = RadarController(_api);
  final Map<String, String> _policyNames = {};
  String? _token;
  bool _matching = false;
  @override
  void initState() {
    super.initState();
    _token = _session.accessToken;
    _session.addListener(_sessionChanged);
    WidgetsBinding.instance.addObserver(this);
    _controller.refresh();
    _loadNames();
  }

  Future<void> _loadNames() async {
    final epoch = _controller.epoch;
    try {
      final policies = await (widget.policyApi ?? PolicyApi.instance)
          .listPolicies();
      if (!mounted || !_controller.current(epoch)) return;
      setState(() {
        _policyNames.addAll({
          for (final p in policies) p.policyId: p.originalFilename,
        });
      });
    } catch (_) {
      /* Names are optional; evidence stays accessible by policy id. */
    }
  }

  void _sessionChanged() {
    if (_token == _session.accessToken) return;
    _token = _session.accessToken;
    _matching = false;
    _controller.clear();
    _policyNames.clear();
    // Keep the navigator even if the auth gate disposes this page first.
    final navigator = Navigator.of(context);
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (navigator.mounted) navigator.popUntil((route) => route.isFirst);
      if (!mounted) return;
      if (_session.isAuthenticated) {
        _controller.refresh();
        _loadNames();
      }
    });
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _controller.setActive(state == AppLifecycleState.resumed);
  }

  @override
  void dispose() {
    _session.removeListener(_sessionChanged);
    WidgetsBinding.instance.removeObserver(this);
    _controller.dispose();
    if (widget.api == null) _api.close();
    super.dispose();
  }

  Future<void> _save(RadarEvent event) async {
    try {
      await _controller.update(
        event.id,
        isSaved: !_controller.stateOf(event).isSaved,
      );
    } catch (error) {
      if (mounted) radarNotice(context, '$error');
    }
  }

  Future<void> _matchExisting() async {
    if (_matching) return;
    final epoch = _controller.epoch, session = _api.payments.sessionIdentity;
    setState(() => _matching = true);
    try {
      await _api.matchDiscoveredPolicies();
      if (!mounted ||
          !_controller.current(epoch) ||
          session != _api.payments.sessionIdentity) {
        return;
      }
      await _controller.refresh();
    } catch (error) {
      if (mounted &&
          _controller.current(epoch) &&
          session == _api.payments.sessionIdentity) {
        radarNotice(context, '$error');
      }
    } finally {
      if (mounted &&
          _controller.current(epoch) &&
          session == _api.payments.sessionIdentity) {
        setState(() => _matching = false);
      }
    }
  }

  Future<void> _openDiscovery() async {
    final epoch = _controller.epoch;
    final session = _api.payments.sessionIdentity;
    await Navigator.of(context).push<void>(
      MaterialPageRoute<void>(
        settings: const RouteSettings(name: '/radar/discovery'),
        builder: (_) => RadarDiscoveryPage(api: _api),
      ),
    );
    if (!mounted ||
        !_controller.current(epoch) ||
        session != _api.payments.sessionIdentity) {
      return;
    }
    await _controller.refresh();
  }

  Future<void> _openPolicy(RadarPolicyCard policy) async {
    _policyNames[policy.id] = policy.displayName;
    await Navigator.push(
      context,
      MaterialPageRoute<void>(
        settings: RouteSettings(name: '/radar/policies/${policy.id}'),
        builder: (_) => RadarPolicyPage(
          policyId: policy.id,
          api: _api,
          policyApi: widget.policyApi,
          session: _session,
        ),
      ),
    );
    if (mounted) _controller.loadPolicies();
  }

  Future<void> _open(RadarEvent event) async {
    final scope = AdaptiveBackgroundScope.maybeOf(context);
    await Navigator.of(context).push<void>(
      MaterialPageRoute(
        settings: RouteSettings(name: '/radar/events/${event.id}'),
        builder: (_) {
          final detail = RadarEventDetailPage(
            eventId: event.id,
            controller: _controller,
            policyNames: _policyNames,
            policyApi: widget.policyApi,
          );
          return scope == null
              ? detail
              : AdaptiveBackgroundScope(
                  engine: scope.engine,
                  parameters: scope.parameters,
                  child: detail,
                );
        },
      ),
    );
  }

  @override
  Widget build(BuildContext context) => SafeArea(
    bottom: false,
    child: ListenableBuilder(
      listenable: _controller,
      builder: (context, _) {
        final c = _controller;
        return RefreshIndicator(
          onRefresh: c.refresh,
          child: ListView(
            physics: const AlwaysScrollableScrollPhysics(),
            padding: EdgeInsets.fromLTRB(
              20,
              20,
              20,
              widget.bottomContentInset + 24,
            ),
            children: [
              Row(
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '保障雷达',
                          style: TextStyle(
                            fontSize: 28,
                            fontWeight: FontWeight.w800,
                            color: radarInk,
                          ),
                        ),
                        SizedBox(height: 5),
                        Text(
                          '从行业动态，读懂与你有关的条款',
                          style: TextStyle(fontSize: 12, color: radarMuted),
                        ),
                      ],
                    ),
                  ),
                  AdaptiveContentGlass(
                    lightGlass: true,
                    radius: 24,
                    padding: EdgeInsets.zero,
                    child: IconButton(
                      tooltip: '刷新已有结果',
                      onPressed:
                          c.loading || c.overviewLoading || c.policiesLoading
                          ? null
                          : c.refresh,
                      icon: const Icon(Icons.refresh_rounded),
                      color: radarBrand,
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 24),
              AdaptiveContentGlass(
                lightGlass: true,
                radius: 22,
                padding: EdgeInsets.zero,
                child: Material(
                  type: MaterialType.transparency,
                  borderRadius: BorderRadius.circular(22),
                  clipBehavior: Clip.antiAlias,
                  child: ListTile(
                    leading: Icon(Icons.travel_explore, color: radarInk),
                    title: const Text(
                      '联网发现',
                      style: TextStyle(fontWeight: FontWeight.w700),
                    ),
                    subtitle: const Text('搜索保险动态，查看来源与原文依据'),
                    trailing: const Icon(Icons.chevron_right),
                    onTap: _openDiscovery,
                  ),
                ),
              ),
              Align(
                alignment: Alignment.centerRight,
                child: TextButton.icon(
                  onPressed: _matching ? null : _matchExisting,
                  icon: const Icon(Icons.compare_arrows, size: 18),
                  label: Text(_matching ? '正在比对…' : '比对已有资讯'),
                ),
              ),
              const SizedBox(height: 8),
              _overview(c),
              const SizedBox(height: 24),
              SizedBox(
                width: double.infinity,
                child: AdaptiveContentGlass(
                  lightGlass: true,
                  radius: 28,
                  padding: EdgeInsets.zero,
                  child: SegmentedButton<String>(
                    segments: const [
                      ButtonSegment(value: 'mine', label: Text('与我相关')),
                      ButtonSegment(value: 'industry', label: Text('行业动态')),
                    ],
                    selected: {c.tab},
                    showSelectedIcon: false,
                    onSelectionChanged: (value) =>
                        c.select(value.first, c.eventType),
                    style: SegmentedButton.styleFrom(
                      selectedBackgroundColor:
                          (AdaptiveBackgroundScope.maybeOf(
                                context,
                              )?.engine.usePlainCanvas ??
                              true)
                          ? AppPalette.of(context).soft
                          : radarInk,
                      selectedForegroundColor:
                          (AdaptiveBackgroundScope.maybeOf(
                                context,
                              )?.engine.usePlainCanvas ??
                              true)
                          ? radarInk
                          : Colors.white,
                      foregroundColor: radarMuted,
                      side: BorderSide(color: AppPalette.of(context).stroke),
                    ),
                  ),
                ),
              ),
              const SizedBox(height: 16),
              Row(
                children: [
                  Expanded(
                    child: Text(
                      c.tab == 'mine' ? '与你的合同有关' : '已审核发布的资讯',
                      style: TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w700,
                        color: radarInk,
                      ),
                    ),
                  ),
                  if (c.tab == 'industry')
                    PopupMenuButton<String>(
                      tooltip: '筛选事件类型',
                      initialValue: c.eventType ?? 'all',
                      onSelected: (v) => c.select(c.tab, v == 'all' ? null : v),
                      itemBuilder: (_) => [
                        const PopupMenuItem(value: 'all', child: Text('全部类型')),
                        for (final e in radarEventTypes.entries)
                          PopupMenuItem(value: e.key, child: Text(e.value)),
                      ],
                      child: Padding(
                        padding: const EdgeInsets.symmetric(vertical: 12),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(
                              radarEventTypes[c.eventType] ?? '全部类型',
                              style: TextStyle(fontSize: 12, color: radarMuted),
                            ),
                            Icon(
                              Icons.expand_more,
                              size: 18,
                              color: radarMuted,
                            ),
                          ],
                        ),
                      ),
                    ),
                ],
              ),
              if (c.tab == 'mine') ...[
                if (c.policiesLoading)
                  LinearProgressIndicator(minHeight: 2, color: radarBrand),
                if (c.policiesError != null)
                  RadarMessage(
                    message: c.policiesError!,
                    onRetry: c.loadPolicies,
                  ),
                if (!c.policiesLoading &&
                    c.policiesError == null &&
                    c.policies.isEmpty)
                  RadarPanel(
                    child: Column(
                      children: [
                        Icon(
                          Icons.description_outlined,
                          size: 38,
                          color: radarInk,
                        ),
                        const SizedBox(height: 14),
                        const Text(
                          '还没有保单',
                          style: TextStyle(
                            fontSize: 18,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                        const SizedBox(height: 10),
                        Text(
                          '上传保单后，每份合同都会显示在这里。',
                          style: TextStyle(color: radarMuted, height: 1.6),
                        ),
                        TextButton(
                          onPressed: widget.onUpload ?? widget.onPolicies,
                          child: const Text('上传保单'),
                        ),
                      ],
                    ),
                  ),
                for (final policy in c.policies) _policyCard(policy),
              ] else ...[
                if (c.loading)
                  LinearProgressIndicator(minHeight: 2, color: radarBrand),
                if (c.feedError != null)
                  RadarMessage(
                    message: c.feedError!,
                    onRetry: () => c.loadFeed(),
                  ),
                if (!c.loading && c.feedError == null && c.items.isEmpty)
                  RadarPanel(
                    child: Column(
                      children: [
                        Icon(Icons.radar_rounded, size: 42, color: radarBrand),
                        const SizedBox(height: 16),
                        Text(
                          c.tab == 'mine' ? '暂无可展示的关联事件' : '暂无已发布的行业动态',
                          style: TextStyle(
                            fontSize: 17,
                            fontWeight: FontWeight.w700,
                            color: radarInk,
                          ),
                        ),
                        const SizedBox(height: 10),
                        Text(
                          c.tab == 'mine'
                              ? '关联结果取决于已发布事件、合同证据及后台扫描进度。你也可以先看看行业动态。'
                              : '新的事件经审核发布后，会出现在这里。',
                          textAlign: TextAlign.center,
                          style: TextStyle(
                            fontSize: 13,
                            height: 1.7,
                            color: radarMuted,
                          ),
                        ),
                        if (c.tab == 'mine')
                          TextButton(
                            onPressed: () => c.select('industry', c.eventType),
                            child: const Text('看看行业动态'),
                          ),
                      ],
                    ),
                  ),
                for (final event in c.items) _card(event, c),
                if (c.nextCursor != null)
                  Center(
                    child: TextButton(
                      onPressed: c.loadingMore || c.loading
                          ? null
                          : () => c.loadFeed(more: true),
                      child: Text(c.loadingMore ? '正在加载…' : '加载更多'),
                    ),
                  ),
                if (c.items.isNotEmpty && c.nextCursor == null && !c.loading)
                  Padding(
                    padding: EdgeInsets.all(16),
                    child: Text(
                      '已展示当前列表全部内容',
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 12, color: radarMuted),
                    ),
                  ),
              ],
            ],
          ),
        );
      },
    ),
  );

  Widget _policyCard(RadarPolicyCard policy) => Padding(
    padding: const EdgeInsets.only(top: 12),
    child: AdaptiveContentGlass(
      lightGlass: true,
      radius: 24,
      padding: EdgeInsets.zero,
      child: Material(
        type: MaterialType.transparency,
        borderRadius: BorderRadius.circular(24),
        child: InkWell(
          key: ValueKey('radar-policy-card-${policy.id}'),
          borderRadius: BorderRadius.circular(24),
          onTap: () => _openPolicy(policy),
          child: Padding(
            padding: const EdgeInsets.all(18),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        policy.displayName,
                        style: TextStyle(
                          fontSize: 19,
                          fontWeight: FontWeight.w700,
                          color: radarInk,
                          height: 1.4,
                        ),
                      ),
                    ),
                    Icon(Icons.chevron_right, color: radarMuted),
                  ],
                ),
                if (policy.insuredPerson != null) ...[
                  const SizedBox(height: 10),
                  Text(
                    policy.insuredPerson!.label,
                    style: TextStyle(fontSize: 13, color: radarMuted),
                  ),
                ],
                const SizedBox(height: 8),
                Text(
                  '关联动态 ${policy.relatedEventCount} 条',
                  style: TextStyle(fontSize: 12, color: radarMuted),
                ),
                const SizedBox(height: 12),
                if (policy.relatedEventCount == 0) ...[
                  Text(
                    policy.discoveryCheck.label,
                    style: TextStyle(
                      fontSize: 12,
                      color: radarMuted,
                      height: 1.6,
                    ),
                  ),
                  const SizedBox(height: 8),
                ],
                Text(
                  '查看关联动态 ›',
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                    color: radarInk,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    ),
  );

  Widget _overview(RadarController c) {
    final overview = c.overview;
    final checks = c.policies.map((policy) => policy.discoveryCheck).toList();
    final hasLocal = checks.any(
      (check) =>
          check.checkedCount > 0 ||
          check.failedCount > 0 ||
          check.status == 'processing',
    );
    final localDates =
        checks
            .map((check) => check.lastCheckedAt)
            .whereType<DateTime>()
            .toList()
          ..sort();
    final status = hasLocal
        ? checks.any((check) => check.status == 'processing')
              ? '正在比对已发现资讯'
              : checks.any((check) => check.failedCount > 0)
              ? '部分资讯比对尚未完成'
              : '已完成资讯条款比对'
        : switch (overview?.status) {
            'never_scanned' => '暂无扫描记录',
            'running' => '后台扫描中',
            'completed' => '最近一轮扫描已完成',
            'partial_failed' => '部分内容处理失败',
            'failed' => '最近一轮扫描未成功完成',
            _ => '扫描状态待确认',
          };
    return RadarPanel(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Icon(Icons.radar, size: 20, color: radarBrand),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  overview == null ? '雷达概览' : status,
                  style: TextStyle(
                    fontWeight: FontWeight.w700,
                    color: radarInk,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 22),
          Row(
            children: [
              Expanded(
                child: _metric(
                  overview == null ? '—' : '${overview.policyCount}',
                  hasLocal ? '可比对保单' : '可扫描保单',
                ),
              ),
              Expanded(
                child: _metric(
                  hasLocal
                      ? '${c.policies.fold<int>(0, (total, policy) => total + policy.relatedEventCount)}'
                      : overview == null
                      ? '—'
                      : '${overview.unreadCount}',
                  hasLocal ? '条款关联' : '未读关联',
                ),
              ),
            ],
          ),
          const SizedBox(height: 20),
          Text(
            hasLocal ? '仅展示有合同条款依据的关联；未核实资讯会保留来源标记。' : '搜索完成后会比对保单条款，也可比对已有资讯。',
            style: TextStyle(fontSize: 12, height: 1.8, color: radarMuted),
          ),
          const SizedBox(height: 8),
          Text(
            hasLocal && localDates.isNotEmpty
                ? '最近条款比对\n${radarTime(localDates.last)}'
                : overview == null
                ? '等待获取扫描信息'
                : '上次完整扫描\n${radarTime(overview.lastScannedAt)}',
            style: TextStyle(fontSize: 12, height: 1.8, color: radarMuted),
          ),
          if (overview?.policyCount == 0) ...[
            const SizedBox(height: 12),
            Text(
              '暂无已就绪的保单，完成上传和解析后可参与雷达扫描。',
              style: TextStyle(fontSize: 13, height: 1.6, color: radarMuted),
            ),
            if (widget.onPolicies != null)
              TextButton(
                onPressed: widget.onPolicies,
                child: const Text('查看我的保单'),
              ),
          ],
          if (overview?.status == 'partial_failed' ||
              overview?.status == 'failed')
            Padding(
              padding: EdgeInsets.only(top: 10),
              child: Text(
                '已有有效结果仍可查看，未完成的部分需后台重新处理。',
                style: TextStyle(fontSize: 12, color: radarMuted),
              ),
            ),
          if (c.overviewError != null)
            RadarMessage(message: c.overviewError!, onRetry: c.loadOverview),
        ],
      ),
    );
  }

  Widget _metric(String value, String label) => Column(
    crossAxisAlignment: CrossAxisAlignment.start,
    children: [
      Text(
        value,
        style: TextStyle(
          fontSize: 34,
          height: 1.1,
          fontWeight: FontWeight.w800,
          color: radarInk,
        ),
      ),
      const SizedBox(height: 7),
      Text(label, style: TextStyle(fontSize: 12, color: radarMuted)),
    ],
  );
  Widget _card(RadarEvent event, RadarController c) {
    final state = c.stateOf(event);
    return Padding(
      padding: const EdgeInsets.only(top: 12),
      child: AdaptiveContentGlass(
        lightGlass: true,
        radius: 24,
        padding: EdgeInsets.zero,
        child: Material(
          color: Colors.transparent,
          borderRadius: BorderRadius.circular(24),
          child: InkWell(
            borderRadius: BorderRadius.circular(24),
            onTap: () => _open(event),
            child: Padding(
              padding: const EdgeInsets.all(18),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          radarEventTypes[event.type] ?? '行业事件',
                          style: TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            color: radarBrand,
                          ),
                        ),
                      ),
                      if (!state.isRead)
                        Text(
                          '未读',
                          style: TextStyle(fontSize: 11, color: radarBrand),
                        ),
                      IconButton(
                        tooltip: state.isSaved ? '取消收藏' : '收藏事件',
                        onPressed: c.pending.contains(event.id)
                            ? null
                            : () => _save(event),
                        icon: Icon(
                          state.isSaved
                              ? Icons.bookmark_rounded
                              : Icons.bookmark_border_rounded,
                          size: 21,
                        ),
                        color: radarBrand,
                      ),
                    ],
                  ),
                  Text(
                    event.title,
                    style: TextStyle(
                      fontSize: 18,
                      height: 1.5,
                      fontWeight: FontWeight.w700,
                      color: radarInk,
                    ),
                  ),
                  const SizedBox(height: 9),
                  Text(
                    event.summary,
                    maxLines: 3,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 13,
                      height: 1.8,
                      color: radarMuted,
                    ),
                  ),
                  if (c.tab == 'mine' && event.policies.isNotEmpty)
                    Padding(
                      padding: const EdgeInsets.only(top: 12),
                      child: Text(
                        '关联 ${event.policies.length} 份保单 · 有合同条款可核对',
                        style: TextStyle(fontSize: 12, color: radarBrand),
                      ),
                    ),
                  const SizedBox(height: 14),
                  Text(
                    radarTime(event.publishedAt),
                    style: TextStyle(fontSize: 11, color: radarMuted),
                  ),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}

class RadarPanel extends StatelessWidget {
  const RadarPanel({super.key, required this.child});
  final Widget child;
  @override
  Widget build(BuildContext context) => SizedBox(
    width: double.infinity,
    child: AdaptiveContentGlass(
      lightGlass: true,
      radius: 24,
      padding: const EdgeInsets.all(20),
      child: child,
    ),
  );
}

class RadarMessage extends StatelessWidget {
  const RadarMessage({super.key, required this.message, required this.onRetry});
  final String message;
  final VoidCallback onRetry;
  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 12),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(message, style: TextStyle(fontSize: 13, color: radarMuted)),
        TextButton(onPressed: onRetry, child: const Text('重试')),
      ],
    ),
  );
}

void radarNotice(BuildContext context, String message) => ScaffoldMessenger.of(
  context,
).showSnackBar(SnackBar(content: Text(message)));
