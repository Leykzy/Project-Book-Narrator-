/// Book detail — UI design page 2 (light) and 20 (dark).
library;

import 'package:flutter/material.dart';

import '../../core/library.dart';
import '../../narr.dart';
import '../../theme.dart';
import '../../widgets/book_cover.dart';
import '../../core/playback.dart';
import '../reader/player_screen.dart';
import '../reader/player_view.dart';

class BookDetailScreen extends StatefulWidget {
  const BookDetailScreen({
    super.key,
    required this.library,
    required this.playback,
    required this.entry,
    this.heroTag,
  });

  final Library library;
  final PlaybackController playback;
  final LibraryEntry entry;

  /// The cover this screen's cover flew from — see [PlayerView.heroTag].
  final Object? heroTag;

  @override
  State<BookDetailScreen> createState() => _BookDetailScreenState();
}

class _BookDetailScreenState extends State<BookDetailScreen> {
  LibraryEntry get _entry => widget.library.entries.firstWhere(
    (e) => e.manifest.bookId == widget.entry.manifest.bookId,
    orElse: () => widget.entry,
  );

  List<ChapterRef> get _playable => _entry.manifest.chapters
      .where((c) => widget.entry.book.audioFile(c.id).existsSync())
      .toList();

  /// [readAlong] picks which of the two sibling views opens: the Reader shows
  /// the whole chapter, the Player shows the cover and three lines.
  Future<void> _open(ChapterRef chapter, {bool readAlong = false}) async {
    await widget.playback.open(_entry, chapter, autoplay: !readAlong);
    if (!mounted) return;
    await Navigator.of(context).push(
      MaterialPageRoute(
        builder: (_) => readAlong
            ? PlayerScreen(library: widget.library, playback: widget.playback)
            // The same tag it received: the cover carries on from this screen
            // to the player, so the flight is one continuous movement from the
            // grid tile the user tapped.
            : PlayerView(
                library: widget.library,
                playback: widget.playback,
                heroTag: widget.heroTag,
              ),
      ),
    );
    if (mounted) setState(() {});
  }

