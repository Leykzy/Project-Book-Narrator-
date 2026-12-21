/// The figure card in the Reader — UI design page 5.
///
/// A figure interrupts the prose, so it is drawn as a card rather than as a
/// line of text: the picture, then a label saying whether it is being read
/// right now, who described it, and the words the voice is actually saying.
///
/// The description IS the spoken text — Stage 5 records it as a single unit,
/// `Figure.` followed by the description — so highlighting the card while
/// that unit plays keeps the read-along honest. The design shades only the first
/// sentence; we shade the whole description, because the whole description
/// is one timed unit and pretending otherwise would put the highlight
/// somewhere the voice is not.
library;

import 'package:flutter/material.dart';

import '../../core/library.dart';
import '../../narr.dart';
import '../../theme.dart';

class FigureCard extends StatelessWidget {
  const FigureCard({
    super.key,
    required this.entry,
    required this.figure,
    required this.unit,
    required this.size,
    required this.isCurrent,
    required this.onTap,
    required this.onOpen,
  });

  final LibraryEntry entry;
  final FigureInfo figure;
  final DisplayUnit unit;
  final double size;
  final bool isCurrent;
  final VoidCallback onTap;
  final VoidCallback onOpen;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final dark = theme.brightness == Brightness.dark;
    final image = entry.book.figureImage(figure);

    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 14),
      child: Material(
        color: theme.colorScheme.surfaceContainerHighest.withValues(
          alpha: dark ? 0.55 : 0.75,
        ),
        borderRadius: BorderRadius.circular(14),
        clipBehavior: Clip.antiAlias,
        child: InkWell(
          onTap: onOpen,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (image.existsSync())
                Container(
                  width: double.infinity,
                  color: dark
                      ? const Color(0xFFEDEBE6)
                      : theme.colorScheme.surface,
                  constraints: const BoxConstraints(maxHeight: 260),
                  child: Image.file(
                    image,
                    fit: BoxFit.contain,
                    // The picture is a nicety; the description is the point.
                    errorBuilder: (_, _, _) => const SizedBox.shrink(),
                  ),
                ),
              Padding(
                padding: const EdgeInsets.fromLTRB(14, 12, 14, 14),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            isCurrent ? 'FIGURE · SPEAKING NOW' : 'FIGURE',
                            style: theme.textTheme.labelSmall?.copyWith(
                              color: theme.colorScheme.primary,
                              fontWeight: FontWeight.w800,
                              letterSpacing: 0.9,
                            ),
                          ),
                        ),
                        if (figure.model != null)
                          Text(
                            'Described by ${figure.model}',
                            style: theme.textTheme.labelSmall?.copyWith(
                              color: AppColors.muted,
                            ),
                          ),
                      ],
                    ),
                    const SizedBox(height: 8),
                    GestureDetector(
                      // Tapping the words seeks, as every other unit does.
                      // Tapping the card opens the figure.
                      onTap: onTap,
                      child: AnimatedContainer(
                        duration: const Duration(milliseconds: 220),
                        curve: Curves.easeOut,
                        decoration: BoxDecoration(
                          color: isCurrent
                              ? theme.colorScheme.primary.withValues(
                                  alpha: dark ? 0.24 : 0.13,
                                )
                              : theme.colorScheme.primary.withValues(alpha: 0),
                          borderRadius: BorderRadius.circular(6),
                        ),
                        padding: const EdgeInsets.symmetric(
                          horizontal: 6,
                          vertical: 3,
                        ),
                        child: AnimatedDefaultTextStyle(
                          duration: const Duration(milliseconds: 220),
                          curve: Curves.easeOut,
                          style: TextStyle(
                            fontFamily: readingFontFamily,
                            fontSize: size,
                            height: 1.52,
                            color: isCurrent
                                ? theme.colorScheme.onSurface
                                : theme.colorScheme.onSurface.withValues(
                                    alpha: 0.78,
                                  ),
                          ),
                          child: Text(unit.text),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
