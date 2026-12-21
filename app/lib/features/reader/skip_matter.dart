/// The Skip button shown while a book's front or back matter plays.
///
/// A Project Gutenberg book opens with a header and closes with a licence, and
/// many books carry prefaces, a contents page or an index. All of it is
/// recorded, because sometimes you want to hear what a book contains; this
/// only offers a way past it. Closing it hides it until the next stretch.
library;

import 'package:flutter/material.dart';

import '../../core/playback.dart';
import '../../narr.dart';

class SkipMatterButton extends StatelessWidget {
  const SkipMatterButton({super.key, required this.playback});
  final PlaybackController playback;

  @override
  Widget build(BuildContext context) {
    final offer = playback.skipOffer;
    if (offer == null) return const SizedBox.shrink();
    final label = switch (offer) {
      SkipToChapter(:final chapter) => 'Skip to ${chapter.title}',
      SkipToEnd() => 'Skip to the end',
    };
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Flexible(
          child: FilledButton.tonalIcon(
            style: FilledButton.styleFrom(
              minimumSize: const Size(0, 42),
              padding: const EdgeInsets.symmetric(horizontal: 18),
            ),
            onPressed: playback.skipMatter,
            icon: const Icon(Icons.fast_forward_rounded, size: 20),
            label: Text(label, maxLines: 1, overflow: TextOverflow.ellipsis),
          ),
        ),
        IconButton(
          tooltip: 'Keep listening',
          visualDensity: VisualDensity.compact,
          icon: const Icon(Icons.close, size: 20),
          onPressed: playback.dismissSkip,
        ),
      ],
    );
  }
}
