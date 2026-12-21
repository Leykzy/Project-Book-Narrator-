/// Laying out two panels when there may not be room for two.
///
/// The desktop screens are drawn at 960x600 logical. A 1280x720 laptop at
/// 150% Windows scaling gives Flutter only 853x480 to work with, so "two
/// columns side by side" is not a safe assumption on the machine this was
/// built for. Below [twoColumnWidth] the panels stack instead.
library;

import 'package:flutter/material.dart';

/// Measured, not guessed: the narrowest width at which the right-hand panel
/// still has room to say anything useful.
const double twoColumnWidth = 820;

class TwoPanels extends StatelessWidget {
  const TwoPanels({
    super.key,
    required this.left,
    required this.right,
    this.leftFlex = 1,
    this.rightFlex = 1,
    this.gap = 18,
  });

  final Widget left;
  final Widget right;
  final int leftFlex;
  final int rightFlex;
  final double gap;

  @override
  Widget build(BuildContext context) {
    return LayoutBuilder(
      builder: (context, constraints) {
        if (constraints.maxWidth < twoColumnWidth) {
          return Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              left,
              SizedBox(height: gap),
              right,
            ],
          );
        }
        return Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Expanded(flex: leftFlex, child: left),
            SizedBox(width: gap),
            Expanded(flex: rightFlex, child: right),
          ],
        );
      },
    );
  }
}
