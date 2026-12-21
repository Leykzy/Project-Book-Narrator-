/// The mini player — the bar above the bottom navigation in design pages 1
/// (light) and 19 (dark).
///
/// It is the answer to "I minimised the player, how do I pause?". Without it
/// pausing costs three taps back into the full player, which is why it sits in
/// the shell rather than on any one screen: it follows you between Library and
/// Settings and stays put.
///
/// It also decides what the Library shows above the grid. A live session is
/// represented HERE, so the Continue Listening card stands down while this is
/// on screen — see [PlaybackController.hasChapter] and library_screen.dart.
/// Showing both at once was the bug: a card inviting you to continue a book
/// that was already playing.
///
/// The pill inverts with the theme, as drawn: near-black on the light
/// background, cream on the dark one.
library;

import 'package:flutter/material.dart';

import '../core/library.dart';
import '../core/playback.dart';
import '../widgets/book_cover.dart';
import '../widgets/play_pause_icon.dart';
import 'reader/player_view.dart';

class MiniPlayer extends StatelessWidget {
  const MiniPlayer({super.key, required this.library, required this.playback});

  final Library library;
  final PlaybackController playback;

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: playback,
      builder: (context, _) {
        final entry = playback.entry;
        final chapter = playback.chapter;
        // Nothing loaded: the Library's Continue Listening card has this job.
        if (entry == null || chapter == null) return const SizedBox.shrink();

        final theme = Theme.of(context);
        final dark = theme.brightness == Brightness.dark;
        final fill = dark ? const Color(0xFFF2F0EC) : const Color(0xFF14151A);
        final ink = dark ? const Color(0xFF14151A) : Colors.white;
        final voice = entry.manifest.voiceLabel;

        return Padding(
          padding: const EdgeInsets.fromLTRB(14, 0, 14, 6),
          child: Material(
            color: fill,
            borderRadius: BorderRadius.circular(16),
            clipBehavior: Clip.antiAlias,
            child: InkWell(
              onTap: () => Navigator.of(context).push(
                MaterialPageRoute(
                  builder: (_) => PlayerView(
                    library: library,
                    playback: playback,
                    // `mini-`, because the mini player shares its route with
                    // the library grid: the same book's tile is a few
                    // centimetres above and already owns `cover-<id>`.
                    heroTag: 'mini-${entry.manifest.bookId}',
                  ),
                ),
              ),
              child: Padding(
                padding: const EdgeInsets.fromLTRB(10, 9, 6, 9),
                child: Row(
                  children: [
                    SizedBox(
                      width: 40,
                      child: BookCover(
                        // No lettering at this size, as drawn: the palette
                        // field alone is what identifies the book.
                        title: '',
                        author: null,
                        paletteSeed: entry.manifest.paletteSeed,
                        showAuthor: false,
                        radius: 8,
                        heroTag: 'mini-${entry.manifest.bookId}',
                      ),
                    ),
                    const SizedBox(width: 12),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        mainAxisSize: MainAxisSize.min,
                        children: [
                          Text(
                            entry.manifest.title,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: theme.textTheme.titleSmall?.copyWith(
                              color: ink,
                              fontWeight: FontWeight.w700,
                            ),
                          ),
                          const SizedBox(height: 1),
                          Text(
                            // The design reads "Book 4 · Daniel (British)".
                            // We have the chapter and the voice the package
                            // was recorded with; a part number is not in the
                            // manifest.
                            voice.isEmpty
                                ? 'Chapter ${chapter.n}'
                                : 'Chapter ${chapter.n} · $voice',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: theme.textTheme.bodySmall?.copyWith(
                              color: ink.withValues(alpha: 0.62),
                            ),
                          ),
                        ],
                      ),
                    ),
                    IconButton(
                      tooltip: playback.playing ? 'Pause' : 'Play',
                      iconSize: 26,
                      color: ink,
                      icon: PlayPauseIcon(playing: playback.playing),
                      onPressed: playback.toggle,
                    ),
                  ],
                ),
              ),
            ),
          ),
        );
      },
    );
  }
}
