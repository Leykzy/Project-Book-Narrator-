/// Settings — UI design page 28, restricted to what is true.
///
/// The design draws a lot of switches. Most of them describe behaviour that
/// does not exist yet — "start with Windows", a nightly processing window,
/// a CPU budget, model installation. Showing them as live controls would be
/// the app lying about itself, so the ones that are not wired are listed
/// plainly as not built, and the ones that are real work.
library;

import 'dart:io';

import 'package:flutter/material.dart';

import '../../core/preferences.dart';
import '../../theme.dart';
import '../engine_client.dart';
import '../responsive.dart';

class SettingsPage extends StatelessWidget {
  const SettingsPage({super.key, required this.engine});
  final EngineClient engine;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final prefs = PreferencesScope.of(context);
    final status = engine.status;

    return ListView(
      padding: const EdgeInsets.fromLTRB(28, 24, 28, 32),
      children: [
        Text('Settings', style: theme.textTheme.headlineMedium),
        const SizedBox(height: 18),
        TwoPanels(
          leftFlex: 1,
          rightFlex: 1,
          left: Column(
            children: [
              _WatchFolderCard(
                path: status['watch_folder'] as String?,
                connected: engine.connected,
              ),
              const SizedBox(height: 14),
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(18),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'General',
                        style: theme.textTheme.titleSmall?.copyWith(
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                      const SizedBox(height: 14),
                      Row(
                        children: [
                          const Expanded(child: Text('Theme')),
                          SegmentedButton<ThemeMode>(
                            // Material 3's default selected fill is
                            // secondaryContainer, which lands teal against this
                            // palette — the same surprise as the phone's filter
                            // chip in Phase 3.
                            style: SegmentedButton.styleFrom(
                              selectedBackgroundColor:
                                  theme.colorScheme.primary,
                              selectedForegroundColor:
                                  theme.colorScheme.onPrimary,
                            ),
                            segments: const [
                              ButtonSegment(
                                value: ThemeMode.system,
                                label: Text('System'),
                              ),
                              ButtonSegment(
                                value: ThemeMode.light,
                                label: Text('Light'),
                              ),
                              ButtonSegment(
                                value: ThemeMode.dark,
                                label: Text('Dark'),
                              ),
                            ],
                            selected: {prefs.themeMode},
                            showSelectedIcon: false,
                            onSelectionChanged: (s) =>
                                prefs.themeMode = s.first,
                          ),
                        ],
                      ),
                      const Divider(height: 28),
                      Text(
                        'The engine keeps running when this window is closed, '
                        'because it is a separate process. Closing the window '
                        'does not stop a book, and phones can still sync.',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: AppColors.muted,
                          height: 1.45,
                        ),
                      ),
                      const SizedBox(height: 14),
                      _NotBuilt(const [
                        'Start with Windows',
                        'Run only while plugged in',
                        'A nightly processing window',
                        'A CPU budget while you work',
                      ]),
                    ],
                  ),
                ),
              ),
            ],
          ),
          right: Column(
            children: [
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(18),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'This PC',
                        style: theme.textTheme.titleSmall?.copyWith(
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                      const SizedBox(height: 12),
                      _Row('Engine', engine.connected ? 'Running' : 'Stopped'),
                      _Row('Books ready', '${status['ready'] ?? 0}'),
                      _Row('In the queue', '${status['queued'] ?? 0}'),
                      _Row('Phones paired', '${engine.devices.length}'),
                      _Row('Originals', '${status['originals'] ?? '—'}'),
                      const SizedBox(height: 12),
                      _EnginePower(engine: engine),
                    ],
                  ),
                ),
              ),
              const SizedBox(height: 14),
              Card(
                child: Padding(
                  padding: const EdgeInsets.all(18),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'Models on this PC',
                        style: theme.textTheme.titleSmall?.copyWith(
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                      const SizedBox(height: 10),
                      Text(
                        'Kokoro-82M, Kyutai Pocket TTS and Chatterbox Nano '
                        'read books; PaddleOCR reads scanned pages; Qwen3-VL '
                        'describes figures. The Voices page shows which '
                        'voices are ready on this PC.',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: AppColors.muted,
                          height: 1.5,
                        ),
                      ),
                      const SizedBox(height: 10),
                      Text(
                        'Installing and updating models from here is not '
                        'built; they are managed on disk.',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: AppColors.muted,
                          height: 1.5,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }
}

/// Start or stop the engine. It runs hidden, with no terminal window to
/// close, so this is the only obvious way to turn it off.
class _EnginePower extends StatelessWidget {
  const _EnginePower({required this.engine});
  final EngineClient engine;

  Future<void> _stop(BuildContext context) async {
    final recording = engine.jobs.any((j) => j.status == 'running');
    if (recording) {
      final sure = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Stop while a book is recording?'),
          content: const Text(
            'Finished chapters are kept. The one being recorded now starts '
            'again from its beginning next time.',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Keep recording'),
            ),
            FilledButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Stop engine'),
            ),
          ],
        ),
      );
      if (sure != true) return;
    }
    try {
      await engine.stopEngine();
    } on EngineException catch (e) {
      if (!context.mounted) return;
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text(e.message)));
    }
  }

  @override
  Widget build(BuildContext context) {
    if (engine.connected) {
      return OutlinedButton(
        onPressed: () => _stop(context),
        child: const Text('Stop engine'),
      );
    }
    return FilledButton(
      onPressed: engine.starting ? null : engine.startEngine,
      child: Text(engine.starting ? 'Starting…' : 'Start engine'),
    );
  }
}

