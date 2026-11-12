/// The bottom navigation from the designs: Library · Sync · Settings.
///
/// Sync is shown because it is in the design, but it is disabled until Phase 4
/// gives it a PC to talk to. A visibly disabled tab is more honest than a tab
/// that opens a screen full of invented state.
library;

import 'package:flutter/material.dart';

import '../core/library.dart';
import '../theme.dart';
import 'library/library_screen.dart';
import 'settings/settings_screen.dart';

class AppShell extends StatefulWidget {
  const AppShell({super.key, required this.library});
  final Library library;

  @override
  State<AppShell> createState() => _AppShellState();
}

class _AppShellState extends State<AppShell> {
  int _tab = 0;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      body: IndexedStack(
        index: _tab,
        children: [
          LibraryScreen(library: widget.library),
          const SettingsScreen(),
        ],
      ),
      bottomNavigationBar: NavigationBarTheme(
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
          selectedIndex: _tab,
          onDestinationSelected: (i) {
            // Index 1 is Sync, which has nothing behind it yet.
            if (i == 1) {
              ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
                content: Text('Syncing with the PC comes in the next phase.'),
                duration: Duration(seconds: 2),
              ));
              return;
            }
            setState(() => _tab = i == 0 ? 0 : 1);
          },
          destinations: const [
            NavigationDestination(
              icon: Icon(Icons.auto_stories_outlined),
              selectedIcon: Icon(Icons.auto_stories),
              label: 'Library',
            ),
            NavigationDestination(
              icon: Icon(Icons.sync, color: AppColors.muted),
              label: 'Sync',
            ),
            NavigationDestination(
              icon: Icon(Icons.tune_outlined),
              selectedIcon: Icon(Icons.tune),
              label: 'Settings',
            ),
          ],
        ),
      ),
    );
  }
}
