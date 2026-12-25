import 'dart:convert';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:policy_lens/models/policy_models.dart';
import 'package:policy_lens/pages/policy_upload_confirm_page.dart';
import 'package:policy_lens/services/policy_api.dart';
import 'package:policy_lens/widgets/insured_person_form.dart';
import 'package:policy_lens/widgets/policy_insured_person.dart';

void main() {
  testWidgets('custom relationship expands, validates, and retains its draft', (
    tester,
  ) async {
    final key = GlobalKey<InsuredPersonFormState>();
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(child: InsuredPersonForm(key: key)),
        ),
      ),
    );
    expect(
      find.byKey(const ValueKey('insured-custom-relationship')),
      findsNothing,
    );
    await tester.enterText(find.byKey(const ValueKey('insured-name')), ' 张建国 ');
    await tester.tap(find.byKey(const ValueKey('relation-自定义')));
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey('insured-custom-relationship')),
      findsOneWidget,
    );
    expect(key.currentState!.validateAndRead(), isNull);
    await tester.pump();
    expect(find.text('请填写自定义关系'), findsOneWidget);
    await tester.enterText(
      find.byKey(const ValueKey('insured-custom-relationship')),
      ' 舅舅 ',
    );
    expect(key.currentState!.validateAndRead()!.label, '舅舅 · 张建国');
    await tester.tap(find.byKey(const ValueKey('relation-父亲')));
    await tester.pumpAndSettle();
    expect(
      find.byKey(const ValueKey('insured-custom-relationship')),
      findsNothing,
    );
    expect(key.currentState!.validateAndRead()!.relationship, '父亲');
    await tester.tap(find.byKey(const ValueKey('relation-自定义')));
    await tester.pumpAndSettle();
    expect(key.currentState!.validateAndRead()!.relationship, '舅舅');
  });

  testWidgets('existing custom person fills the same validated form', (
    tester,
  ) async {
    final key = GlobalKey<InsuredPersonFormState>();
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: InsuredPersonForm(
              key: key,
              savedPeople: const [
                InsuredPersonInfo(name: '林女士', relationship: '监护人'),
              ],
            ),
          ),
        ),
      ),
    );
    await tester.tap(find.text('选择已保存的人'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('林女士'));
    await tester.pumpAndSettle();
    expect(key.currentState!.validateAndRead()!.label, '监护人 · 林女士');
    expect(
      find.byKey(const ValueKey('insured-custom-relationship')),
      findsOneWidget,
    );
  });

  testWidgets(
    'confirmation stays usable on small screens and returns assignment with files',
    (tester) async {
      tester.view.physicalSize = const Size(375, 812);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.reset);
      ConfirmedPolicyUpload? confirmed;
      await tester.pumpWidget(
        MaterialApp(
          home: Builder(
            builder: (context) => Scaffold(
              body: TextButton(
                onPressed: () async {
                  confirmed = await Navigator.push(
                    context,
                    MaterialPageRoute<ConfirmedPolicyUpload>(
                      builder: (_) => PolicyUploadConfirmPage(
                        attachments: [
                          UploadAttachment(
                            name: '合同.pdf',
                            bytes: Uint8List.fromList([1]),
                          ),
                        ],
                      ),
                    ),
                  );
                },
                child: const Text('开始'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('开始'));
      await tester.pumpAndSettle();
      await tester.enterText(find.byKey(const ValueKey('insured-name')), '张明');
      await tester.ensureVisible(find.byKey(const ValueKey('relation-自定义')));
      await tester.tap(find.byKey(const ValueKey('relation-自定义')));
      await tester.pumpAndSettle();
      await tester.ensureVisible(
        find.byKey(const ValueKey('insured-custom-relationship')),
      );
      await tester.enterText(
        find.byKey(const ValueKey('insured-custom-relationship')),
        '朋友',
      );
      await tester.ensureVisible(find.text('确认并上传'));
      await tester.tap(find.text('确认并上传'));
      await tester.pumpAndSettle();
      expect(confirmed!.insuredPerson.label, '朋友 · 张明');
      expect(confirmed!.attachments.single.name, '合同.pdf');
      expect(tester.takeException(), isNull);
    },
  );

  test(
    'upload includes filing label and edit uses authenticated PATCH',
    () async {
      var sawUpload = false;
      final api = PolicyApi(
        baseUrl: 'http://localhost:8001',
        accessToken: () => 'test-token',
        client: MockClient((request) async {
          expect(request.headers['Authorization'], 'Bearer test-token');
          if (request.method == 'POST') {
            final body = utf8.decode(request.bodyBytes, allowMalformed: true);
            expect(body, contains('name="insured_name"'));
            expect(body, contains('张建国'));
            expect(body, contains('舅舅'));
            sawUpload = true;
            return http.Response(
              jsonEncode({
                'policy_id': 'p1',
                'original_filename': 'demo.pdf',
                'status': 'uploaded',
                'insured_person': {'name': '张建国', 'relationship': '舅舅'},
              }),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            );
          }
          expect(request.method, 'PATCH');
          expect(request.url.path, '/api/v1/policies/p1/insured-person');
          expect(jsonDecode(request.body), {
            'name': '张明',
            'relationship': '本人',
          });
          return http.Response(
            jsonEncode({
              'insured_person': {'name': '张明', 'relationship': '本人'},
            }),
            200,
            headers: {'content-type': 'application/json; charset=utf-8'},
          );
        }),
      );
      final uploaded = await api.uploadFiles(
        [
          UploadAttachment(name: 'demo.pdf', bytes: Uint8List.fromList([1])),
        ],
        insuredPerson: const InsuredPersonInfo(name: '张建国', relationship: '舅舅'),
      );
      expect(sawUpload, isTrue);
      expect(uploaded.insuredPerson!.label, '舅舅 · 张建国');
      final saved = await api.updateInsuredPerson(
        'p1',
        const InsuredPersonInfo(name: '张明', relationship: '本人'),
      );
      expect(saved.label, '本人 · 张明');
    },
  );

  test(
    'saved people only come from explicit policy labels and are deduplicated',
    () {
      const person = InsuredPersonInfo(name: '张明', relationship: '朋友');
      final people = savedInsuredPeople(const [
        PolicyRecord(
          policyId: 'p1',
          originalFilename: '父亲合同.pdf',
          status: 'ready',
        ),
        PolicyRecord(
          policyId: 'p2',
          originalFilename: '合同.pdf',
          status: 'ready',
          insuredPerson: person,
        ),
        PolicyRecord(
          policyId: 'p3',
          originalFilename: '合同.pdf',
          status: 'ready',
          insuredPerson: person,
        ),
      ]);
      expect(people.single.label, '朋友 · 张明');
    },
  );
}
