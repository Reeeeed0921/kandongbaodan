import 'dart:convert';

import 'package:shared_preferences/shared_preferences.dart';

class DemoAccountStore {
  DemoAccountStore._();

  static final DemoAccountStore instance = DemoAccountStore._();

  static const String demoReportId = 'demo_report_001';

  static const String _keyPrefix = 'policy_lens_demo_v1_';

  SharedPreferences? _prefs;

  Future<void> initialize() async {
    _prefs ??= await SharedPreferences.getInstance();
  }

  SharedPreferences get _storage {
    final prefs = _prefs;
    if (prefs == null) {
      throw StateError('请先调用 DemoAccountStore.initialize()');
    }
    return prefs;
  }

  // ---------------- 会员及免费权益 ----------------

  bool get isMember => _storage.getBool('${_keyPrefix}is_member') ?? false;

  int get freeCredits => _storage.getInt('${_keyPrefix}free_credits') ?? 1;

  bool get canUnlockForFree => isMember || freeCredits > 0;

  String get benefitLabel {
    if (isMember) return '会员无限次免费';
    if (freeCredits > 0) return '新人免费体验 · 剩余 $freeCredits 次';
    return '单次解锁 ¥9.9';
  }

  // 仅用于前端演示，不代表真实会员购买成功。
  Future<void> setDemoMember(bool value) async {
    await _storage.setBool('${_keyPrefix}is_member', value);
  }

  // ---------------- 个人信息 ----------------

  Map<String, dynamic>? get savedProfile {
    final raw = _storage.getString('${_keyPrefix}profile');

    if (raw == null) return null;

    try {
      return Map<String, dynamic>.from(jsonDecode(raw) as Map);
    } catch (_) {
      return null;
    }
  }

  Future<void> saveProfile(Map<String, dynamic> profile) async {
    await _storage.setString('${_keyPrefix}profile', jsonEncode(profile));
  }

  Future<void> deleteProfile() async {
    await _storage.remove('${_keyPrefix}profile');
  }

  // ---------------- 报告记录 ----------------

  List<Map<String, dynamic>> get reports {
    final raw = _storage.getString('${_keyPrefix}reports');
    if (raw == null) return [];

    try {
      final decoded = jsonDecode(raw) as List;
      return decoded
          .map((item) => Map<String, dynamic>.from(item as Map))
          .toList();
    } catch (_) {
      return [];
    }
  }

  Map<String, dynamic>? findReport(String reportId) {
    for (final report in reports) {
      if (report['report_id'] == reportId) return report;
    }
    return null;
  }

  bool isUnlocked(String reportId) => findReport(reportId)?['unlocked'] == true;

  Future<void> _saveReports(List<Map<String, dynamic>> items) async {
    await _storage.setString('${_keyPrefix}reports', jsonEncode(items));
  }

  /// 分析完成后，保存待解锁报告。
  /// 已解锁的报告不会被重新锁定。
  Future<void> savePendingReport({
    required String reportId,
    String policyName = '平安 XX 重大疾病保险',
  }) async {
    final items = reports;

    final existingIndex = items.indexWhere(
      (item) => item['report_id'] == reportId,
    );

    if (existingIndex >= 0) return;

    items.insert(0, {
      'report_id': reportId,
      'policy_name': policyName,
      'created_at': DateTime.now().toIso8601String(),
      'unlocked': false,
      'unlock_method': null,
      'demo': true,
    });

    await _saveReports(items);
  }

  /// 使用会员权益或新人免费次数解锁。
  /// 已解锁则直接返回，不重复扣费。
  Future<bool> unlockWithBenefits(String reportId) async {
    if (isUnlocked(reportId)) return true;
    if (!canUnlockForFree) return false;

    await savePendingReport(reportId: reportId);

    final items = reports;
    final index = items.indexWhere((item) => item['report_id'] == reportId);

    if (index < 0) return false;

    final method = isMember ? 'demo_member' : 'demo_free_credit';

    // 演示环境，无真实交易与账户核验。
    items[index]['unlocked'] = true;
    items[index]['unlock_method'] = method;

    await _saveReports(items);

    if (!isMember) {
      await _storage.setInt('${_keyPrefix}free_credits', freeCredits - 1);
    }

    return true;
  }

  /// 只供模拟支付成功按钮调用。
  /// 正式环境必须改为服务端确认订单后解锁。
  Future<void> unlockWithDemoPayment(String reportId) async {
    if (isUnlocked(reportId)) return;

    await savePendingReport(reportId: reportId);

    final items = reports;
    final index = items.indexWhere((item) => item['report_id'] == reportId);

    if (index < 0) return;

    items[index]['unlocked'] = true;
    items[index]['unlock_method'] = 'demo_payment';

    await _saveReports(items);
  }

  // ---------------- 首次保存提示 ----------------

  bool get hasShownSaveNotice =>
      _storage.getBool('${_keyPrefix}save_notice_shown') ?? false;

  Future<bool> claimFirstSaveNotice() async {
    if (hasShownSaveNotice) return false;

    await _storage.setBool('${_keyPrefix}save_notice_shown', true);

    return true;
  }
}
