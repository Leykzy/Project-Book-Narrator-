/// The generated typographic cover.
///
/// The designs draw covers as the title and author set on a soft colour field
/// rather than artwork, which is also the answer to "where does cover.jpg come
/// from for a PDF?" - it does not. The engine ships `cover.palette_seed`,
/// derived from book_id, so the same book gets the same colour on every device
/// and after reprocessing.
library;

import 'dart:ui' show lerpDouble;

import 'package:flutter/material.dart';

import '../theme.dart';

class BookCover extends StatelessWidget {
  const BookCover({
    super.key,
    required this.title,
    required this.author,
    required this.paletteSeed,
    this.aspectRatio = 1.0,
    this.titleSize = 22,
    this.radius = 12,
    this.showAuthor = true,
    this.dashed = false,
    this.heroTag,
  });

  final String title;
  final String? author;
  final int paletteSeed;
  final double aspectRatio;
  final double titleSize;

  /// Corner radius. Smaller for the mini player's 40px thumbnail, where the
  /// default reads as a circle.
  final double radius;
  final bool showAuthor;

  /// The designs outline a book that is still processing on the PC with a
  /// dashed border rather than a solid card.
  final bool dashed;

  /// Set to make this cover fly to the next screen's cover.
  ///
  /// The tag identifies the FLIGHT, not the book, which is why callers pass
  /// things like `cover-<id>` and `mini-<id>` rather than the book id itself:
  /// Hero requires tags to be unique within a route, and the library screen
  /// shows the same book as a grid tile, possibly as the Continue card, and
  /// again in the mini player — all in one route. Sharing a tag between them
  /// throws at runtime rather than animating.
  final Object? heroTag;

  @override
  Widget build(BuildContext context) {
    final dark = Theme.of(context).brightness == Brightness.dark;
    final field = AppColors.coverField(paletteSeed, dark: dark);
    final ink = AppColors.coverInk(paletteSeed, dark: dark);

    final cover = AspectRatio(
      aspectRatio: aspectRatio,
      child: Container(
        decoration: BoxDecoration(
          color: dashed ? Colors.transparent : field,
          borderRadius: BorderRadius.circular(radius),
          border: dashed
              ? Border.all(color: Theme.of(context).colorScheme.outlineVariant)
              : null,
        ),
        padding: EdgeInsets.all(titleSize * 0.64),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Expanded(
              child: Text(
                title,
                maxLines: 4,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  // Serif on the cover, as drawn - it reads as a book jacket
                  // against the rounded sans used everywhere else.
                  fontFamily: coverFontFamily,
                  fontSize: titleSize,
                  height: 1.2,
                  color: ink,
                ),
              ),
            ),
            if (showAuthor && (author?.isNotEmpty ?? false))
              Text(
                author!,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(
                  fontFamily: coverFontFamily,
                  fontSize: titleSize * 0.46,
                  color: ink.withValues(alpha: 0.75),
                ),
              ),
          ],
        ),
      ),
    );

    final tag = heroTag;
    if (tag == null) return cover;
    return Hero(
      tag: tag,
      // The two covers differ in width, aspect ratio and font size, so the
      // default flight would show the destination's text squeezed into the
      // source's box for the whole journey. Rebuilding at the flight's own
      // size each frame lets the type settle as the box grows, which is the
      // whole reason to animate it rather than cut.
      flightShuttleBuilder: (_, animation, _, from, to) {
        // The ancestor, NOT `(from.widget as Hero).child`: this build method
        // wraps an AspectRatio in the Hero, so the Hero's child is that
        // AspectRatio and the cast threw the moment a flight started. The
        // contexts handed in are the Heroes', and the widget that built each
        // one is the BookCover directly above it.
        final start = from.findAncestorWidgetOfExactType<BookCover>()!;
        final end = to.findAncestorWidgetOfExactType<BookCover>()!;
        return AnimatedBuilder(
          animation: animation,
          builder: (context, _) {
            final t = Curves.easeInOut.transform(animation.value);
            return BookCover(
              // The DESTINATION's text, not this widget's. The mini player
              // draws its 40px cover with no lettering at all, so taking the
              // text from either end at random would make the title vanish on
              // the way out to the player and reappear on the way back.
              title: end.title,
              author: end.author,
              paletteSeed: end.paletteSeed,
              aspectRatio: lerpDouble(start.aspectRatio, end.aspectRatio, t)!,
              titleSize: lerpDouble(start.titleSize, end.titleSize, t)!,
              radius: lerpDouble(start.radius, end.radius, t)!,
              // Pops in only once there is room for it, rather than being
              // clipped to nothing for the first half of the flight.
              showAuthor: t > 0.5 ? end.showAuthor : start.showAuthor,
            );
          },
        );
      },
      child: cover,
    );
  }
}
