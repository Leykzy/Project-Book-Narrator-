/// Library — UI design page 1 (light) and 19 (dark).
///
/// Honest about Phase 3: the designs show a "Synced with PC" line and an
/// "On PC" filter, both of which need the sync client from Phase 4. Rather
/// than fake them, they are left out until there is a PC to sync with.
library;

import 'package:flutter/material.dart';

import '../../core/library.dart';
import '../../theme.dart';
import '../../widgets/book_cover.dart';
import 'book_detail_screen.dart';

enum LibraryFilter { all, inProgress, finished }

class LibraryScreen extends StatefulWidget {
  const LibraryScreen({super.key, required this.library});
  final Library library;

  @override
  State<LibraryScreen> createState() => _LibraryScreenState();
}

class _LibraryScreenState extends State<LibraryScreen> {
  LibraryFilter _filter = LibraryFilter.all;

  List<LibraryEntry> get _visible {
    final all = widget.library.entries;
    return switch (_filter) {
      LibraryFilter.all => all,
      LibraryFilter.inProgress =>
        all.where((e) => e.started && !e.finished).toList(),
      LibraryFilter.finished => all.where((e) => e.finished).toList(),
    };
  }

  LibraryEntry? get _continueListening {
    final started =
        widget.library.entries.where((e) => e.started && !e.finished).toList();
    if (started.isEmpty) return null;
    started.sort((a, b) =>
        b.progress!.updatedAt.compareTo(a.progress!.updatedAt));
    return started.first;
  }

