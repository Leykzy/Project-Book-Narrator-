/// Downloads & storage — UI design page 16.
///
/// Sizes are measured off the unpacked files rather than tracked, so they
/// cannot drift from what is actually on disk.
library;

import 'dart:io';

import 'package:flutter/material.dart';

import '../../core/library.dart';
import '../../theme.dart';

class StorageScreen extends StatefulWidget {
  const StorageScreen({super.key, required this.library});
  final Library library;

  @override
  State<StorageScreen> createState() => _StorageScreenState();
}

class _BookUsage {
  _BookUsage(this.entry, this.audio, this.text);
  final LibraryEntry entry;
  final int audio;
  final int text;
  int get total => audio + text;
}

class _StorageScreenState extends State<StorageScreen> {
  List<_BookUsage> _usage = [];
  bool _loading = true;

  @override
  void initState() {
    super.initState();
    _measure();
  }

  Future<void> _measure() async {
    final out = <_BookUsage>[];
    for (final entry in widget.library.entries) {
      out.add(
        _BookUsage(
          entry,
          _dirSize(Directory('${entry.book.dir.path}/audio')),
          _dirSize(Directory('${entry.book.dir.path}/content')) +
              _dirSize(Directory('${entry.book.dir.path}/figures')),
        ),
      );
    }
    out.sort((a, b) => b.total.compareTo(a.total));
    if (mounted) {
      setState(() {
        _usage = out;
        _loading = false;
      });
    }
  }

  int _dirSize(Directory d) {
    if (!d.existsSync()) return 0;
    var total = 0;
    for (final f in d.listSync(recursive: true)) {
      if (f is File) total += f.lengthSync();
    }
    return total;
  }

  String _mb(int bytes) => bytes < 1024 * 1024
      ? '${(bytes / 1024).round()} KB'
      : '${(bytes / 1048576).toStringAsFixed(bytes < 10 * 1048576 ? 1 : 0)} MB';

  Future<void> _delete(_BookUsage u) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Remove ${u.entry.manifest.title}?'),
        // Honest about what is lost. Once sync exists this really is
        // re-downloadable; until then a USB copy is the only way back.
        content: const Text(
          'The audio and text are deleted from this phone. Your place in the '
          'book is kept.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancel'),
          ),
          TextButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(
              'Remove',
              style: TextStyle(color: Theme.of(ctx).colorScheme.error),
            ),
          ),
        ],
      ),
    );
    if (ok != true) return;
    u.entry.book.dir.deleteSync(recursive: true);
    await widget.library.load();
    await _measure();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final audio = _usage.fold(0, (s, u) => s + u.audio);
    final text = _usage.fold(0, (s, u) => s + u.text);
    final total = audio + text;

    return Scaffold(
      appBar: AppBar(
        leading: const BackButton(),
        title: const Text('Downloads & storage'),
      ),
      body: _loading
          ? const Center(child: CircularProgressIndicator())
          : ListView(
              padding: const EdgeInsets.fromLTRB(20, 4, 20, 32),
              children: [
                Card(
                  child: Padding(
                    padding: const EdgeInsets.all(18),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          crossAxisAlignment: CrossAxisAlignment.baseline,
                          textBaseline: TextBaseline.alphabetic,
                          children: [
                            Text(
                              _mb(total),
                              style: theme.textTheme.headlineMedium?.copyWith(
                                fontWeight: FontWeight.w800,
                              ),
                            ),
                            const SizedBox(width: 10),
                            Text(
                              'used by Book Narrator',
                              style: theme.textTheme.bodySmall?.copyWith(
                                color: AppColors.muted,
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 14),
                        ClipRRect(
                          borderRadius: BorderRadius.circular(4),
                          child: SizedBox(
                            height: 8,
                            child: Row(
                              children: [
                                Expanded(
                                  flex: total == 0 ? 1 : audio,
                                  child: Container(
                                    color: theme.colorScheme.primary,
                                  ),
                                ),
                                Expanded(
                                  flex: total == 0 ? 0 : text,
                                  child: Container(
                                    color: theme.colorScheme.primary.withValues(
                                      alpha: 0.45,
                                    ),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                        const SizedBox(height: 12),
                        Row(
                          children: [
                            _Key(
                              color: theme.colorScheme.primary,
                              label: 'Audio ${_mb(audio)}',
                            ),
                            const SizedBox(width: 18),
                            _Key(
                              color: theme.colorScheme.primary.withValues(
                                alpha: 0.45,
                              ),
                              label: 'Text & figures ${_mb(text)}',
                            ),
                          ],
                        ),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 22),
                Text(
                  'BOOKS ON THIS PHONE',
                  style: theme.textTheme.labelSmall?.copyWith(
                    color: AppColors.muted,
                    letterSpacing: 1.0,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                const SizedBox(height: 8),
                Card(
                  child: Column(
                    children: [
                      for (var i = 0; i < _usage.length; i++) ...[
                        if (i > 0)
                          Divider(
                            height: 1,
                            color: theme.colorScheme.outlineVariant,
                          ),
                        ListTile(
                          title: Text(
                            _usage[i].entry.manifest.title,
                            style: theme.textTheme.bodyLarge?.copyWith(
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                          subtitle: Text(
                            '${_mb(_usage[i].total)} · '
                            '${_usage[i].entry.finished
                                ? 'finished'
                                : _usage[i].entry.started
                                ? 'in progress'
                                : 'not started'}',
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: AppColors.muted,
                            ),
                          ),
                          trailing: IconButton(
                            icon: const Icon(Icons.delete_outline),
                            onPressed: () => _delete(_usage[i]),
                          ),
                        ),
                      ],
                      if (_usage.isEmpty)
                        const Padding(
                          padding: EdgeInsets.all(20),
                          child: Text('No books on this phone yet.'),
                        ),
                    ],
                  ),
                ),
                const SizedBox(height: 18),
                Text(
                  // The two toggles the design puts here both act on sync.
                  'Automatic downloads and removing finished books arrive with '
                  'PC syncing.',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: AppColors.muted,
                    height: 1.4,
                  ),
                ),
              ],
            ),
    );
  }
}

class _Key extends StatelessWidget {
  const _Key({required this.color, required this.label});
  final Color color;
  final String label;

  @override
  Widget build(BuildContext context) => Row(
    mainAxisSize: MainAxisSize.min,
    children: [
      Container(
        width: 10,
        height: 10,
        decoration: BoxDecoration(color: color, shape: BoxShape.circle),
      ),
      const SizedBox(width: 6),
      Text(
        label,
        style: Theme.of(
          context,
        ).textTheme.bodySmall?.copyWith(color: AppColors.muted),
      ),
    ],
  );
}
