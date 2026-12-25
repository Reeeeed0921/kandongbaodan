import 'dart:math' as math;
import 'dart:ui';

import 'package:flutter/material.dart';

import 'dock_symbols.dart';

@immutable
class GlassDockItem {
  const GlassDockItem({
    required this.id,
    required this.icon,
    required this.label,
    this.selectedIcon,
    this.symbol,
  });
  final String id;
  final IconData icon;
  final IconData? selectedIcon;
  final DockSymbol? symbol;
  final String label;
}

/// Material properties are independent of the destinations and their count.
@immutable
class GlassDockStyle {
  const GlassDockStyle({
    this.height = 58,
    this.margin = const EdgeInsets.fromLTRB(24, 0, 24, 8),
    this.blurSigma = 16,
    this.minimumItemWidth = 56,
    this.selectedMaxWidth = 76,
    this.iconSize = 24,
    this.labelSize = 10,
    this.silver = false,
    this.dark = false,
    this.foreground = const Color(0xFF4B4D45),
    this.selectedForeground = const Color(0xFF252820),
    this.selectedTint = const Color(0x203B3B2E),
    this.tint = const Color(0x24FFFEF7),
    this.highlight = const Color(0x99FFFFFF),
  }) : assert(height >= 48),
       assert(minimumItemWidth >= 44),
       assert(blurSigma >= 0);

  /// Light material used on the account tab; wallpaper tabs retain their own style.
  const GlassDockStyle.revolutLight({this.dark = false})
    : height = 64,
      margin = const EdgeInsets.fromLTRB(18, 0, 18, 10),
      blurSigma = 22,
      minimumItemWidth = 56,
      selectedMaxWidth = 96,
      iconSize = 25,
      labelSize = 11,
      silver = true,
      foreground = dark ? const Color(0xFFB0B0B8) : const Color(0xFF88888E),
      selectedForeground = dark
          ? const Color(0xFFF5F5F7)
          : const Color(0xFF17171A),
      selectedTint = dark ? const Color(0x33FFFFFF) : const Color(0x66BDBDC5),
      tint = dark ? const Color(0x99303034) : const Color(0x66D4D4D9),
      highlight = dark ? const Color(0x40FFFFFF) : const Color(0xFFFFFFFF);

  final double height;
  final EdgeInsets margin;
  final double blurSigma;
  final double minimumItemWidth;
  final double selectedMaxWidth;
  final double iconSize;
  final double labelSize;
  final bool silver;
  final bool dark;
  final Color foreground;
  final Color selectedForeground;
  final Color selectedTint;
  final Color tint;
  final Color highlight;

  double bottomClearance(BuildContext context) =>
      height + margin.vertical + MediaQuery.viewPaddingOf(context).bottom;
}

/// A floating, backdrop-sampling Dock. Its parent must paint content behind it
/// (for Scaffold use extendBody: true), and pad scroll content at its end.
class GlassBottomNavigation extends StatefulWidget {
  const GlassBottomNavigation({
    super.key,
    required this.items,
    required this.selectedPageIndex,
    required this.onPageChanged,
    this.style = const GlassDockStyle(),
  }) : assert(items.length > 0),
       assert(selectedPageIndex >= 0 && selectedPageIndex < items.length);

  final List<GlassDockItem> items;
  final int selectedPageIndex;
  final ValueChanged<int> onPageChanged;
  final GlassDockStyle style;

  @override
  State<GlassBottomNavigation> createState() => _GlassBottomNavigationState();
}

class _GlassBottomNavigationState extends State<GlassBottomNavigation> {
  final _scroll = ScrollController();
  double _itemWidth = 0;

  @override
  void initState() {
    super.initState();
    _revealSelected();
  }

