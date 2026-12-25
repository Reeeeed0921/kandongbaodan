import 'package:flutter/material.dart';
import '../config/app_appearance.dart';

import '../models/policy_models.dart';
import '../services/auth_session.dart';
import '../services/policy_api.dart';
import '../services/radar_api.dart';
import '../widgets/policy_insured_person.dart';
import 'radar_page.dart';
import 'radar_favorites_page.dart';
import 'analysis_progress_page.dart';
import 'policy_overview_page.dart';
import 'login_page.dart';

class MyReportsPage extends StatefulWidget {
  const MyReportsPage({
    super.key,
    this.embedded = false,
    this.bottomContentInset = 0,
    this.api,
    this.session,
    this.onAnalyze,
    this.onRadar,
    this.radarApi,
  });

  final bool embedded;
  final double bottomContentInset;
  final PolicyApi? api;
  final AuthSession? session;
  final VoidCallback? onAnalyze;
  final VoidCallback? onRadar;
  final RadarApi? radarApi;

  @override
  State<MyReportsPage> createState() => _MyReportsPageState();
}

// Local adapter for today's policy list. A future GET /api/v1/me/dashboard can
// populate profile, summary counts, recent_policies and radar here.
// Missing policy metadata stays null rather than being guessed from filenames.
class _MyDashboardVm {
  const _MyDashboardVm({
    required this.profileName,
    required this.policyCount,
    required this.savedCount,
    required this.recentPolicies,
  });

  final String? profileName;
  final int policyCount;
  final int? savedCount;
  final List<_RecentPolicyVm> recentPolicies;

  factory _MyDashboardVm.fromPolicies(
    List<PolicyRecord> policies, {
    String? profileName,
  }) {
    final recent = [...policies]
      ..sort((a, b) {
        final left = a.uploadedAt;
        final right = b.uploadedAt;
        if (left == null && right == null) return 0;
        if (left == null) return 1;
        if (right == null) return -1;
        return right.compareTo(left);
      });
    return _MyDashboardVm(
      profileName: profileName,
      policyCount: policies.length,
      savedCount: null,
      recentPolicies: recent.map(_RecentPolicyVm.fromRecord).toList(),
    );
  }
}

class _RecentPolicyVm {
  const _RecentPolicyVm({
    required this.record,
    required this.displayName,
    required this.basicInfoLabel,
    required this.analysisStatus,
    required this.waitingPeriod,
    required this.coolingOffPeriod,
  });

  final PolicyRecord record;
  final String displayName;
  final String basicInfoLabel;
  final String analysisStatus;
  final String? waitingPeriod;
  final String? coolingOffPeriod;

  factory _RecentPolicyVm.fromRecord(PolicyRecord record) => _RecentPolicyVm(
    record: record,
    displayName: record.originalFilename.trim().isEmpty
        ? '未命名保单'
        : record.originalFilename,
    basicInfoLabel: record.basicInfoLabel,
    analysisStatus: record.isReady
        ? '已解析'
        : record.isAwaitingPayment
        ? '待付款'
        : record.isFailed
        ? '处理失败'
        : record.status == 'uploaded'
        ? '等待处理'
        : '处理中',
    waitingPeriod: null,
    coolingOffPeriod: null,
  );
}

class _MyReportsPageState extends State<MyReportsPage> {
  Color get _canvas => AppPalette.of(context).canvas;
  Color get _paper => AppPalette.of(context).surface;
  Color get _ink => AppPalette.of(context).ink;
  Color get _bodyInk => AppPalette.of(context).ink;
  Color get _mutedInk => AppPalette.of(context).muted;
  Color get _brand => AppPalette.of(context).ink;

  List<PolicyRecord> _policies = [];
  bool _loading = true;
  bool _showAllPolicies = false;
  String? _error;
  final Set<String> _deleting = {};
  PolicyApi get _api => widget.api ?? PolicyApi.instance;
  AuthSession get _session => widget.session ?? AuthSession.instance;

  @override
  void initState() {
    super.initState();
    _load();
  }

  Future<void> _load() async {
    setState(() {
      _loading = _policies.isEmpty;
      _error = null;
    });
    try {
      final policies = await _api.listPolicies();
      if (mounted) setState(() => _policies = policies);
    } on PolicyApiException catch (error) {
      if (mounted) setState(() => _error = error.userMessage);
    } catch (_) {
      if (mounted) setState(() => _error = '暂时无法加载保单列表');
    } finally {
      if (mounted) setState(() => _loading = false);
    }
  }

  Future<void> _open(PolicyRecord policy) async {
    await Navigator.push(
      context,
      MaterialPageRoute(
        builder: (_) => policy.isReady
            ? PolicyOverviewPage(policyId: policy.policyId, api: _api)
            : AnalysisProgressPage(existingPolicy: policy, api: _api),
      ),
    );
    if (mounted) _load();
  }

