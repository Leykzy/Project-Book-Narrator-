/// Sync — UI design page 12.
///
/// Honest about what exists. The design's "Being prepared on your PC" section
/// needs the processing queue to report stage and percent, which is the
/// desktop app's half of Phase 4 and not built yet, so it is absent rather
/// than faked. Everything else on the page is real.
library;

import 'dart:io';

import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';

import '../../core/library.dart';
import '../../core/sync/sync_api.dart';
import '../../core/sync/sync_service.dart';
import '../../theme.dart';
import 'pair_screen.dart';

class SyncScreen extends StatefulWidget {
  const SyncScreen({super.key, required this.sync, required this.library});

  final SyncService sync;
  final Library library;

  @override
  State<SyncScreen> createState() => _SyncScreenState();
}

class _SyncScreenState extends State<SyncScreen> {
  SyncService get sync => widget.sync;
  Library get library => widget.library;

  bool _picking = false;

  @override
  void initState() {
    super.initState();
    // Ask the PC how the books this phone sent are getting on. Unawaited and
    // silent: it is a courtesy refresh, and a PC that is asleep should not
    // greet you with an error for merely opening the screen.
    sync.refreshSent().ignore();
  }

  /// "Send to PC" — README §7.1's POST /books.
  ///
  /// The phone cannot make a book; Kokoro and PaddleOCR are on the PC. This
  /// is how an EPUB or PDF that is on the phone becomes a book you can hear.
  Future<void> _sendBook() async {
    setState(() => _picking = true);
    try {
      final picked = await FilePicker.pickFiles(
        dialogTitle: 'Choose an EPUB or PDF to send',
        // Android resolves many book files to no MIME type, and filtering
        // then hides the very files we want — the same reason the library's
        // importer takes FileType.any. The PC checks the extension anyway.
        type: FileType.any,
        withData: false,
      );
      final path = picked?.files.singleOrNull?.path;
      if (path == null) return;

      final sent = await sync.sendBook(File(path));
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
            sent.duplicate
                ? '${sent.title} is already on the PC'
                : '${sent.title} sent — the PC is processing it',
          ),
        ),
      );
    } on SyncException catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(e.message)));
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('Could not send that file: $e')));
    } finally {
      if (mounted) setState(() => _picking = false);
    }
  }

  String _ago(DateTime? at) {
    if (at == null) return 'never';
    final d = DateTime.now().difference(at);
    if (d.inSeconds < 45) return 'just now';
    if (d.inMinutes < 60) return '${d.inMinutes} min ago';
    if (d.inHours < 24) return '${d.inHours} h ago';
    return '${d.inDays} d ago';
  }

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: sync,
      builder: (context, _) {
        final theme = Theme.of(context);
        return Scaffold(
          body: SafeArea(
            child: ListView(
              padding: const EdgeInsets.fromLTRB(20, 14, 20, 32),
              children: [
                Text('Sync', style: theme.textTheme.headlineMedium),
                const SizedBox(height: 18),
                if (!sync.isPaired)
                  _NotPaired(sync: sync)
                else ...[
                  _ConnectedCard(sync: sync, ago: _ago(sync.lastSync)),
                  if (sync.download != null) ...[
                    const SizedBox(height: 22),
                    const _Label('DOWNLOADING TO THIS PHONE'),
                    _DownloadCard(progress: sync.download!),
                  ],
                  if (sync.upload != null) ...[
                    const SizedBox(height: 22),
                    const _Label('SENDING TO THE PC'),
                    _UploadCard(progress: sync.upload!),
                  ],
                  const SizedBox(height: 22),
                  const _Label('SEND A BOOK TO THE PC'),
                  Card(
                    child: Padding(
                      padding: const EdgeInsets.fromLTRB(16, 14, 16, 14),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            'An EPUB or PDF on this phone is turned into a '
                            'book on the PC, then comes back ready to hear. '
                            'Recording happens there because the voice and '
                            'the OCR live there.',
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: AppColors.muted,
                              height: 1.45,
                            ),
                          ),
                          const SizedBox(height: 12),
                          SizedBox(
                            width: double.infinity,
                            child: FilledButton.icon(
                              onPressed: (_picking || sync.upload != null)
                                  ? null
                                  : _sendBook,
                              icon: _picking
                                  ? const SizedBox(
                                      width: 18,
                                      height: 18,
                                      child: CircularProgressIndicator(
                                        strokeWidth: 2.2,
                                      ),
                                    )
                                  : const Icon(Icons.upload_file),
                              label: const Text('Choose a book to send'),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                  if (sync.onPc.isNotEmpty) ...[
                    const SizedBox(height: 22),
                    const _Label('PROCESSING ON THE PC'),
                    for (final book in sync.onPc)
                      _OnPcCard(
                        book: book,
                        onDismiss: () => sync.stopFollowing(book.bookId),
                      ),
                  ],
                  if (sync.error != null) ...[
                    const SizedBox(height: 18),
                    Card(
                      color: theme.colorScheme.errorContainer,
                      child: Padding(
                        padding: const EdgeInsets.all(16),
                        child: Text(
                          sync.error!,
                          style: TextStyle(
                            color: theme.colorScheme.onErrorContainer,
                            height: 1.4,
                          ),
                        ),
                      ),
                    ),
                  ],
                  const SizedBox(height: 22),
                  const _Label('SYNC METHOD'),
                  Card(
                    child: Column(
                      children: [
                        ListTile(
                          title: const Text(
                            'Home Wi-Fi',
                            style: TextStyle(fontWeight: FontWeight.w700),
                          ),
                          subtitle: const Text('Fast, private, no setup'),
                          trailing: Icon(
                            Icons.check_box,
                            color: theme.colorScheme.primary,
                          ),
                        ),
                        Divider(
                          height: 1,
                          color: theme.colorScheme.outlineVariant,
                        ),
                        ListTile(
                          enabled: false,
                          title: const Text('Google Drive'),
                          subtitle: const Text(
                            'Sync away from home · comes in a later phase',
                          ),
                          trailing: Icon(
                            Icons.check_box_outline_blank,
                            color: AppColors.muted,
                          ),
                        ),
                      ],
                    ),
                  ),
                  const SizedBox(height: 18),
                  Center(
                    child: TextButton(
                      // NOT forget()-then-pair. Forgetting first meant that
                      // backing out of the pairing screen left the phone
                      // unpaired, having destroyed a working pairing to do
                      // nothing. Pairing overwrites the saved server, token
                      // and name anyway, so the old one only needs to go
                      // when a new one has actually arrived.
                      onPressed: sync.isRunning
                          ? null
                          : () => _openPairing(context),
                      child: const Text('Pair a different PC'),
                    ),
                  ),
                ],
                const SizedBox(height: 10),
                Text(
                  'Books are prepared on the PC. This screen only moves the '
                  'finished packages and your place in them.',
                  textAlign: TextAlign.center,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: AppColors.muted,
                    height: 1.45,
                  ),
                ),
              ],
            ),
          ),
        );
      },
    );
  }

  void _openPairing(BuildContext context) {
    Navigator.of(
      context,
    ).push(MaterialPageRoute(builder: (_) => PairScreen(sync: sync)));
  }
}

