/// Library — UI design page 23, with the Add books panel of page 26.
///
/// Drop target, "Processing now", then "Ready". The drop target is the
/// primary way books get in: on a desktop, dragging a file onto a window is
/// the gesture people already know.
library;

import 'dart:io';

import 'package:desktop_drop/desktop_drop.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../theme.dart';
import '../../widgets/book_cover.dart';
import '../engine_client.dart';
import 'processing_page.dart';

const _accepted = {'.epub', '.pdf'};

class LibraryPage extends StatefulWidget {
  const LibraryPage({super.key, required this.engine});
  final EngineClient engine;

  @override
  State<LibraryPage> createState() => _LibraryPageState();
}

class _LibraryPageState extends State<LibraryPage> {
  bool _hovering = false;
  String _search = '';

  Future<void> _addFiles(List<File> files) async {
    final usable = files
        .where((f) => _accepted.contains(_suffix(f.path)))
        .toList();
    final rejected = files.length - usable.length;

    if (usable.isEmpty) {
      _say(
        rejected > 0
            ? 'Only EPUB and PDF files can be processed.'
            : 'Nothing to add.',
      );
      return;
    }

    final voice = await _askVoice(usable.length);
    if (voice == null) return;

    var added = 0;
    for (final file in usable) {
      try {
        await widget.engine.addBook(file, voice: voice);
        added++;
      } on EngineException catch (e) {
        _say('${_name(file.path)}: ${e.message}');
      }
    }
    if (added > 0) {
      _say(
        '$added book${added == 1 ? '' : 's'} queued'
        '${rejected > 0 ? ' · $rejected skipped' : ''}',
      );
    }
  }

  /// Design page 26 is a whole screen for this. Until the watch folder and
  /// the per-book options exist, the only choice that changes the output is
  /// the voice, so it is one dialog rather than a page of disabled switches.
  Future<String?> _askVoice(int count) async {
    final voices = widget.engine.voices;
    if (voices.isEmpty) {
      _say('The engine has not reported any voices yet.');
      return null;
    }
    var picked = voices.first.id;

    return showDialog<String>(
      context: context,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setLocal) => AlertDialog(
          title: Text(count == 1 ? 'Add a book' : 'Add $count books'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text('Narrator voice'),
              const SizedBox(height: 10),
              DropdownButtonFormField<String>(
                initialValue: picked,
                items: [
                  for (final v in voices)
                    DropdownMenuItem(
                      value: v.id,
                      child: Text('${v.label} · ${v.accent} · Kokoro'),
                    ),
                ],
                onChanged: (v) => setLocal(() => picked = v ?? picked),
              ),
              const SizedBox(height: 14),
              Text(
                'Figures, footnotes and tables use the engine defaults. They '
                'are baked into the audio, so they are chosen here and not on '
                'the phone.',
                style: Theme.of(ctx).textTheme.bodySmall?.copyWith(
                  color: AppColors.muted,
                  height: 1.4,
                ),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const Text('Cancel'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, picked),
              child: const Text('Start processing'),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _browse() async {
    final picked = await FilePicker.pickFiles(
      allowMultiple: true,
      type: FileType.custom,
      allowedExtensions: const ['epub', 'pdf'],
      dialogTitle: 'Choose EPUB or PDF files',
    );
    final files = [
      for (final f in picked?.files ?? const [])
        if (f.path != null) File(f.path!),
    ];
    if (files.isNotEmpty) await _addFiles(files);
  }

  void _say(String message) {
    if (!mounted) return;
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text(message)));
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final engine = widget.engine;
    final query = _search.trim().toLowerCase();
    final ready = engine.books
        .where((b) => query.isEmpty || b.title.toLowerCase().contains(query))
        .toList();
    final busy = engine.active;

    return DropTarget(
      onDragEntered: (_) => setState(() => _hovering = true),
      onDragExited: (_) => setState(() => _hovering = false),
      onDragDone: (d) {
        setState(() => _hovering = false);
        _addFiles([for (final f in d.files) File(f.path)]);
      },
      child: ListView(
        padding: const EdgeInsets.fromLTRB(28, 24, 28, 32),
        children: [
          LayoutBuilder(
            builder: (context, c) {
              final search = SizedBox(
                width: 200,
                child: TextField(
                  decoration: const InputDecoration(
                    hintText: 'Search books',
                    isDense: true,
                    border: OutlineInputBorder(),
                  ),
                  onChanged: (v) => setState(() => _search = v),
                ),
              );
              final add = FilledButton(
                onPressed: engine.connected ? _browse : null,
                child: const Text('Add book'),
              );
              final title = Text(
                'Library',
                style: theme.textTheme.headlineMedium,
              );
              // An explicit breakpoint rather than a Wrap: predictable, and
              // the only thing that matters on an 853-logical-wide screen.
              if (c.maxWidth >= 560) {
                return Row(
                  children: [
                    title,
                    const Spacer(),
                    search,
                    const SizedBox(width: 12),
                    add,
                  ],
                );
              }
              return Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  title,
                  const SizedBox(height: 12),
                  Row(
                    children: [
                      Expanded(child: search),
                      const SizedBox(width: 12),
                      add,
                    ],
                  ),
                ],
              );
            },
          ),
          const SizedBox(height: 18),
          _DropZone(hovering: _hovering, onBrowse: _browse),
          if (!engine.connected) ...[
            const SizedBox(height: 18),
            _EngineDown(engine: engine),
          ],
          if (busy.isNotEmpty) ...[
            const SizedBox(height: 24),
            Text(
              'Processing now',
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const SizedBox(height: 10),
            for (final job in busy) JobRow(job: job, engine: engine),
          ],
          const SizedBox(height: 24),
          Text(
            'Ready',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 12),
          if (ready.isEmpty)
            Padding(
              padding: const EdgeInsets.symmetric(vertical: 30),
              child: Text(
                engine.connected
                    ? 'No finished books yet. Drop one above and it starts on its own.'
                    : '',
                style: theme.textTheme.bodyMedium?.copyWith(
                  color: AppColors.muted,
                ),
              ),
            )
          else
            Wrap(
              spacing: 18,
              runSpacing: 18,
              children: [
                for (final b in ready) _BookTile(book: b, engine: engine),
              ],
            ),
        ],
      ),
    );
  }
}

class _DropZone extends StatelessWidget {
  const _DropZone({required this.hovering, required this.onBrowse});
  final bool hovering;
  final VoidCallback onBrowse;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return AnimatedContainer(
      duration: const Duration(milliseconds: 120),
      padding: const EdgeInsets.all(20),
      decoration: BoxDecoration(
        color: hovering
            ? theme.colorScheme.primary.withValues(alpha: 0.06)
            : Colors.transparent,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(
          color: hovering
              ? theme.colorScheme.primary
              : theme.colorScheme.outlineVariant,
          width: hovering ? 1.6 : 1,
        ),
      ),
      child: Row(
        children: [
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  hovering
                      ? 'Drop them to start'
                      : 'Drop EPUB or PDF files here',
                  style: theme.textTheme.titleSmall?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  'They are copied into the engine originals folder and start '
                  'processing on their own.',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: AppColors.muted,
                  ),
                ),
              ],
            ),
          ),
          OutlinedButton(onPressed: onBrowse, child: const Text('Browse…')),
        ],
      ),
    );
  }
}

