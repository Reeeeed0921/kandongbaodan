import 'dart:ui';



import 'package:flutter/material.dart';

import 'package:flutter/services.dart';

import 'package:characters/characters.dart';

import '../pages/insured_people_page.dart';

import '../background/background_engine.dart';

import '../background/adaptive_background.dart';

import '../background/background_settings.dart';



class InsuredPerson {

  const InsuredPerson(

    this.name, [

    this.relation = '',

  ]);



  final String name;

  final String relation;



  String get symbol {

    final value = name.trim();

    if (value.isEmpty) return '?';



    final words = value.split(RegExp(r'\s+'));

    final first = words.first.characters.first;



    // 中文开头：显示第一个汉字

    if (RegExp(r'[\u4E00-\u9FFF]').hasMatch(first)) {

      return first;

    }



    // 英文姓名只有两个单词：显示两个首字母

    if (words.length == 2 &&

        RegExp(r'^[A-Za-z]').hasMatch(words[0]) &&

        RegExp(r'^[A-Za-z]').hasMatch(words[1])) {

      return '${words[0][0]}${words[1][0]}'.toUpperCase();

    }



    // 其他情况：只显示首字符

    return first.toUpperCase();

  }

}



/// Local UI demo only: selection does not filter or reassign backend policies.

class InsuredUiState extends ChangeNotifier {

  final backgroundEngine = BackgroundEngine(

    autoLoad: adaptiveBackgroundEnabled,

  );

  bool _stateDisposed = false;

  InsuredUiState() {

    if (adaptiveBackgroundEnabled) {

      backgroundEngine.ready.then((_) {

        if (_stateDisposed) return;

        background = backgroundEngine.asset;

        localBackground = backgroundEngine.bytes;

      });

    }

  }

  final people = <InsuredPerson>[

  const InsuredPerson('脸比史丑拒加 没瓦邻国拒加', '本人'),

  const InsuredPerson('能犬', '配偶'),

  const InsuredPerson('music too good even devil cry', '孩子'),

  const InsuredPerson('?滚🙋‍♀️', '孩子'),

  const InsuredPerson('Pibbleman', '宠物'),

];

  int selected = 0;

  String background = 'assets/backgrounds/pudding.jpg';

  Uint8List? localBackground;

  void update() {

    if (adaptiveBackgroundEnabled &&

        (backgroundEngine.asset != background ||

            backgroundEngine.bytes != localBackground)) {

      backgroundEngine.setSource(asset: background, bytes: localBackground);

    }

    notifyListeners();

  }



  @override

  void dispose() {

    _stateDisposed = true;

    backgroundEngine.dispose();

    super.dispose();

  }

}



class InsuredBackground extends StatelessWidget {

  const InsuredBackground({

    super.key,

    required this.state,

    required this.child,

    this.blurSigma = 0,

    this.softened = false,

  });

  final InsuredUiState state;

  final Widget child;

  final double blurSigma;

  final bool softened;

  @override

  Widget build(BuildContext context) => adaptiveBackgroundEnabled

      ? AdaptiveBackground(

          engine: state.backgroundEngine,

          fullBlur: blurSigma / 48,

          profile: softened,

          child: child,

        )

      : _buildLegacy(context);