  Future<void> _continue({bool readAlong = false}) async {
    final progress = _entry.progress;
    final chapters = _playable;
    if (chapters.isEmpty) return;
    final target = progress == null
        ? chapters.first
        : chapters.firstWhere(
            (c) => c.id == progress.chapterId,
            orElse: () => chapters.first,
          );
    await _open(target, readAlong: readAlong);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final entry = _entry;
    final m = entry.manifest;
    final body = m.chapters.where((c) => c.isBody).length;
    final current = entry.currentChapter;
    final playable = _playable;

    return Scaffold(
      appBar: AppBar(leading: const BackButton()),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(20, 0, 20, 40),
        children: [
          Center(
            child: SizedBox(
              width: 190,
              child: BookCover(
                title: m.title,
                author: m.author,
                paletteSeed: m.paletteSeed,
                aspectRatio: 0.72,
                titleSize: 24,
                heroTag: widget.heroTag,
              ),
            ),
          ),
          const SizedBox(height: 22),
          Center(
            child: Text(
              m.title,
              textAlign: TextAlign.center,
              style: theme.textTheme.headlineSmall?.copyWith(
                fontWeight: FontWeight.w800,
              ),
            ),
          ),
          const SizedBox(height: 6),
          Center(
            child: Text(
              [
                if (m.author != null) m.author!,
                body == 1 ? '1 chapter' : '$body chapters',
                // The designs print the source format here. has_page_numbers is
                // false for EPUB, which is also what stops the reader inventing
                // page numbers.
                m.hasPageNumbers ? 'PDF' : 'EPUB',
              ].join(' · '),
              style: theme.textTheme.bodyMedium?.copyWith(
                color: AppColors.muted,
              ),
            ),
          ),
          const SizedBox(height: 22),
          if (current != null) ...[
            Row(
              children: [
                Text(
                  'Chapter ${current.n} of ${m.chapters.length}',
                  style: theme.textTheme.bodyMedium?.copyWith(
                    color: AppColors.muted,
                  ),
                ),
                const Spacer(),
                Text(
                  '${(entry.fraction * 100).round()}% · '
                  '${entry.remaining.inMinutes} min left',
                  style: theme.textTheme.bodyMedium?.copyWith(
                    color: AppColors.muted,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 8),
            ClipRRect(
              borderRadius: BorderRadius.circular(3),
              child: LinearProgressIndicator(
                value: entry.fraction,
                minHeight: 5,
                backgroundColor: theme.colorScheme.outlineVariant,
              ),
            ),
            const SizedBox(height: 20),
          ],
          Row(
            children: [
              Expanded(
                child: FilledButton.icon(
                  onPressed: playable.isEmpty ? null : _continue,
                  icon: const Icon(Icons.play_arrow),
                  label: Text(entry.started ? 'Continue' : 'Start'),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: playable.isEmpty
                      ? null
                      : () => _continue(readAlong: true),
                  icon: const Icon(Icons.menu_book_outlined),
                  label: const Text('Read along'),
                ),
              ),
            ],
          ),
          const SizedBox(height: 22),
          Card(
            child: Column(
              children: [
                _Row(
                  label: 'Voice',
                  value: m.voiceLabel.isEmpty ? 'unknown' : m.voiceLabel,
                ),
                Divider(height: 1, color: theme.colorScheme.outlineVariant),
                _Row(
                  label: 'Footnotes',
                  // Baked into the audio at synthesis, so this reports what the
                  // package did - it is not a switch.
                  value: m.footnotes == 'read' ? 'Read aloud' : 'Skipped',
                ),
                Divider(height: 1, color: theme.colorScheme.outlineVariant),
                _Row(
                  label: 'On this phone',
                  value:
                      '${playable.length} of ${m.chapters.length} '
                      'chapters have audio',
                ),
              ],
            ),
          ),
          const SizedBox(height: 26),
          Text('Chapters', style: theme.textTheme.titleLarge),
          const SizedBox(height: 6),
          for (final c in m.chapters)
            _ChapterRow(
              chapter: c,
              state: _stateOf(c, entry),
              hasAudio: widget.entry.book.audioFile(c.id).existsSync(),
              onTap: () => _open(c),
            ),
        ],
      ),
    );
  }

  /// "Done / Playing / waiting" derives from the current chapter - it needs no
  /// extra field in the package.
  String _stateOf(ChapterRef c, LibraryEntry entry) {
    final current = entry.currentChapter;
    if (current == null) return '';
    if (c.id == current.id) return 'Playing';
    return c.n < current.n ? 'Done' : '';
  }
}

class _Row extends StatelessWidget {
  const _Row({required this.label, required this.value});
  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 14),
      child: Row(
        children: [
          Text(
            label,
            style: theme.textTheme.bodyMedium?.copyWith(color: AppColors.muted),
          ),
          const Spacer(),
          Flexible(
            child: Text(
              value,
              textAlign: TextAlign.right,
              style: theme.textTheme.bodyMedium?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _ChapterRow extends StatelessWidget {
  const _ChapterRow({
    required this.chapter,
    required this.state,
    required this.hasAudio,
    required this.onTap,
  });

  final ChapterRef chapter;
  final String state;
  final bool hasAudio;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final playing = state == 'Playing';
    final minutes = (chapter.durationMs / 60000).round();
    return InkWell(
      onTap: hasAudio ? onTap : null,
      child: Padding(
        padding: const EdgeInsets.symmetric(vertical: 14),
        child: Row(
          children: [
            SizedBox(
              width: 30,
              child: Text(
                '${chapter.n}',
                style: theme.textTheme.bodyMedium?.copyWith(
                  color: playing ? theme.colorScheme.primary : AppColors.muted,
                ),
              ),
            ),
            Expanded(
              child: Text(
                chapter.title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: theme.textTheme.bodyLarge?.copyWith(
                  color: playing
                      ? theme.colorScheme.primary
                      : hasAudio
                      ? null
                      : AppColors.muted,
                  fontWeight: playing ? FontWeight.w700 : null,
                ),
              ),
            ),
            const SizedBox(width: 10),
            Text(
              !hasAudio
                  ? 'no audio'
                  : state.isNotEmpty
                  ? state
                  : '$minutes min',
              style: theme.textTheme.bodySmall?.copyWith(
                color: playing ? theme.colorScheme.primary : AppColors.muted,
                fontWeight: playing ? FontWeight.w700 : null,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
