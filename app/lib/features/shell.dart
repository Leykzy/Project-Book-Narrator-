/// The bottom navigation from the designs: Library · Sync · Settings.
///
/// All three are live as of Phase 4. Sync was a deliberately disabled
/// placeholder until there was a PC for it to talk to.
library;

import 'package:flutter/material.dart';

import '../core/audio_handler.dart';
import '../core/library.dart';
import '../core/playback.dart';
import '../core/preferences.dart';
import '../theme.dart';
import '../core/sync/sync_service.dart';
import 'library/library_screen.dart';
import 'mini_player.dart';
import 'settings/settings_screen.dart';
import 'sync/sync_screen.dart';

class AppShell extends StatefulWidget {
  const AppShell({super.key, required this.library, required this.handler});
  final Library library;
  final NarratorAudioHandler handler;

  @override
  State<AppShell> createState() => _AppShellState();
}

class _AppShellState extends State<AppShell> {
  /// Index into [NavigationBar.destinations]: 0 Library, 1 Sync, 2 Settings.
  /// Kept separate from the IndexedStack index, which has no Sync child —
  /// using one number for both lit the Sync tab while Settings was on screen.
  int _destination = 0;

  static const _stackIndexFor = <int, int>{0: 0, 1: 1, 2: 2};

  late final SyncService _sync = SyncService(widget.library)..load();
  late final PlaybackController _playback = PlaybackController(
    widget.library,
    widget.handler,
  );

  AppPreferences? _prefs;

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    // The skip interval and the default speed are preferences but act on
    // playback, so they are applied here rather than read by every button.
    final prefs = PreferencesScope.of(context);
    if (!identical(prefs, _prefs)) {
      _prefs?.removeListener(_applyPreferences);
      _prefs = prefs..addListener(_applyPreferences);
    }
    _applyPreferences();
  }

  /// Both setters guard on equality. They have to: this runs during the build
  /// phase, and notifying unconditionally called setState() on the Library
  /// while it was building.
  void _applyPreferences() {
    _playback.skip = _prefs!.skip;
    _playback.defaultSpeed = _prefs!.defaultSpeed;
  }

  @override
  void dispose() {
    _prefs?.removeListener(_applyPreferences);
    _sync.dispose();
    _playback.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      body: IndexedStack(
        index: _stackIndexFor[_destination] ?? 0,
        children: [
          LibraryScreen(library: widget.library, playback: _playback),
          SyncScreen(sync: _sync, library: widget.library),
          SettingsScreen(library: widget.library),
        ],
      ),
      // The mini player rides above the navigation, as drawn. Putting it in
      // bottomNavigationBar rather than floating it over the body means the
      // last row of the grid is never hidden behind it.
      bottomNavigationBar: Column(
        mainAxisSize: MainAxisSize.min,
        children: [
          MiniPlayer(library: widget.library, playback: _playback),
          _navigationBar(context),
        ],
      ),
    );
  }

  Widget _navigationBar(BuildContext context) {
    final theme = Theme.of(context);
    return NavigationBarTheme(
      data: NavigationBarThemeData(
        backgroundColor: theme.scaffoldBackgroundColor,
        indicatorColor: Colors.transparent,
        labelTextStyle: WidgetStateProperty.resolveWith(
          (states) => theme.textTheme.labelMedium?.copyWith(
            fontWeight: states.contains(WidgetState.selected)
                ? FontWeight.w700
                : FontWeight.w500,
            color: states.contains(WidgetState.selected)
                ? theme.colorScheme.onSurface
                : AppColors.muted,
          ),
        ),
      ),
      child: NavigationBar(
        height: 68,
        selectedIndex: _destination,
        onDestinationSelected: (i) => setState(() => _destination = i),
        destinations: const [
          NavigationDestination(
            icon: Icon(Icons.auto_stories_outlined),
            selectedIcon: Icon(Icons.auto_stories),
            label: 'Library',
          ),
          NavigationDestination(
            icon: Icon(Icons.sync_outlined),
            selectedIcon: Icon(Icons.sync),
            label: 'Sync',
          ),
          NavigationDestination(
            icon: Icon(Icons.tune_outlined),
            selectedIcon: Icon(Icons.tune),
            label: 'Settings',
          ),
        ],
      ),
    );
  }
}