  Widget _buildLegacy(BuildContext context) => ListenableBuilder(

    listenable: state,

    builder: (context, _) => LayoutBuilder(

      builder: (context, constraints) {

        final size = constraints.biggest;

        final frame = state.localBackground == null

            ? _WallpaperFrame.forAsset(state.background)

            : null;

        // Paint beyond the viewport before blurring, so transparent filter

        // edges cannot wash the original image into a pale border.

        final bleed = blurSigma * 3;

        final imageWidth = size.width * (frame?.zoom ?? 1);

        final photo = SizedBox(

          width: size.width + bleed * 2,

          height: size.height + bleed * 2,

          child: Stack(

            fit: StackFit.expand,

            children: [

              ColoredBox(color: frame?.rawBase ?? const Color(0xFFF0D5A5)),

              if (frame != null)

                Positioned(

                  left: bleed + (size.width - imageWidth) / 2,

                  top: bleed + size.width * frame.topInWidths,

                  width: imageWidth,

                  height: imageWidth * frame.heightOverWidth,

                  child: Image.asset(

                    state.background,

                    fit: BoxFit.fill,

                    filterQuality: FilterQuality.high,

                  ),

                )

              else

                Positioned.fill(

                  child: state.localBackground != null

                      ? Image.memory(

                          state.localBackground!,

                          fit: BoxFit.cover,

                          filterQuality: FilterQuality.high,

                        )

                      : Image.asset(

                          state.background,

                          fit: BoxFit.cover,

                          filterQuality: FilterQuality.high,

                        ),

                ),

            ],

          ),

        );

        final graded = ColorFiltered(

          colorFilter: ColorFilter.matrix(

            softened ? _BackgroundTone.profile : _BackgroundTone.home,

          ),

          child: photo,

        );

        return Stack(

          fit: StackFit.expand,

          children: [

            ClipRect(

              child: OverflowBox(

                maxWidth: size.width + bleed * 2,

                maxHeight: size.height + bleed * 2,

                child: blurSigma > 0

                    ? ImageFiltered(

                        imageFilter: ImageFilter.blur(

                          sigmaX: blurSigma,

                          sigmaY: blurSigma,

                          tileMode: TileMode.clamp,

                        ),

                        child: graded,

                      )

                    : graded,

              ),

            ),

            // A color handoff, not an additional blur. Keep the top original

            // crisp while the lower wallpaper settles into its material tone.

            if (frame != null)

              DecoratedBox(

                decoration: BoxDecoration(

                  gradient: softened ? frame.profileSurface : frame.homeSurface,

                ),

              ),

            child,

          ],

        );

      },

    ),

  );

}



/// Art-directed framing measured from the supplied full-resolution references.

/// Offsets are in viewport widths, independent of DPR and browser zoom.

class _WallpaperFrame {

  const _WallpaperFrame({

    required this.zoom,

    required this.topInWidths,

    required this.heightOverWidth,

    required this.rawBase,

    required this.homeSurface,

    required this.profileSurface,

  });

  final double zoom;

  final double topInWidths;

  final double heightOverWidth;

  final Color rawBase;

  final LinearGradient homeSurface;

  final LinearGradient profileSurface;



  static _WallpaperFrame? forAsset(String asset) => switch (asset) {

    'assets/backgrounds/pudding.jpg' => const _WallpaperFrame(

      zoom: 1.14,

      topInWidths: -37 / 393,

      heightOverWidth: 2,

      rawBase: Color(0xFFFFDB78),

      homeSurface: LinearGradient(

        begin: Alignment.topCenter,

        end: Alignment.bottomCenter,

        stops: [0, .38, .59, 1],

        colors: [

          Color(0x00E6D093),

          Color(0x00E6D093),

          Color(0xF2E6D093),

          Color(0xFFE8D9A0),

        ],

      ),

      profileSurface: LinearGradient(

        begin: Alignment.topCenter,

        end: Alignment.bottomCenter,

        stops: [0, .35, .62, 1],

        colors: [

          Color(0x00F7F2E4),

          Color(0x00F7F2E4),

          Color(0xCCF7F2E4),

          Color(0xFFF7F2E4),

        ],

      ),

    ),

    'assets/backgrounds/caramel.jpg' => const _WallpaperFrame(

      zoom: 1.13,

      topInWidths: -318 / 393,

      heightOverWidth: 1233 / 569,

      rawBase: Color(0xFFF2D3A3),

      homeSurface: LinearGradient(

        begin: Alignment.topCenter,

        end: Alignment.bottomCenter,

        stops: [0, .32, .58, .72, 1],

        colors: [

          Color(0x00C6B8A4),

          Color(0x00C6B8A4),

          Color(0xBFC6B8A4),

          Color(0xFFC8B79B),

          Color(0xFFE3D4B5),

        ],

      ),

      profileSurface: LinearGradient(

        begin: Alignment.topCenter,

        end: Alignment.bottomCenter,

        stops: [0, .35, .62, 1],

        colors: [

          Color(0x00F5F1E8),

          Color(0x00F5F1E8),

          Color(0xCCF5F1E8),

          Color(0xFFF5F1E8),

        ],

      ),

    ),

    _ => null,

  };

}