class _EngineDown extends StatelessWidget {
  const _EngineDown({required this.engine});
  final EngineClient engine;

  Future<void> _choose() async {
    final folder = await FilePicker.getDirectoryPath(
      dialogTitle: 'Choose the Book Narrator folder',
    );
    if (folder != null) await engine.useEngineFolder(folder);
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final ink = theme.colorScheme.onErrorContainer;
    // Starting is not an error, so it does not get to be red.
    final starting = engine.starting;
    return Card(
      color: starting ? null : theme.colorScheme.errorContainer,
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Row(
          children: [
            if (starting)
              const SizedBox(
                width: 22,
                height: 22,
                child: CircularProgressIndicator(strokeWidth: 2.5),
              )
            else
              Icon(Icons.power_off, color: ink),
            const SizedBox(width: 12),
            Expanded(
              child: Text(
                starting
                    ? 'Starting the engine. The first time after the PC '
                          'starts can take up to a minute.'
                    : engine.startProblem ?? 'The engine is not running.',
                style: TextStyle(color: starting ? null : ink, height: 1.4),
              ),
            ),
            if (!starting) ...[
              const SizedBox(width: 12),
              if (engine.needsFolder)
                FilledButton(
                  onPressed: _choose,
                  child: const Text('Choose folder'),
                )
              else
                FilledButton(
                  onPressed: engine.startEngine,
                  child: const Text('Start engine'),
                ),
            ],
          ],
        ),
      ),
    );
  }
}

class _BookTile extends StatelessWidget {
  const _BookTile({required this.book, required this.engine});
  final ReadyBook book;
  final EngineClient engine;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return SizedBox(
      width: 168,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Stack(
            children: [
              BookCover(
                title: book.title,
                author: book.author,
                paletteSeed: book.bookId.hashCode,
                aspectRatio: 1.05,
                titleSize: 15,
              ),
              Positioned(
                top: 4,
                right: 4,
                child: IconButton(
                  tooltip: 'Delete this package',
                  iconSize: 18,
                  icon: const Icon(Icons.more_horiz),
                  onPressed: () => _confirmDelete(context),
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Text(
            book.title,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: theme.textTheme.bodyMedium?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            book.isPartial
                ? '${book.chaptersWithAudio} of ${book.chapters} chapters have audio'
                : '${book.chapters} chapters · ${(book.sizeBytes / 1e6).round()} MB',
            maxLines: 2,
            style: theme.textTheme.labelSmall?.copyWith(
              color: book.isPartial ? theme.colorScheme.error : AppColors.muted,
              height: 1.3,
            ),
          ),
        ],
      ),
    );
  }

  Future<void> _confirmDelete(BuildContext context) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Delete ${book.title}?'),
        content: const Text(
          'The .narr package is deleted from this PC. Phones that already '
          'have it keep their copy, and your place in the book is kept.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancel'),
          ),
          TextButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(
              'Delete',
              style: TextStyle(color: Theme.of(ctx).colorScheme.error),
            ),
          ),
        ],
      ),
    );
    if (ok == true) await engine.deleteBook(book.bookId);
  }
}

String _suffix(String path) {
  final dot = path.lastIndexOf('.');
  return dot < 0 ? '' : path.substring(dot).toLowerCase();
}

String _name(String path) => path.split(Platform.pathSeparator).last;