  Future<void> _openBook(LibraryEntry entry) async {
    await Navigator.of(context).push(MaterialPageRoute(
      builder: (_) => BookDetailScreen(library: widget.library, entry: entry),
    ));
    if (mounted) setState(() {}); // progress may have moved
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final entries = _visible;

    return Scaffold(
      body: SafeArea(
        child: CustomScrollView(
          slivers: [
            SliverToBoxAdapter(
              child: Padding(
                padding: const EdgeInsets.fromLTRB(20, 12, 12, 4),
                child: Row(
                  children: [
                    Text('Library', style: theme.textTheme.headlineMedium),
                    const Spacer(),
                    IconButton(
                      icon: const Icon(Icons.search),
                      // Screen 15. Needs an index over the sentence text, which
                      // the package already carries - see docs/ui-audit.md.
                      onPressed: null,
                      tooltip: 'Search (not built yet)',
                    ),
                  ],
                ),
              ),
            ),
            if (_continueListening != null)
              SliverToBoxAdapter(
                child: _ContinueCard(
                  entry: _continueListening!,
                  onPlay: () => _openBook(_continueListening!),
                ),
              ),
            SliverToBoxAdapter(
              child: _Filters(
                value: _filter,
                onChanged: (f) => setState(() => _filter = f),
              ),
            ),
            if (entries.isEmpty)
              const SliverFillRemaining(
                hasScrollBody: false,
                child: _EmptyLibrary(),
              )
            else
              SliverPadding(
                padding: const EdgeInsets.fromLTRB(20, 4, 20, 32),
                sliver: SliverGrid(
                  gridDelegate:
                      const SliverGridDelegateWithFixedCrossAxisCount(
                    crossAxisCount: 2,
                    mainAxisSpacing: 22,
                    crossAxisSpacing: 16,
                    childAspectRatio: 0.72,
                  ),
                  delegate: SliverChildBuilderDelegate(
                    (context, i) => _BookTile(
                      entry: entries[i],
                      onTap: () => _openBook(entries[i]),
                    ),
                    childCount: entries.length,
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _ContinueCard extends StatelessWidget {
  const _ContinueCard({required this.entry, required this.onPlay});
  final LibraryEntry entry;
  final VoidCallback onPlay;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final chapter = entry.currentChapter;
    final mins = entry.remaining.inMinutes;
    return Padding(
      padding: const EdgeInsets.fromLTRB(20, 8, 20, 18),
      child: Card(
        child: Padding(
          padding: const EdgeInsets.all(14),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              SizedBox(
                width: 62,
                child: BookCover(
                  title: entry.manifest.title,
                  author: entry.manifest.author,
                  paletteSeed: entry.book.manifest.paletteSeed,
                  aspectRatio: 0.78,
                  titleSize: 10,
                  showAuthor: false,
                ),
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('CONTINUE LISTENING',
                        style: theme.textTheme.labelSmall?.copyWith(
                          color: theme.colorScheme.primary,
                          fontWeight: FontWeight.w800,
                          letterSpacing: 0.8,
                        )),
                    const SizedBox(height: 4),
                    Text(entry.manifest.title,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: theme.textTheme.titleMedium),
                    const SizedBox(height: 2),
                    Text(
                      '${chapter?.title ?? ''} · $mins min left',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: theme.textTheme.bodySmall
                          ?.copyWith(color: AppColors.muted),
                    ),
                    const SizedBox(height: 10),
                    ClipRRect(
                      borderRadius: BorderRadius.circular(3),
                      child: LinearProgressIndicator(
                        value: entry.fraction,
                        minHeight: 5,
                        backgroundColor: theme.colorScheme.outlineVariant,
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 10),
              IconButton.filled(
                iconSize: 28,
                onPressed: onPlay,
                icon: const Icon(Icons.play_arrow),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

class _Filters extends StatelessWidget {
  const _Filters({required this.value, required this.onChanged});
  final LibraryFilter value;
  final ValueChanged<LibraryFilter> onChanged;

  @override
  Widget build(BuildContext context) => SingleChildScrollView(
        scrollDirection: Axis.horizontal,
        padding: const EdgeInsets.fromLTRB(20, 0, 20, 14),
        child: Row(
          children: [
            for (final (f, label) in const [
              (LibraryFilter.all, 'All'),
              (LibraryFilter.inProgress, 'In progress'),
              (LibraryFilter.finished, 'Finished'),
              // "On PC" omitted: it lists books still processing on the PC,
              // which needs the sync client. Phase 4.
            ])
              Padding(
                padding: const EdgeInsets.only(right: 10),
                child: _FilterChip(
                  label: label,
                  selected: value == f,
                  onTap: () => onChanged(f),
                ),
              ),
          ],
        ),
      );
}

/// The pill filters from design page 1: the selected one is solid near-black
/// with white text, the rest are white with a hairline border. Material 3's
/// default ChoiceChip uses secondaryContainer, which came out teal.
class _FilterChip extends StatelessWidget {
  const _FilterChip({
    required this.label,
    required this.selected,
    required this.onTap,
  });

  final String label;
  final bool selected;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final dark = theme.brightness == Brightness.dark;
    final fill = selected
        ? (dark ? theme.colorScheme.onSurface : const Color(0xFF14151A))
        : theme.colorScheme.surface;
    final ink = selected
        ? (dark ? theme.colorScheme.surface : Colors.white)
        : theme.colorScheme.onSurface;

    return Material(
      color: fill,
      shape: StadiumBorder(
        side: selected
            ? BorderSide.none
            : BorderSide(color: theme.colorScheme.outlineVariant),
      ),
      clipBehavior: Clip.antiAlias,
      child: InkWell(
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 11),
          child: Text(
            label,
            style: theme.textTheme.bodyMedium?.copyWith(
              color: ink,
              fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
            ),
          ),
        ),
      ),
    );
  }
}

class _BookTile extends StatelessWidget {
  const _BookTile({required this.entry, required this.onTap});
  final LibraryEntry entry;
  final VoidCallback onTap;

  String get _status {
    if (entry.finished) return 'Finished';
    final p = entry.progress;
    if (p == null) return 'Not started';
    final chapter = entry.currentChapter?.title ?? '';
    return '$chapter · ${(entry.fraction * 100).round()}%';
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return GestureDetector(
      onTap: onTap,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(
            child: BookCover(
              title: entry.manifest.title,
              author: entry.manifest.author,
              paletteSeed: entry.book.manifest.paletteSeed,
              aspectRatio: 1,
            ),
          ),
          const SizedBox(height: 8),
          Text(entry.manifest.title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.titleSmall
                  ?.copyWith(fontWeight: FontWeight.w700)),
          const SizedBox(height: 2),
          Text(_status,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style:
                  theme.textTheme.bodySmall?.copyWith(color: AppColors.muted)),
        ],
      ),
    );
  }
}

class _EmptyLibrary extends StatelessWidget {
  const _EmptyLibrary();

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Container(
              width: 110,
              height: 110,
              decoration: BoxDecoration(
                borderRadius: BorderRadius.circular(16),
                border: Border.all(
                    color: theme.colorScheme.outlineVariant,
                    style: BorderStyle.solid),
              ),
              child: Icon(Icons.menu_book_outlined,
                  size: 44, color: AppColors.muted),
            ),
            const SizedBox(height: 22),
            Text('No books yet', style: theme.textTheme.titleLarge),
            const SizedBox(height: 10),
            Text(
              'Copy a .narr package onto this phone and it will appear here.\n'
              'Syncing from the PC comes later.',
              textAlign: TextAlign.center,
              style: theme.textTheme.bodyMedium?.copyWith(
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
