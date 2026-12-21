/// Speed and sleep timer — UI design page 14.
library;

import 'package:flutter/material.dart';

import '../../core/playback.dart';
import '../../core/preferences.dart';
import '../../theme.dart';

Future<void> showSpeedSleepSheet(
  BuildContext context,
  PlaybackController playback, {
  bool sleepFirst = false,
}) => showModalBottomSheet<void>(
  context: context,
  backgroundColor: Theme.of(context).colorScheme.surface,
  shape: const RoundedRectangleBorder(
    borderRadius: BorderRadius.vertical(top: Radius.circular(24)),
  ),
  builder: (_) => _SpeedSleepSheet(playback: playback),
);

class _SpeedSleepSheet extends StatefulWidget {
  const _SpeedSleepSheet({required this.playback});
  final PlaybackController playback;

  @override
  State<_SpeedSleepSheet> createState() => _SpeedSleepSheetState();
}

class _SpeedSleepSheetState extends State<_SpeedSleepSheet> {
  static const _presets = [0.8, 1.0, 1.1, 1.25, 1.5];

  PlaybackController get p => widget.playback;

  String _fmt(double v) => formatSpeed(v);

  @override
  Widget build(BuildContext context) => AnimatedBuilder(
    // Listen to the controller rather than mirroring it with local setState.
    //
    // Every number in this sheet — the speed, which preset is lit, the sleep
    // countdown — belongs to the PlaybackController, and the controller
    // notifies on each change. Tapping a preset DID set the speed before this
    // (the player behind the sheet showed the new value as soon as the sheet
    // was dismissed), but the sheet itself went on showing the old one.
    // Listening to the source makes the sheet correct for changes it did not
    // cause either: a chapter advance, or the default being changed in
    // Settings while the sheet is open.
    animation: p,
    builder: (context, _) => _body(context),
  );

