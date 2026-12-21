/// Colours and type, read off docs/ui-designs.pdf.
library;

import 'package:flutter/material.dart';

/// The UI typeface.
///
/// NUNITO, not Torus — and the reason is worth recording so nobody "restores"
/// Torus without re-checking.
///
/// The bundled Torus is the Fontspring DEMO. It carries only ~96 codepoints,
/// and 28 of those are a DEMO watermark badge rather than the real glyph:
///
///   ! " ' # $ % & ( ) * + - / < = > @ [ \ ] ^ _ ` { | } ~   and the digit 4
///
/// They are present in the cmap, so a coverage check passes and
/// fontFamilyFallback does NOT rescue them — Flutter only falls back for
/// MISSING glyphs. On screen "76%" rendered as a badge, and "Chapter 4" or
/// "14 min" would too. Stripping them to force a fallback works for symbols
/// but splits numbers across two fonts, which looks broken.
///
/// Nunito is the closest free match to Torus: same rounded-geometric feel,
/// full Unicode, and a real licence. Switching back is one line here — a
/// licensed Torus with complete outlines would just work.
const String uiFontFamily = 'Nunito';
const List<String> uiFontFallback = <String>[];

/// The reading typeface. Book text needs curly quotes, dashes and accents,
/// none of which the demo Torus has at all.
const String readingFontFamily = 'Nunito';
const List<String> readingFontFallback = <String>[];

/// Kept for the cover, which sets the title like a book jacket.
const String coverFontFamily = 'Nunito';

class AppColors {
  // Light
  static const background = Color(0xFFF5F4F1); // warm off-white
  static const surface = Color(0xFFFFFFFF);
  static const primary = Color(0xFF2B4ACB); // the Continue / play blue
  static const onSurface = Color(0xFF14151A);
  static const muted = Color(0xFF6E7179);
  static const divider = Color(0xFFE4E3DF);
  static const danger = Color(0xFF9B3B2E); // "Remove download"

  // Dark
  static const backgroundDark = Color(0xFF0F1012);
  static const surfaceDark = Color(0xFF191A1D);
  static const primaryDark = Color(0xFF8FA6F2);
  static const onSurfaceDark = Color(0xFFF2F2F0);
  static const mutedDark = Color(0xFF9A9CA3);
  static const dividerDark = Color(0xFF2A2C31);

  /// Backgrounds for generated typographic covers.
  ///
  /// The designs draw covers as title and author on a soft colour field rather
  /// than artwork, so the colour has to be chosen deterministically. The engine
  /// ships `cover.palette_seed`, derived from book_id, which indexes this list -
  /// so a book looks the same on every device and after reprocessing.
  static const coverFields = <Color>[
    Color(0xFFE8DFD0), // sand        - The Art of War
    Color(0xFFD9E0EC), // pale blue   - Pride and Prejudice
    Color(0xFFE5DCE6), // mauve       - The Republic
    Color(0xFFE4E6DF), // sage        - On the Origin of Species
    Color(0xFFEDE2DA), // clay
    Color(0xFFDCE6E4), // eucalyptus
  ];

  static const coverFieldsDark = <Color>[
    Color(0xFF3A3328),
    Color(0xFF26303F),
    Color(0xFF342B36),
    Color(0xFF2E332B),
    Color(0xFF3A2F28),
    Color(0xFF26332F),
  ];

  static Color coverField(int seed, {required bool dark}) {
    final palette = dark ? coverFieldsDark : coverFields;
    return palette[seed % palette.length];
  }

  static Color coverInk(int seed, {required bool dark}) =>
      dark ? const Color(0xFFD9D4CA) : const Color(0xFF4A4238);
}

ThemeData _base(ColorScheme scheme, Color background) {
  final text = Typography.englishLike2021.apply(
    fontFamily: uiFontFamily,
    fontFamilyFallback: uiFontFallback,
    bodyColor: scheme.onSurface,
    displayColor: scheme.onSurface,
  );
  return ThemeData(
    useMaterial3: true,
    colorScheme: scheme,
    scaffoldBackgroundColor: background,
    fontFamily: uiFontFamily,
    fontFamilyFallback: uiFontFallback,
    textTheme: text.copyWith(
      // The designs set screen titles large, tight and heavy.
      headlineMedium: text.headlineMedium?.copyWith(
        fontWeight: FontWeight.w800,
        letterSpacing: -0.5,
      ),
      titleLarge: text.titleLarge?.copyWith(fontWeight: FontWeight.w700),
      titleMedium: text.titleMedium?.copyWith(fontWeight: FontWeight.w600),
    ),
    appBarTheme: AppBarTheme(
      backgroundColor: background,
      surfaceTintColor: Colors.transparent,
      elevation: 0,
      centerTitle: false,
      titleTextStyle: text.titleLarge?.copyWith(
        fontWeight: FontWeight.w700,
        color: scheme.onSurface,
      ),
    ),
    cardTheme: CardThemeData(
      color: scheme.surface,
      elevation: 0,
      margin: EdgeInsets.zero,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
    ),
    filledButtonTheme: FilledButtonThemeData(
      style: FilledButton.styleFrom(
        minimumSize: const Size(0, 52),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(28)),
        textStyle: const TextStyle(
          fontFamily: uiFontFamily,
          fontFamilyFallback: uiFontFallback,
          fontWeight: FontWeight.w700,
          fontSize: 16,
        ),
      ),
    ),
    outlinedButtonTheme: OutlinedButtonThemeData(
      style: OutlinedButton.styleFrom(
        minimumSize: const Size(0, 52),
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(28)),
        textStyle: const TextStyle(
          fontFamily: uiFontFamily,
          fontFamilyFallback: uiFontFallback,
          fontWeight: FontWeight.w700,
          fontSize: 16,
        ),
      ),
    ),
    sliderTheme: const SliderThemeData(
      trackHeight: 4,
      overlayShape: RoundSliderOverlayShape(overlayRadius: 14),
    ),
  );
}

ThemeData lightTheme() => _base(
  const ColorScheme.light(
    primary: AppColors.primary,
    onPrimary: Colors.white,
    surface: AppColors.surface,
    onSurface: AppColors.onSurface,
    outlineVariant: AppColors.divider,
    error: AppColors.danger,
  ),
  AppColors.background,
);

ThemeData darkTheme() => _base(
  const ColorScheme.dark(
    primary: AppColors.primaryDark,
    onPrimary: Color(0xFF10203F),
    surface: AppColors.surfaceDark,
    onSurface: AppColors.onSurfaceDark,
    outlineVariant: AppColors.dividerDark,
  ),
  AppColors.backgroundDark,
);
