/// Book Narrator - MINIMAL TEST PLAYER.
///
/// Deliberately plain. This exists to prove three things before any design work
/// goes in, because all three could change what the engine has to produce:
///
///   1. the highlight tracks timings.json against real playback
///   2. tapping a sentence seeks without clipping its first word (seekLeadMs)
///   3. Ogg Opus seeks accurately on ExoPlayer
///
/// The real interface is docs/ui-designs.pdf - 22 phone screens, already drawn.
/// These widgets get REPLACED by it, not restyled. See CONTEXT.md section 12.
library;

import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:just_audio/just_audio.dart';
import 'package:path_provider/path_provider.dart';

import 'narr.dart';

void main() => runApp(const BookNarratorApp());

class BookNarratorApp extends StatelessWidget {
  const BookNarratorApp({super.key});

  @override
  Widget build(BuildContext context) => MaterialApp(
        title: 'Book Narrator (test)',
        theme: ThemeData(colorSchemeSeed: Colors.indigo, useMaterial3: true),
        home: const LibraryScreen(),
      );
}

/// Loads the bundled sample package. The real app discovers packages that the
/// sync client downloaded; this just needs something on disk to play.
Future<UnpackedBook> _loadSample() async {
  final support = await getApplicationSupportDirectory();
  final target = Directory('${support.path}/books/sample');
  await target.create(recursive: true);
  final bytes = await rootBundle.load(
      'assets/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.narr');
  return UnpackedBook.open(bytes.buffer.asUint8List(), target);
}

class LibraryScreen extends StatefulWidget {
  const LibraryScreen({super.key});
  @override
  State<LibraryScreen> createState() => _LibraryScreenState();
}

class _LibraryScreenState extends State<LibraryScreen> {
  late final Future<UnpackedBook> _book = _loadSample();

  @override
  Widget build(BuildContext context) => Scaffold(
        appBar: AppBar(title: const Text('Library (test build)')),
        body: FutureBuilder<UnpackedBook>(
          future: _book,
          builder: (context, snap) {
            if (snap.hasError) {
              return Padding(
                padding: const EdgeInsets.all(24),
                child: Text('Could not open the package:\n\n${snap.error}'),
              );
            }
            if (!snap.hasData) {
              return const Center(child: CircularProgressIndicator());
            }
            final book = snap.data!;
            final m = book.manifest;
            return ListView(
              children: [
                ListTile(
                  title: Text(m.title,
                      style: Theme.of(context).textTheme.titleLarge),
                  subtitle: Text(
                    '${m.author ?? 'Unknown'} · ${m.bodyChapterCount} chapters'
                    '${m.chapters.length != m.bodyChapterCount ? ' (+${m.chapters.length - m.bodyChapterCount} front/back matter)' : ''}'
                    '\nvoice: ${m.voiceLabel}',
                  ),
                ),
                const Divider(),
                for (final ch in m.chapters)
                  ListTile(
                    leading: Text('${ch.n}'),
                    title: Text(ch.title),
                    subtitle: Text(
                      '${ch.kind}  ·  ${(ch.durationMs / 60000).toStringAsFixed(1)} min'
                      '${book.audioFile(ch.id).existsSync() ? '' : '  ·  no audio'}',
                    ),
                    enabled: book.audioFile(ch.id).existsSync(),
                    onTap: () => Navigator.of(context).push(
                      MaterialPageRoute(
                        builder: (_) => PlayerScreen(book: book, chapter: ch),
                      ),
                    ),
                  ),
              ],
            );
          },
        ),
      );
}

class PlayerScreen extends StatefulWidget {
  const PlayerScreen({super.key, required this.book, required this.chapter});
  final UnpackedBook book;
  final ChapterRef chapter;

  @override
  State<PlayerScreen> createState() => _PlayerScreenState();
}

class _PlayerScreenState extends State<PlayerScreen> {
  final _player = AudioPlayer();
  final _scroll = ScrollController();
  final _keys = <String, GlobalKey>{};

  ChapterContent? _content;
  TimingIndex? _timings;
  String? _currentSid;
  String? _error;

  /// Measured seek error, which is the whole reason this screen exists: how far
  /// from the requested position did the player actually land?
  int? _lastSeekErrorMs;
  final _seekErrors = <int>[];

  @override
  void initState() {
    super.initState();
    _open();
  }

