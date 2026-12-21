/// Settings — UI design pages 18 (light) and 22 (dark).
///
/// Only the rows that mean something in Phase 3 are live. The listening
/// toggles - footnotes, figures, tables - are deliberately absent: those are
/// baked into the audio at synthesis, so they are a property of each package
/// rather than a switch on the phone. The book detail screen reports them.
///
/// The three live rows read and write [AppPreferences], which sits above
/// MaterialApp, so the theme repaints and the player picks up the new skip
/// interval as soon as they change.
library;

import 'package:flutter/material.dart';

import '../../core/library.dart';
import '../../core/preferences.dart';
import '../../theme.dart';
import 'storage_screen.dart';

class SettingsScreen extends StatelessWidget {
  const SettingsScreen({super.key, required this.library});
  final Library library;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final prefs = PreferencesScope.of(context);

    return Scaffold(
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(20, 14, 20, 32),
          children: [
            Text('Settings', style: theme.textTheme.headlineMedium),
            const SizedBox(height: 20),
            const _SectionLabel('Appearance'),
            Card(
              child: Padding(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('Theme', style: theme.textTheme.titleSmall),
                    const SizedBox(height: 10),
                    _Segmented(
                      options: const ['System', 'Light', 'Dark'],
                      selected: switch (prefs.themeMode) {
                        ThemeMode.light => 1,
                        ThemeMode.dark => 2,
                        ThemeMode.system => 0,
                      },
                      onChanged: (i) => prefs.themeMode = const [
                        ThemeMode.system,
                        ThemeMode.light,
                        ThemeMode.dark,
                      ][i],
                    ),
                    const SizedBox(height: 18),
                    Text(
                      'Reading text size',
                      style: theme.textTheme.titleSmall,
                    ),
                    Slider(
                      value: prefs.readingTextSize,
                      min: 14,
                      max: 26,
                      divisions: 6,
                      label: '${prefs.readingTextSize.round()} pt',
                      onChanged: (v) => prefs.readingTextSize = v,
                    ),
                    Text(
                      'Every book is a conversation waiting to happen.',
                      style: TextStyle(
                        fontFamily: readingFontFamily,
                        fontSize: prefs.readingTextSize,
                        height: 1.5,
                      ),
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 22),
            const _SectionLabel('Listening'),
            Card(
              child: Column(
                children: [
                  _Row(
                    label: 'Skip back / forward',
                    value: '${prefs.skipSeconds} s',
                    onTap: () {
                      const steps = [10, 15, 30];
                      prefs.skipSeconds =
                          steps[(steps.indexOf(prefs.skipSeconds) + 1) %
                              steps.length];
                    },
                  ),
                  Divider(
                    height: 1,
                    color: theme.colorScheme.outlineVariant,
                  ),
                  Padding(
                    padding: const EdgeInsets.fromLTRB(16, 12, 16, 10),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Expanded(
                              child: Text(
                                'Speed for new books',
                                style: theme.textTheme.titleSmall,
                              ),
                            ),
                            Text(
                              '${formatSpeed(prefs.defaultSpeed)}×',
                              style: theme.textTheme.titleSmall?.copyWith(
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                          ],
                        ),
                        Slider(
                          value: prefs.defaultSpeed,
                          min: AppPreferences.minSpeed,
                          max: AppPreferences.maxSpeed,
                          divisions: 30,
                          onChanged: (v) => prefs.defaultSpeed = double.parse(
                            v.toStringAsFixed(2),
                          ),
                        ),
                        Text(
                          // The distinction is worth spelling out: without it,
                          // setting a speed in the player looks like it should
                          // have changed this.
                          'A book keeps its own speed once you change it while '
                          'listening. This is only the speed a book starts at.',
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: AppColors.muted,
                            height: 1.4,
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 22),
            const _SectionLabel('Storage'),
            Card(
              child: _Row(
                label: 'Books on this phone',
                value: '${library.entries.length}',
                onTap: () => Navigator.of(context).push(
                  MaterialPageRoute(
                    builder: (_) => StorageScreen(library: library),
                  ),
                ),
              ),
            ),
            const SizedBox(height: 22),
            Text(
              'Footnotes, figures and tables are chosen on the PC before a book '
              'is recorded, so they are fixed inside each package. The book '
              'detail screen shows what each one used.',
              style: theme.textTheme.bodySmall?.copyWith(
                color: AppColors.muted,
                height: 1.45,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _SectionLabel extends StatelessWidget {
  const _SectionLabel(this.text);
  final String text;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(left: 4, bottom: 8),
    child: Text(
      text.toUpperCase(),
      style: Theme.of(context).textTheme.labelSmall?.copyWith(
        color: AppColors.muted,
        letterSpacing: 1.0,
        fontWeight: FontWeight.w700,
      ),
    ),
  );
}

class _Segmented extends StatelessWidget {
  const _Segmented({
    required this.options,
    required this.selected,
    required this.onChanged,
  });

  final List<String> options;
  final int selected;
  final ValueChanged<int> onChanged;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      decoration: BoxDecoration(
        color: theme.scaffoldBackgroundColor,
        borderRadius: BorderRadius.circular(12),
      ),
      padding: const EdgeInsets.all(4),
      child: Row(
        children: [
          for (var i = 0; i < options.length; i++)
            Expanded(
              child: GestureDetector(
                onTap: () => onChanged(i),
                child: Container(
                  alignment: Alignment.center,
                  padding: const EdgeInsets.symmetric(vertical: 10),
                  decoration: BoxDecoration(
                    color: i == selected ? theme.colorScheme.surface : null,
                    borderRadius: BorderRadius.circular(9),
                  ),
                  child: Text(
                    options[i],
                    style: theme.textTheme.bodyMedium?.copyWith(
                      fontWeight: i == selected
                          ? FontWeight.w700
                          : FontWeight.w500,
                      color: i == selected ? null : AppColors.muted,
                    ),
                  ),
                ),
              ),
            ),
        ],
      ),
    );
  }
}

class _Row extends StatelessWidget {
  const _Row({required this.label, required this.value, this.onTap});
  final String label;
  final String value;
  final VoidCallback? onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return InkWell(
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 16),
        child: Row(
          children: [
            Text(label, style: theme.textTheme.bodyLarge),
            const Spacer(),
            Text(
              value,
              style: theme.textTheme.bodyMedium?.copyWith(
                color: AppColors.muted,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
