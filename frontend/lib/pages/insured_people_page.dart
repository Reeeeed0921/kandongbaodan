import 'dart:ui';
import 'membership_page.dart';

import 'package:flutter/material.dart';
import '../config/app_appearance.dart';
import 'package:image_picker/image_picker.dart';

import '../widgets/insured_home_shell.dart';
import '../background/background_engine.dart';
import '../background/background_settings.dart';

class InsuredPeoplePage extends StatelessWidget {
  const InsuredPeoplePage({super.key, required this.state});
  final InsuredUiState state;

  Future<void> _add(BuildContext context) async {
    final name = TextEditingController();
    String relation = '';
    bool pet = false;
    final result = await showDialog<InsuredPerson>(
      context: context,
      builder: (context) => StatefulBuilder(
        builder: (context, setState) => AlertDialog(
          title: const Text('添加参保者'),
          content: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                TextField(
                  controller: name,
                  maxLength: 20,
                  autofocus: true,
                  decoration: const InputDecoration(labelText: '姓名或昵称'),
                ),
                const SizedBox(height: 12),
                DropdownButtonFormField<String>(
                  initialValue: '',
                  decoration: const InputDecoration(labelText: '关系（可不填）'),
                  items: const [
                    DropdownMenuItem(value: '', child: Text('不填写')),
                    DropdownMenuItem(value: '本人', child: Text('本人')),
                    DropdownMenuItem(value: '配偶', child: Text('配偶')),
                    DropdownMenuItem(value: '孩子', child: Text('孩子')),
                    DropdownMenuItem(value: '父母', child: Text('父母')),
                    DropdownMenuItem(value: '其他', child: Text('其他')),
                  ],
                  onChanged: (value) => relation = value ?? '',
                ),
                SwitchListTile(
                  contentPadding: EdgeInsets.zero,
                  title: const Text('这是宠物'),
                  value: pet,
                  onChanged: (value) => setState(() => pet = value),
                ),
              ],
            ),
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('取消'),
            ),
            FilledButton(
              onPressed: () {
                final text = name.text.trim();
                if (text.isEmpty) return;
                Navigator.pop(
                  context,
                  InsuredPerson(name.text.trim(), relation),
                );
              },
              child: const Text('添加'),
            ),
          ],
        ),
      ),
    );
    // Dispose after the dialog's exit animation has released its text field.
    await Future<void>.delayed(const Duration(milliseconds: 300));
    name.dispose();
    if (result != null) {
      state.people.add(result);
      state.update();
    }
  }

  Future<void> _backgrounds(BuildContext context) async {
    if (!adaptiveBackgroundEnabled) return _legacyBackgrounds(context);
    await showAdaptiveBackgroundSettings(context, state.backgroundEngine, () {
      state.background = state.backgroundEngine.asset;
      state.localBackground = state.backgroundEngine.bytes;
      state.update();
    });
  }

  Future<void> _legacyBackgrounds(BuildContext context) async {
    await showModalBottomSheet<void>(
      context: context,
      showDragHandle: true,
      constraints: const BoxConstraints(maxWidth: 430),
      builder: (sheetContext) => SafeArea(
        child: Padding(
          padding: const EdgeInsets.fromLTRB(24, 0, 24, 24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text(
                '选择背景',
                style: TextStyle(fontSize: 22, fontWeight: FontWeight.w600),
              ),
              const SizedBox(height: 18),
              Row(
                children: [
                  for (final item in [('pudding', '布丁'), ('caramel', '焦糖')])
                    Expanded(
                      child: Padding(
                        padding: const EdgeInsets.only(right: 12),
                        child: InkWell(
                          borderRadius: BorderRadius.circular(20),
                          onTap: () {
                            state.background =
                                'assets/backgrounds/${item.$1}.jpg';
                            state.localBackground = null;
                            state.update();
                            Navigator.pop(sheetContext);
                          },
                          child: Material(
                            type: MaterialType.transparency,
                            child: Column(
                              children: [
                                ClipRRect(
                                  borderRadius: BorderRadius.circular(20),
                                  child: Image.asset(
                                    'assets/backgrounds/${item.$1}.jpg',
                                    height: 130,
                                    width: double.infinity,
                                    fit: BoxFit.cover,
                                  ),
                                ),
                                const SizedBox(height: 8),
                                Text(item.$2),
                              ],
                            ),
                          ),
                        ),
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 18),
              ListTile(
                contentPadding: EdgeInsets.zero,
                leading: const Icon(Icons.photo_library_outlined),
                title: const Text('从本地相册选择'),
                onTap: () async {
                  Navigator.pop(sheetContext);
                  try {
                    final photo = await ImagePicker().pickImage(
                      source: ImageSource.gallery,
                      maxWidth: 2400,
                      imageQuality: 90,
                    );
                    if (photo == null) return;
                    final bytes = await photo.readAsBytes();
                    if (!context.mounted) return;
                    // Reject files the browser cannot decode before replacing the background.
                    final codec = await instantiateImageCodec(bytes);
                    final frame = await codec.getNextFrame();
                    frame.image.dispose();
                    codec.dispose();
                    if (!context.mounted) return;
                    state.localBackground = bytes;
                    state.update();
                  } catch (_) {
                    if (context.mounted) {
                      ScaffoldMessenger.of(context).showSnackBar(
                        const SnackBar(content: Text('无法读取图片，请重新选择')),
                      );
                    }
                  }
                },
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) => Theme(
    data: Theme.of(context).copyWith(
      textTheme: Theme.of(context).textTheme.apply(fontFamily: 'InsuredSans'),
    ),
    child: Scaffold(
      backgroundColor: AppPalette.of(context).canvas,
      body: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 430),
          child: InsuredBackground(
            state: state,
            blurSigma: 48,
            softened: true,
            child: SafeArea(
              child: ListenableBuilder(
                listenable: state,
                builder: (context, _) => SingleChildScrollView(
                  padding: const EdgeInsets.fromLTRB(22, 10, 22, 32),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          IconButton.filledTonal(
                            tooltip: '关闭参保者页',
                            style: IconButton.styleFrom(
                              backgroundColor: Colors.white.withValues(
                                alpha: .36,
                              ),
                            ),
                            onPressed: () => Navigator.pop(context),
                            icon: Icon(
                              Icons.close,
                              color: Theme.of(context).colorScheme.onSurface,
                            ),
                          ),
                          TextButton(
                            onPressed: () => Navigator.push(
                              context,
                              MaterialPageRoute<void>(
                                builder: (_) => const MembershipPage(),
                              ),
                            ),
                            style: TextButton.styleFrom(
                              foregroundColor: Theme.of(
                                context,
                              ).colorScheme.onSurface,
                              backgroundColor: Colors.white.withValues(
                                alpha: .30,
                              ),
                              side: BorderSide(
                                color: Colors.white.withValues(alpha: .42),
                              ),
                            ),
                            child: const Text('升级会员'),
                          ),
                        ],
                      ),
                      const SizedBox(height: 26),
                      Center(
                        child: PersonAvatar(
                          person: state.people[state.selected],
                          size: 88,
                        ),
                      ),
                      const SizedBox(height: 14),
                      Text(
                        state.people[state.selected].name,
                        textAlign: TextAlign.center,
                        style: TextStyle(
                          color: Theme.of(context).colorScheme.onSurface,
                          fontSize: 28,
                          fontWeight: FontWeight.w600,
                        ),
                      ),

                      const SizedBox(height: 32),
                      ClipRRect(
                        borderRadius: BorderRadius.circular(30),
                        child: BackdropFilter(
                          filter: ImageFilter.blur(sigmaX: 18, sigmaY: 18),
                          child: Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 12,
                              vertical: 10,
                            ),
                            decoration: BoxDecoration(
                              gradient: LinearGradient(
                                begin: Alignment.topLeft,
                                end: Alignment.bottomRight,
                                colors: [
                                  AppPalette.of(
                                    context,
                                  ).surface.withValues(alpha: .82),
                                  AppPalette.of(
                                    context,
                                  ).surface.withValues(alpha: .70),
                                  AppPalette.of(
                                    context,
                                  ).surface.withValues(alpha: .76),
                                ],
                              ),
                              borderRadius: BorderRadius.circular(30),
                              border: Border.all(
                                color: Colors.white.withValues(alpha: .52),
                                width: .8,
                              ),
                            ),
                            child: Material(
                              type: MaterialType.transparency,
                              child: Column(
                                children: [
                                  for (var i = 0; i < state.people.length; i++)
                                    Semantics(
                                      selected: state.selected == i,
                                      child: ListTile(
                                        minVerticalPadding: 12,
                                        leading: PersonAvatar(
                                          person: state.people[i],
                                          size: 42,
                                        ),
                                        title: Text(
                                          state.people[i].name,
                                          style: TextStyle(
                                            color: AppPalette.of(context).ink,
                                            fontWeight: FontWeight.w500,
                                          ),
                                        ),
                                        subtitle:
                                            state.people[i].relation.isEmpty
                                            ? null
                                            : Text(
                                                state.people[i].relation,
                                                style: TextStyle(
                                                  fontSize: 12,
                                                  color: AppPalette.of(
                                                    context,
                                                  ).muted,
                                                ),
                                              ),
                                        trailing: state.selected == i
                                            ? Container(
                                                width: 22,
                                                height: 22,
                                                decoration: BoxDecoration(
                                                  shape: BoxShape.circle,
                                                  color: AppPalette.of(
                                                    context,
                                                  ).ink,
                                                ),
                                                child: Icon(
                                                  Icons.check,
                                                  size: 17,
                                                  color: AppPalette.of(
                                                    context,
                                                  ).inverse,
                                                  semanticLabel: '已选中',
                                                ),
                                              )
                                            : null,
                                        onTap: () {
                                          state.selected = i;
                                          state.update();
                                        },
                                      ),
                                    ),
                                  ListTile(
                                    leading: const SizedBox(
                                      width: 42,
                                      height: 42,
                                      child: Icon(Icons.add),
                                    ),
                                    title: const Text('添加参保者'),
                                    onTap: () => _add(context),
                                  ),
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(height: 18),
                      Center(
                        child: TextButton.icon(
                          onPressed: () => _backgrounds(context),
                          icon: const Icon(Icons.wallpaper_outlined, size: 18),
                          label: const Text('更换背景'),
                          style: TextButton.styleFrom(
                            foregroundColor: AppPalette.of(context).ink,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    ),
  );
}
