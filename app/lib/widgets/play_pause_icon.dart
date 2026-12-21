/// The play button that becomes a pause button.
///
/// Three screens draw this control — the mini player, the Player and the
/// Reader — and all three were swapping one [Icon] for another, which reads as
/// a flicker rather than a state change. One widget, so the morph is identical
/// everywhere and the animation cannot drift out of step between the mini
/// player and the full player showing the same audio.
library;

import 'package:flutter/material.dart';

class PlayPauseIcon extends StatefulWidget {
  const PlayPauseIcon({
    super.key,
    required this.playing,
    this.size,
    this.color,
  });

  final bool playing;
  final double? size;
  final Color? color;

  @override
  State<PlayPauseIcon> createState() => _PlayPauseIconState();
}

class _PlayPauseIconState extends State<PlayPauseIcon>
    with SingleTickerProviderStateMixin {
  // Short. This follows a tap, and anything slower feels like the button is
  // thinking about it.
  late final AnimationController _controller = AnimationController(
    duration: const Duration(milliseconds: 180),
    vsync: this,
    // Starts AT the right end rather than animating to it, so opening the
    // player while audio is already playing shows a pause icon immediately
    // instead of morphing into one unprompted.
    value: widget.playing ? 1 : 0,
  );

  @override
  void didUpdateWidget(PlayPauseIcon old) {
    super.didUpdateWidget(old);
    if (widget.playing != old.playing) {
      widget.playing ? _controller.forward() : _controller.reverse();
    }
  }

  @override
  void dispose() {
    _controller.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AnimatedIcon(
    icon: AnimatedIcons.play_pause,
    progress: _controller,
    size: widget.size,
    color: widget.color,
    semanticLabel: widget.playing ? 'Pause' : 'Play',
  );
}
