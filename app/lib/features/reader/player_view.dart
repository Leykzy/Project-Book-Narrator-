/// Player — UI design pages 3 (light) and 21 (dark).
///
/// The sibling of the Reader: same playback, different view. This one shows the
/// cover and three lines of context; the Reader shows the whole chapter. The
/// book icon top-right switches between them.
library;

import 'package:flutter/material.dart';

import '../../core/library.dart';
import '../../core/playback.dart';
import '../../theme.dart';
import '../../widgets/book_cover.dart';
import '../../widgets/play_pause_icon.dart';
import '../../widgets/skip_icon.dart';
import 'chapters_screen.dart';
import 'player_screen.dart';
import 'skip_matter.dart';
import 'speed_sleep_sheet.dart';

class PlayerView extends StatelessWidget {
  const PlayerView({
    super.key,
    required this.library,
    required this.playback,
    this.heroTag,
  });

  final Library library;
  final PlaybackController playback;

  /// The cover this screen's cover flew from, supplied by whoever pushed it.
  ///
  /// The player is reachable from the grid, the Continue card, the book detail
  /// screen and the mini player, and each of those draws its own cover. The
  /// tag has to come from the caller because only the caller knows which one
  /// the eye was last on.
  final Object? heroTag;

  String _clock(Duration d) =>
      '${d.inMinutes}:${(d.inSeconds % 60).toString().padLeft(2, '0')}';

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return AnimatedBuilder(
      animation: playback,
      builder: (context, _) {
        final entry = playback.entry;
        final chapter = playback.chapter;
        if (entry == null || chapter == null) {
          return const Scaffold(body: Center(child: Text('Nothing playing')));
        }
        final (before, current, after) = playback.context;

        return Scaffold(
          appBar: AppBar(
            leading: IconButton(
              icon: const Icon(Icons.keyboard_arrow_down),
              onPressed: () => Navigator.of(context).pop(),
            ),
            centerTitle: true,
            title: Column(
              children: [
                Text(
                  'Playing from',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: AppColors.muted,
                  ),
                ),
                Text(
                  entry.manifest.title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: theme.textTheme.titleMedium,
                ),
              ],
            ),
            actions: [
              IconButton(
                tooltip: 'Read along',
                icon: const Icon(Icons.menu_book_outlined),
                onPressed: () => Navigator.of(context).pushReplacement(
                  MaterialPageRoute(
                    builder: (_) =>
                        PlayerScreen(library: library, playback: playback),
                  ),
                ),
              ),
            ],
          ),
          body: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 22),
            child: Column(
              children: [
                const SizedBox(height: 4),
                Flexible(
                  flex: 5,
                  child: Center(
                    child: SizedBox(
                      width: 230,
                      child: BookCover(
                        title: entry.manifest.title,
                        author: entry.manifest.author,
                        paletteSeed: entry.manifest.paletteSeed,
                        aspectRatio: 0.72,
                        titleSize: 26,
                        heroTag: heroTag,
                      ),
                    ),
                  ),
                ),
                const SizedBox(height: 18),
                Align(
                  alignment: Alignment.centerLeft,
                  child: Text(
                    'Chapter ${chapter.n} · ${chapter.title}',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: theme.textTheme.titleSmall?.copyWith(
                      color: theme.colorScheme.primary,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                const SizedBox(height: 10),
                // Expanded, not Flexible: sized to its text, this area grew and
                // shrank with every sentence and the controls under it jumped,
                // so a tap aimed at the Skip button could land on the slider.
                Expanded(
                  flex: 4,
                  child: SingleChildScrollView(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        if (before != null) _Line(before.text, faded: true),
                        if (current != null) _Line(current.text, faded: false),
                        if (after != null) _Line(after.text, faded: true),
                      ],
                    ),
                  ),
                ),
                SkipMatterButton(playback: playback),
                _Scrubber(playback: playback, clock: _clock),
                _StepRow(playback: playback),
                _Transport(playback: playback),
                _BottomRow(library: library, playback: playback),
                const SizedBox(height: 6),
              ],
            ),
          ),
        );
      },
    );
  }
}

class _Line extends StatelessWidget {
  const _Line(this.text, {required this.faded});
  final String text;
  final bool faded;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: Text(
        text,
        style: TextStyle(
          fontFamily: readingFontFamily,
          fontSize: faded ? 17 : 21,
          height: 1.4,
          color: theme.colorScheme.onSurface.withValues(
            alpha: faded ? 0.38 : 1.0,
          ),
        ),
      ),
    );
  }
}

class _Scrubber extends StatelessWidget {
  const _Scrubber({required this.playback, required this.clock});
  final PlaybackController playback;
  final String Function(Duration) clock;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return StreamBuilder<Duration>(
      stream: playback.positionStream,
      builder: (context, snap) {
        final pos = snap.data ?? Duration.zero;
        final total = playback.duration;
        final max = total.inMilliseconds.toDouble();
        return Column(
          children: [
            SliderTheme(
              data: SliderTheme.of(context).copyWith(
                thumbShape: const RoundSliderThumbShape(enabledThumbRadius: 7),
              ),
              child: Slider(
                value: max == 0
                    ? 0
                    : pos.inMilliseconds.clamp(0, max.toInt()).toDouble(),
                max: max == 0 ? 1 : max,
                onChanged: (v) =>
                    playback.seek(Duration(milliseconds: v.round())),
              ),
            ),
            Padding(
              padding: const EdgeInsets.symmetric(horizontal: 6),
              child: Row(
                children: [
                  Text(
                    clock(pos),
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: AppColors.muted,
                    ),
                  ),
                  const Spacer(),
                  Text(
                    '-${clock(total - pos)}',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: AppColors.muted,
                    ),
                  ),
                ],
              ),
            ),
          ],
        );
      },
    );
  }
}

