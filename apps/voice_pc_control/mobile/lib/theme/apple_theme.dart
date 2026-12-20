import 'dart:ui';

import 'package:material_ui/material_ui.dart';

/// Authentic Apple Dark Pro / Liquid Glass design tokens.
class AppleColors {
  static const Color bg = Color(0xFF000000);
  static const Color surface = Color(0xFF1C1C1E);
  static const Color surfaceElevated = Color(0xFF2C2C2E);
  static const Color surfacePressed = Color(0xFF3A3A3C);

  static const Color blue = Color(0xFF0A84FF);
  static const Color cyan = Color(0xFF64D2FF);
  static const Color green = Color(0xFF30D158);
  static const Color indigo = Color(0xFF5E5CE6);
  static const Color amber = Color(0xFFFF9F0A);
  static const Color red = Color(0xFFFF453A);

  static const Color label = Color(0xFFFFFFFF);
  static const Color labelSecondary = Color(0x99EBEBF5);
  static const Color labelTertiary = Color(0x5CEBEBF5);
  static const Color hairline = Color(0x1FFFFFFF);
}

ThemeData buildAppleDarkTheme() {
  return ThemeData(
    brightness: Brightness.dark,
    useMaterial3: true,
    scaffoldBackgroundColor: AppleColors.bg,
    colorScheme: const ColorScheme.dark(
      primary: AppleColors.blue,
      secondary: AppleColors.cyan,
      surface: AppleColors.surface,
      error: AppleColors.red,
    ),
    cardTheme: CardThemeData(
      color: AppleColors.surface,
      elevation: 0,
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(20),
        side: const BorderSide(color: AppleColors.hairline, width: 0.6),
      ),
    ),
    appBarTheme: const AppBarTheme(
      backgroundColor: AppleColors.bg,
      elevation: 0,
      scrolledUnderElevation: 0,
      centerTitle: true,
      titleTextStyle: TextStyle(
        fontSize: 17,
        fontWeight: FontWeight.w600,
        letterSpacing: -0.3,
        color: AppleColors.label,
      ),
    ),
    sliderTheme: const SliderThemeData(
      activeTrackColor: AppleColors.blue,
      thumbColor: Colors.white,
      inactiveTrackColor: Color(0x33FFFFFF),
    ),
    switchTheme: SwitchThemeData(
      thumbColor: WidgetStateProperty.all(Colors.white),
      trackColor: WidgetStateProperty.resolveWith(
        (s) => s.contains(WidgetState.selected) ? AppleColors.green : const Color(0xFF39393D),
      ),
    ),
  );
}

/// Frosted Liquid Glass container matching iOS Control Center / visionOS surfaces.
class GlassSurface extends StatelessWidget {
  const GlassSurface({
    super.key,
    required this.child,
    this.radius = 22,
    this.padding,
    this.borderColor,
    this.tint,
    this.blur = 22,
  });

  final Widget child;
  final double radius;
  final EdgeInsetsGeometry? padding;
  final Color? borderColor;
  final Color? tint;
  final double blur;

  @override
  Widget build(BuildContext context) {
    return ClipRRect(
      borderRadius: BorderRadius.circular(radius),
      child: BackdropFilter(
        filter: ImageFilter.blur(sigmaX: blur, sigmaY: blur),
        child: Container(
          padding: padding,
          decoration: BoxDecoration(
            color: (tint ?? AppleColors.surface).withValues(alpha: 0.78),
            borderRadius: BorderRadius.circular(radius),
            border: Border.all(
              color: borderColor ?? AppleColors.hairline,
              width: 0.7,
            ),
          ),
          child: child,
        ),
      ),
    );
  }
}

/// Floating frosted capsule navigation dock inspired by iOS 26 Liquid Glass.
class AppleFloatingDock extends StatelessWidget {
  const AppleFloatingDock({
    super.key,
    required this.selectedIndex,
    required this.onSelect,
  });

  final int selectedIndex;
  final ValueChanged<int> onSelect;

  static const _items = [
    (Icons.mic_rounded, 'Voice'),
    (Icons.mouse_rounded, 'Mouse'),
    (Icons.screen_share_rounded, 'Screen'),
    (Icons.arrow_upward_rounded, 'Drop'),
    (Icons.keyboard_alt_rounded, 'کٲشُر'),
  ];

  @override
  Widget build(BuildContext context) {
    return SafeArea(
      top: false,
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 4, 16, 10),
        child: ClipRRect(
          borderRadius: BorderRadius.circular(32),
          child: BackdropFilter(
            filter: ImageFilter.blur(sigmaX: 28, sigmaY: 28),
            child: Container(
              height: 62,
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 6),
              decoration: BoxDecoration(
                color: const Color(0xFF1C1C1E).withValues(alpha: 0.82),
                borderRadius: BorderRadius.circular(32),
                border: Border.all(color: Colors.white.withValues(alpha: 0.14), width: 0.7),
                boxShadow: [
                  BoxShadow(
                    color: Colors.black.withValues(alpha: 0.55),
                    blurRadius: 24,
                    offset: const Offset(0, 10),
                  ),
                ],
              ),
              child: Row(
                children: List.generate(_items.length, (i) {
                  final selected = i == selectedIndex;
                  final item = _items[i];
                  return Expanded(
                    child: GestureDetector(
                      behavior: HitTestBehavior.opaque,
                      onTap: () => onSelect(i),
                      child: AnimatedContainer(
                        duration: const Duration(milliseconds: 220),
                        curve: Curves.easeOutCubic,
                        decoration: BoxDecoration(
                          color: selected
                              ? Colors.white.withValues(alpha: 0.16)
                              : Colors.transparent,
                          borderRadius: BorderRadius.circular(26),
                        ),
                        child: Column(
                          mainAxisAlignment: MainAxisAlignment.center,
                          children: [
                            Icon(
                              item.$1,
                              size: 21,
                              color: selected ? AppleColors.label : AppleColors.labelSecondary,
                            ),
                            const SizedBox(height: 2),
                            Text(
                              item.$2,
                              style: TextStyle(
                                fontSize: 10,
                                fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                                letterSpacing: -0.2,
                                color: selected ? AppleColors.label : AppleColors.labelSecondary,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  );
                }),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
