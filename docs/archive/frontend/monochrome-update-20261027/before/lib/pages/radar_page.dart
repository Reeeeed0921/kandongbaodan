import 'package:flutter/material.dart';
import '../background/adaptive_background.dart';
import '../controllers/radar_controller.dart';
import '../models/radar_models.dart';
import '../services/auth_session.dart';
import '../services/policy_api.dart';
import '../services/radar_api.dart';
import 'radar_event_detail_page.dart';

const radarInk = Color(0xFF20221F);
const radarMuted = Color(0xFF6B6D67);
const radarBrand = Color(0xFF3E617C);

class RadarPage extends StatefulWidget {
  const RadarPage({
    super.key,
    this.api,
    this.policyApi,
    this.session,
    this.bottomContentInset = 100,
    this.onPolicies,
  });
  final RadarApi? api;
  final PolicyApi? policyApi;
  final AuthSession? session;
  final double bottomContentInset;
  final VoidCallback? onPolicies;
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
                  const Expanded(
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
                      tooltip: '刷新雷达',
                      onPressed: c.loading || c.overviewLoading
                          ? null
                          : c.refresh,
                      icon: const Icon(Icons.refresh_rounded),
                      color: radarBrand,
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 24),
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
                          ? const Color(0x80C4CBD5)
                          : radarInk,
                      selectedForegroundColor:
                          (AdaptiveBackgroundScope.maybeOf(
                                context,
                              )?.engine.usePlainCanvas ??
                              true)
                          ? radarInk
                          : Colors.white,
                      foregroundColor: radarMuted,
                      side: const BorderSide(color: Color(0xFFCDD2DB)),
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
                      style: const TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w700,
                        color: radarInk,
                      ),
                    ),
                  ),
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
                            style: const TextStyle(
                              fontSize: 12,
                              color: radarMuted,
                            ),
                          ),
                          const Icon(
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
              if (c.loading)
                const LinearProgressIndicator(minHeight: 2, color: radarBrand),
              if (c.feedError != null)
                RadarMessage(
                  message: c.feedError!,
                  onRetry: () => c.loadFeed(),
                ),
              if (!c.loading && c.feedError == null && c.items.isEmpty)
                RadarPanel(
                  child: Column(
                    children: [
                      const Icon(
                        Icons.radar_rounded,
                        size: 42,
                        color: radarBrand,
                      ),
                      const SizedBox(height: 16),
                      Text(
                        c.tab == 'mine' ? '暂无可展示的关联事件' : '暂无已发布的行业动态',
                        style: const TextStyle(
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
                        style: const TextStyle(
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
                const Padding(
                  padding: EdgeInsets.all(16),
                  child: Text(
                    '已展示当前列表全部内容',
                    textAlign: TextAlign.center,
                    style: TextStyle(fontSize: 12, color: radarMuted),
                  ),
                ),
            ],
          ),
        );
      },
    ),
  );

  Widget _overview(RadarController c) {
    final overview = c.overview;
    final status = switch (overview?.status) {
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
              const Icon(Icons.radar, size: 20, color: radarBrand),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  overview == null ? '雷达概览' : status,
                  style: const TextStyle(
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
                  '监测保单',
                ),
              ),
              Expanded(
                child: _metric(
                  overview == null ? '—' : '${overview.unreadCount}',
                  '未读关联',
                ),
              ),
            ],
          ),
          const SizedBox(height: 20),
          Text(
            overview == null
                ? '等待获取扫描信息'
                : '上次完整扫描\n${radarTime(overview.lastScannedAt)}',
            style: const TextStyle(
              fontSize: 12,
              height: 1.8,
              color: radarMuted,
            ),
          ),
          if (overview?.policyCount == 0) ...[
            const SizedBox(height: 12),
            const Text(
              '暂无已就绪的监测保单，完成上传和解析后可参与关联。',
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
            const Padding(
              padding: EdgeInsets.only(top: 10),
              child: Text(
                '已有有效结果仍可查看，可稍后刷新。',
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
        style: const TextStyle(
          fontSize: 34,
          height: 1.1,
          fontWeight: FontWeight.w800,
          color: radarInk,
        ),
      ),
      const SizedBox(height: 7),
      Text(label, style: const TextStyle(fontSize: 12, color: radarMuted)),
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
                          style: const TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            color: radarBrand,
                          ),
                        ),
                      ),
                      if (!state.isRead)
                        const Text(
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
                    style: const TextStyle(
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
                    style: const TextStyle(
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
                        style: const TextStyle(fontSize: 12, color: radarBrand),
                      ),
                    ),
                  const SizedBox(height: 14),
                  Text(
                    radarTime(event.publishedAt),
                    style: const TextStyle(fontSize: 11, color: radarMuted),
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
        Text(message, style: const TextStyle(fontSize: 13, color: radarMuted)),
        TextButton(onPressed: onRetry, child: const Text('重试')),
      ],
    ),
  );
}

void radarNotice(BuildContext context, String message) => ScaffoldMessenger.of(
  context,
).showSnackBar(SnackBar(content: Text(message)));