/// Shared RGB transforms fitted to unobstructed image regions after registration.

/// These are reference approximations, not Revolut's proprietary implementation.

abstract final class _BackgroundTone {

  // Home: 65.6% luminance gain, 83.3% saturation and a small lifted black point.

  static const home = <double>[

    .56992,

    .07863,

    .00794,

    0,

    11.2,

    .02337,

    .62517,

    .00794,

    0,

    11.4,

    .02337,

    .07863,

    .55448,

    0,

    11.4,

    0,

    0,

    0,

    1,

    0,

  ];

  // Profile: narrow luminance range, preserving peach / stone hue differences.

  static const profile = <double>[

    .21609,

    -.07414,

    -.00748,

    0,

    196.45,

    -.02204,

    .16400,

    -.00748,

    0,

    200.11,

    -.02204,

    -.07414,

    .23065,

    0,

    201.77,

    0,

    0,

    0,

    1,

    0,

  ];

}



class PersonAvatar extends StatelessWidget {

  const PersonAvatar({super.key, required this.person, this.size = 44});

  final InsuredPerson person;

  final double size;

  @override

  Widget build(BuildContext context) => Container(

    width: size,

    height: size,

    decoration: const BoxDecoration(

      shape: BoxShape.circle,

      color: Color(0xFFE6E0D8),

    ),

    alignment: Alignment.center,

    child: person.symbol == '🐱'

        ? Icon(

            Icons.pets_rounded,

            size: size * .44,

            color: const Color(0xFF6A7163),

          )

        : Text(

            person.symbol,

            style: TextStyle(

              fontSize: size * .38,

              fontFamily: 'InsuredSans',

              color: const Color(0xFF343830),

              fontWeight: FontWeight.w600,

            ),

          ),

  );

}



/// Pointer-down only animates blur. Navigation is exclusively on valid release.

class InsuredHomeShell extends StatefulWidget {

  const InsuredHomeShell({

    super.key,

    required this.child,

    this.enabled = true,

    this.onHoldFeedback,

  });

  final Widget child;

  final bool enabled;

  // Future native iOS host can inject haptic feedback. Web makes no haptic call.

  final VoidCallback? onHoldFeedback;

  @override

  State<InsuredHomeShell> createState() => _InsuredHomeShellState();

}