  @override
  void didUpdateWidget(GlassBottomNavigation oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.selectedPageIndex != widget.selectedPageIndex ||
        oldWidget.items.length != widget.items.length ||
        oldWidget.style != widget.style) {
      _revealSelected();
    }
  }

  void _revealSelected() {
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (!mounted || !_scroll.hasClients) return;
      final position = _scroll.position;
      final center = (widget.selectedPageIndex + .5) * _itemWidth;
      final target = (center - position.viewportDimension / 2).clamp(
        0.0,
        position.maxScrollExtent,
      );
      if ((target - _scroll.offset).abs() > 1) {
        _scroll.animateTo(
          target,
          duration: const Duration(milliseconds: 260),
          curve: Curves.easeOutCubic,
        );
      }
    });
  }

  @override
  void dispose() {
    _scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final isAccount = widget.items[widget.selectedPageIndex].id == 'account';
    final isLightAccount = isAccount && !widget.style.dark;
    final style = isAccount
        ? GlassDockStyle.revolutLight(dark: widget.style.dark)
        : widget.style;
    assert(
      widget.items.map((item) => item.id).toSet().length == widget.items.length,
    );
    return SafeArea(
      top: false,
      child: Padding(
        padding: style.margin,
        child: SizedBox(
          height: style.height,
          child: DecoratedBox(
            decoration: BoxDecoration(
              borderRadius: BorderRadius.circular(style.height / 2),
              boxShadow: [
                BoxShadow(
                  color: style.silver
                      ? const Color(0x24777777)
                      : const Color(0x16312B1F),
                  blurRadius: 18,
                  offset: Offset(0, 4),
                ),
              ],
            ),
            child: ClipRRect(
              borderRadius: BorderRadius.circular(style.height / 2),
              child: BackdropFilter(
                filter: ImageFilter.blur(
                  sigmaX: style.blurSigma,
                  sigmaY: style.blurSigma,
                ),
                child: ColoredBox(
                  color: style.tint,
                  child: DecoratedBox(
                    decoration: BoxDecoration(
                      gradient: LinearGradient(
                        begin: Alignment.topCenter,
                        end: Alignment.bottomCenter,
                        stops: [0, .30, .65, 1],
                        colors: style.dark
                            ? const [
                                Color(0x18FFFFFF),
                                Color(0x06FFFFFF),
                                Color(0x16000000),
                                Color(0x26FFFFFF),
                              ]
                            : style.silver
                            ? const [
                                Color(0xD9FFFFFF),
                                Color(0x40FFFFFF),
                                Color(0x149D9DA3),
                                Color(0x4DC1C1C8),
                              ]
                            : const [
                                Color(0x4DFFFFFF),
                                Color(0x14FFFFFF),
                                Color(0x08FFFFFF),
                                Color(0x38FFFDF2),
                              ],
                      ),
                    ),
                    child: CustomPaint(
                      foregroundPainter: _GlassRim(style.highlight),
                      child: LayoutBuilder(
                        builder: (context, constraints) {
                          final contentWidth = math.max(
                            constraints.maxWidth,
                            widget.items.length * style.minimumItemWidth + 8,
                          );
                          final nextItemWidth =
                              (contentWidth - 8) / widget.items.length;
                          if (nextItemWidth != _itemWidth) {
                            _itemWidth = nextItemWidth;
                            _revealSelected();
                          }
                          final bubbleWidth = math.min(
                            _itemWidth - 4,
                            style.selectedMaxWidth,
                          );
                          return SingleChildScrollView(
                            controller: _scroll,
                            scrollDirection: Axis.horizontal,
                            child: SizedBox(
                              width: contentWidth,
                              height: style.height,
                              child: Stack(
                                children: [
                                  AnimatedPositioned(
                                    duration: const Duration(milliseconds: 320),
                                    curve: Curves.easeOutCubic,
                                    left:
                                        4 +
                                        widget.selectedPageIndex * _itemWidth +
                                        (_itemWidth - bubbleWidth) / 2,
                                    top: 4,
                                    bottom: 4,
                                    width: bubbleWidth,
                                    child: IgnorePointer(
                                      child: DecoratedBox(
                                        decoration: BoxDecoration(
                                          color: style.selectedTint,
                                          boxShadow: isLightAccount
                                              ? const [
                                                  BoxShadow(
                                                    color: Color(0x1D777782),
                                                    blurRadius: 12,
                                                    offset: Offset(0, 2),
                                                  ),
                                                ]
                                              : null,
                                          borderRadius: BorderRadius.circular(
                                            (style.height - 8) / 2,
                                          ),
                                          border: Border.all(
                                            color: isLightAccount
                                                ? const Color(0xFFFFFFFF)
                                                : const Color(0x33FFFFFF),
                                            width: .65,
                                          ),
                                        ),
                                      ),
                                    ),
                                  ),
                                  Positioned.fill(
                                    left: 4,
                                    right: 4,
                                    child: Row(
                                      children: [
                                        for (
                                          var i = 0;
                                          i < widget.items.length;
                                          i++
                                        )
                                          Expanded(child: _item(i)),
                                      ],
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          );
                        },
                      ),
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

  Widget _item(int index) {
    final item = widget.items[index];
    final selected = index == widget.selectedPageIndex;
    final style = widget.items[widget.selectedPageIndex].id == 'account'
        ? GlassDockStyle.revolutLight(dark: widget.style.dark)
        : widget.style;
    final color = selected ? style.selectedForeground : style.foreground;
    return Semantics(
      key: ValueKey(item.id),
      label: item.label,
      selected: selected,
      button: true,
      child: ExcludeSemantics(
        child: Material(
          type: MaterialType.transparency,
          child: InkWell(
            borderRadius: BorderRadius.circular(style.height / 2),
            onTap: () => widget.onPageChanged(index),
            child: Center(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  if (item.symbol != null)
                    DockSymbolIcon(
                      symbol: item.symbol!,
                      size: style.iconSize,
                      color: color,
                    )
                  else
                    Icon(
                      selected ? item.selectedIcon ?? item.icon : item.icon,
                      size: style.iconSize,
                      color: color,
                    ),
                  const SizedBox(height: 2),
                  Padding(
                    padding: const EdgeInsets.symmetric(horizontal: 4),
                    child: Text(
                      item.label,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        color: color,
                        fontSize: style.labelSize,
                        fontWeight: selected
                            ? FontWeight.w700
                            : FontWeight.w600,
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
}

class _GlassRim extends CustomPainter {
  const _GlassRim(this.highlight);
  final Color highlight;

  @override
  void paint(Canvas canvas, Size size) {
    final rect = (Offset.zero & size).deflate(.65);
    final rim = RRect.fromRectAndRadius(rect, Radius.circular(size.height / 2));
    canvas.drawRRect(
      rim,
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = .9
        ..shader = LinearGradient(
          begin: Alignment.topLeft,
          end: Alignment.bottomRight,
          stops: const [0, .25, .55, 1],
          colors: [
            highlight,
            const Color(0x26FFFFFF),
            const Color(0x1A514734),
            highlight,
          ],
        ).createShader(rect),
    );
  }

  @override
  bool shouldRepaint(_GlassRim oldDelegate) =>
      oldDelegate.highlight != highlight;
}
