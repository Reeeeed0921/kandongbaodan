import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/pages/my_reports_page.dart';
import 'package:policy_lens/services/policy_api.dart';

Map<String, dynamic> record({String status = 'ready', Object? info}) => {
  'policy_id': 'p1',
  'original_filename': '测试保单.pdf',
  'status': status,
  'summary_info': info,
};
Map<String, dynamic> field(String status, [String? value]) => {
  'status': status,
  'value': value,
};
Map<String, dynamic> info({
  String status = 'available',
  String insurerStatus = 'found',
  String typeStatus = 'found',
  String? type = 'critical_illness',
}) => {
  'status': status,
  'insurer': field(insurerStatus, insurerStatus == 'found' ? '测试保险公司' : null),
  'insurance_type': field(typeStatus, typeStatus == 'found' ? type : null),
};
http.Response response(Object body) =>
    http.Response.bytes(utf8.encode(jsonEncode(body)), 200);

void main() {
  test('confirmed values and enum labels are read from list metadata', () {
    expect(
      PolicyRecord.fromJson(record(info: info())).basicInfoLabel,
      '测试保险公司 · 重大疾病保险',
    );
    expect(
      PolicyRecord.fromJson(record(info: info(type: 'other'))).basicInfoLabel,
      '测试保险公司 · 其他保险',
    );
    expect(
      PolicyRecord.fromJson(
        record(info: info(type: 'invented_type')),
      ).basicInfoLabel,
      '测试保险公司 · 险种待核对',
    );
  });
  test(
    'pending, absent, failed and legacy metadata are not reported as unprovided',
    () {
      expect(
        PolicyRecord.fromJson(
          record(info: info(status: 'pending')),
        ).basicInfoLabel,
        '保险公司、险种分析中',
      );
      expect(
        PolicyRecord.fromJson(
          record(info: info(status: 'not_generated')),
        ).basicInfoLabel,
        '摘要待生成，暂未获取公司与险种',
      );
      expect(
        PolicyRecord.fromJson(
          record(info: info(status: 'unavailable')),
        ).basicInfoLabel,
        '基础信息暂不可用',
      );
      expect(PolicyRecord.fromJson(record()).basicInfoLabel, '摘要信息待同步');
      expect(
        PolicyRecord.fromJson(record(status: 'processing')).basicInfoLabel,
        '保险公司、险种分析中',
      );
      expect(
        PolicyRecord.fromJson(record(status: 'failed')).basicInfoLabel,
        '基础信息暂不可用',
      );
      expect(
        PolicyRecord.fromJson(
          record(info: 'malformed optional field'),
        ).basicInfoLabel,
        '摘要信息待同步',
      );
    },
  );
  test('individual fact states do not borrow unconfirmed or blank values', () {
    expect(
      PolicyRecord.fromJson(
        record(
          info: info(insurerStatus: 'not_found', typeStatus: 'unclear'),
        ),
      ).basicInfoLabel,
      '未识别到保险公司 · 险种待核对',
    );
    expect(
      PolicyRecord.fromJson(
        record(
          info: info(
            insurerStatus: 'missing_material',
            typeStatus: 'not_found',
          ),
        ),
      ).basicInfoLabel,
      '保险公司需补充材料 · 未识别到险种',
    );
    final untrusted = info();
    untrusted['insurer'] = field('unclear', '不能显示的公司名');
    untrusted['insurance_type'] = field('found', ' ');
    expect(
      PolicyRecord.fromJson(record(info: untrusted)).basicInfoLabel,
      '保险公司待核对 · 险种待核对',
    );
  });
  for (final width in [320.0, 430.0]) {
    testWidgets(
      'My cards display cached data in one request and update on refresh, width $width',
      (tester) async {
        tester.view.physicalSize = Size(width, 900);
        tester.view.devicePixelRatio = 1;
        addTearDown(tester.view.reset);
        var calls = 0;
        var available = false;
        final api = PolicyApi(
          client: MockClient((request) async {
            expect(request.method, 'GET');
            expect(request.url.path, '/api/v1/policies');
            calls++;
            return response({
              'policies': [
                record(
                  info: available ? info() : info(status: 'not_generated'),
                ),
                {
                  ...record(info: info(type: 'other')),
                  'policy_id': 'p2',
                  'original_filename': '机动车保单.pdf',
                },
              ],
            });
          }),
        );
        await tester.pumpWidget(MaterialApp(home: MyReportsPage(api: api)));
        await tester.pumpAndSettle();
        await tester.scrollUntilVisible(find.text('摘要待生成，暂未获取公司与险种'), 150);
        expect(find.text('测试保险公司 · 其他保险'), findsOneWidget);
        expect(find.textContaining('未提供'), findsNothing);
        expect(calls, 1);
        available = true;
        await tester
            .widget<RefreshIndicator>(find.byType(RefreshIndicator))
            .onRefresh();
        await tester.pumpAndSettle();
        expect(calls, 2);
        expect(
          find.byType(Scrollable),
          findsWidgets,
          reason: tester
              .widgetList<Text>(find.byType(Text))
              .map((t) => t.data ?? t.textSpan?.toPlainText())
              .join(' / '),
        );
        await tester.scrollUntilVisible(find.text('测试保险公司 · 重大疾病保险'), 150);
        expect(calls, 2);
        expect(find.text('摘要待生成，暂未获取公司与险种'), findsNothing);
        expect(tester.takeException(), isNull);
      },
    );
  }
}
