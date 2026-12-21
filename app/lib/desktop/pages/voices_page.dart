/// Voices — UI design page 27.
///
/// The list is real: it comes from the engine, which reports every voice it
/// can actually use across all three engines — Kokoro, Kyutai Pocket TTS and
/// Chatterbox Nano — and says which are available on this PC.
///
/// **Grouped by engine, not by accent.** A cloned clip is offered under both
/// expressive engines, as `pk:<id>` and `cb:<id>`, with the same label and
/// the same accent. Grouping by accent alone listed it twice identically,
/// with nothing to say which was which.
///
/// **Cloning is here now.** Pick a recording or drop one on the panel, give
/// it a name, and the engine makes a voice of it. The engine does the real
/// work — decode, fold to mono, refuse one that is too short or unreadable,
/// and LEVEL it, because Pocket TTS reproduces the level of whatever it is
/// given and a quiet clip would otherwise make a quiet audiobook.
///
/// **Preview** is still absent rather than faked: it needs the engine to
/// synthesise a line on demand and hand back audio, which is a real endpoint
/// and a real player. The button says so instead of doing nothing.
library;

import 'dart:io';

import 'package:desktop_drop/desktop_drop.dart';
import 'package:file_picker/file_picker.dart';
import 'package:flutter/material.dart';
import 'package:path/path.dart' as p;

import '../../theme.dart';
import '../engine_client.dart';
import '../responsive.dart';

/// What the engine will decode. Mirrors CLIP_SUFFIXES in jobs/api.py.
const _clipExtensions = ['wav', 'flac', 'ogg', 'mp3', 'm4a'];

/// Mirrors MIN/MAX_CLIP_SECONDS in store/voices.py. Only used for the
/// guidance text — the engine is the one that enforces it, and it measures
/// the decoded audio rather than trusting a file name.
const _minClipSeconds = 3;
const _maxClipSeconds = 30;

class VoicesPage extends StatefulWidget {
  const VoicesPage({super.key, required this.engine});
  final EngineClient engine;

  @override
  State<VoicesPage> createState() => _VoicesPageState();
}

class _VoicesPageState extends State<VoicesPage> {
  final _label = TextEditingController();
  File? _clip;
  bool _hovering = false;
  bool _busy = false;
  String? _error;

  @override
  void dispose() {
    _label.dispose();
    super.dispose();
  }

  // ---- picking ----------------------------------------------------------

  Future<void> _browse() async {
    final picked = await FilePicker.pickFiles(
      type: FileType.custom,
      allowedExtensions: _clipExtensions,
      dialogTitle: 'Choose a recording of the voice',
    );
    final path = picked?.files.singleOrNull?.path;
    if (path != null) _take(File(path));
  }

  /// Accepts one clip and suggests a name from the file, which is almost
  /// always better than an empty box and always editable.
  void _take(File file) {
    final ext = p.extension(file.path).replaceFirst('.', '').toLowerCase();
    if (!_clipExtensions.contains(ext)) {
      setState(() {
        _error =
            'That is a .$ext file. Use one of: ${_clipExtensions.join(', ')}.';
      });
      return;
    }
    setState(() {
      _clip = file;
      _error = null;
      if (_label.text.trim().isEmpty) {
        final stem = p.basenameWithoutExtension(file.path);
        _label.text = stem
            .replaceAll(RegExp(r'[_\-]+'), ' ')
            .split(' ')
            .where((w) => w.isNotEmpty)
            .map((w) => w[0].toUpperCase() + w.substring(1))
            .join(' ');
      }
    });
  }

