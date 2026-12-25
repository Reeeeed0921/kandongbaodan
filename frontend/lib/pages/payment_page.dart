import 'dart:math';
import 'package:flutter/material.dart';
import '../config/app_appearance.dart';
import '../services/payment_api.dart';
import '../services/payment_window_stub.dart'
    if (dart.library.js_interop) '../services/payment_window_web.dart';
import '../widgets/glass_back_button.dart';

/// One uploaded policy owns one analysis purchase. No local flag grants access.
class PaymentPage extends StatefulWidget {
  const PaymentPage({
    super.key,
    required this.policyId,
    required this.api,
    required this.onAuthorized,
    this.policyName,
    this.checkoutWindow,
  });
  final String policyId;
  final String? policyName;
  final PaymentApi api;
  final VoidCallback onAuthorized;
  final PaymentWindow Function()? checkoutWindow;
  @override
  State<PaymentPage> createState() => _PaymentPageState();
}

class _PaymentPageState extends State<PaymentPage> {
  AnalysisPayment? _info;
  String? _error;
  bool _busy = true;
  bool _authorized = false;
  bool _refreshing = false;
  bool _checkoutOpened = false;
  String _idempotencyKey = _newKey();
  static String _newKey() =>
      'analysis_${DateTime.now().microsecondsSinceEpoch}_${Random.secure().nextInt(1 << 30)}';

  @override
  void initState() {
    super.initState();
    _refresh();
  }

