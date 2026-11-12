/// Reader with live highlight — UI design pages 4 and 7.
///
/// The highlight is driven by PLAYBACK order (timings.json tells us which id is
/// being spoken) but drawn in READING order (the text as it sits on the page).
/// The sentence id is what joins the two.
library;

import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart' show ScrollDirection;
import 'package:just_audio/just_audio.dart';

import '../../core/library.dart';
import '../../narr.dart';
import '../../theme.dart';

class PlayerScreen extends StatefulWidget {
  const PlayerScreen({
    super.key,
    required this.library,
    required this.entry,
    required this.chapter,
  });

  final Library library;
  final LibraryEntry entry;
  final ChapterRef chapter;

  @override
  State<PlayerScreen> createState() => _PlayerScreenState();
}

class _PlayerScreenState extends State<PlayerScreen> {
  final _player = AudioPlayer();
  final _scrollController = ScrollController();
  final _keys = <String, GlobalKey>{};

  ChapterContent? _content;
  TimingIndex? _timings;
  String? _currentSid;
  String? _error;

  /// True when you have scrolled away from the sentence being spoken, which is
  /// what puts the "Back to current sentence" button on screen.
  bool _followingPlayback = true;
  Timer? _saveTimer;

  @override
  void initState() {
    super.initState();
    _open();
  }

  Future<void> _open() async {
    try {
      final content = await widget.entry.book.content(widget.chapter.id);
      final timings = await widget.entry.book.timings(widget.chapter.id);
      for (final u in content.units) {
        _keys[u.id] = GlobalKey();
      }
      await _player.setFilePath(
          widget.entry.book.audioFile(widget.chapter.id).path);

      // Resume where we left off, if this is the chapter we were in.
      final p = widget.entry.progress;
      if (p != null && p.chapterId == widget.chapter.id) {
        final resumeAt = _resumePosition(p, timings);
        if (resumeAt > 0) {
          await _player.seek(Duration(milliseconds: resumeAt));
        }
      }

      _player.positionStream.listen(_onPosition);
      // Save every few seconds rather than on every frame.
      _saveTimer = Timer.periodic(const Duration(seconds: 5), (_) => _save());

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

  /// Where to resume from.
  ///
  /// Prefers the saved SENTENCE, because a re-voiced book has entirely different
  /// timestamps but the same sentence ids. Falls back to the raw position when
  /// the book has been re-segmented since - different ids, so the sid would land
  /// somewhere arbitrary.
  int _resumePosition(Progress p, TimingIndex timings) {
    if (p.trustsSid(widget.entry.manifest.segmenterVersion)) {
      final t = timings.forSid(p.sid);
      if (t != null) return (t.startMs - seekLeadMs).clamp(0, 1 << 30);
    }
    return p.positionMs;
  }

  void _onPosition(Duration position) {
    final index = _timings;
    if (index == null) return;
    // nearestAtOrBefore, not at(): landing in one of the 150ms gaps between
    // units should keep showing the sentence just spoken, not blank out.
    final unit = index.nearestAtOrBefore(position.inMilliseconds);
    if (unit != null && unit.sid != _currentSid) {
      setState(() => _currentSid = unit.sid);
      if (_followingPlayback) _scrollTo(unit.sid);
    }
  }

  void _scrollTo(String sid) {
    final ctx = _keys[sid]?.currentContext;
    if (ctx == null) return;
    Scrollable.ensureVisible(ctx,
        duration: const Duration(milliseconds: 300), alignment: 0.32);
  }

  Future<void> _seekToSid(String sid) async {
    final t = _timings?.forSid(sid);
    if (t == null) return;
    // Aim into the silence before the sentence so an overshoot cannot clip its
    // first word. Stage 5 leaves the gap for exactly this.
    await _player.seek(
        Duration(milliseconds: (t.startMs - seekLeadMs).clamp(0, 1 << 30)));
    setState(() => _followingPlayback = true);
    if (!_player.playing) _player.play(); // never awaited - see CONTEXT.md
  }

  Future<void> _save() async {
    final sid = _currentSid;
    if (sid == null) return;
    await widget.library.saveProgress(Progress(
      bookId: widget.entry.manifest.bookId,
      chapterId: widget.chapter.id,
      sid: sid,
      positionMs: _player.position.inMilliseconds,
      updatedAt: DateTime.now(),
      segmenterVersion: widget.entry.manifest.segmenterVersion,
    ));
  }

  @override
  void dispose() {
    _saveTimer?.cancel();
    _save();
    _player.dispose();
    _scrollController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);

    if (_error != null) {
      return Scaffold(
        appBar: AppBar(title: Text(widget.chapter.title)),
        body: Padding(padding: const EdgeInsets.all(24), child: Text(_error!)),
      );
    }
    final content = _content;
    if (content == null) {
      return Scaffold(
        appBar: AppBar(),
        body: const Center(child: CircularProgressIndicator()),
      );
    }

    return Scaffold(
      appBar: AppBar(
        leading: const BackButton(),
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(widget.chapter.title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: theme.textTheme.titleMedium),
            Text(
              'Chapter ${widget.chapter.n}',
              style:
                  theme.textTheme.bodySmall?.copyWith(color: AppColors.muted),
            ),
          ],
        ),
        centerTitle: true,
      ),
      body: Stack(
        children: [
          NotificationListener<UserScrollNotification>(
            onNotification: (n) {
              // Scrolling by hand detaches the view from playback; the button
              // below brings it back.
              if (n.direction != ScrollDirection.idle && _followingPlayback) {
                setState(() => _followingPlayback = false);
              }
              return false;
            },
            child: ListView.builder(
              controller: _scrollController,
              padding: const EdgeInsets.fromLTRB(22, 10, 22, 150),
              itemCount: content.units.length,
              itemBuilder: (context, i) =>
                  _Unit(
                unit: content.units[i],
                isCurrent: content.units[i].id == _currentSid,
                anchor: _keys[content.units[i].id]!,
                onTap: () => _seekToSid(content.units[i].id),
              ),
            ),
          ),
          if (!_followingPlayback && _currentSid != null)
            Positioned(
              left: 0,
              right: 0,
              bottom: 96,
              child: Center(
                child: FilledButton.tonalIcon(
                  style: FilledButton.styleFrom(
                    minimumSize: const Size(0, 42),
                    padding: const EdgeInsets.symmetric(horizontal: 18),
                  ),
                  onPressed: () {
                    setState(() => _followingPlayback = true);
                    _scrollTo(_currentSid!);
                  },
                  icon: const Icon(Icons.arrow_downward, size: 18),
                  label: const Text('Back to current sentence'),
                ),
              ),
            ),
          Align(
            alignment: Alignment.bottomCenter,
            // Opaque behind the card: the list scrolls underneath, and a
            // sliver of text showing below the controls looks like a bug.
            child: Container(
              color: Theme.of(context).scaffoldBackgroundColor,
              child: _MiniControls(player: _player),
            ),
          ),
        ],
      ),
    );
  }
}