class _NotPaired extends StatelessWidget {
  const _NotPaired({required this.sync});
  final SyncService sync;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(20),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Icon(Icons.wifi_off, color: AppColors.muted),
                const SizedBox(width: 12),
                Text(
                  'No PC paired',
                  style: theme.textTheme.titleMedium?.copyWith(
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 10),
            Text(
              'Pair once and your books and your place move between the PC '
              'and this phone on their own.',
              style: theme.textTheme.bodyMedium?.copyWith(
                color: AppColors.muted,
                height: 1.45,
              ),
            ),
            const SizedBox(height: 16),
            FilledButton(
              style: FilledButton.styleFrom(
                minimumSize: const Size.fromHeight(50),
              ),
              onPressed: () => Navigator.of(
                context,
              ).push(MaterialPageRoute(builder: (_) => PairScreen(sync: sync))),
              child: const Text('Pair with your PC'),
            ),
          ],
        ),
      ),
    );
  }
}

class _ConnectedCard extends StatelessWidget {
  const _ConnectedCard({required this.sync, required this.ago});
  final SyncService sync;
  final String ago;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final busy = sync.isRunning;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          children: [
            Row(
              children: [
                Container(
                  width: 46,
                  height: 46,
                  decoration: BoxDecoration(
                    color: theme.colorScheme.primary.withValues(alpha: 0.12),
                    shape: BoxShape.circle,
                  ),
                  child: Icon(Icons.wifi, color: theme.colorScheme.primary),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        sync.serverName ?? 'Your PC',
                        style: theme.textTheme.titleMedium?.copyWith(
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        busy
                            ? switch (sync.phase) {
                                SyncPhase.progress => 'Comparing your place…',
                                SyncPhase.downloading => 'Downloading…',
                                _ => 'Working…',
                              }
                            : 'Home Wi-Fi · last sync $ago',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: AppColors.muted,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
            if (sync.summary != null && !busy) ...[
              const SizedBox(height: 12),
              Align(
                alignment: Alignment.centerLeft,
                child: Text(
                  sync.summary!,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.primary,
                    fontWeight: FontWeight.w700,
                  ),
                ),
              ),
            ],
            const SizedBox(height: 14),
            OutlinedButton(
              style: OutlinedButton.styleFrom(
                minimumSize: const Size.fromHeight(50),
              ),
              onPressed: busy ? sync.cancel : sync.syncNow,
              child: Text(busy ? 'Cancel' : 'Sync now'),
            ),
          ],
        ),
      ),
    );
  }
}