  Future<void> _delete(PolicyRecord policy) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (context) => AlertDialog(
        backgroundColor: _paper,
        title: Text('删除这份保单？', style: TextStyle(color: _ink)),
        content: Text(
          '将删除“${policy.originalFilename}”的文件、解析结果和报告，删除后需要重新上传。',
          style: TextStyle(color: _bodyInk),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(context, false),
            style: TextButton.styleFrom(foregroundColor: _brand),
            child: const Text('取消'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(context, true),
            style: FilledButton.styleFrom(backgroundColor: _brand),
            child: const Text('删除'),
          ),
        ],
      ),
    );
    if (!mounted || confirmed != true) return;
    setState(() => _deleting.add(policy.policyId));
    try {
      await _api.deletePolicy(policy.policyId);
      if (mounted) await _load();
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(const SnackBar(content: Text('删除失败，请稍后重试')));
      }
    } finally {
      if (mounted) setState(() => _deleting.remove(policy.policyId));
    }
  }

  void _goAnalyze() {
    if (widget.onAnalyze != null) {
      widget.onAnalyze!();
    } else if (Navigator.canPop(context)) {
      Navigator.pop(context);
    }
  }

  void _goRadar() {
    if (widget.onRadar != null) {
      widget.onRadar!();
      return;
    }
    Navigator.of(context).push<void>(
      MaterialPageRoute(
        builder: (_) => Scaffold(
          appBar: AppBar(title: const Text('保障雷达')),
          body: RadarPage(
            api: widget.radarApi,
            policyApi: _api,
            session: _session,
            bottomContentInset: 0,
          ),
        ),
      ),
    );
  }

  Future<void> _openFavorites() async {
    final api = widget.radarApi ?? RadarApi();
    await Navigator.of(context).push<void>(
      MaterialPageRoute(builder: (_) => RadarFavoritesPage(api: api)),
    );
    if (widget.radarApi == null) api.close();
  }

  void _placeholder(String title) {
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text('$title暂未开放')));
  }

  Future<void> _signOut() async {
    try {
      await _session.logout();
    } catch (_) {
      // Local credentials are cleared even if the server is unavailable.
    }
  }

  @override
  Widget build(BuildContext context) {
    final dashboard = _MyDashboardVm.fromPolicies(
      _policies,
      profileName: _session.user?.maskedPhone,
    );
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 430),
        child: Scaffold(
          backgroundColor: _canvas,
          appBar: AppBar(
            automaticallyImplyLeading: !widget.embedded,
            title: Text(
              '我的',
              style: TextStyle(
                fontSize: 22,
                fontWeight: FontWeight.w700,
                color: _ink,
              ),
            ),
            backgroundColor: _canvas,
            foregroundColor: _ink,
            surfaceTintColor: Colors.transparent,
          ),
          body: _loading
              ? Center(child: CircularProgressIndicator(color: _brand))
              : RefreshIndicator(
                  color: _brand,
                  onRefresh: _load,
                  child: ListView(
                    physics: const AlwaysScrollableScrollPhysics(),
                    padding: EdgeInsets.fromLTRB(
                      20,
                      14,
                      20,
                      28 + widget.bottomContentInset,
                    ),
                    children: [
                      _profileSummary(dashboard),
                      const SizedBox(height: 28),
                      _policiesHeader(),
                      const SizedBox(height: 10),
                      if (_error != null)
                        _errorState()
                      else if (dashboard.policyCount == 0)
                        _emptyPolicies()
                      else
                        for (final policy
                            in _showAllPolicies
                                ? dashboard.recentPolicies
                                : dashboard.recentPolicies.take(2))
                          _policyRow(policy, showDelete: _showAllPolicies),
                      const SizedBox(height: 26),
                      _sectionTitle('我的内容'),
                      const SizedBox(height: 10),
                      _directory([
                        _DirectoryItem('雷达关注', null, _goRadar),
                        _DirectoryItem('我的收藏', null, _openFavorites),
                      ]),
                      const SizedBox(height: 26),
                      _sectionTitle('数据与隐私'),
                      const SizedBox(height: 10),
                      _directory([
                        if (_session.user != null && !_session.user!.isMock)
                          _DirectoryItem('修改密码', null, () {
                            Navigator.of(context).push(
                              MaterialPageRoute<void>(
                                builder: (_) => LoginPage(
                                  session: _session,
                                  changePassword: true,
                                ),
                              ),
                            );
                          }),
                        _DirectoryItem(
                          '通知与雷达设置',
                          null,
                          () => _placeholder('通知与雷达设置'),
                        ),
                        _DirectoryItem(
                          '保单与文件管理',
                          null,
                          () => _placeholder('保单与文件管理'),
                        ),
                        _DirectoryItem(
                          '隐私与数据授权',
                          null,
                          () => _placeholder('隐私与数据授权'),
                        ),
                        _DirectoryItem(
                          '数据导出',
                          null,
                          () => _placeholder('数据导出'),
                        ),
                      ]),
                      const SizedBox(height: 26),
                      _sectionTitle('帮助'),
                      const SizedBox(height: 10),
                      _directory([
                        _DirectoryItem(
                          '使用帮助',
                          null,
                          () => _placeholder('使用帮助'),
                        ),
                        _DirectoryItem(
                          '意见反馈',
                          null,
                          () => _placeholder('意见反馈'),
                        ),
                        _DirectoryItem(
                          '关于看懂保单',
                          null,
                          () => _placeholder('关于看懂保单'),
                        ),
                      ]),
                    ],
                  ),
                ),
        ),
      ),
    );
  }

  Widget _profileSummary(_MyDashboardVm dashboard) => Container(
    padding: const EdgeInsets.fromLTRB(22, 24, 22, 22),
    decoration: BoxDecoration(
      color: _paper,
      borderRadius: BorderRadius.circular(30),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Container(
              width: 52,
              height: 52,
              decoration: BoxDecoration(
                color: _ink,
                borderRadius: BorderRadius.circular(28),
              ),
              child: Icon(
                Icons.person_rounded,
                size: 30,
                color: AppPalette.of(context).inverse,
              ),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    dashboard.profileName?.trim().isNotEmpty == true
                        ? dashboard.profileName!.trim()
                        : '我的保险资料',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 19,
                      fontWeight: FontWeight.w800,
                      color: _ink,
                    ),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    '个人保障中心',
                    style: TextStyle(fontSize: 13, color: _mutedInk),
                  ),
                ],
              ),
            ),
            if (_session.isAuthenticated)
              IconButton(
                tooltip: '退出登录',
                onPressed: _signOut,
                icon: const Icon(Icons.logout_rounded, size: 20),
                color: _mutedInk,
                style: IconButton.styleFrom(
                  backgroundColor: AppPalette.of(context).soft,
                ),
              ),
          ],
        ),
        const SizedBox(height: 26),
        Text(
          '已保存保单',
          style: TextStyle(
            fontSize: 13,
            fontWeight: FontWeight.w600,
            color: _mutedInk,
          ),
        ),
        const SizedBox(height: 2),
        Row(
          crossAxisAlignment: CrossAxisAlignment.end,
          children: [
            Text(
              !_loading && _error == null ? '${dashboard.policyCount}' : '—',
              style: TextStyle(
                fontSize: 48,
                height: 1.1,
                fontWeight: FontWeight.w800,
                letterSpacing: -2,
                color: _ink,
              ),
            ),
            Padding(
              padding: EdgeInsets.only(bottom: 7, left: 7),
              child: Text(
                '份保单',
                style: TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w700,
                  color: _ink,
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 12),
        Text(
          '在雷达中查看关联动态与合同证据',
          style: TextStyle(fontSize: 13, color: _mutedInk),
        ),
      ],
    ),
  );

  Widget _policiesHeader() => Row(
    children: [
      Expanded(child: _sectionTitle('我的保单')),
      TextButton(
        onPressed: _policies.isEmpty
            ? null
            : () => setState(() => _showAllPolicies = !_showAllPolicies),
        style: TextButton.styleFrom(foregroundColor: _brand),
        child: Text(_showAllPolicies ? '收起' : '全部 >'),
      ),
    ],
  );

  Widget _sectionTitle(String title) => Text(
    title,
    style: TextStyle(color: _ink, fontSize: 20, fontWeight: FontWeight.w700),
  );

  Widget _errorState() => Container(
    padding: const EdgeInsets.all(18),
    decoration: BoxDecoration(
      color: _paper,
      borderRadius: BorderRadius.circular(24),
    ),
    child: Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(_error!, style: TextStyle(color: _bodyInk)),
        const SizedBox(height: 10),
        TextButton(
          onPressed: _load,
          style: TextButton.styleFrom(foregroundColor: _brand),
          child: const Text('重试'),
        ),
      ],
    ),
  );

  Widget _emptyPolicies() => Container(
    height: 222,
    decoration: BoxDecoration(
      color: _paper,
      borderRadius: BorderRadius.circular(28),
      border: Border.all(color: AppPalette.of(context).soft),
    ),
    child: Column(
      mainAxisAlignment: MainAxisAlignment.center,
      children: [
        Text(
          '还没有保存的保单',
          style: TextStyle(
            fontSize: 17,
            fontWeight: FontWeight.w700,
            color: _ink,
          ),
        ),
        const SizedBox(height: 9),
        Text(
          '完成一次保单分析后，它会自动收进这里。',
          textAlign: TextAlign.center,
          style: TextStyle(fontSize: 13, color: _mutedInk),
        ),
        const SizedBox(height: 18),
        FilledButton(
          onPressed: _goAnalyze,
          style: FilledButton.styleFrom(
            backgroundColor: _brand,
            foregroundColor: _paper,
          ),
          child: const Text('去分析一份保单'),
        ),
      ],
    ),
  );

  Widget _policyRow(_RecentPolicyVm policy, {required bool showDelete}) {
    final record = policy.record;
    final processing =
        !record.isReady && !record.isFailed && record.status != 'uploaded';
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Material(
        color: _paper,
        borderRadius: BorderRadius.circular(24),
        child: InkWell(
          borderRadius: BorderRadius.circular(24),
          onTap: () => _open(record),
          child: Padding(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Icon(Icons.description_outlined, color: _brand, size: 22),
                    const SizedBox(width: 9),
                    Expanded(
                      child: Text(
                        policy.displayName,
                        maxLines: 2,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 16,
                          fontWeight: FontWeight.w700,
                          color: _ink,
                        ),
                      ),
                    ),
                    Icon(Icons.chevron_right, color: _mutedInk),
                  ],
                ),
                const SizedBox(height: 9),
                PolicyInsuredPersonTag(
                  person: record.insuredPerson,
                  onPressed: () async {
                    final saved = await editPolicyInsuredPerson(
                      context,
                      policyId: record.policyId,
                      api: _api,
                      initialValue: record.insuredPerson,
                    );
                    if (saved != null && mounted) _load();
                  },
                ),
                const SizedBox(height: 8),
                Text(
                  policy.basicInfoLabel,
                  style: TextStyle(fontSize: 13, color: _mutedInk, height: 1.5),
                ),
                const SizedBox(height: 6),
                Text(
                  policy.analysisStatus,
                  style: TextStyle(fontSize: 13, color: _bodyInk),
                ),
                if (policy.waitingPeriod != null ||
                    policy.coolingOffPeriod != null)
                  Padding(
                    padding: const EdgeInsets.only(top: 6),
                    child: Text(
                      [
                        if (policy.waitingPeriod != null)
                          '等待期 ${policy.waitingPeriod}',
                        if (policy.coolingOffPeriod != null)
                          '犹豫期 ${policy.coolingOffPeriod}',
                      ].join(' · '),
                      style: TextStyle(fontSize: 13, color: _mutedInk),
                    ),
                  ),
                const SizedBox(height: 6),
                Text(
                  record.isReady
                      ? '可参与雷达扫描 · 关联结果以扫描为准'
                      : record.isAwaitingPayment
                      ? '付款确认后开始分析，就绪后可参与雷达扫描'
                      : record.isFailed
                      ? '保单处理失败，暂不能参与雷达扫描'
                      : '保单处理中，就绪后可参与雷达扫描',
                  style: TextStyle(fontSize: 13, color: _mutedInk),
                ),
                if (showDelete && !processing)
                  Align(
                    alignment: Alignment.centerRight,
                    child: TextButton(
                      onPressed: _deleting.contains(record.policyId)
                          ? null
                          : () => _delete(record),
                      style: TextButton.styleFrom(
                        foregroundColor: AppPalette.of(context).ink,
                      ),
                      child: const Text('删除'),
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _directory(List<_DirectoryItem> items) => Container(
    decoration: BoxDecoration(
      color: _paper,
      borderRadius: BorderRadius.circular(24),
      border: Border.all(color: AppPalette.of(context).soft),
    ),
    child: Column(
      children: [
        for (var i = 0; i < items.length; i++) ...[
          SizedBox(
            height: 54,
            child: Material(
              color: Colors.transparent,
              child: InkWell(
                onTap: items[i].onTap,
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16),
                  child: Row(
                    children: [
                      Expanded(
                        child: Text(
                          items[i].label,
                          style: TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w600,
                            color: _ink,
                          ),
                        ),
                      ),
                      if (items[i].count != null)
                        Text(
                          items[i].count!,
                          style: TextStyle(fontSize: 14, color: _mutedInk),
                        ),
                      const SizedBox(width: 8),
                      Icon(Icons.chevron_right, size: 18, color: _mutedInk),
                    ],
                  ),
                ),
              ),
            ),
          ),
          if (i < items.length - 1)
            Divider(
              height: 1,
              indent: 16,
              endIndent: 16,
              color: AppPalette.of(context).soft,
            ),
        ],
      ],
    ),
  );
}

class _DirectoryItem {
  const _DirectoryItem(this.label, this.count, this.onTap);
  final String label;
  final String? count;
  final VoidCallback onTap;
}
