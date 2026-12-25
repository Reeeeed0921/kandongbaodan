import 'dart:async';
import 'package:flutter/material.dart';
import 'package:url_launcher/url_launcher.dart';
import '../config/app_appearance.dart';
import '../models/radar_models.dart';
import '../services/radar_api.dart';
import '../services/payment_api.dart';
import 'membership_page.dart';

/// Explicit web search, separate from the reviewed feed and contract matching.
class RadarDiscoveryPage extends StatefulWidget {
  const RadarDiscoveryPage({super.key, required this.api});
  final RadarApi api;
  @override
  State<RadarDiscoveryPage> createState() => _RadarDiscoveryPageState();
}

class _RadarDiscoveryPageState extends State<RadarDiscoveryPage>
    with WidgetsBindingObserver {
  String _category = 'regulation';
  int _days = 90, _version = 0;
  RadarWebJob? _job;
  MembershipStatus? _membership;
  String? _error;
  bool _starting = false, _restoring = true, _active = true;
  Timer? _poll;
  Set<String> _savedUrls = {};
  final Set<String> _savingUrls = {};
  DateTime? _pollStart;
  bool get _busy => _starting || (_job?.running ?? false);

  bool _current(int version, Object? session) {
    if (!mounted || version != _version) return false;
    if (session == widget.api.payments.sessionIdentity) return true;
    _version++;
    _poll?.cancel();
    setState(() {
      _job = null;
      _membership = null;
      _savedUrls.clear();
      _starting = false;
      _restoring = false;
      _error = '登录状态已变化，请重新打开联网发现';
    });
    return false;
  }

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _restore();
  }

  Future<void> _restore() async {
    final version = ++_version;
    final session = widget.api.payments.sessionIdentity;
    _poll?.cancel();
    setState(() {
      _restoring = true;
      _error = null;
      _job = null;
    });
    try {
      final membership = await widget.api.payments.membership();
      if (!_current(version, session)) return;
      setState(() => _membership = membership);
      if (!membership.active && !membership.radarPreview) return;
      try {
        final favorites = await widget.api.favorites();
        if (!_current(version, session)) return;
        setState(() => _savedUrls = favorites.map((item) => item.url).toSet());
      } catch (_) {
        // Loading saved articles must not block membership or discovery.
      }
      if (!_current(version, session)) return;
      final result = await widget.api.latestDiscovery(
        category: _category,
        days: _days,
      );
      if (!_current(version, session)) return;
      setState(() => _job = result);
      _pollStart = DateTime.now();
      _schedule();
    } catch (error) {
      if (_current(version, session)) setState(() => _error = '$error');
    } finally {
      if (_current(version, session)) setState(() => _restoring = false);
    }
  }

  Future<void> _start() async {
    if (_busy || _restoring) return;
    final version = ++_version;
    final session = widget.api.payments.sessionIdentity;
    setState(() {
      _starting = true;
      _error = null;
    });
    try {
      final membership = await widget.api.payments.membership();
      if (!_current(version, session)) return;
      setState(() => _membership = membership);
      if (!membership.active && !membership.radarPreview) {
        setState(() {
          _error = null;
          _job = null;
        });
        return;
      }
      if (!membership.radarUnlimited && membership.radarRemainingToday <= 0) {
        setState(() => _error = '今日搜索机会已用完，请明天再试');
        return;
      }
      final result = await widget.api.discover(
        category: _category,
        days: _days,
        forceRefresh: _job != null,
      );
      if (!_current(version, session)) return;
      MembershipStatus? updatedMembership;
      try {
        updatedMembership = await widget.api.payments.membership();
      } catch (_) {
        /* Preserve the created job and poll it. */
      }
      if (!_current(version, session)) return;
      setState(() {
        if (updatedMembership != null) _membership = updatedMembership;
        _job = result;
        _category = result.category;
        _days = result.days;
      });
      _pollStart = DateTime.now();
      _schedule();
    } catch (error) {
      if (_current(version, session)) setState(() => _error = '$error');
    } finally {
      if (_current(version, session)) setState(() => _starting = false);
    }
  }

  void _schedule() {
    _poll?.cancel();
    if (_active && (_job?.running ?? false)) {
      _poll = Timer(const Duration(seconds: 2), _read);
    }
  }

  Future<void> _read() async {
    final id = _job?.id;
    if (id == null) return;
    final version = _version;
    final session = widget.api.payments.sessionIdentity;
    try {
      final result = await widget.api.discovery(id);
      if (!_current(version, session)) return;
      MembershipStatus? membership;
      if (!result.running) {
        try {
          membership = await widget.api.payments.membership();
        } catch (_) {
          /* Keep the completed result. */
        }
      }
      if (!_current(version, session)) return;
      setState(() {
        _job = result;
        if (membership != null) _membership = membership;
        _error = null;
      });
      if (_pollStart != null &&
          DateTime.now().difference(_pollStart!) > const Duration(minutes: 5) &&
          result.running) {
        setState(() => _error = '等待时间较长，可先返回，稍后重新打开查看结果。');
      } else {
        _schedule();
      }
    } catch (error) {
      if (_current(version, session)) setState(() => _error = '$error');
    }
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    _active = state == AppLifecycleState.resumed;
    _poll?.cancel();
    if (_active) {
      if (_job?.running ?? false) {
        _read();
      } else {
        _restore();
      }
    }
  }

  Future<void> _upgrade() async {
    await Navigator.push(
      context,
      MaterialPageRoute<void>(
        builder: (_) => MembershipPage(api: widget.api.payments),
      ),
    );
    if (mounted) _restore();
  }

  @override
  void dispose() {
    _version++;
    _poll?.cancel();
    WidgetsBinding.instance.removeObserver(this);
    super.dispose();
  }

  Future<void> _openSource(RadarWebArticle article) async {
    final uri = Uri.tryParse(article.url);
    if (uri == null ||
        !['https', 'http'].contains(uri.scheme) ||
        uri.host.isEmpty ||
        uri.userInfo.isNotEmpty) {
      return;
    }
    try {
      if (await launchUrl(uri, mode: LaunchMode.externalApplication)) return;
    } catch (_) {
      /* Show the source URL if an external browser cannot open it. */
    }
    if (mounted) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: SelectableText(article.url)));
    }
  }

  Future<void> _toggleFavorite(RadarWebArticle article) async {
    final job = _job;
    if (job == null || _savingUrls.contains(article.url)) return;
    final session = widget.api.payments.sessionIdentity;
    final save = !_savedUrls.contains(article.url);
    setState(() => _savingUrls.add(article.url));
    try {
      await widget.api.setFavorite(job.id, article.url, save);
      if (!mounted || session != widget.api.payments.sessionIdentity) return;
      setState(() {
        if (save) {
          _savedUrls.add(article.url);
        } else {
          _savedUrls.remove(article.url);
        }
      });
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(
          context,
        ).showSnackBar(SnackBar(content: Text('$error')));
      }
    } finally {
      if (mounted) setState(() => _savingUrls.remove(article.url));
    }
  }

  void _readOriginal(RadarWebArticle article) {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: AppPalette.of(context).surface,
      builder: (context) => SafeArea(
        child: SizedBox(
          height: MediaQuery.sizeOf(context).height * .85,
          child: Column(
            children: [
              ListTile(
                title: const Text('来源原文'),
                trailing: IconButton(
                  tooltip: '关闭原文',
                  icon: const Icon(Icons.close),
                  onPressed: () => Navigator.pop(context),
                ),
              ),
              Expanded(
                child: SingleChildScrollView(
                  padding: const EdgeInsets.fromLTRB(20, 0, 20, 24),
                  child: SelectionArea(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          article.title,
                          style: const TextStyle(
                            fontSize: 20,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                        const SizedBox(height: 8),
                        Text(article.siteName),
                        const SizedBox(height: 20),
                        Text(
                          article.content,
                          style: const TextStyle(fontSize: 15, height: 1.7),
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
    );
  }

  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context);
    final job = _job;
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 430),
        child: Scaffold(
          backgroundColor: p.canvas,
          appBar: AppBar(title: const Text('联网发现'), backgroundColor: p.canvas),
          body: ListView(
            padding: const EdgeInsets.all(20),
            children: [
              Text(
                '搜索公开保险动态',
                style: TextStyle(
                  fontSize: 25,
                  fontWeight: FontWeight.w800,
                  color: p.ink,
                ),
              ),
              const SizedBox(height: 8),
              Text(
                '读取来源正文，识别事件类型，保留可核对的原文依据。',
                style: TextStyle(color: p.muted, height: 1.6),
              ),
              const SizedBox(height: 20),
              if (_membership != null) ...[
                if (!_membership!.active && !_membership!.radarPreview) ...[
                  const Text(
                    '您还不是会员，没有搜索机会',
                    key: ValueKey('radar-membership-required'),
                    style: TextStyle(fontSize: 16, fontWeight: FontWeight.w600),
                  ),
                  const SizedBox(height: 8),
                  OutlinedButton(
                    onPressed: _upgrade,
                    child: const Text('升级会员'),
                  ),
                ] else ...[
                  Text(
                    _membership!.radarUnlimited
                        ? '测试账号 · 雷达搜索不限次数'
                        : _membership!.radarPreview
                        ? '本机体验 · 今日搜索剩余 ${_membership!.radarRemainingToday} / ${_membership!.radarDailyLimit} 次'
                        : '今日搜索机会：剩余 ${_membership!.radarRemainingToday} / ${_membership!.radarDailyLimit} 次',
                    key: const ValueKey('radar-daily-quota'),
                    style: const TextStyle(fontWeight: FontWeight.w600),
                  ),
                  if (!_membership!.radarUnlimited &&
                      _membership!.radarRemainingToday == 0 &&
                      _error == null)
                    const Padding(
                      padding: EdgeInsets.only(top: 8),
                      child: Text('今日搜索机会已用完，请明天再试'),
                    ),
                  TextButton(
                    onPressed: _busy || _restoring ? null : _restore,
                    child: Text(
                      _membership!.radarUnlimited
                          ? '刷新测试账号状态'
                          : _membership!.radarPreview
                          ? '刷新本机体验额度'
                          : '刷新会员额度',
                    ),
                  ),
                ],
                const SizedBox(height: 20),
              ],
              Wrap(
                spacing: 8,
                runSpacing: 6,
                children: [
                  for (final entry in radarEventTypes.entries)
                    ChoiceChip(
                      label: Text(entry.value),
                      selected: _category == entry.key,
                      onSelected: _busy || _restoring
                          ? null
                          : (_) {
                              setState(() => _category = entry.key);
                              _restore();
                            },
                    ),
                ],
              ),
              const SizedBox(height: 12),
              DropdownButtonFormField<int>(
                initialValue: _days,
                decoration: const InputDecoration(
                  labelText: '搜索时间范围',
                  border: OutlineInputBorder(),
                ),
                items: const [
                  DropdownMenuItem(value: 7, child: Text('近 7 天')),
                  DropdownMenuItem(value: 30, child: Text('近 30 天')),
                  DropdownMenuItem(value: 90, child: Text('近 90 天')),
                ],
                onChanged: _busy || _restoring
                    ? null
                    : (value) {
                        if (value != null) {
                          setState(() => _days = value);
                          _restore();
                        }
                      },
              ),
              const SizedBox(height: 16),
              FilledButton.icon(
                onPressed: _busy || _restoring ? null : _start,
                icon: _busy
                    ? const SizedBox(
                        width: 18,
                        height: 18,
                        child: CircularProgressIndicator(strokeWidth: 2),
                      )
                    : const Icon(Icons.travel_explore),
                label: Text(
                  _busy
                      ? '正在搜索与分析'
                      : job != null
                      ? '重新搜索'
                      : '搜索动态',
                ),
              ),
              const SizedBox(height: 10),
              Text(
                _membership?.radarUnlimited == true
                    ? '测试账号可不限次数搜索，含重新搜索。查看已有结果不会重新发起搜索。每次最多读取3篇来源。'
                    : _membership?.radarPreview == true
                    ? '本机体验每天可搜索2次，含重新搜索，按北京时间每日重置。查看已有结果不扣次数。每次最多读取3篇来源。'
                    : '会员每天可搜索 2 次，含重新搜索，按北京时间每日重置。查看已有结果不扣次数。每次最多读取 3 篇来源。',
                style: TextStyle(fontSize: 12, height: 1.6, color: p.muted),
              ),
              const SizedBox(height: 20),
              if (_restoring) const LinearProgressIndicator(),
              if (_error != null) ...[
                Text(_error!, style: TextStyle(color: p.ink)),
                TextButton(
                  onPressed: () => job?.running == true ? _read() : _restore(),
                  child: const Text('重新读取状态'),
                ),
              ],
              if (job != null) ...[
                Text(
                  job.cached ? '已复用近期搜索结果' : job.message,
                  style: const TextStyle(fontWeight: FontWeight.w600),
                ),
                const SizedBox(height: 6),
                if (job.running)
                  Text(
                    '已读取 ${job.checkedCount} 篇来源',
                    style: TextStyle(color: p.muted),
                  ),
                if (job.status == 'partial_failed')
                  Text(
                    '部分来源读取或分析未完成，已保留可用结果。',
                    style: TextStyle(color: p.muted),
                  ),
                if (job.items.isNotEmpty) ...[
                  const SizedBox(height: 12),
                  Text(
                    '联网结果尚未人工核实；是否影响你的保障，仍需结合合同核对。',
                    style: TextStyle(fontSize: 12, height: 1.6, color: p.muted),
                  ),
                ],
                for (final article in job.items)
                  Padding(
                    padding: const EdgeInsets.only(top: 16),
                    child: Container(
                      padding: const EdgeInsets.all(18),
                      decoration: BoxDecoration(
                        color: p.surface,
                        borderRadius: BorderRadius.circular(22),
                        border: Border.all(color: p.stroke),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            article.title,
                            style: TextStyle(
                              fontSize: 17,
                              height: 1.5,
                              fontWeight: FontWeight.w700,
                              color: p.ink,
                            ),
                          ),
                          const SizedBox(height: 10),
                          Text(
                            '${article.siteName}\n${article.publishedOn ?? '日期未提供'} · ${article.dateBasis}',
                            style: TextStyle(
                              fontSize: 12,
                              height: 1.6,
                              color: p.muted,
                            ),
                          ),
                          const SizedBox(height: 12),
                          Text(
                            article.analysisStatus == 'completed'
                                ? 'AI 识别：${radarEventTypes[article.eventType] ?? '保险事件'}'
                                : '分析暂未完成，可先核对来源原文',
                            style: const TextStyle(fontWeight: FontWeight.w600),
                          ),
                          if (article.quote.isNotEmpty) ...[
                            const SizedBox(height: 12),
                            Text(
                              '原文依据',
                              style: TextStyle(fontSize: 12, color: p.muted),
                            ),
                            const SizedBox(height: 6),
                            SelectableText(
                              article.quote,
                              style: TextStyle(color: p.ink, height: 1.6),
                            ),
                          ],
                          const SizedBox(height: 10),
                          Wrap(
                            spacing: 4,
                            children: [
                              TextButton.icon(
                                onPressed: _savingUrls.contains(article.url)
                                    ? null
                                    : () => _toggleFavorite(article),
                                icon: Icon(
                                  _savedUrls.contains(article.url)
                                      ? Icons.bookmark
                                      : Icons.bookmark_border,
                                  size: 17,
                                ),
                                label: Text(
                                  _savedUrls.contains(article.url)
                                      ? '已收藏'
                                      : '收藏',
                                ),
                              ),
                              TextButton.icon(
                                onPressed: () => _readOriginal(article),
                                icon: const Icon(
                                  Icons.article_outlined,
                                  size: 17,
                                ),
                                label: const Text('查看原文'),
                              ),
                              TextButton.icon(
                                onPressed: () => _openSource(article),
                                icon: const Icon(Icons.open_in_new, size: 17),
                                label: const Text('打开来源'),
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ),
              ],
              if (!_restoring && job == null && _error == null)
                Text(
                  '选择类别后点击“搜索动态”，开始本次联网发现。',
                  style: TextStyle(color: p.muted, height: 1.6),
                ),
            ],
          ),
        ),
      ),
    );
  }
}
