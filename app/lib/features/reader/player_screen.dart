/// Reader with live highlight — UI design pages 4 and 7.
///
/// The highlight is driven by PLAYBACK order (timings.json says which id is
/// being spoken) but drawn in READING order (the text as it sits on the page).
/// The sentence id joins the two. A footnote is where they differ: it prints at
/// the foot of the page but is read right after the sentence referencing it.
///
/// Sibling of the Player view (page 3); both observe one PlaybackController.
library;

import 'package:flutter/material.dart';
import 'package:flutter/rendering.dart' show ScrollDirection;

import '../../core/library.dart';
import '../../core/playback.dart';
import '../../core/preferences.dart';
import '../../narr.dart';
import '../../theme.dart';
import '../../widgets/play_pause_icon.dart';
import '../../widgets/skip_icon.dart';
import 'chapters_screen.dart';
import 'figure_card.dart';
import 'figure_screen.dart';
import 'skip_matter.dart';
import 'speed_sleep_sheet.dart';

class PlayerScreen extends StatefulWidget {
  const PlayerScreen({
    super.key,
    required this.library,
    required this.playback,
  });

  final Library library;
  final PlaybackController playback;

  @override
  State<PlayerScreen> createState() => _PlayerScreenState();
}

class _PlayerScreenState extends State<PlayerScreen> {
  final _keys = <String, GlobalKey>{};
  String? _lastScrolledTo;

  /// The book's figures, by figure_id. Read once when the screen opens
  /// rather than per frame — the Reader rebuilds on every position tick.
  Map<String, FigureInfo> _figures = const {};

  /// True while the view follows playback. Scrolling by hand detaches it, which
  /// is what puts "Back to current sentence" on screen.
  bool _following = true;

  PlaybackController get p => widget.playback;

  @override
  void initState() {
    super.initState();
    p.addListener(_onPlayback);
    _loadFigures();
  }

  Future<void> _loadFigures() async {
    final entry = p.entry;
    if (entry == null) return;
    final figures = await entry.book.figures();
    if (mounted) setState(() => _figures = figures);
  }

  @override
  void dispose() {
    p.removeListener(_onPlayback);
    super.dispose();
  }

  void _onPlayback() {
    final sid = p.currentSid;
    if (sid != null && sid != _lastScrolledTo && _following) {
      _lastScrolledTo = sid;
      WidgetsBinding.instance.addPostFrameCallback((_) => _scrollTo(sid));
    }
    if (mounted) setState(() {});
  }