/// The watch folder — README §4, Stage 1.
///
/// A feature whose whole value is being invisible still has to tell you
/// where it is listening, or dropping a book in becomes a guess. Read-only
/// for now: the folder is chosen with `--watch` when the engine starts, and
/// changing it from here would need the engine to persist settings of its
/// own, which it does not yet do.
class _WatchFolderCard extends StatelessWidget {
  const _WatchFolderCard({required this.path, required this.connected});

  final String? path;
  final bool connected;

  Future<void> _reveal(BuildContext context) async {
    final folder = path;
    if (folder == null) return;
    try {
      // explorer.exe exits non-zero even when it succeeds, so the result is
      // deliberately not checked — only a failure to start it is an error.
      await Process.start('explorer', [folder]);
    } catch (e) {
      if (!context.mounted) return;
      ScaffoldMessenger.of(
        context,
      ).showSnackBar(SnackBar(content: Text('Could not open the folder: $e')));
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final folder = path;

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Watch folder',
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w800,
              ),
            ),
            const SizedBox(height: 10),
            if (!connected)
              Text(
                'Start the engine to see where it is listening.',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: AppColors.muted,
                ),
              )
            else if (folder == null)
              Text(
                'Not watching a folder. The engine was started with '
                '--no-watch.',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: AppColors.muted,
                  height: 1.45,
                ),
              )
            else ...[
              Container(
                width: double.infinity,
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 10,
                ),
                decoration: BoxDecoration(
                  color: theme.colorScheme.surfaceContainerHighest.withValues(
                    alpha: 0.6,
                  ),
                  borderRadius: BorderRadius.circular(8),
                ),
                child: SelectableText(
                  folder,
                  maxLines: 2,
                  style: theme.textTheme.bodySmall?.copyWith(height: 1.4),
                ),
              ),
              const SizedBox(height: 12),
              Align(
                alignment: Alignment.centerLeft,
                child: OutlinedButton.icon(
                  onPressed: () => _reveal(context),
                  icon: const Icon(Icons.folder_open, size: 18),
                  label: const Text('Open folder'),
                ),
              ),
            ],
            const SizedBox(height: 12),
            Text(
              'Drop an EPUB or PDF in here and this PC starts on it by '
              'itself. It waits until the copy has finished before touching '
              'the file, then keeps the original.',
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

class _Row extends StatelessWidget {
  const _Row(this.label, this.value);
  final String label;
  final String value;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 8),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Expanded(child: Text(label, style: theme.textTheme.bodySmall)),
          Expanded(
            child: Text(
              value,
              textAlign: TextAlign.right,
              style: theme.textTheme.bodySmall?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _NotBuilt extends StatelessWidget {
  const _NotBuilt(this.items);
  final List<String> items;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: theme.colorScheme.surfaceContainerHighest.withValues(alpha: 0.6),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            'In the design, not built yet',
            style: theme.textTheme.labelSmall?.copyWith(
              color: AppColors.muted,
              fontWeight: FontWeight.w700,
              letterSpacing: 0.6,
            ),
          ),
          const SizedBox(height: 6),
          for (final i in items)
            Text(
              '· $i',
              style: theme.textTheme.bodySmall?.copyWith(
                color: AppColors.muted,
                height: 1.5,
              ),
            ),
        ],
      ),
    );
  }
}
