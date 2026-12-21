/// Book Narrator.
///
/// Phase 3: the phone player. Packages arrive by USB; sync is Phase 4.
/// Screens follow docs/ui-designs.pdf - see docs/ui-audit.md for which of the
/// 22 designed screens belong to this phase and which are waiting on a PC.
library;

import 'dart:async';
import 'dart:io';

import 'package:audio_service/audio_service.dart';
import 'package:flutter/material.dart';

import 'core/audio_handler.dart';
import 'core/library.dart';
import 'core/preferences.dart';
import 'desktop/desktop_shell.dart';
import 'desktop/engine_client.dart';
import 'features/shell.dart';
import 'theme.dart';

/// The desktop app and the phone app are the same Flutter project and share
/// the theme, the package reader and the cover widget - but almost nothing
/// else. The phone plays books; the PC makes them. Branching here rather than
/// shipping two projects keeps `narr.dart` and `theme.dart` single copies.
bool get isDesktop =>
    Platform.isWindows || Platform.isLinux || Platform.isMacOS;

const sampleAsset =
    'assets/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.narr';

Future<void> main() async {
  WidgetsFlutterBinding.ensureInitialized();

  if (isDesktop) {
    final prefs = await AppPreferences.load();
    final engine = EngineClient();
    unawaited(engine.start());
    runApp(BookNarratorDesktop(engine: engine, prefs: prefs));
    return;
  }

  // Starts the foreground service that keeps audio running once the screen is
  // off. It has to happen before runApp: the service is what owns the player,
  // and the UI is only ever a view onto it.
  final handler = await AudioService.init(
    builder: NarratorAudioHandler.new,
    config: const AudioServiceConfig(
      androidNotificationChannelId: 'com.lekan.book_narrator.audio',
      androidNotificationChannelName: 'Book Narrator',
      androidNotificationChannelDescription: 'Playback controls',
      // The status bar tints by alpha, so the monochrome adaptive layer is
      // the right source - the full-colour launcher icon becomes a white blob.
      androidNotificationIcon: 'mipmap/ic_launcher_monochrome',
      // Keep the notification when paused: an audiobook you paused to think
      // about is not one you finished with. audio_service asserts that
      // "ongoing" (undismissable) and this are mutually exclusive, and being
      // able to resume matters more than being unable to swipe it away.
      androidNotificationOngoing: false,
      androidStopForegroundOnPause: false,
      fastForwardInterval: defaultSkipInterval,
      rewindInterval: defaultSkipInterval,
    ),
  );

  final prefs = await AppPreferences.load();

  runApp(BookNarratorApp(handler: handler, prefs: prefs));
}

class BookNarratorApp extends StatelessWidget {
  const BookNarratorApp({
    super.key,
    required this.handler,
    required this.prefs,
  });

  final NarratorAudioHandler handler;
  final AppPreferences prefs;

  @override
  Widget build(BuildContext context) => PreferencesScope(
    preferences: prefs,
    // The theme toggle on design page 18 sits below MaterialApp, so the
    // preference has to be listened to from above it.
    child: AnimatedBuilder(
      animation: prefs,
      builder: (context, _) => MaterialApp(
        title: 'Book Narrator',
        debugShowCheckedModeBanner: false,
        theme: lightTheme(),
        darkTheme: darkTheme(),
        themeMode: prefs.themeMode,
        home: _Boot(handler: handler),
      ),
    ),
  );
}

class _Boot extends StatefulWidget {
  const _Boot({required this.handler});
  final NarratorAudioHandler handler;

  @override
  State<_Boot> createState() => _BootState();
}

class _BootState extends State<_Boot> {
  late final Future<Library> _library = _load();

  Future<Library> _load() async {
    final library = await Library.open();
    // Until sync exists there has to be something to open.
    await library.installSampleIfEmpty(sampleAsset);
    await library.load();
    return library;
  }

  @override
  Widget build(BuildContext context) => FutureBuilder<Library>(
    future: _library,
    builder: (context, snap) {
      if (snap.hasError) {
        return Scaffold(
          body: Center(
            child: Padding(
              padding: const EdgeInsets.all(28),
              child: Text('Could not open the library:\n\n${snap.error}'),
            ),
          ),
        );
      }
      if (!snap.hasData) {
        return const Scaffold(body: Center(child: CircularProgressIndicator()));
      }
      return AppShell(library: snap.data!, handler: widget.handler);
    },
  );
}

/// The PC application — designs 23 to 28.
class BookNarratorDesktop extends StatelessWidget {
  const BookNarratorDesktop({
    super.key,
    required this.engine,
    required this.prefs,
  });

  final EngineClient engine;
  final AppPreferences prefs;

  @override
  Widget build(BuildContext context) => PreferencesScope(
    preferences: prefs,
    child: AnimatedBuilder(
      animation: prefs,
      builder: (context, _) => MaterialApp(
        title: 'Book Narrator',
        debugShowCheckedModeBanner: false,
        theme: lightTheme(),
        darkTheme: darkTheme(),
        themeMode: prefs.themeMode,
        home: DesktopShell(engine: engine),
      ),
    ),
  );
}