class _DownloadCard extends StatelessWidget {
  const _DownloadCard({required this.progress});
  final DownloadProgress progress;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final f = progress.fraction;
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    progress.title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: theme.textTheme.titleSmall?.copyWith(
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                ),
                Text(
                  f == null ? '…' : '${(f * 100).round()}%',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: AppColors.muted,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 10),
            ClipRRect(
              borderRadius: BorderRadius.circular(3),
              child: LinearProgressIndicator(
                value: f,
                minHeight: 6,
                backgroundColor: theme.colorScheme.outlineVariant,
              ),
            ),
            const SizedBox(height: 8),
            Text(
              'Resumes automatically if Wi-Fi drops',
              style: theme.textTheme.bodySmall?.copyWith(
                color: AppColors.muted,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

class _UploadCard extends StatelessWidget {
  const _UploadCard({required this.progress});
  final UploadProgress progress;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final mb = (progress.total / 1e6).toStringAsFixed(1);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    progress.title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                ),
                Text(
                  progress.fraction == null
                      ? '$mb MB'
                      : '${((progress.fraction ?? 0) * 100).round()}%',
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: AppColors.muted,
                  ),
                ),
              ],
            ),
            const SizedBox(height: 10),
            ClipRRect(
              borderRadius: BorderRadius.circular(4),
              child: LinearProgressIndicator(
                value: progress.fraction,
                minHeight: 6,
              ),
            ),
          ],
        ),
      ),
    );
  }
}

/// One book the PC is working on, as the PC describes it.
class _OnPcCard extends StatelessWidget {
  const _OnPcCard({required this.book, required this.onDismiss});
  final BookStatus book;
  final VoidCallback onDismiss;

  /// Six stages, from README §4. Showing "3 of 6 · Clean" is the difference
  /// between a progress bar and knowing the PC has not simply hung.
  String get _line {
    if (book.isReady) return 'Ready — it will arrive on the next sync';
    if (book.isFailed) return book.error ?? 'Processing failed';
    final n = book.stageNumber, label = book.stageLabel;
    final detail = book.stageDetail;
    final stage = (n != null && label != null)
        ? 'Step $n of 6 · $label'
        : book.status;
    return (detail != null && detail.isNotEmpty) ? '$stage · $detail' : stage;
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final failed = book.isFailed;
    return Card(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 14, 8, 14),
        child: Row(
          children: [
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    book.title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(fontWeight: FontWeight.w700),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    _line,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: failed ? theme.colorScheme.error : AppColors.muted,
                      height: 1.35,
                    ),
                  ),
                  if (!book.isFinished) ...[
                    const SizedBox(height: 10),
                    ClipRRect(
                      borderRadius: BorderRadius.circular(4),
                      child: LinearProgressIndicator(
                        // Null while a stage has not said how much there is
                        // to do, which draws an indeterminate bar rather
                        // than a confident and wrong zero.
                        value: book.fraction,
                        minHeight: 5,
                      ),
                    ),
                  ],
                ],
              ),
            ),
            IconButton(
              tooltip: 'Stop following this book',
              icon: const Icon(Icons.close, size: 18),
              onPressed: onDismiss,
            ),
          ],
        ),
      ),
    );
  }
}

class _Label extends StatelessWidget {
  const _Label(this.text);
  final String text;

  @override
  Widget build(BuildContext context) => Padding(
    padding: const EdgeInsets.only(left: 4, bottom: 8),
    child: Text(
      text,
      style: Theme.of(context).textTheme.labelSmall?.copyWith(
        color: AppColors.muted,
        letterSpacing: 1.0,
        fontWeight: FontWeight.w700,
      ),
    ),
  );
}
