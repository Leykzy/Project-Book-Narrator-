/// The replay / forward button face, carrying whatever interval the Skip
/// setting is on.
///
/// Material ships replay_5/10/30 and forward_5/10/30 but nothing for 15, which
/// is the usual audiobook default, so that one is composed from the plain
/// arrow and a number. Using the built-in glyph where it exists keeps the
/// common cases pixel-correct.
library;

import 'package:flutter/material.dart';

class SkipIcon extends StatelessWidget {
  const SkipIcon({super.key, required this.seconds, required this.forward});

  final int seconds;
  final bool forward;

  static const _builtIn = <int, (IconData, IconData)>{
    5: (Icons.replay_5, Icons.forward_5),
    10: (Icons.replay_10, Icons.forward_10),
    30: (Icons.replay_30, Icons.forward_30),
  };

  @override
  Widget build(BuildContext context) {
    final pair = _builtIn[seconds];
    if (pair != null) return Icon(forward ? pair.$2 : pair.$1);

    final size = IconTheme.of(context).size ?? 24;
    return SizedBox(
      width: size,
      height: size,
      child: Stack(
        alignment: Alignment.center,
        children: [
          Icon(forward ? Icons.refresh : Icons.replay, size: size),
          Padding(
            // The arrow's gap sits a little below centre in both glyphs.
            padding: EdgeInsets.only(top: size * 0.08),
            child: Text(
              '$seconds',
              style: TextStyle(
                fontSize: size * 0.4,
                fontWeight: FontWeight.w700,
                height: 1,
                color: IconTheme.of(context).color,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
