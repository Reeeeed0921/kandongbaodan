import 'dart:typed_data';
import 'dart:ui';
import 'package:flutter/material.dart';
import '../config/app_appearance.dart';
import 'package:image_picker/image_picker.dart';
import 'background_engine.dart';
import 'theme_preview.dart';

Future<void> showAdaptiveBackgroundSettings(
  BuildContext context,
  BackgroundEngine engine,
  VoidCallback onApplied,
) async {
  final draft = BackgroundEngine(persistence: false, autoLoad: false);
  draft.themeMode = engine.themeMode;
  draft.usePlainCanvas = engine.usePlainCanvas;
  draft.ready = draft
      .setSource(
        asset: engine.asset,
        bytes: engine.bytes,
        crop: engine.crop,
        save: false,
      )
      .then((_) {});
  try {
    if (!context.mounted) return;
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      isDismissible: true,
      enableDrag: true,
      showDragHandle: false,
      backgroundColor: AppPalette.of(context).canvas,
      barrierColor: Colors.black38,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(34)),
      ),
      clipBehavior: Clip.antiAlias,
      constraints: BoxConstraints(
        maxWidth: 430,
        maxHeight:
            MediaQuery.sizeOf(context).height -
            MediaQuery.paddingOf(context).top -
            8,
      ),
      builder: (_) =>
          _AppearanceSheet(draft: draft, engine: engine, onApplied: onApplied),
    );
  } finally {
    // Avoid disposing an image while the dismiss animation is still painting it.
    await Future<void>.delayed(const Duration(milliseconds: 320));
    draft.dispose();
  }
}

class _AppearanceSheet extends StatefulWidget {
  const _AppearanceSheet({
    required this.draft,
    required this.engine,
    required this.onApplied,
  });
  final BackgroundEngine draft;
  final BackgroundEngine engine;
  final VoidCallback onApplied;
  @override
  State<_AppearanceSheet> createState() => _AppearanceSheetState();
}

class _AppearanceSheetState extends State<_AppearanceSheet> {
  AppPalette get _palette => AppPalette(draft.themeMode == ThemeMode.dark);
  Color get _ink => _palette.ink;
  Color get _canvas => _palette.canvas;
  Color get _muted => _palette.muted;
  bool _busy = false;
  String? _error;
  BackgroundEngine get draft => widget.draft;

