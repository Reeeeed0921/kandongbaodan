import 'dart:typed_data';

import 'package:flutter/material.dart';

class BackgroundGallery extends StatelessWidget {
  const BackgroundGallery({
    super.key,
    required this.uploadedImages,
    required this.onUpload,
    required this.onSelectUploaded,
    required this.onSelectRecommended,
  });

  final List<Uint8List> uploadedImages;
  final VoidCallback onUpload;
  final ValueChanged<int> onSelectUploaded;
  final ValueChanged<String> onSelectRecommended;

  @override
  Widget build(BuildContext context) {
    return DefaultTabController(
      length: 2,
      initialIndex: uploadedImages.isEmpty ? 1 : 0,
      child: Column(
        children: [
          const TabBar(
            tabs: [
              Tab(text: '已上传'),
              Tab(text: '系统推荐'),
            ],
          ),
          const SizedBox(height: 16),
          Expanded(
            child: TabBarView(
              children: [_buildUploaded(), _buildRecommended()],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildUploaded() {
    return GridView.builder(
      padding: const EdgeInsets.all(16),
      gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
        crossAxisCount: 3,
        crossAxisSpacing: 12,
        mainAxisSpacing: 12,
        childAspectRatio: 0.65,
      ),
      itemCount: uploadedImages.length + 1,
      itemBuilder: (context, index) {
        if (index == 0) {
          return _tile(
            child: const Center(
              child: Icon(Icons.add_photo_alternate_outlined, size: 32),
            ),
            onTap: onUpload,
          );
        }

        return _tile(
          child: Image.memory(uploadedImages[index - 1], fit: BoxFit.cover),
          onTap: () => onSelectUploaded(index - 1),
        );
      },
    );
  }

  Widget _buildRecommended() {
    const recommendations = ['pudding', 'caramel'];

    return GridView.builder(
      padding: const EdgeInsets.all(16),
      gridDelegate: const SliverGridDelegateWithFixedCrossAxisCount(
        crossAxisCount: 3,
        crossAxisSpacing: 12,
        mainAxisSpacing: 12,
        childAspectRatio: 0.65,
      ),
      itemCount: recommendations.length,
      itemBuilder: (context, index) {
        final name = recommendations[index];

        return _tile(
          child: Image.asset('assets/backgrounds/$name.jpg', fit: BoxFit.cover),
          onTap: () => onSelectRecommended(name),
        );
      },
    );
  }

  Widget _tile({required Widget child, required VoidCallback onTap}) {
    return Material(
      color: const Color(0xFF303034),
      borderRadius: BorderRadius.circular(18),
      clipBehavior: Clip.antiAlias,
      child: InkWell(onTap: onTap, child: child),
    );
  }
}
