import 'dart:math';
import 'package:flutter/material.dart';
import '../config/app_appearance.dart';
import '../services/auth_session.dart';
import '../services/payment_api.dart';
import '../services/payment_window_stub.dart'
    if (dart.library.js_interop) '../services/payment_window_web.dart';
import '../widgets/glass_back_button.dart';

class MembershipPage extends StatefulWidget {
  const MembershipPage({
    super.key,
    this.api,
    this.session,
    this.checkoutWindow,
  });
  final PaymentApi? api;
  final AuthSession? session;
  final PaymentWindow Function()? checkoutWindow;
  @override
  State<MembershipPage> createState() => _MembershipPageState();
}

class _MembershipPageState extends State<MembershipPage> {
  late final AuthSession _session = widget.session ?? AuthSession.instance;
  late final PaymentApi _api =
      widget.api ??
      PaymentApi(
        accessToken: () => _session.accessToken,
        onUnauthorized: _session.invalidateIfCurrent,
      );
  MembershipStatus? _info;
  PaymentOrder? _createdOrder;
  String? _error, _sessionToken;
  bool _loading = false, _paying = false, _checkoutOpened = false;
  int _generation = 0;
  String _idempotencyKey = _newKey();
  bool get _busy => _loading || _paying;
  static String _newKey() =>
      'member_${DateTime.now().microsecondsSinceEpoch}_${Random.secure().nextInt(1 << 30)}';
  bool _current(int generation) => mounted && generation == _generation;

  @override
  void initState() {
    super.initState();
    _sessionToken = _session.accessToken;
    _session.addListener(_sessionChanged);
    _refresh();
  }

  void _sessionChanged() {
    if (_sessionToken == _session.accessToken) return;
    _sessionToken = _session.accessToken;
    _generation++;
    setState(() {
      _info = null;
      _createdOrder = null;
      _error = null;
      _loading = false;
      _paying = false;
      _checkoutOpened = false;
      _idempotencyKey = _newKey();
    });
    if (_session.isAuthenticated) {
      _refresh();
    } else {
      setState(() => _error = '请先登录后查看会员');
    }
  }

  Future<MembershipStatus> _readStatus({bool queryOrder = false}) async {
    var info = await _api.membership();
    final order = info.order ?? _createdOrder;
    if (queryOrder && !info.active && order != null) {
      await _api.queryMembershipOrder(order.id);
      info = await _api.membership();
    }
    return info;
  }

