import 'package:flutter/material.dart';
import 'upload_source_button.dart';

/// 聊天框附件弹出菜单。仅负责展示及向首页传递点击操作。
class AttachmentMenu extends StatelessWidget {
  const AttachmentMenu({
    super.key,
    required this.onPickPdf,
    required this.onPickPhotos,
    required this.onScan,
    required this.onTapOutside,
  });

  final VoidCallback onPickPdf;
  final VoidCallback onPickPhotos;
  final VoidCallback onScan;
  final VoidCallback onTapOutside;

  @override
  Widget build(BuildContext context) {
    return TapRegion(
      groupId: 'attachment_menu',
      onTapOutside: (_) => onTapOutside(),
      child: Material(
        color: Colors.white,
        borderRadius: BorderRadius.circular(18),
        elevation: 6,
        child: Container(
          width: 230,
          padding: const EdgeInsets.symmetric(vertical: 8),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(18),
            border: Border.all(color: Colors.grey.shade300),
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              ListTile(
                leading: const UploadSourceIcon(
                  artwork: UploadSourceArtwork.file,
                  size: 34,
                ),
                title: const Text('文件', style: TextStyle(fontSize: 17)),
                onTap: onPickPdf,
              ),
              ListTile(
                leading: const UploadSourceIcon(
                  artwork: UploadSourceArtwork.album,
                  size: 34,
                ),
                title: const Text('相册'),
                onTap: onPickPhotos,
              ),
              ListTile(
                leading: const UploadSourceIcon(
                  artwork: UploadSourceArtwork.camera,
                  size: 34,
                ),
                title: const Text('扫描', style: TextStyle(fontSize: 17)),
                onTap: onScan,
              ),
            ],
          ),
        ),
      ),
    );
  }
}
