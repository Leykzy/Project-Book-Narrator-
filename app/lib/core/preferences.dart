/// The three settings from design page 18 that actually act on the app.
///
/// They were persisting to SharedPreferences and going nowhere: the theme
/// toggle could not reach MaterialApp from inside it, the text-size slider only
/// restyled its own preview, and the skip interval never met the player. This
/// holds them above MaterialApp so each one has somewhere to land.
library;

import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

class AppPreferences extends ChangeNotifier {
  AppPreferences._(this._prefs)
    : _themeMode = _decodeTheme(_prefs.getString(_kTheme)),
      _readingTextSize = _prefs.getDouble(_kTextSize) ?? 18,
      _skipSeconds = _prefs.getInt(_kSkip) ?? 10,
      _defaultSpeed = _prefs.getDouble(_kDefaultSpeed) ?? 1.0;

  static const _kTheme = 'theme_mode';
  static const _kTextSize = 'reading_text_size';
  static const _kSkip = 'skip_seconds';
  static const _kDefaultSpeed = 'default_speed';

  /// The narrowest and widest the player will go. Kokoro's output stays
  /// intelligible well past both, but the slider has to stop somewhere and
  /// these match `progress.schema.json`'s bounds on the per-book value.
  static const minSpeed = 0.5;
  static const maxSpeed = 2.0;

  final SharedPreferences _prefs;

  static Future<AppPreferences> load() async =>
      AppPreferences._(await SharedPreferences.getInstance());

  static ThemeMode _decodeTheme(String? v) => switch (v) {
    'light' => ThemeMode.light,
    'dark' => ThemeMode.dark,
    _ => ThemeMode.system,
  };

  static String _encodeTheme(ThemeMode m) => switch (m) {
    ThemeMode.light => 'light',
    ThemeMode.dark => 'dark',
    ThemeMode.system => 'system',
  };

  ThemeMode _themeMode;
  ThemeMode get themeMode => _themeMode;
  set themeMode(ThemeMode value) {
    if (value == _themeMode) return;
    _themeMode = value;
    _prefs.setString(_kTheme, _encodeTheme(value));
    notifyListeners();
  }

  /// Body size in the Reader. Headings scale with it.
  double _readingTextSize;
  double get readingTextSize => _readingTextSize;
  set readingTextSize(double value) {
    if (value == _readingTextSize) return;
    _readingTextSize = value;
    _prefs.setDouble(_kTextSize, value);
    notifyListeners();
  }

  /// The speed a book plays at when it has no speed of its own.
  ///
  /// Per-book speed (progress.schema.json) overrides this. Keeping the two
  /// separate is what makes "I like 1.2× generally, but this one is dense"
  /// expressible: without a default, choosing a speed per book would mean
  /// setting it on every book you own.
  double _defaultSpeed;
  double get defaultSpeed => _defaultSpeed;
  set defaultSpeed(double value) {
    final next = value.clamp(minSpeed, maxSpeed);
    if (next == _defaultSpeed) return;
    _defaultSpeed = next;
    _prefs.setDouble(_kDefaultSpeed, next);
    notifyListeners();
  }

  /// Used by the on-screen replay/forward buttons and by the notification.
  int _skipSeconds;
  int get skipSeconds => _skipSeconds;
  Duration get skip => Duration(seconds: _skipSeconds);
  set skipSeconds(int value) {
    if (value == _skipSeconds) return;
    _skipSeconds = value;
    _prefs.setInt(_kSkip, value);
    notifyListeners();
  }
}

/// `1.0` not `1`, and `1.15` not `1.1500000000000001`.
///
/// Shared by the Settings slider and the player's speed sheet so the same
/// number never reads differently in two places.
String formatSpeed(double value) =>
    value % 1 == 0 ? value.toStringAsFixed(1) : value.toStringAsFixed(2);

/// Makes the preferences reachable from any screen without threading them
/// through six constructors. It is an InheritedNotifier, so a screen that
/// reads [AppPreferences.of] rebuilds when a setting changes.
class PreferencesScope extends InheritedNotifier<AppPreferences> {
  const PreferencesScope({
    super.key,
    required AppPreferences preferences,
    required super.child,
  }) : super(notifier: preferences);

  static AppPreferences of(BuildContext context) {
    final scope = context
        .dependOnInheritedWidgetOfExactType<PreferencesScope>();
    assert(scope != null, 'No PreferencesScope above this widget');
    return scope!.notifier!;
  }
}
