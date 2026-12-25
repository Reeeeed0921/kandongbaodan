import 'package:file_picker/file_picker.dart';

import 'file_selection_options_stub.dart'
    if (dart.library.js_interop) 'file_selection_options_web.dart'
    as platform;

WebOptions fileSelectionWebOptions() => platform.fileSelectionWebOptions();
