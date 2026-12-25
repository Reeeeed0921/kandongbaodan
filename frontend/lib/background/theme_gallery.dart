import 'package:flutter/material.dart';

class ThemeGallery extends StatefulWidget {
  const ThemeGallery({
    super.key,
    required this.themes,
    required this.initialIndex,
    required this.onSelected,
    required this.onAdd,
  });

  final List<Widget> themes;
  final int initialIndex;
  final ValueChanged<int> onSelected;
  final VoidCallback onAdd;

  @override
  State<ThemeGallery> createState() => _ThemeGalleryState();
}

class _ThemeGalleryState extends State<ThemeGallery> {
  late final PageController _controller;
  late int _index;

  @override
  void initState() {
    super.initState();
    _index = widget.initialIndex;
    _controller = PageController(initialPage: _index, viewportFraction: 0.82);
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Expanded(
          child: PageView.builder(
            controller: _controller,
            itemCount: widget.themes.length + 1,
            onPageChanged: (index) {
              setState(() => _index = index);
            },
            itemBuilder: (context, index) {
              final isAdd = index == widget.themes.length;

              return Padding(
                padding: const EdgeInsets.symmetric(horizontal: 8),
                child: GestureDetector(
                  onTap: () {
                    if (isAdd) {
                      widget.onAdd();
                    } else {
                      widget.onSelected(index);
                    }
                  },
                  child: Container(
                    decoration: BoxDecoration(
                      color: const Color(0xFF202020),
                      borderRadius: BorderRadius.circular(28),
                    ),
                    clipBehavior: Clip.antiAlias,
                    child: isAdd
                        ? const Center(
                            child: Icon(
                              Icons.add_rounded,
                              size: 54,
                              color: Colors.white,
                            ),
                          )
                        : widget.themes[index],
                  ),
                ),
              );
            },
          ),
        ),
        const SizedBox(height: 22),
        Row(
          mainAxisAlignment: MainAxisAlignment.center,
          children: List.generate(
            widget.themes.length + 1,
            (index) => Container(
              width: index == _index ? 9 : 6,
              height: index == _index ? 9 : 6,
              margin: const EdgeInsets.symmetric(horizontal: 4),
              decoration: BoxDecoration(
                shape: BoxShape.circle,
                color: index == _index ? Colors.white : Colors.white38,
              ),
            ),
          ),
        ),
      ],
    );
  }
}
