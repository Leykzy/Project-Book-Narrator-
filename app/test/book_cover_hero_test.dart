/// Cover flights.
///
/// Hero is the one animation in the app that can *crash* rather than merely
/// look wrong: two heroes sharing a tag inside one route throws, and the
/// library route legitimately shows the same book two or three times at once
/// (a grid tile, the Continue card, the mini player). These tests cover the
/// flight working and the collision being avoided, because neither is visible
/// in a static read of the code.
library;

import 'package:book_narrator/widgets/book_cover.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

/// The two ends of the real flight: the mini player's 40px blank swatch and
/// the player's 230px titled cover.
BookCover _mini(String id) => BookCover(
  title: '',
  author: null,
  paletteSeed: 7,
  showAuthor: false,
  radius: 8,
  heroTag: 'mini-$id',
);

BookCover _full(String id) => BookCover(
  title: 'The Art of War',
  author: 'Sun Tzu',
  paletteSeed: 7,
  aspectRatio: 0.72,
  titleSize: 26,
  heroTag: 'mini-$id',
);

void main() {
  testWidgets('a cover flies from the small source to the large destination', (
    tester,
  ) async {
    final navigator = GlobalKey<NavigatorState>();

    await tester.pumpWidget(
      MaterialApp(
        navigatorKey: navigator,
        home: Scaffold(
          body: Center(child: SizedBox(width: 40, child: _mini('a'))),
        ),
      ),
    );

    navigator.currentState!.push(
      MaterialPageRoute(
        builder: (_) => Scaffold(
          body: Center(child: SizedBox(width: 230, child: _full('a'))),
        ),
      ),
    );

    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    // Mid-flight, a cover exists that is between the two sizes rather than
    // snapped to either end. Checked across every BookCover on screen because
    // the source and destination are both still mounted — Hero only replaces
    // their subtrees with placeholders of the original size, so both report
    // their resting widths and only the overlay's shuttle is in motion.
    final widths = tester
        .renderObjectList<RenderBox>(find.byType(BookCover))
        .map((b) => b.size.width)
        .toList();
    expect(
      widths.any((w) => w > 40 && w < 230),
      isTrue,
      reason: 'no cover was in flight; widths were $widths',
    );

    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });

  testWidgets('the destination title is used, so it never vanishes in flight', (
    tester,
  ) async {
    final navigator = GlobalKey<NavigatorState>();

    await tester.pumpWidget(
      MaterialApp(
        navigatorKey: navigator,
        home: Scaffold(
          body: Center(child: SizedBox(width: 40, child: _mini('a'))),
        ),
      ),
    );

    navigator.currentState!.push(
      MaterialPageRoute(
        builder: (_) => Scaffold(
          body: Center(child: SizedBox(width: 230, child: _full('a'))),
        ),
      ),
    );

    await tester.pump();
    await tester.pump(const Duration(milliseconds: 100));

    // The source draws no lettering at all. Taking the text from the source
    // would leave the cover blank for the whole flight and pop the title in
    // at the end.
    expect(find.text('The Art of War'), findsWidgets);

    await tester.pumpAndSettle();
    expect(tester.takeException(), isNull);
  });

  testWidgets('one book shown three times in a route does not collide', (
    tester,
  ) async {
    // The real library screen: a grid tile, a Continue card and a mini player
    // can all show the same book in the same route at the same time. Hero
    // throws on a duplicate tag, so the prefixes are load-bearing.
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: Column(
            children: [
              SizedBox(
                width: 100,
                child: BookCover(
                  title: 'The Art of War',
                  author: 'Sun Tzu',
                  paletteSeed: 7,
                  heroTag: 'cover-abc',
                ),
              ),
              // The Continue card's cover carries no tag at all — see the
              // comment in library_screen's _resume.
              const SizedBox(
                width: 62,
                child: BookCover(
                  title: 'The Art of War',
                  author: 'Sun Tzu',
                  paletteSeed: 7,
                  showAuthor: false,
                ),
              ),
              SizedBox(width: 40, child: _mini('abc')),
            ],
          ),
        ),
      ),
    );

    expect(tester.takeException(), isNull);
    expect(find.byType(Hero), findsNWidgets(2));
  });

  testWidgets('a cover with no tag is not a Hero at all', (tester) async {
    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(
          body: SizedBox(
            width: 100,
            child: BookCover(title: 'T', author: null, paletteSeed: 1),
          ),
        ),
      ),
    );
    expect(find.byType(Hero), findsNothing);
  });
}
