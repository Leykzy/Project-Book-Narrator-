/// Figure detail — UI design page 17.
///
/// The picture full width with pinch to zoom, what it shows, who described
/// it, and a way to hear it read.
///
/// The design also draws "Not right? Redo". That cannot work from the phone
/// and is drawn here saying so rather than as a button that does nothing:
/// the description is baked into the audio by Stage 5, so changing it means
/// describing the figure again on the PC, re-recording that passage and
/// re-packaging the book. The phone only ever reads what arrived.
library;

import 'dart:io';

import 'package:flutter/material.dart';

import '../../core/library.dart';
import '../../core/playback.dart';
import '../../narr.dart';
import '../../theme.dart';

class FigureScreen extends StatelessWidget {
  const FigureScreen({
    super.key,
    required this.entry,
    required this.figure,
    required this.playback,
  });

  final LibraryEntry entry;
  final FigureInfo figure;
  final PlaybackController playback;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final image = entry.book.figureImage(figure);
    final described = figure.isDescribed;

    return Scaffold(
      appBar: AppBar(
        leading: IconButton(
          icon: const Icon(Icons.close),
          onPressed: () => Navigator.of(context).pop(),
        ),
        centerTitle: true,
        title: Text(
          'Figure · Chapter ${figure.chapter}',
          style: theme.textTheme.titleMedium?.copyWith(
            fontWeight: FontWeight.w700,
          ),
        ),
      ),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(20, 4, 20, 32),
        children: [
          _Picture(image: image),
          const SizedBox(height: 20),
          if (described) ...[
            Text(
              'WHAT THIS FIGURE SHOWS',
              style: theme.textTheme.labelMedium?.copyWith(
                color: theme.colorScheme.primary,
                fontWeight: FontWeight.w800,
                letterSpacing: 0.9,
              ),
            ),
            const SizedBox(height: 10),
            SelectableText(
              figure.spoken,
              style: TextStyle(
                fontFamily: readingFontFamily,
                fontSize: 19,
                height: 1.55,
                color: theme.colorScheme.onSurface,
              ),
            ),
            const SizedBox(height: 16),
            Text(
              figure.edited
                  ? 'Edited by you on the PC.'
                  : 'Described on your PC by ${figure.model ?? 'the vision model'} '
                        'using the figure and the paragraph around it.',
              style: theme.textTheme.bodySmall?.copyWith(
                color: AppColors.muted,
                height: 1.45,
              ),
            ),
          ] else
            _NotDescribed(figure: figure),
          const SizedBox(height: 26),
          Row(
            children: [
              Expanded(
                child: FilledButton.icon(
                  onPressed: described
                      ? () {
                          playback.seekToSid(figure.id);
                          Navigator.of(context).pop();
                        }
                      : null,
                  icon: const Icon(Icons.play_arrow),
                  label: const Text('Play description'),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: OutlinedButton(
                  // Deliberately dead, with the reason one tap away. See the
                  // library docstring: a redo is a PC job, not a phone one.
                  onPressed: () => _explainRedo(context),
                  child: const Text('Not right? Redo'),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  void _explainRedo(BuildContext context) {
    showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Redo happens on the PC'),
        content: const Text(
          'The description you hear is recorded into the audio when the book '
          'is made, so it cannot be changed on the phone.\n\n'
          'Describe the figure again on the PC, and the book comes back over '
          'Wi-Fi with the new wording already spoken.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('I see'),
          ),
        ],
      ),
    );
  }
}

class _Picture extends StatelessWidget {
  const _Picture({required this.image});
  final File image;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final exists = image.existsSync();

    return ClipRRect(
      borderRadius: BorderRadius.circular(14),
      child: Container(
        color: theme.colorScheme.surfaceContainerHighest,
        constraints: const BoxConstraints(minHeight: 200),
        child: exists
            ? Stack(
                alignment: Alignment.bottomRight,
                children: [
                  // Pinch to zoom, as the design labels it. A diagram is the
                  // one thing in this app where the detail matters and the
                  // phone screen is too small for it.
                  InteractiveViewer(
                    maxScale: 6,
                    child: Image.file(
                      image,
                      fit: BoxFit.contain,
                      errorBuilder: (_, _, _) => const _NoPicture(),
                    ),
                  ),
                  Padding(
                    padding: const EdgeInsets.all(10),
                    child: Container(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 12,
                        vertical: 6,
                      ),
                      decoration: BoxDecoration(
                        color: theme.colorScheme.surface.withValues(alpha: 0.9),
                        borderRadius: BorderRadius.circular(20),
                      ),
                      child: Text(
                        'Pinch to zoom',
                        style: theme.textTheme.labelSmall,
                      ),
                    ),
                  ),
                ],
              )
            : const _NoPicture(),
      ),
    );
  }
}

class _NoPicture extends StatelessWidget {
  const _NoPicture();

  @override
  Widget build(BuildContext context) => SizedBox(
    height: 200,
    child: Center(
      child: Text(
        'The picture is not in this package.',
        style: Theme.of(
          context,
        ).textTheme.bodySmall?.copyWith(color: AppColors.muted),
      ),
    ),
  );
}

class _NotDescribed extends StatelessWidget {
  const _NotDescribed({required this.figure});
  final FigureInfo figure;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final skipped = figure.status == 'skipped';
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        if ((figure.caption ?? '').trim().isNotEmpty) ...[
          Text(
            figure.caption!.trim(),
            style: TextStyle(
              fontFamily: readingFontFamily,
              fontSize: 18,
              height: 1.5,
            ),
          ),
          const SizedBox(height: 14),
        ],
        Text(
          skipped
              ? 'This one was too small or too plain to be worth describing, '
                    'so it is not read aloud.'
              : 'The PC has not described this figure yet. It will arrive '
                    'with the next version of the book.',
          style: theme.textTheme.bodySmall?.copyWith(
            color: AppColors.muted,
            height: 1.45,
          ),
        ),
      ],
    );
  }
}