class _Unit extends StatelessWidget {
  const _Unit({
    required this.unit,
    required this.isCurrent,
    required this.anchor,
    required this.onTap,
  });

  final DisplayUnit unit;
  final bool isCurrent;
  final GlobalKey anchor;
  final VoidCallback onTap;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final dark = theme.brightness == Brightness.dark;
    return Padding(
      key: anchor,
      padding: EdgeInsets.only(bottom: unit.isHeading ? 16 : 10, top: 2),
      child: GestureDetector(
        onTap: onTap,
        child: Container(
          decoration: BoxDecoration(
            color: isCurrent
                ? theme.colorScheme.primary.withValues(alpha: dark ? 0.22 : 0.12)
                : null,
            borderRadius: BorderRadius.circular(6),
          ),
          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 3),
          child: Text(
            unit.text,
            style: TextStyle(
              fontFamily: readingFontFamily,
              fontSize: unit.isHeading ? 21 : 18,
              height: 1.52,
              fontWeight: unit.isHeading ? FontWeight.w700 : FontWeight.w400,
              // The designs grey out text already read; the current sentence is
              // full strength.
              color: isCurrent
                  ? theme.colorScheme.onSurface
                  : theme.colorScheme.onSurface.withValues(alpha: 0.82),
            ),
          ),
        ),
      ),
    );
  }
}

class _MiniControls extends StatelessWidget {
  const _MiniControls({required this.player});
  final AudioPlayer player;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 0, 16, 12),
        child: Card(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(8, 6, 8, 6),
            child: StreamBuilder<Duration>(
              stream: player.positionStream,
              builder: (context, snap) {
                final pos = snap.data ?? Duration.zero;
                final total = player.duration ?? Duration.zero;
                return Column(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    ClipRRect(
                      borderRadius: BorderRadius.circular(3),
                      child: LinearProgressIndicator(
                        value: total.inMilliseconds == 0
                            ? 0
                            : pos.inMilliseconds / total.inMilliseconds,
                        minHeight: 4,
                        backgroundColor: theme.colorScheme.outlineVariant,
                      ),
                    ),
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceEvenly,
                      children: [
                        IconButton(
                          icon: const Icon(Icons.replay_10),
                          onPressed: () =>
                              player.seek(pos - const Duration(seconds: 10)),
                        ),
                        StreamBuilder<PlayerState>(
                          stream: player.playerStateStream,
                          builder: (context, s) {
                            final playing = s.data?.playing ?? false;
                            return IconButton.filled(
                              iconSize: 30,
                              icon: Icon(
                                  playing ? Icons.pause : Icons.play_arrow),
                              // play() is not awaited anywhere: in just_audio it
                              // completes when playback STOPS, so awaiting it
                              // would hang until the chapter ended.
                              onPressed: () =>
                                  playing ? player.pause() : player.play(),
                            );
                          },
                        ),
                        IconButton(
                          icon: const Icon(Icons.forward_10),
                          onPressed: () =>
                              player.seek(pos + const Duration(seconds: 10)),
                        ),
                      ],
                    ),
                  ],
                );
              },
            ),
          ),
        ),
      ),
    );
  }
}