/// Sentence and paragraph stepping — README §8's "skip sentence or paragraph".
///
/// Kept deliberately quiet: two small chevron pairs with a label between them,
/// so the eye still lands on the main transport underneath. The 10-second
/// buttons are what you reach for while walking; these are for when you missed
/// a line, or want the paragraph again.
class _StepRow extends StatelessWidget {
  const _StepRow({required this.playback});
  final PlaybackController playback;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);

    Widget group(String label, VoidCallback back, VoidCallback forward) => Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        IconButton(
          tooltip: 'Previous $label',
          visualDensity: VisualDensity.compact,
          iconSize: 20,
          color: AppColors.muted,
          icon: const Icon(Icons.chevron_left),
          onPressed: back,
        ),
        Text(
          label,
          style: theme.textTheme.labelMedium?.copyWith(color: AppColors.muted),
        ),
        IconButton(
          tooltip: 'Next $label',
          visualDensity: VisualDensity.compact,
          iconSize: 20,
          color: AppColors.muted,
          icon: const Icon(Icons.chevron_right),
          onPressed: forward,
        ),
      ],
    );

    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceEvenly,
      children: [
        group('Sentence', playback.previousSentence, playback.nextSentence),
        group('Paragraph', playback.previousParagraph, playback.nextParagraph),
      ],
    );
  }
}

class _Transport extends StatelessWidget {
  const _Transport({required this.playback});
  final PlaybackController playback;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.symmetric(vertical: 10),
    child: Row(
      mainAxisAlignment: MainAxisAlignment.spaceEvenly,
      children: [
        IconButton(
          iconSize: 26,
          tooltip: 'Previous chapter',
          icon: const Icon(Icons.skip_previous),
          // Restarts the chapter first and only steps back on a second
          // press, the way every other player behaves.
          onPressed: playback.previousChapter,
        ),
        IconButton(
          iconSize: 30,
          icon: SkipIcon(seconds: playback.skip.inSeconds, forward: false),
          onPressed: playback.skipBack,
        ),
        StreamBuilder<Object>(
          stream: playback.playerStateStream,
          builder: (context, _) => Container(
            width: 74,
            height: 74,
            decoration: BoxDecoration(
              color: Theme.of(context).colorScheme.primary,
              shape: BoxShape.circle,
            ),
            child: IconButton(
              iconSize: 38,
              color: Theme.of(context).colorScheme.onPrimary,
              icon: PlayPauseIcon(playing: playback.playing),
              onPressed: playback.toggle,
            ),
          ),
        ),
        IconButton(
          iconSize: 30,
          icon: SkipIcon(seconds: playback.skip.inSeconds, forward: true),
          onPressed: playback.skipForward,
        ),
        IconButton(
          iconSize: 26,
          tooltip: 'Next chapter',
          icon: const Icon(Icons.skip_next),
          onPressed: playback.hasNextChapter ? playback.nextChapter : null,
        ),
      ],
    ),
  );
}

class _BottomRow extends StatelessWidget {
  const _BottomRow({required this.library, required this.playback});
  final Library library;
  final PlaybackController playback;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final entry = playback.entry!;
    Widget item(String label, Widget icon, VoidCallback onTap) => Expanded(
      child: InkWell(
        onTap: onTap,
        borderRadius: BorderRadius.circular(12),
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 8),
          child: Column(
            children: [
              icon,
              const SizedBox(height: 4),
              Text(
                label,
                style: theme.textTheme.labelSmall?.copyWith(
                  color: AppColors.muted,
                ),
              ),
            ],
          ),
        ),
      ),
    );

    return Row(
      children: [
        item(
          'Speed',
          Text(
            '${playback.speed.toStringAsFixed(playback.speed % 1 == 0 ? 1 : 2)}×',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w800,
            ),
          ),
          () => showSpeedSleepSheet(context, playback),
        ),
        item(
          'Sleep',
          const Icon(Icons.bedtime_outlined, size: 22),
          () => showSpeedSleepSheet(context, playback, sleepFirst: true),
        ),
        item(
          entry.manifest.voiceLabel.isEmpty
              ? 'Voice'
              : entry.manifest.voiceLabel,
          const Icon(Icons.mic_none, size: 22),
          () => ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(
              content: Text('The voice is chosen on the PC before recording.'),
              duration: Duration(seconds: 2),
            ),
          ),
        ),
        item('Chapters', const Icon(Icons.list, size: 22), () {
          Navigator.of(context).push(
            MaterialPageRoute(
              builder: (_) => ChaptersScreen(
                library: library,
                playback: playback,
                entry: entry,
              ),
            ),
          );
        }),
      ],
    );
  }
}