  Future<void> _refresh({bool queryOrder = false}) async {
    if (_busy) return;
    final generation = ++_generation;
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final info = await _readStatus(queryOrder: queryOrder);
      if (!_current(generation)) return;
      setState(() => _info = info);
      if (info.order?.status == 'CLOSED') _idempotencyKey = _newKey();
    } on PaymentApiException catch (error) {
      if (_current(generation)) setState(() => _error = error.message);
    } catch (_) {
      if (_current(generation)) setState(() => _error = '会员状态暂时无法读取，请稍后重试');
    } finally {
      if (_current(generation)) setState(() => _loading = false);
    }
  }

  Future<void> _pay() async {
    final info = _info;
    if (_busy ||
        info == null ||
        info.active ||
        !info.available ||
        info.amount == null ||
        !['sandbox', 'production'].contains(info.environment)) {
      return;
    }
    // Reserve the window in this synchronous tap, before creating the order.
    late final PaymentWindow checkout;
    try {
      checkout = (widget.checkoutWindow ?? PaymentWindow.new)();
    } catch (_) {
      setState(() => _error = '收银台窗口无法打开，请在浏览器中允许弹出窗口后重试');
      return;
    }
    if (!checkout.opened) {
      checkout.close();
      setState(() => _error = '浏览器阻止了收银台窗口，请允许本站弹出窗口后重试');
      return;
    }
    final generation = ++_generation;
    setState(() {
      _paying = true;
      _error = null;
    });
    try {
      final result = await _api.createMembershipOrder(_idempotencyKey);
      if (!_current(generation)) {
        checkout.close();
        return;
      }
      _createdOrder = result.order;
      if (result.order.status == 'PAID' ||
          result.order.status == 'CLOSED' ||
          result.html == null) {
        checkout.close();
        final status = await _readStatus(queryOrder: true);
        if (!_current(generation)) return;
        setState(() => _info = status);
        if (result.order.status == 'CLOSED') _idempotencyKey = _newKey();
        return;
      }
      checkout.submit(result.html!, info.environment!);
      setState(() => _checkoutOpened = true);
    } on PaymentApiException catch (error) {
      checkout.close();
      if (_current(generation)) {
        setState(() => _error = error.message);
        // Another tab may have completed this purchase; never open a second one.
        if (error.statusCode == 409) {
          try {
            final status = await _readStatus();
            if (_current(generation)) setState(() => _info = status);
          } catch (_) {
            /* Keep the original safe error. */
          }
        }
      }
    } catch (_) {
      checkout.close();
      if (_current(generation)) setState(() => _error = '收银台暂时无法打开，请查询付款结果后重试');
    } finally {
      if (_current(generation)) setState(() => _paying = false);
    }
  }

  @override
  void dispose() {
    _generation++;
    _session.removeListener(_sessionChanged);
    if (widget.api == null) _api.close();
    super.dispose();
  }

  String _expiry(DateTime? date) {
    if (date == null) return '以服务端确认时间为准';
    final local = date.toLocal();
    String pad(int number) => number.toString().padLeft(2, '0');
    return '${local.year}-${pad(local.month)}-${pad(local.day)} ${pad(local.hour)}:${pad(local.minute)}';
  }

  @override
  Widget build(BuildContext context) {
    final p = AppPalette.of(context), info = _info;
    final active = info?.active == true;
    final canPay =
        !_busy &&
        info != null &&
        !active &&
        info.available &&
        info.amount != null &&
        ['sandbox', 'production'].contains(info.environment);
    final order = info?.order ?? _createdOrder;
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 430),
        child: Scaffold(
          backgroundColor: p.canvas,
          appBar: AppBar(
            title: Text(active ? '我的会员' : '升级会员'),
            backgroundColor: p.canvas,
            surfaceTintColor: Colors.transparent,
            leading: GlassBackButton(
              onPressed: () => Navigator.maybePop(context),
            ),
          ),
          body: ListView(
            padding: const EdgeInsets.all(24),
            children: [
              Icon(
                active
                    ? Icons.verified_outlined
                    : Icons.workspace_premium_outlined,
                size: 46,
                color: p.ink,
              ),
              const SizedBox(height: 18),
              Text(
                active
                    ? '会员已开通'
                    : info?.expiresAt != null
                    ? '会员已到期'
                    : '月度会员',
                style: TextStyle(
                  fontSize: 28,
                  fontWeight: FontWeight.w700,
                  color: p.ink,
                ),
              ),
              const SizedBox(height: 12),
              Text(
                '付款确认后生效，有效期 30 天。会员期内可使用 3 份保单分析权益，每天可发起 2 次雷达联网搜索。',
                style: TextStyle(color: p.muted, height: 1.7),
              ),
              const SizedBox(height: 24),
              if (info != null)
                Container(
                  padding: const EdgeInsets.all(20),
                  decoration: BoxDecoration(
                    color: p.surface,
                    borderRadius: BorderRadius.circular(24),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      if (active) ...[
                        Text(
                          '有效期至 ${_expiry(info.expiresAt)}',
                          key: const ValueKey('membership-expiry'),
                          style: const TextStyle(
                            fontSize: 16,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        const SizedBox(height: 18),
                        Text(
                          '保单分析剩余 ${info.analysisRemaining} / ${info.analysisTotal} 份',
                          key: const ValueKey('membership-analysis-quota'),
                        ),
                        const SizedBox(height: 12),
                        Text(
                          info.radarUnlimited
                              ? '测试账号 · 雷达搜索不限次数'
                              : '今日雷达搜索剩余 ${info.radarRemainingToday} / ${info.radarDailyLimit} 次',
                          key: const ValueKey('membership-radar-quota'),
                        ),
                        const SizedBox(height: 12),
                        Text(
                          info.radarUnlimited
                              ? '测试账号可不限次数搜索，含重新搜索。查看已有结果不会重新发起搜索。'
                              : '今日已使用 ${info.radarUsedToday} 次。读取已有结果、查看进度不扣次数。',
                          style: TextStyle(color: p.muted, height: 1.6),
                        ),
                      ] else ...[
                        Text(
                          info.subject,
                          style: const TextStyle(
                            fontSize: 18,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        if (info.amount != null) ...[
                          const SizedBox(height: 12),
                          Text(
                            '¥${info.amount}',
                            style: const TextStyle(
                              fontSize: 30,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                        ],
                        if (info.expiresAt != null) ...[
                          const SizedBox(height: 12),
                          Text(
                            '上次到期时间 ${_expiry(info.expiresAt)}',
                            style: TextStyle(color: p.muted),
                          ),
                        ],
                        if (!info.available) ...[
                          const SizedBox(height: 12),
                          const Text('会员收款暂未开放，请稍后再试。'),
                        ],
                      ],
                      if (info.environment == 'sandbox') ...[
                        const SizedBox(height: 16),
                        const Text(
                          '沙箱测试 · 仅使用沙箱资金，不会真实扣款',
                          style: TextStyle(height: 1.6),
                        ),
                      ],
                      if (info.message != null) ...[
                        const SizedBox(height: 12),
                        Text(
                          info.message!,
                          style: TextStyle(color: p.muted, height: 1.6),
                        ),
                      ],
                    ],
                  ),
                ),
              if (_busy)
                const Padding(
                  padding: EdgeInsets.all(20),
                  child: Center(child: CircularProgressIndicator()),
                ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 16),
                  child: Semantics(
                    liveRegion: true,
                    child: Text(
                      _error!,
                      style: TextStyle(color: p.ink, height: 1.6),
                    ),
                  ),
                ),
              if (_checkoutOpened && !active)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 16),
                  child: Text(
                    '收银台已在新窗口打开。付款后回到这里查询；只有服务端确认会员生效后才会显示权益。',
                    style: TextStyle(height: 1.6),
                  ),
                ),
              if (!active && order != null)
                Padding(
                  padding: const EdgeInsets.only(top: 16),
                  child: SelectableText(
                    '订单号：${order.id}',
                    style: TextStyle(fontSize: 12, color: p.muted),
                  ),
                ),
              const SizedBox(height: 24),
              if (!active)
                FilledButton.icon(
                  key: const ValueKey('buy-membership'),
                  onPressed: canPay ? _pay : null,
                  icon: const Icon(Icons.open_in_new),
                  label: Text(
                    info?.environment == 'sandbox' ? '前往支付宝沙箱开通' : '支付宝开通会员',
                  ),
                ),
              if (active)
                const Text('会员有效期内无需重复购买', textAlign: TextAlign.center),
              const SizedBox(height: 12),
              OutlinedButton(
                key: const ValueKey('refresh-membership'),
                onPressed: _busy ? null : () => _refresh(queryOrder: true),
                child: Text(active ? '刷新会员状态' : '已付款，查询会员状态'),
              ),
              const SizedBox(height: 12),
              TextButton(
                onPressed: () => Navigator.maybePop(context),
                child: const Text('返回'),
              ),
              const SizedBox(height: 12),
              Text(
                '分析次数在实际开始分析时扣除；同一份已授权保单重试不重复扣次。联网搜索含重新搜索，每日额度以服务器为准。',
                textAlign: TextAlign.center,
                style: TextStyle(fontSize: 12, color: p.muted, height: 1.7),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