  Future<void> _refresh({bool queryOrder = false}) async {
    if (_authorized || _refreshing) return;
    _refreshing = true;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      var info = await widget.api.analysisPayment(widget.policyId);
      if (queryOrder && !info.paid && info.order != null) {
        await widget.api.queryOrder(info.order!.id, widget.policyId);
        info = await widget.api.analysisPayment(widget.policyId);
      }
      if (!mounted) return;
      setState(() => _info = info);
      if (info.order?.status == 'CLOSED') _idempotencyKey = _newKey();
      if (info.paid || !info.paymentRequired) {
        _authorized = true;
        widget.onAuthorized();
      }
    } on PaymentApiException catch (error) {
      if (mounted) setState(() => _error = error.message);
    } catch (_) {
      if (mounted) setState(() => _error = '暂时无法读取付款状态，请稍后重试');
    } finally {
      _refreshing = false;
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _pay() async {
    final info = _info;
    if (_busy ||
        _authorized ||
        info == null ||
        !info.available ||
        info.amount == null ||
        !['sandbox', 'production'].contains(info.environment)) {
      return;
    }
    // This must happen before the first await, during the user's click.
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
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final result = await widget.api.createAnalysisOrder(
        widget.policyId,
        _idempotencyKey,
      );
      if (!mounted) {
        checkout.close();
        return;
      }
      if (result.order.status == 'PAID' ||
          result.order.status == 'CLOSED' ||
          result.html == null) {
        checkout.close();
        if (result.order.status == 'CLOSED') _idempotencyKey = _newKey();
        await _refresh(queryOrder: true);
        return;
      }
      checkout.submit(result.html!, info.environment!);
      if (mounted) setState(() => _checkoutOpened = true);
    } on PaymentApiException catch (error) {
      checkout.close();
      if (error.statusCode == 409 && mounted) await _refresh();
      if (mounted) setState(() => _error = error.message);
    } catch (_) {
      checkout.close();
      if (mounted) setState(() => _error = '收银台暂时无法打开，请查询付款结果后重试');
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final palette = AppPalette.of(context);
    final info = _info;
    final canPay =
        !_busy &&
        info?.available == true &&
        info?.amount != null &&
        ['sandbox', 'production'].contains(info?.environment) &&
        !_authorized;
    return Center(
      child: ConstrainedBox(
        constraints: const BoxConstraints(maxWidth: 430),
        child: Scaffold(
          backgroundColor: palette.canvas,
          appBar: AppBar(
            title: const Text('支付后开始分析'),
            backgroundColor: palette.canvas,
            surfaceTintColor: Colors.transparent,
            leading: GlassBackButton(
              onPressed: () => Navigator.maybePop(context),
            ),
          ),
          body: ListView(
            padding: const EdgeInsets.all(24),
            children: [
              const Icon(Icons.task_alt_rounded, size: 44),
              const SizedBox(height: 16),
              const Text(
                '保单已上传',
                style: TextStyle(fontSize: 25, fontWeight: FontWeight.w700),
              ),
              const SizedBox(height: 12),
              Text(
                widget.policyName ?? '已保存的保单',
                style: TextStyle(color: palette.muted),
              ),
              const SizedBox(height: 12),
              Text(
                '材料已保存，尚未开始分析。付款确认后再识别合同、整理条款并生成摘要。',
                style: TextStyle(color: palette.muted, height: 1.6),
              ),
              const SizedBox(height: 24),
              if (info != null)
                Container(
                  padding: const EdgeInsets.all(20),
                  decoration: BoxDecoration(
                    color: palette.surface,
                    borderRadius: BorderRadius.circular(24),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        info.subject,
                        style: const TextStyle(
                          fontSize: 18,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      const SizedBox(height: 12),
                      if (info.amount != null)
                        Text(
                          '¥${info.amount}',
                          style: const TextStyle(
                            fontSize: 30,
                            fontWeight: FontWeight.w700,
                          ),
                        ),
                      if (info.environment == 'sandbox') ...[
                        const SizedBox(height: 12),
                        const Text(
                          '沙箱测试 · 仅使用沙箱资金，不会真实扣款',
                          style: TextStyle(height: 1.5),
                        ),
                      ],
                      if (!info.available && !info.paid) ...[
                        const SizedBox(height: 12),
                        const Text('付款暂未开放，保单将保留，可稍后继续。'),
                      ],
                      if (info.message != null) ...[
                        const SizedBox(height: 10),
                        Text(
                          info.message!,
                          style: TextStyle(color: palette.muted, height: 1.5),
                        ),
                      ],
                      if (info.order != null) ...[
                        const SizedBox(height: 12),
                        SelectableText(
                          '订单号：${info.order!.id}',
                          style: TextStyle(fontSize: 12, color: palette.muted),
                        ),
                        const SizedBox(height: 8),
                        Text(
                          info.order!.status == 'CLOSED'
                              ? '订单已关闭，可重新发起付款'
                              : '请以查询到的付款结果为准',
                          style: TextStyle(fontSize: 12, color: palette.muted),
                        ),
                      ],
                    ],
                  ),
                ),
              if (_busy)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 20),
                  child: Center(child: CircularProgressIndicator()),
                ),
              if (_error != null)
                Padding(
                  padding: const EdgeInsets.symmetric(vertical: 16),
                  child: Semantics(
                    liveRegion: true,
                    child: Text(
                      _error!,
                      style: TextStyle(color: palette.ink, height: 1.5),
                    ),
                  ),
                ),
              if (_checkoutOpened)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 16),
                  child: Text(
                    '收银台已在新窗口打开。付款后回到这里查询；取消付款也可稍后继续。',
                    style: TextStyle(height: 1.6),
                  ),
                ),
              const SizedBox(height: 20),
              FilledButton.icon(
                key: const ValueKey('pay-for-analysis'),
                onPressed: canPay ? _pay : null,
                icon: const Icon(Icons.open_in_new),
                label: Text(
                  info?.environment == 'sandbox' ? '前往支付宝沙箱付款' : '前往支付宝付款',
                ),
              ),
              const SizedBox(height: 12),
              OutlinedButton(
                key: const ValueKey('check-analysis-payment'),
                onPressed: _busy ? null : () => _refresh(queryOrder: true),
                child: const Text('已付款，查询结果'),
              ),
              const SizedBox(height: 10),
              TextButton(
                key: const ValueKey('pay-later'),
                onPressed: () => Navigator.maybePop(context),
                child: const Text('稍后支付，返回保单列表'),
              ),
              const SizedBox(height: 12),
              Text(
                '返回列表不会删除材料，也不会开始分析。不要重复上传同一份保单。',
                textAlign: TextAlign.center,
                style: TextStyle(
                  fontSize: 12,
                  color: palette.muted,
                  height: 1.6,
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
