import 'dart:typed_data';

/// Browser-only viewer; native builds keep the document text page available.
class PdfWindow {
  bool get opened => false;

  void show(Uint8List bytes, int page) {
    throw UnsupportedError('PDF browser window is unavailable');
  }

  void close() {}
}