  Future<void> _pickWallpaper() async {
    if (_busy) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final photo = await ImagePicker().pickImage(source: ImageSource.gallery);
      if (photo == null) return;
      final data = await photo.readAsBytes();
      if (data.length > 24 * 1024 * 1024) {
        throw const FormatException('壁纸不能超过 24 MB');
      }
      if (!mounted) return;
      await _openPreview(asset: 'custom', bytes: data);
    } catch (error) {
      if (mounted) {
        setState(
          () => _error = error is FormatException ? error.message : '无法读取图片',
        );
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _openPreview({required String asset, Uint8List? bytes}) async {
    if (!mounted) return;
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: const Color(0xFF19191B),
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(30)),
      ),
      clipBehavior: Clip.antiAlias,
      builder: (previewContext) => SizedBox(
        height:
            MediaQuery.sizeOf(previewContext).height -
            MediaQuery.paddingOf(previewContext).top -
            8,
        child: ThemePreview(
          asset: asset,
          bytes: bytes,
          onApply: () async {
            Navigator.pop(previewContext);
            setState(() {
              _busy = true;
              _error = null;
            });
            final applied = await draft.setSource(
              asset: asset,
              bytes: bytes,
              save: false,
            );
            if (!mounted) return;
            if (applied) {
              draft.setTheme(ThemeMode.light);
              draft.setPlainCanvas(false);
              await _apply();
            } else {
              setState(() {
                _busy = false;
                _error = draft.error;
              });
            }
          },
        ),
      ),
    );
  }

  Future<void> _apply() async {
    if (_busy && !draft.usePlainCanvas && draft.image == null) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    final engine = widget.engine;
    final changed =
        draft.asset != engine.asset || !identical(draft.bytes, engine.bytes);
    // Never decode or change image sources when simply choosing the white theme.
    if (!draft.usePlainCanvas && changed) {
      final ok = await engine.setSource(
        asset: draft.asset,
        bytes: draft.bytes,
        crop: draft.crop,
        save: false,
      );
      if (!ok) {
        if (mounted) {
          setState(() {
            _busy = false;
            _error = engine.error;
          });
        }
        return;
      }
    } else if (!draft.usePlainCanvas) {
      engine.setCrop(draft.crop);
    }
    engine.setTheme(draft.themeMode);
    engine.setPlainCanvas(draft.usePlainCanvas);
    await engine.persist();
    widget.onApplied();
    if (!mounted) return;
    if (engine.storageWarning != null) {
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(engine.storageWarning!)));
    }
    Navigator.pop(context);
  }

  Widget _glassCircle(IconData icon, VoidCallback tap) => ClipOval(
    child: BackdropFilter(
      filter: ImageFilter.blur(sigmaX: 12, sigmaY: 12),
      child: SizedBox(
        width: 50,
        height: 50,
        child: IconButton(
          onPressed: tap,
          icon: Icon(icon, size: 25),
          color: _ink,
          style: IconButton.styleFrom(
            backgroundColor: _palette.soft.withValues(alpha: .72),
            side: const BorderSide(color: Color(0xFFE4E4E8)),
          ),
        ),
      ),
    ),
  );

  Widget _themeCard({
    required String label,
    required bool selected,
    required bool enabled,
    required bool dark,
    required VoidCallback onTap,
  }) => GestureDetector(
    onTap: enabled ? onTap : null,
    child: AnimatedContainer(
      duration: const Duration(milliseconds: 300),
      curve: Curves.easeOutCubic,
      width: 206,
      height: 272,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: _palette.surface,
        borderRadius: BorderRadius.circular(28),
        border: Border.all(
          color: selected ? _ink : _palette.stroke,
          width: selected ? 2 : 1,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(
            child: Container(
              decoration: BoxDecoration(
                color: dark ? const Color(0xFF111113) : const Color(0xFFF8F8FA),
                borderRadius: BorderRadius.circular(20),
              ),
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Container(
                      width: 104,
                      height: 12,
                      decoration: BoxDecoration(
                        color: dark ? Colors.white : const Color(0xFF19191B),
                        borderRadius: BorderRadius.circular(12),
                      ),
                    ),
                    const SizedBox(height: 20),
                    Expanded(
                      child: Container(
                        decoration: BoxDecoration(
                          color: dark
                              ? const Color(0xFF323236)
                              : const Color(0xFFEDEDF0),
                          borderRadius: BorderRadius.circular(16),
                        ),
                      ),
                    ),
                    const SizedBox(height: 14),
                    Row(
                      children: [
                        Expanded(
                          child: Container(
                            height: 18,
                            decoration: BoxDecoration(
                              color: dark
                                  ? const Color(0xFFC8C8CE)
                                  : const Color(0xFF19191B),
                              borderRadius: BorderRadius.circular(20),
                            ),
                          ),
                        ),
                        const SizedBox(width: 6),
                        Expanded(
                          child: Container(
                            height: 18,
                            decoration: BoxDecoration(
                              color: dark
                                  ? const Color(0xFF444448)
                                  : const Color(0xFFD9D9DE),
                              borderRadius: BorderRadius.circular(20),
                            ),
                          ),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            ),
          ),
          const SizedBox(height: 12),
          Row(
            children: [
              Expanded(
                child: Text(
                  label,
                  style: TextStyle(fontWeight: FontWeight.w800, color: _ink),
                ),
              ),
              if (selected)
                Icon(Icons.check_circle_outline_rounded, color: _ink, size: 21),
            ],
          ),
        ],
      ),
    ),
  );

  Widget _addCard() => InkWell(
    onTap: _busy ? null : _pickWallpaper,
    borderRadius: BorderRadius.circular(28),
    child: Container(
      width: 206,
      height: 272,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: _palette.surface,
        borderRadius: BorderRadius.circular(28),
        border: Border.all(color: _palette.stroke),
      ),
      child: Column(
        children: [
          Expanded(
            child: Container(
              decoration: BoxDecoration(
                color: _palette.soft,
                borderRadius: BorderRadius.circular(20),
              ),
              child: Center(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(Icons.add_rounded, size: 42, color: _ink),
                    SizedBox(height: 12),
                    Text(
                      '添加壁纸',
                      style: TextStyle(
                        fontWeight: FontWeight.w700,
                        color: _ink,
                      ),
                    ),
                  ],
                ),
              ),
            ),
          ),
          const SizedBox(height: 12),
          Align(
            alignment: Alignment.centerLeft,
            child: Text(
              '自定义',
              style: TextStyle(fontWeight: FontWeight.w800, color: _ink),
            ),
          ),
        ],
      ),
    ),
  );

  Widget _savedWallpaper() {
    final data = draft.bytes;
    if (data == null) return const SizedBox.shrink();
    return GestureDetector(
      onTap: _busy ? null : () => _openPreview(asset: 'custom', bytes: data),
      child: Container(
        width: 206,
        height: 272,
        padding: const EdgeInsets.all(10),
        decoration: BoxDecoration(
          color: Colors.white,
          borderRadius: BorderRadius.circular(28),
          border: Border.all(
            color: !draft.usePlainCanvas ? _ink : _palette.stroke,
            width: !draft.usePlainCanvas ? 2 : 1,
          ),
        ),
        child: Column(
          children: [
            Expanded(
              child: ClipRRect(
                borderRadius: BorderRadius.circular(20),
                child: Image.memory(
                  data,
                  fit: BoxFit.cover,
                  width: double.infinity,
                ),
              ),
            ),
            const SizedBox(height: 12),
            Align(
              alignment: Alignment.centerLeft,
              child: Text(
                '我的壁纸',
                style: TextStyle(fontWeight: FontWeight.w800, color: _ink),
              ),
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) => ListenableBuilder(
    listenable: draft,
    builder: (context, _) => Theme(
      data: monochromeTheme(
        draft.themeMode == ThemeMode.dark ? Brightness.dark : Brightness.light,
      ),
      child: ColoredBox(
        color: _canvas,
        child: SafeArea(
          child: SizedBox(
            height: MediaQuery.sizeOf(context).height * .88,
            child: Column(
              children: [
                Padding(
                  padding: const EdgeInsets.fromLTRB(20, 18, 20, 8),
                  child: Row(
                    children: [
                      _glassCircle(
                        Icons.close_rounded,
                        () => Navigator.pop(context),
                      ),
                      Expanded(
                        child: Text(
                          '外观',
                          textAlign: TextAlign.center,
                          style: TextStyle(
                            fontSize: 24,
                            fontWeight: FontWeight.w800,
                            color: _ink,
                          ),
                        ),
                      ),
                      _glassCircle(Icons.add_rounded, _pickWallpaper),
                    ],
                  ),
                ),
                Expanded(
                  child: ListView(
                    children: [
                      Padding(
                        padding: EdgeInsets.fromLTRB(22, 18, 22, 18),
                        child: Text(
                          '选择应用主题',
                          style: TextStyle(color: _muted, fontSize: 14),
                        ),
                      ),
                      SizedBox(
                        height: 280,
                        child: ListView(
                          scrollDirection: Axis.horizontal,
                          padding: const EdgeInsets.symmetric(horizontal: 22),
                          children: [
                            _themeCard(
                              label: '白色',
                              selected:
                                  draft.usePlainCanvas &&
                                  draft.themeMode != ThemeMode.dark,
                              enabled: !_busy,
                              dark: false,
                              onTap: () {
                                draft.setTheme(ThemeMode.light);
                                draft.setPlainCanvas(true);
                              },
                            ),
                            const SizedBox(width: 12),
                            _themeCard(
                              label: '黑色',
                              selected:
                                  draft.usePlainCanvas &&
                                  draft.themeMode == ThemeMode.dark,
                              enabled: !_busy,
                              dark: true,
                              onTap: () {
                                draft.setTheme(ThemeMode.dark);
                                draft.setPlainCanvas(true);
                              },
                            ),
                            const SizedBox(width: 12),
                            _addCard(),
                            if (draft.bytes != null) ...[
                              const SizedBox(width: 12),
                              _savedWallpaper(),
                            ],
                          ],
                        ),
                      ),
                      Padding(
                        padding: EdgeInsets.fromLTRB(22, 16, 22, 0),
                        child: Text(
                          '左右滑动选择外观。壁纸仅在主动应用后显示。',
                          style: TextStyle(
                            color: _muted,
                            fontSize: 12,
                            height: 1.5,
                          ),
                        ),
                      ),
                      if (_error != null)
                        Padding(
                          padding: const EdgeInsets.fromLTRB(22, 14, 22, 0),
                          child: Text(
                            _error!,
                            style: const TextStyle(color: Color(0xFFAB4945)),
                          ),
                        ),
                    ],
                  ),
                ),
                Padding(
                  padding: const EdgeInsets.fromLTRB(22, 12, 22, 24),
                  child: SizedBox(
                    width: double.infinity,
                    height: 54,
                    child: FilledButton(
                      onPressed: _busy ? null : _apply,
                      style: FilledButton.styleFrom(
                        backgroundColor: _ink,
                        foregroundColor: _palette.inverse,
                        shape: const StadiumBorder(),
                      ),
                      child: Text(
                        _busy ? '处理中…' : '应用',
                        style: const TextStyle(
                          fontSize: 16,
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    ),
  );
}