  Widget _body(BuildContext context) {
    final theme = Theme.of(context);
    return SafeArea(
      // The content is a few pixels taller than the sheet on a short screen —
      // it overflowed by 2.7px once the per-book speed line was added, and a
      // larger system font would make that worse. Scrolling costs nothing
      // when everything fits.
      child: SingleChildScrollView(
        padding: const EdgeInsets.fromLTRB(20, 10, 20, 20),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Center(
              child: Container(
                width: 44,
                height: 4,
                decoration: BoxDecoration(
                  color: theme.colorScheme.outlineVariant,
                  borderRadius: BorderRadius.circular(2),
                ),
              ),
            ),
            const SizedBox(height: 18),
            Row(
              children: [
                Text('Speed', style: theme.textTheme.titleLarge),
                const Spacer(),
                // Which book this applies to is not cosmetic: the same sheet
                // used to change every book at once, and the speed was
                // forgotten on restart. Saying so is the only way the
                // difference is visible.
                if (p.speedIsPerBook)
                  TextButton(
                    onPressed: () async {
                      await p.clearSpeed();
                    },
                    child: Text('Use ${_fmt(p.defaultSpeed)}× default'),
                  ),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              p.speedIsPerBook
                  ? 'This book only. Kept when you come back to it.'
                  : 'Following your default. Changing it here applies to this '
                        'book only.',
              style: theme.textTheme.bodySmall?.copyWith(
                color: AppColors.muted,
                height: 1.4,
              ),
            ),
            const SizedBox(height: 10),
            Center(
              child: RichText(
                text: TextSpan(
                  style: theme.textTheme.displaySmall?.copyWith(
                    fontWeight: FontWeight.w800,
                  ),
                  children: [
                    TextSpan(text: _fmt(p.speed)),
                    TextSpan(
                      text: ' ×',
                      style: theme.textTheme.titleMedium?.copyWith(
                        color: AppColors.muted,
                      ),
                    ),
                  ],
                ),
              ),
            ),
            Row(
              children: [
                _RoundButton(icon: Icons.remove, onTap: () => _nudge(-0.05)),
                Expanded(
                  child: Slider(
                    value: p.speed.clamp(
                      AppPreferences.minSpeed,
                      AppPreferences.maxSpeed,
                    ),
                    min: AppPreferences.minSpeed,
                    max: AppPreferences.maxSpeed,
                    divisions: 30,
                    // Heard live while dragging, written once on release —
                    // see PlaybackController.previewSpeed.
                    onChanged: (v) =>
                          p.previewSpeed(double.parse(v.toStringAsFixed(2))),
                    onChangeEnd: (v) =>
                        p.setSpeed(double.parse(v.toStringAsFixed(2))),
                  ),
                ),
                _RoundButton(icon: Icons.add, onTap: () => _nudge(0.05)),
              ],
            ),
            const SizedBox(height: 6),
            Row(
              children: [
                for (final preset in _presets)
                  Expanded(
                    child: Padding(
                      padding: const EdgeInsets.symmetric(horizontal: 3),
                      child: _Pill(
                        label: '${_fmt(preset)}×',
                        selected: (p.speed - preset).abs() < 0.001,
                        onTap: () => p.setSpeed(preset),
                      ),
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 26),
            Divider(color: theme.colorScheme.outlineVariant, height: 1),
            const SizedBox(height: 20),
            Text('Sleep timer', style: theme.textTheme.titleLarge),
            const SizedBox(height: 12),
            Wrap(
              spacing: 10,
              runSpacing: 10,
              children: [
                _Pill(
                  label: 'Off',
                  selected: p.sleepAt == null && !p.sleepAtChapterEnd,
                  wide: true,
                  onTap: () => p.setSleepIn(null),
                ),
                for (final mins in const [15, 30, 45, 60])
                  _Pill(
                    label: mins == 60 ? '1 hour' : '$mins min',
                    selected: _isSleepIn(mins),
                    wide: true,
                    onTap: () => p.setSleepIn(Duration(minutes: mins)),
                  ),
                _Pill(
                  label: 'End of chapter',
                  selected: p.sleepAtChapterEnd,
                  wide: true,
                  onTap: () => p.setSleepAtChapterEnd(),
                ),
              ],
            ),
            const SizedBox(height: 16),
            Text(
              // Not marketing copy - the controller really does wait for a unit
              // boundary before pausing.
              'Stops at the end of a sentence, never mid-word'
              '${_remainingLabel()}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: AppColors.muted,
                height: 1.4,
              ),
            ),
          ],
        ),
      ),
    );
  }

  bool _isSleepIn(int minutes) {
    final left = p.sleepRemaining;
    if (left == null) return false;
    // Within half a minute of the preset, allowing for the clock ticking down.
    return (left.inSeconds - minutes * 60).abs() < 30;
  }

  String _remainingLabel() {
    final left = p.sleepRemaining;
    if (left == null) return '';
    final m = left.inMinutes;
    final s = left.inSeconds % 60;
    return ' · $m:${s.toString().padLeft(2, '0')} left';
  }

  void _nudge(double by) {
    final next = (p.speed + by).clamp(
      AppPreferences.minSpeed,
      AppPreferences.maxSpeed,
    );
    p.setSpeed(double.parse(next.toStringAsFixed(2)));
  }
}

class _RoundButton extends StatelessWidget {
  const _RoundButton({required this.icon, required this.onTap});
  final IconData icon;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) => Material(
    shape: CircleBorder(
      side: BorderSide(color: Theme.of(context).colorScheme.outlineVariant),
    ),
    clipBehavior: Clip.antiAlias,
    child: InkWell(
      onTap: onTap,
      child: Padding(padding: const EdgeInsets.all(10), child: Icon(icon)),
    ),
  );
}

class _Pill extends StatelessWidget {
  const _Pill({
    required this.label,
    required this.selected,
    required this.onTap,
    this.wide = false,
  });

  final String label;
  final bool selected;
  final VoidCallback onTap;
  final bool wide;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Material(
      color: selected ? theme.colorScheme.primary : theme.colorScheme.surface,
      clipBehavior: Clip.antiAlias,
      // NOT also `borderRadius:`. Material asserts the two are mutually
      // exclusive, so passing both threw on every build of this pill — which
      // meant the whole speed and sleep sheet rendered as a wall of red error
      // boxes. The shape already carries the same radius; the borderRadius
      // was redundant as well as illegal.
      shape: RoundedRectangleBorder(
        borderRadius: BorderRadius.circular(12),
        side: selected
            ? BorderSide.none
            : BorderSide(color: theme.colorScheme.outlineVariant),
      ),
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: EdgeInsets.symmetric(
            horizontal: wide ? 18 : 6,
            vertical: wide ? 14 : 11,
          ),
          child: Text(
            label,
            textAlign: TextAlign.center,
            style: theme.textTheme.bodyMedium?.copyWith(
              color: selected ? theme.colorScheme.onPrimary : null,
              fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
            ),
          ),
        ),
      ),
    );
  }
}
