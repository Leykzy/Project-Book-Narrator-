/// Settings — UI design pages 18 (light) and 22 (dark).
///
/// Only the rows that mean something in Phase 3 are live. The listening
/// toggles - footnotes, figures, tables - are deliberately absent: those are
/// baked into the audio at synthesis, so they are a property of each package
/// rather than a switch on the phone. The book detail screen reports them.
library;

import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../../theme.dart';

class SettingsScreen extends StatefulWidget {
  const SettingsScreen({super.key});

  @override
  State<SettingsScreen> createState() => _SettingsScreenState();
}

class _SettingsScreenState extends State<SettingsScreen> {
  static const _kTheme = 'theme_mode';
  static const _kTextSize = 'reading_text_size';
  static const _kSkip = 'skip_seconds';

  SharedPreferences? _prefs;
  String _themeMode = 'system';
  double _textSize = 18;
  int _skipSeconds = 15;

  @override
  void initState() {
    super.initState();
    SharedPreferences.getInstance().then((p) {
      if (!mounted) return;
      setState(() {
        _prefs = p;
        _themeMode = p.getString(_kTheme) ?? 'system';
        _textSize = p.getDouble(_kTextSize) ?? 18;
        _skipSeconds = p.getInt(_kSkip) ?? 15;
      });
    });
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Scaffold(
      body: SafeArea(
        child: ListView(
          padding: const EdgeInsets.fromLTRB(20, 14, 20, 32),
          children: [
            Text('Settings', style: theme.textTheme.headlineMedium),
            const SizedBox(height: 20),
            _SectionLabel('Appearance'),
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
                      selected: switch (_themeMode) {
                        'light' => 1,
                        'dark' => 2,
                        _ => 0,
                      },
                      onChanged: (i) {
                        final v = ['system', 'light', 'dark'][i];
                        setState(() => _themeMode = v);
                        _prefs?.setString(_kTheme, v);
                        // Applying this live needs the theme lifted above
                        // MaterialApp. Wired when the player work settles.
                      },
                    ),
                    const SizedBox(height: 18),
                    Text('Reading text size',
                        style: theme.textTheme.titleSmall),
                    Slider(
                      value: _textSize,
                      min: 14,
                      max: 26,
                      divisions: 6,
                      label: '${_textSize.round()} pt',
                      onChanged: (v) {
                        setState(() => _textSize = v);
                        _prefs?.setDouble(_kTextSize, v);
                      },
                    ),
                    Text(
                      'Every book is a conversation waiting to happen.',
                      style: TextStyle(
                        fontFamily: readingFontFamily,
                        fontSize: _textSize,
                        height: 1.5,
                      ),
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 22),
            _SectionLabel('Listening'),
            Card(
              child: Column(
                children: [
                  _Row(
                    label: 'Skip back / forward',
                    value: '$_skipSeconds s',
                    onTap: () {
                      const steps = [10, 15, 30];
                      final next =
                          steps[(steps.indexOf(_skipSeconds) + 1) % steps.length];
                      setState(() => _skipSeconds = next);
                      _prefs?.setInt(_kSkip, next);
                    },
                  ),
                ],
              ),
            ),
            const SizedBox(height: 22),
            Text(
              'Footnotes, figures and tables are chosen on the PC before a book '
              'is recorded, so they are fixed inside each package. The book '
              'detail screen shows what each one used.',
              style: theme.textTheme.bodySmall
                  ?.copyWith(color: AppColors.muted, height: 1.45),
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
                      fontWeight:
                          i == selected ? FontWeight.w700 : FontWeight.w500,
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
            Text(value,
                style: theme.textTheme.bodyMedium
                    ?.copyWith(color: AppColors.muted)),
          ],
        ),
      ),
    );
  }
}