class _InsuredHomeShellState extends State<InsuredHomeShell>

    with SingleTickerProviderStateMixin, WidgetsBindingObserver {

  final _state = InsuredUiState();

  final _avatarKey = GlobalKey();

  late final _hold = AnimationController(

    vsync: this,

    duration: const Duration(milliseconds: 420),

    reverseDuration: const Duration(milliseconds: 220),

  );

  Offset? _down;

  int? _pointer;

  bool _opening = false;

  @override

  void initState() {

    super.initState();

    WidgetsBinding.instance.addObserver(this);

  }



  @override

  void dispose() {

    WidgetsBinding.instance.removeObserver(this);

    _hold.dispose();

    _state.dispose();

    super.dispose();

  }



  @override

  void didChangeAppLifecycleState(AppLifecycleState state) {

    if (state != AppLifecycleState.resumed) _cancel();

  }



  void _cancel() {

    _down = null;

    _pointer = null;

    _hold.reverse();

  }



Future<void> _openTheme() async {

  if (_opening) return;

  _opening = true;



  try {

    await showAdaptiveBackgroundSettings(

      context,

      _state.backgroundEngine,

      () {

        _state.background = _state.backgroundEngine.asset;

        _state.localBackground = _state.backgroundEngine.bytes;

        _state.update();

      },

    );

  } finally {

    _opening = false;

  }

}



  Future<void> _open() async {

    if (_opening) return;

    _opening = true;

    _cancel();

    await Navigator.of(context).push<void>(

      PageRouteBuilder(

        settings: const RouteSettings(name: '/insured-people'),

        transitionDuration: const Duration(milliseconds: 260),

        reverseTransitionDuration: const Duration(milliseconds: 260),

        pageBuilder: (_, _, _) => InsuredPeoplePage(state: _state),

        transitionsBuilder: (context, animation, _, child) {

          // The same curve is traversed backwards on close.

          final progress = animation.drive(

            CurveTween(curve: Curves.easeOutCubic),

          );

          return FadeTransition(

            opacity: progress,

            child: SlideTransition(

              position: progress.drive(

                Tween(begin: const Offset(0, .055), end: Offset.zero),

              ),

              child: child,

            ),

          );

        },

      ),

    );

    if (mounted) {

      _opening = false;

      setState(() {});

    }

  }



  @override

  Widget build(BuildContext context) => Stack(

    fit: StackFit.expand,

    children: [

      AnimatedBuilder(

        animation: _hold,

        builder: (_, _) {

          final progress = Curves.easeOutCubic.transform(_hold.value);

          return InsuredBackground(

            state: _state,

            blurSigma: 48 * progress,

            child: GestureDetector(

  behavior: HitTestBehavior.translucent,

  onLongPress: _openTheme,

  child: ImageFiltered(

              imageFilter: ImageFilter.blur(

                sigmaX: 12 * progress,

                sigmaY: 12 * progress,

              ),

              child: AbsorbPointer(

                absorbing: _down != null,

                child: widget.child,

              ),

            ),

            ),

          );

        },

      ),

      if (widget.enabled)

        Positioned(

          top: 6,

          left: 16,

          child: SafeArea(

            bottom: false,

            child: Semantics(

              label: '当前参保者：${_state.people[_state.selected].name}，有未读消息，打开参保者',

              button: true,

              child: Tooltip(

                message: '切换参保者',

                child: FocusableActionDetector(

                  shortcuts: const {

                    SingleActivator(LogicalKeyboardKey.enter): ActivateIntent(),

                    SingleActivator(LogicalKeyboardKey.space): ActivateIntent(),

                  },

                  actions: {

                    ActivateIntent: CallbackAction<ActivateIntent>(

                      onInvoke: (_) {

                        _open();

                        return null;

                      },

                    ),

                  },

                  child: Listener(

                    onPointerDown: (event) {

                      if (_opening || _pointer != null || event.buttons != 1) {

                        return;

                      }

                      _pointer = event.pointer;

                      _down = event.position;

                      _hold.forward(from: 0);

                      widget.onHoldFeedback?.call();

                    },

                    onPointerMove: (event) {

                      if (_pointer == event.pointer &&

                          _down != null &&

                          (event.position - _down!).distance > 24) {

                        _cancel();

                      }

                    },

                    onPointerCancel: (event) {

                      if (_pointer == event.pointer) _cancel();

                    },

                    onPointerUp: (event) {

                      if (_pointer == event.pointer && _down != null) _open();

                    },

                    child: MouseRegion(

                      cursor: SystemMouseCursors.click,

                      child: SizedBox(

                        key: _avatarKey,

                        width: 44,

                        height: 44,

                        child: Stack(

                          children: [

                            PersonAvatar(

                              person: _state.people[_state.selected],

                            ),

                            Positioned(

                              top: 1,

                              right: 1,

                              child: Container(

                                width: 9,

                                height: 9,

                                decoration: BoxDecoration(

                                  color: const Color(0xFFE45154),

                                  shape: BoxShape.circle,

                                  border: Border.all(

                                    color: Colors.white,

                                    width: 1.5,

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

              ),

            ),

          ),

        ),

    ],

  );

}