  Future<void> _clone() async {
    final clip = _clip;
    final label = _label.text.trim();
    if (clip == null || label.isEmpty || _busy) return;

    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      final made = await widget.engine.cloneVoice(clip, label);
      if (!mounted) return;
      setState(() {
        _clip = null;
        _label.clear();
      });
      final seconds = (made['seconds'] as num?)?.toStringAsFixed(1);
      _say(
        '${made['label']} is ready'
        '${seconds != null ? ' — $seconds seconds of reference' : ''}. '
        'It is listed under both expressive engines.',
      );
    } on EngineException catch (e) {
      // The engine's own words. It knows why — too short, unreadable, no
      // voices folder — and repeating it beats inventing a vaguer message.
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _forget(EngineVoice voice) async {
    // The list shows `pk:<id>` / `cb:<id>`; the clip itself is the bare id.
    final bare = voice.id.contains(':') ? voice.id.split(':').last : voice.id;
    final sure = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Forget ${voice.label}?'),
        content: const Text(
          'The recording is deleted from this PC. Books already recorded in '
          'this voice keep their audio — but the voice cannot be used again '
          'without cloning it from a recording.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Keep'),
          ),
          FilledButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Forget'),
          ),
        ],
      ),
    );
    if (sure != true) return;
    try {
      await widget.engine.forgetVoice(bare);
      if (mounted) _say('${voice.label} forgotten.');
    } on EngineException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  void _say(String message) {
    if (!mounted) return;
    ScaffoldMessenger.of(
      context,
    ).showSnackBar(SnackBar(content: Text(message)));
  }

  // ---- build ------------------------------------------------------------

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final engine = widget.engine;

    // Grouped by ENGINE first, then accent. There are three engines now, and
    // a cloned clip appears under two of them with the same label and the
    // same accent, so grouping by accent alone showed it twice identically.
    final groups = <String, List<EngineVoice>>{};
    for (final v in engine.voices) {
      final heading = v.accent.isEmpty
          ? v.engineLabel
          : '${v.engineLabel} · ${v.accent.toUpperCase()}';
      groups.putIfAbsent(heading, () => []).add(v);
    }

    return ListView(
      padding: const EdgeInsets.fromLTRB(28, 24, 28, 32),
      children: [
        Text('Voices', style: theme.textTheme.headlineMedium),
        const SizedBox(height: 18),
        TwoPanels(
          leftFlex: 5,
          rightFlex: 4,
          left: Card(
            child: Padding(
              padding: const EdgeInsets.all(18),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  if (engine.voices.isEmpty)
                    Text(
                      engine.connected
                          ? 'The engine reported no voices.'
                          : 'Start the engine to see the voices it has.',
                      style: theme.textTheme.bodyMedium?.copyWith(
                        color: AppColors.muted,
                      ),
                    ),
                  for (final heading in groups.keys) ...[
                    Padding(
                      padding: const EdgeInsets.only(top: 6, bottom: 10),
                      child: Text(
                        heading,
                        style: theme.textTheme.labelSmall?.copyWith(
                          color: AppColors.muted,
                          letterSpacing: 1,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                    for (final v in groups[heading]!)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 12),
                        child: Row(
                          children: [
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    v.label,
                                    style: TextStyle(
                                      fontWeight: FontWeight.w700,
                                      color: v.available
                                          ? null
                                          : AppColors.muted,
                                    ),
                                  ),
                                  Text(
                                    // An unavailable voice says WHY it is
                                    // listed but unusable, rather than just
                                    // looking broken.
                                    v.available
                                        ? v.id
                                        : '${v.id} · not available on this PC',
                                    style: theme.textTheme.labelSmall?.copyWith(
                                      color: AppColors.muted,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                            if (v.accent == 'Cloned')
                              IconButton(
                                tooltip: 'Forget this voice',
                                icon: const Icon(Icons.delete_outline),
                                onPressed: engine.connected
                                    ? () => _forget(v)
                                    : null,
                              ),
                            OutlinedButton(
                              // Honest: no preview endpoint exists yet.
                              onPressed: null,
                              child: const Text('Preview'),
                            ),
                          ],
                        ),
                      ),
                  ],
                  const Divider(height: 28),
                  Text(
                    'Preview needs the engine to synthesise a line on '
                    'demand, which is not built yet. Until then, render '
                    'one chapter of a real book and listen to that — it '
                    'is the only way to judge a voice properly anyway.',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: AppColors.muted,
                      height: 1.45,
                    ),
                  ),
                ],
              ),
            ),
          ),
          right: _clonePanel(theme, engine),
        ),
      ],
    );
  }

  Widget _clonePanel(ThemeData theme, EngineClient engine) {
    final clip = _clip;
    final ready =
        engine.connected &&
        clip != null &&
        _label.text.trim().isNotEmpty &&
        !_busy;

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Clone a voice',
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w800,
              ),
            ),
            const SizedBox(height: 10),
            Text(
              'Between $_minClipSeconds and $_maxClipSeconds seconds of one '
              'person speaking clearly, with no music and as little room '
              'noise as you can manage. The clip is levelled on the way in, '
              'so a quiet recording will not become a quiet audiobook.',
              style: theme.textTheme.bodySmall?.copyWith(
                color: AppColors.muted,
                height: 1.5,
              ),
            ),
            const SizedBox(height: 14),
            DropTarget(
              onDragEntered: (_) => setState(() => _hovering = true),
              onDragExited: (_) => setState(() => _hovering = false),
              onDragDone: (d) {
                setState(() => _hovering = false);
                final first = d.files.singleOrNull;
                if (first != null) _take(File(first.path));
              },
              child: InkWell(
                onTap: engine.connected && !_busy ? _browse : null,
                borderRadius: BorderRadius.circular(10),
                child: Container(
                  width: double.infinity,
                  padding: const EdgeInsets.symmetric(vertical: 22),
                  decoration: BoxDecoration(
                    borderRadius: BorderRadius.circular(10),
                    color: _hovering
                        ? theme.colorScheme.primary.withValues(alpha: 0.06)
                        : null,
                    border: Border.all(
                      color: _hovering
                          ? theme.colorScheme.primary
                          : theme.colorScheme.outlineVariant,
                      width: _hovering ? 2 : 1,
                    ),
                  ),
                  child: Center(
                    child: Column(
                      children: [
                        Icon(
                          clip == null ? Icons.mic_none : Icons.graphic_eq,
                          color: AppColors.muted,
                        ),
                        const SizedBox(height: 8),
                        Text(
                          clip == null
                              ? 'Drop a recording here, or click to choose'
                              : p.basename(clip.path),
                          textAlign: TextAlign.center,
                          style: theme.textTheme.bodySmall?.copyWith(
                            color: clip == null ? AppColors.muted : null,
                            fontWeight: clip == null ? null : FontWeight.w700,
                          ),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          _clipExtensions.map((e) => '.$e').join('  '),
                          style: theme.textTheme.labelSmall?.copyWith(
                            color: AppColors.muted,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ),
            const SizedBox(height: 14),
            TextField(
              controller: _label,
              enabled: engine.connected && !_busy,
              decoration: const InputDecoration(
                labelText: 'Name this voice',
                hintText: 'Karen Savage',
                isDense: true,
                border: OutlineInputBorder(),
              ),
              onChanged: (_) => setState(() {}),
              onSubmitted: (_) => _clone(),
            ),
            if (_error != null) ...[
              const SizedBox(height: 12),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  borderRadius: BorderRadius.circular(8),
                  color: theme.colorScheme.errorContainer,
                ),
                child: Text(
                  _error!,
                  style: theme.textTheme.bodySmall?.copyWith(
                    color: theme.colorScheme.onErrorContainer,
                    height: 1.4,
                  ),
                ),
              ),
            ],
            const SizedBox(height: 14),
            Row(
              children: [
                if (clip != null && !_busy)
                  TextButton(
                    onPressed: () => setState(() {
                      _clip = null;
                      _error = null;
                    }),
                    child: const Text('Clear'),
                  ),
                const Spacer(),
                FilledButton(
                  onPressed: ready ? _clone : null,
                  child: _busy
                      ? const SizedBox(
                          width: 16,
                          height: 16,
                          child: CircularProgressIndicator(strokeWidth: 2),
                        )
                      : const Text('Create voice'),
                ),
              ],
            ),
            if (!engine.connected) ...[
              const SizedBox(height: 10),
              Text(
                'The engine is not running, so there is nowhere to send a '
                'clip. Start it from the Library page.',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: AppColors.muted,
                  height: 1.45,
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }
}
