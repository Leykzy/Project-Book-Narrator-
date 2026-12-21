/// Chapters — UI design page 6.
library;

import 'package:flutter/material.dart';

import '../../core/library.dart';
import '../../core/playback.dart';
import '../../narr.dart';
import '../../theme.dart';

class ChaptersScreen extends StatefulWidget {
  const ChaptersScreen({
    super.key,
    required this.library,
    required this.playback,
    required this.entry,
  });

  final Library library;
  final PlaybackController playback;
  final LibraryEntry entry;

  @override
  State<ChaptersScreen> createState() => _ChaptersScreenState();
}

class _ChaptersScreenState extends State<ChaptersScreen> {
  String _query = '';

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final m = widget.entry.manifest;
    final body = m.chapters.where((c) => c.isBody).length;
    final current = widget.playback.chapter;

    final chapters = m.chapters
        .where(
          (c) =>
              _query.isEmpty ||
              c.title.toLowerCase().contains(_query.toLowerCase()),
        )
        .toList();

    return Scaffold(
      appBar: AppBar(
        leading: const BackButton(),
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('Chapters', style: theme.textTheme.titleLarge),
            Text(
              '${m.title} · ${body == 1 ? '1 chapter' : '$body chapters'}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: AppColors.muted,
              ),
            ),
          ],
        ),
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(20, 4, 20, 32),
        children: [
          TextField(
            onChanged: (v) => setState(() => _query = v),
            decoration: InputDecoration(
              // Chapter titles only. Searching the TEXT of a book is screen 15,
              // which needs an index over the sentences - see docs/ui-audit.md.
              hintText: 'Search chapter titles',
              filled: true,
              fillColor: theme.colorScheme.surface,
              prefixIcon: const Icon(Icons.search),
              border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(14),
                borderSide: BorderSide(color: theme.colorScheme.outlineVariant),
              ),
              enabledBorder: OutlineInputBorder(
                borderRadius: BorderRadius.circular(14),
                borderSide: BorderSide(color: theme.colorScheme.outlineVariant),
              ),
            ),
          ),
          const SizedBox(height: 10),
          for (final c in chapters)
            _ChapterRow(
              chapter: c,
              isCurrent: c.id == current?.id,
              isDone: current != null && c.n < current.n,
              hasAudio: widget.entry.book.audioFile(c.id).existsSync(),
              onTap: () async {
                await widget.playback.open(widget.entry, c, autoplay: true);
                if (context.mounted) Navigator.of(context).pop();
              },
            ),
        ],
      ),
    );
  }
}

class _ChapterRow extends StatelessWidget {
  const _ChapterRow({
    required this.chapter,
    required this.isCurrent,
    required this.isDone,
    required this.hasAudio,
    required this.onTap,
  });

  final ChapterRef chapter;
  final bool isCurrent;
  final bool isDone;
  final bool hasAudio;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final minutes = (chapter.durationMs / 60000).round();
    final trailing = !hasAudio
        ? 'no audio'
        : isCurrent
        ? 'Playing'
        : isDone
        ? 'Done'
        : '$minutes min';

    return InkWell(
      onTap: hasAudio ? onTap : null,
      child: Container(
        decoration: BoxDecoration(
          border: Border(
            bottom: BorderSide(color: theme.colorScheme.outlineVariant),
          ),
        ),
        padding: const EdgeInsets.symmetric(vertical: 18),
        child: Row(
          children: [
            SizedBox(
              width: 34,
              child: Text(
                '${chapter.n}',
                style: theme.textTheme.bodyMedium?.copyWith(
                  color: isCurrent
                      ? theme.colorScheme.primary
                      : AppColors.muted,
                  fontWeight: isCurrent ? FontWeight.w700 : null,
                ),
              ),
            ),
            Expanded(
              child: Text(
                chapter.title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: theme.textTheme.bodyLarge?.copyWith(
                  color: isCurrent
                      ? theme.colorScheme.primary
                      : isDone || !hasAudio
                      ? AppColors.muted
                      : null,
                  fontWeight: isCurrent ? FontWeight.w700 : null,
                ),
              ),
            ),
            const SizedBox(width: 10),
            Text(
              trailing,
              style: theme.textTheme.bodySmall?.copyWith(
                color: isCurrent ? theme.colorScheme.primary : AppColors.muted,
                fontWeight: isCurrent ? FontWeight.w700 : null,
              ),
            ),
          ],
        ),
      ),
    );
  }
}
