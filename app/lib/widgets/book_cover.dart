/// The generated typographic cover.
///
/// The designs draw covers as the title and author set on a soft colour field
/// rather than artwork, which is also the answer to "where does cover.jpg come
/// from for a PDF?" - it does not. The engine ships `cover.palette_seed`,
/// derived from book_id, so the same book gets the same colour on every device
/// and after reprocessing.
library;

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
    this.showAuthor = true,
    this.dashed = false,
  });

  final String title;
  final String? author;
  final int paletteSeed;
  final double aspectRatio;
  final double titleSize;
  final bool showAuthor;

  /// The designs outline a book that is still processing on the PC with a
  /// dashed border rather than a solid card.
  final bool dashed;

  @override
  Widget build(BuildContext context) {
    final dark = Theme.of(context).brightness == Brightness.dark;
    final field = AppColors.coverField(paletteSeed, dark: dark);
    final ink = AppColors.coverInk(paletteSeed, dark: dark);

    return AspectRatio(
      aspectRatio: aspectRatio,
      child: Container(
        decoration: BoxDecoration(
          color: dashed ? Colors.transparent : field,
          borderRadius: BorderRadius.circular(12),
          border: dashed
              ? Border.all(color: Theme.of(context).colorScheme.outlineVariant)
              : null,
        ),
        padding: const EdgeInsets.all(14),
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
  }
}