  void _scrollTo(String sid) {
    final ctx = _keys[sid]?.currentContext;
    if (ctx == null) return;
    Scrollable.ensureVisible(
      ctx,
      duration: const Duration(milliseconds: 300),
      alignment: 0.32,
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final content = p.content;
    final chapter = p.chapter;
    final entry = p.entry;

    if (content == null || chapter == null || entry == null) {
      return Scaffold(
        appBar: AppBar(leading: const BackButton()),
        body: const Center(child: CircularProgressIndicator()),
      );
    }
    for (final u in content.units) {
      _keys.putIfAbsent(u.id, GlobalKey.new);
    }

    return Scaffold(
      appBar: AppBar(
        leading: const BackButton(),
        centerTitle: true,
        title: Column(
          children: [
            Text(
              chapter.title,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: theme.textTheme.titleMedium,
            ),
            Text(
              // has_page_numbers is false for EPUB, so this says which chapter
              // rather than inventing a page number.
              'Chapter ${chapter.n}',
              style: theme.textTheme.bodySmall?.copyWith(
                color: AppColors.muted,
              ),
            ),
          ],
        ),
        actions: [
          IconButton(
            tooltip: 'Chapters',
            icon: const Icon(Icons.list),
            onPressed: () => Navigator.of(context).push(
              MaterialPageRoute(
                builder: (_) => ChaptersScreen(
                  library: widget.library,
                  playback: p,
                  entry: entry,
                ),
              ),
            ),
          ),
        ],
      ),
      body: Stack(
        children: [
          NotificationListener<UserScrollNotification>(
            onNotification: (n) {
              if (n.direction != ScrollDirection.idle && _following) {
                setState(() => _following = false);
              }
              return false;
            },
            child: ListView.builder(
              padding: const EdgeInsets.fromLTRB(22, 10, 22, 170),
              itemCount: content.units.length,
              itemBuilder: (context, i) {
                final u = content.units[i];
                final size = PreferencesScope.of(context).readingTextSize;
                final isCurrent = u.id == p.currentSid;

                // A figure is not a line of prose and is not drawn as one:
                // design page 5 gives it a card with the picture above the
                // words. The id is the discriminator because that is what
                // the chapter JSON carries — a figure block's unit id is its
                // figure_id.
                final figure = _figures[u.id];
                if (figure != null) {
                  return FigureCard(
                    key: _keys[u.id],
                    entry: entry,
                    figure: figure,
                    unit: u,
                    size: size,
                    isCurrent: isCurrent,
                    onTap: () {
                      setState(() => _following = true);
                      p.seekToSid(u.id);
                    },
                    onOpen: () => Navigator.of(context).push(
                      MaterialPageRoute(
                        builder: (_) => FigureScreen(
                          entry: entry,
                          figure: figure,
                          playback: p,
                        ),
                      ),
                    ),
                  );
                }

                return _Unit(
                  unit: u,
                  size: size,
                  isCurrent: isCurrent,
                  anchor: _keys[u.id]!,
                  onTap: () {
                    setState(() => _following = true);
                    p.seekToSid(u.id);
                  },
                );
              },
            ),
          ),
          Positioned(
            left: 16,
            right: 16,
            bottom: 118,
            // Stacked, so the two floating buttons never sit on each other.
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                if (!_following && p.currentSid != null)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 8),
                    child: FilledButton.tonalIcon(
                      style: FilledButton.styleFrom(
                        minimumSize: const Size(0, 42),
                        padding: const EdgeInsets.symmetric(horizontal: 18),
                      ),
                      onPressed: () {
                        setState(() => _following = true);
                        _scrollTo(p.currentSid!);
                      },
                      icon: const Icon(Icons.arrow_downward, size: 18),
                      label: const Text('Back to current sentence'),
                    ),
                  ),
                SkipMatterButton(playback: p),
              ],
            ),
          ),
          Align(
            alignment: Alignment.bottomCenter,
            // Opaque: the list scrolls underneath, and a sliver of text
            // showing below the controls reads as a bug.
            child: Container(
              color: theme.scaffoldBackgroundColor,
              child: _MiniControls(playback: p),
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
    required this.size,
    required this.isCurrent,
    required this.anchor,
    required this.onTap,
  });

  final DisplayUnit unit;
  final double size;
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
        // The highlight moves on every sentence — once every few seconds for
        // as long as you listen — so it is the one animation in the app that
        // has to be right. Snapping between two sentences reads as a flicker
        // and pulls the eye off the line being read; a short fade lets the
        // highlight look like it travelled there. Deliberately shorter than
        // the shortest sentence Stage 3 will emit, so it always finishes
        // before the next one starts.
        child: AnimatedContainer(
          duration: const Duration(milliseconds: 220),
          curve: Curves.easeOut,
          decoration: BoxDecoration(
            // Transparent rather than null: a null lerps from the theme's
            // default and flashes a surface colour on the way.
            color: isCurrent
                ? theme.colorScheme.primary.withValues(
                    alpha: dark ? 0.24 : 0.13,
                  )
                : theme.colorScheme.primary.withValues(alpha: 0),
            borderRadius: BorderRadius.circular(6),
          ),
          padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 3),
          child: AnimatedDefaultTextStyle(
            duration: const Duration(milliseconds: 220),
            curve: Curves.easeOut,
            style: TextStyle(
              fontFamily: readingFontFamily,
              fontSize: unit.isHeading ? size * 1.17 : size,
              height: 1.52,
              fontWeight: unit.isHeading ? FontWeight.w700 : FontWeight.w400,
              color: isCurrent
                  ? theme.colorScheme.onSurface
                  : theme.colorScheme.onSurface.withValues(alpha: 0.78),
            ),
            child: Text(unit.text),
          ),
        ),
      ),
    );
  }
}

class _MiniControls extends StatelessWidget {
  const _MiniControls({required this.playback});
  final PlaybackController playback;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return SafeArea(
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
        child: Card(
          child: Padding(
            padding: const EdgeInsets.fromLTRB(4, 6, 4, 2),
            child: StreamBuilder<Duration>(
              stream: playback.positionStream,
              builder: (context, snap) {
                final pos = snap.data ?? Duration.zero;
                final total = playback.duration;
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
                      children: [
                        TextButton(
                          onPressed: () =>
                              showSpeedSleepSheet(context, playback),
                          child: Text(
                            '${playback.speed.toStringAsFixed(playback.speed % 1 == 0 ? 1 : 2)}×',
                            style: theme.textTheme.titleSmall?.copyWith(
                              fontWeight: FontWeight.w800,
                            ),
                          ),
                        ),
                        const Spacer(),
                        IconButton(
                          icon: SkipIcon(
                            seconds: playback.skip.inSeconds,
                            forward: false,
                          ),
                          onPressed: playback.skipBack,
                        ),
                        IconButton.filled(
                          iconSize: 26,
                          icon: PlayPauseIcon(playing: playback.playing),
                          onPressed: playback.toggle,
                        ),
                        IconButton(
                          icon: SkipIcon(
                            seconds: playback.skip.inSeconds,
                            forward: true,
                          ),
                          onPressed: playback.skipForward,
                        ),
                        const Spacer(),
                        IconButton(
                          tooltip: 'Player',
                          icon: const Icon(Icons.keyboard_arrow_up),
                          onPressed: () => Navigator.of(context).pop(),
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