  Future<void> _open() async {
    try {
      final content = await widget.book.content(widget.chapter.id);
      final timings = await widget.book.timings(widget.chapter.id);
      for (final u in content.units) {
        _keys[u.id] = GlobalKey();
      }
      await _player.setFilePath(widget.book.audioFile(widget.chapter.id).path);
      _player.positionStream.listen(_onPosition);
      if (mounted) {
        setState(() {
          _content = content;
          _timings = timings;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = '$e');
    }
  }

  void _onPosition(Duration position) {
    final index = _timings;
    if (index == null) return;
    // nearestAtOrBefore, not at(): landing in a 150ms gap should keep showing the
    // sentence just spoken rather than flickering the highlight off.
    final unit = index.nearestAtOrBefore(position.inMilliseconds);
    if (unit != null && unit.sid != _currentSid) {
      setState(() => _currentSid = unit.sid);
      _scrollTo(unit.sid);
    }
  }

  void _scrollTo(String sid) {
    final key = _keys[sid];
    final ctx = key?.currentContext;
    if (ctx != null) {
      Scrollable.ensureVisible(ctx,
          duration: const Duration(milliseconds: 250), alignment: 0.35);
    }
  }

  /// Seek to a sentence, landing slightly early so an overshoot hits the gap.
  Future<void> _seekToSid(String sid) async {
    final t = _timings?.forSid(sid);
    if (t == null) return;
    final target = (t.startMs - seekLeadMs).clamp(0, 1 << 30);
    await _player.seek(Duration(milliseconds: target));
    final landed = _player.position.inMilliseconds;
    final error = landed - target;
    setState(() {
      _lastSeekErrorMs = error;
      _seekErrors.add(error.abs());
    });
    if (!_player.playing) _player.play();
  }

  @override
  void dispose() {
    _player.dispose();
    _scroll.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_error != null) {
      return Scaffold(
        appBar: AppBar(title: Text(widget.chapter.title)),
        body: Padding(padding: const EdgeInsets.all(24), child: Text(_error!)),
      );
    }
    final content = _content;
    if (content == null) {
      return Scaffold(
        appBar: AppBar(title: Text(widget.chapter.title)),
        body: const Center(child: CircularProgressIndicator()),
      );
    }

    final worst = _seekErrors.isEmpty
        ? null
        : _seekErrors.reduce((a, b) => a > b ? a : b);

    return Scaffold(
      appBar: AppBar(title: Text(widget.chapter.title)),
      body: Column(
        children: [
          // Diagnostics strip - the reason this build exists.
          Container(
            width: double.infinity,
            color: Theme.of(context).colorScheme.surfaceContainerHighest,
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
            child: Text(
              'sid: ${_currentSid ?? "-"}'
              '   seek error: ${_lastSeekErrorMs == null ? "-" : "${_lastSeekErrorMs}ms"}'
              '   worst: ${worst == null ? "-" : "${worst}ms"}'
              '   (lead ${seekLeadMs}ms)',
              style: const TextStyle(fontFamily: 'monospace', fontSize: 11),
            ),
          ),
          Expanded(
            child: ListView.builder(
              controller: _scroll,
              padding: const EdgeInsets.all(16),
              itemCount: content.units.length,
              itemBuilder: (context, i) {
                final u = content.units[i];
                final isCurrent = u.id == _currentSid;
                return Padding(
                  key: _keys[u.id],
                  padding: const EdgeInsets.only(bottom: 10),
                  child: GestureDetector(
                    onTap: () => _seekToSid(u.id),
                    child: Container(
                      color: isCurrent
                          ? Theme.of(context).colorScheme.primaryContainer
                          : null,
                      padding: const EdgeInsets.symmetric(
                          horizontal: 4, vertical: 2),
                      child: Text(
                        u.text,
                        style: TextStyle(
                          fontSize: u.isHeading ? 20 : 16,
                          height: 1.45,
                          fontWeight:
                              u.isHeading ? FontWeight.bold : FontWeight.normal,
                          color: isCurrent
                              ? Theme.of(context).colorScheme.onPrimaryContainer
                              : null,
                        ),
                      ),
                    ),
                  ),
                );
              },
            ),
          ),
          _Controls(player: _player),
        ],
      ),
    );
  }
}

class _Controls extends StatelessWidget {
  const _Controls({required this.player});
  final AudioPlayer player;

  String _fmt(Duration d) =>
      '${d.inMinutes}:${(d.inSeconds % 60).toString().padLeft(2, '0')}';

  @override
  Widget build(BuildContext context) => SafeArea(
        child: StreamBuilder<Duration>(
          stream: player.positionStream,
          builder: (context, snap) {
            final pos = snap.data ?? Duration.zero;
            final total = player.duration ?? Duration.zero;
            return Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Slider(
                  value: total.inMilliseconds == 0
                      ? 0
                      : pos.inMilliseconds
                          .clamp(0, total.inMilliseconds)
                          .toDouble(),
                  max: total.inMilliseconds.toDouble().clamp(1, double.infinity),
                  onChanged: (v) =>
                      player.seek(Duration(milliseconds: v.round())),
                ),
                Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16),
                  child: Row(
                    children: [
                      Text(_fmt(pos)),
                      const Spacer(),
                      IconButton(
                        icon: const Icon(Icons.replay_10),
                        onPressed: () => player
                            .seek(pos - const Duration(seconds: 10)),
                      ),
                      StreamBuilder<PlayerState>(
                        stream: player.playerStateStream,
                        builder: (context, s) {
                          final playing = s.data?.playing ?? false;
                          return IconButton.filled(
                            iconSize: 34,
                            icon: Icon(
                                playing ? Icons.pause : Icons.play_arrow),
                            onPressed: () =>
                                playing ? player.pause() : player.play(),
                          );
                        },
                      ),
                      IconButton(
                        icon: const Icon(Icons.forward_10),
                        onPressed: () => player
                            .seek(pos + const Duration(seconds: 10)),
                      ),
                      const Spacer(),
                      Text(_fmt(total)),
                    ],
                  ),
                ),
                const SizedBox(height: 8),
              ],
            );
          },
        ),
      );
}
