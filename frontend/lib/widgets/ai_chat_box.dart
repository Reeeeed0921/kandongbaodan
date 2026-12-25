import 'dart:typed_data';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import 'attachment_menu.dart';

/// 聊天输入、附件预览与附件弹窗。数据和操作由上层首页提供。
class AiChatBox extends StatelessWidget {
  const AiChatBox({
    super.key,
    required this.controller,
    required this.files,
    required this.photoPreviews,
    required this.maxFileCount,
    required this.isAttachmentMenuOpen,
    required this.onToggleAttachmentMenu,
    required this.onCloseAttachmentMenu,
    required this.onRemoveFile,
    required this.onPickPdf,
    required this.onPickPhotos,
    required this.onScan,
    required this.onShowMessage,
  });

  final TextEditingController controller;
  final List<PlatformFile> files;
  final Map<PlatformFile, Uint8List> photoPreviews;
  final int maxFileCount;
  final bool isAttachmentMenuOpen;
  final VoidCallback onToggleAttachmentMenu;
  final VoidCallback onCloseAttachmentMenu;
  final ValueChanged<PlatformFile> onRemoveFile;
  final VoidCallback onPickPdf;
  final VoidCallback onPickPhotos;
  final VoidCallback onScan;
  final ValueChanged<String> onShowMessage;

  bool _isPhoto(PlatformFile file) {
    final extension = file.name.split('.').last.toLowerCase();
    return const ['jpg', 'jpeg', 'png', 'webp'].contains(extension);
  }

  @override
  Widget build(BuildContext context) {
    return Stack(
      clipBehavior: Clip.none,
      children: [
        Container(
          width: double.infinity,
          height: 340,
          padding: const EdgeInsets.all(18),
          decoration: BoxDecoration(
            color: const Color(0xFFF7F8FA),
            borderRadius: BorderRadius.circular(24),
            border: Border.all(color: Colors.grey.shade300),
          ),
          child: Column(
            children: [
              Expanded(
                child: TextField(
                  controller: controller,
                  maxLines: null,
                  expands: true,
                  textAlignVertical: TextAlignVertical.top,
                  decoration: const InputDecoration(
                    hintText: '您好，有什么保险问题想了解？',
                    hintStyle: TextStyle(fontSize: 18, color: Colors.black54),
                    border: InputBorder.none,
                  ),
                  style: const TextStyle(fontSize: 18),
                ),
              ),
              if (files.isNotEmpty)
                Container(
                  margin: const EdgeInsets.only(bottom: 12),
                  constraints: const BoxConstraints(maxHeight: 180),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        '已添加 ${files.length}/$maxFileCount 个附件',
                        style: const TextStyle(
                          fontSize: 13,
                          color: Colors.black54,
                        ),
                      ),
                      const SizedBox(height: 8),
                      Flexible(
                        child: ListView.builder(
                          shrinkWrap: true,
                          itemCount: files.length,
                          itemBuilder: (context, index) {
                            final file = files[index];
                            final imageData = photoPreviews[file];
                            return Container(
                              margin: const EdgeInsets.only(bottom: 6),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 10,
                                vertical: 4,
                              ),
                              decoration: BoxDecoration(
                                color: Colors.white,
                                borderRadius: BorderRadius.circular(12),
                                border: Border.all(color: Colors.grey.shade300),
                              ),
                              child: Row(
                                children: [
                                  if (_isPhoto(file) && imageData != null)
                                    ClipRRect(
                                      borderRadius: BorderRadius.circular(6),
                                      child: Image.memory(
                                        imageData,
                                        width: 44,
                                        height: 44,
                                        fit: BoxFit.cover,
                                        errorBuilder: (_, _, _) => const Icon(
                                          Icons.broken_image_outlined,
                                          size: 28,
                                        ),
                                      ),
                                    )
                                  else
                                    const Icon(
                                      Icons.picture_as_pdf,
                                      color: Colors.redAccent,
                                      size: 26,
                                    ),
                                  const SizedBox(width: 8),
                                  Expanded(
                                    child: Text(
                                      file.name,
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                      style: const TextStyle(fontSize: 14),
                                    ),
                                  ),
                                  IconButton(
                                    tooltip: '移除附件',
                                    icon: const Icon(Icons.close, size: 20),
                                    onPressed: () => onRemoveFile(file),
                                  ),
                                ],
                              ),
                            );
                          },
                        ),
                      ),
                    ],
                  ),
                ),
              const SizedBox(height: 12),
              Row(
                children: [
                  TapRegion(
                    groupId: 'attachment_menu',
                    child: IconButton(
                      onPressed: onToggleAttachmentMenu,
                      tooltip: '添加附件',
                      icon: const Icon(Icons.add_circle_outline, size: 30),
                    ),
                  ),
                  const SizedBox(width: 8),
                  IconButton(
                    onPressed: () => onShowMessage('语音输入功能即将开放'),
                    icon: const Icon(Icons.mic_none, size: 28),
                  ),
                  const Spacer(),
                  IconButton(
                    onPressed: () {
                      final message = controller.text.trim();
                      if (message.isNotEmpty) {
                        onShowMessage('已输入：$message（尚未连接 AI）');
                      }
                    },
                    icon: const Icon(Icons.arrow_upward, size: 28),
                  ),
                ],
              ),
            ],
          ),
        ),
        if (isAttachmentMenuOpen)
          Positioned(
            left: 12,
            bottom: 68,
            child: AttachmentMenu(
              onPickPdf: onPickPdf,
              onPickPhotos: onPickPhotos,
              onScan: onScan,
              onTapOutside: onCloseAttachmentMenu,
            ),
          ),
      ],
    );
  }
}
