/// The play/pause morph.
///
/// One behaviour here is easy to get wrong and invisible in a code read: the
/// controller must START at the right end rather than animate to it. Opening
/// the player on a book that is already playing should show a pause icon, not
/// morph into one as though the user had just pressed play.
library;

import 'package:book_narrator/widgets/play_pause_icon.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

double _progress(WidgetTester tester) =>
    tester.widget<AnimatedIcon>(find.byType(AnimatedIcon)).progress.value;

Widget _wrap(Widget child) => MaterialApp(home: Scaffold(body: child));

void main() {
  testWidgets('mounting while playing shows pause at once', (tester) async {
    await tester.pumpWidget(_wrap(const PlayPauseIcon(playing: true)));
    expect(_progress(tester), 1.0);
  });

  testWidgets('mounting while paused shows play at once', (tester) async {
    await tester.pumpWidget(_wrap(const PlayPauseIcon(playing: false)));
    expect(_progress(tester), 0.0);
  });

  testWidgets('a change animates rather than jumping', (tester) async {
    await tester.pumpWidget(_wrap(const PlayPauseIcon(playing: false)));
    await tester.pumpWidget(_wrap(const PlayPauseIcon(playing: true)));

    await tester.pump(const Duration(milliseconds: 90));
    final midway = _progress(tester);
    expect(midway, greaterThan(0.0));
    expect(midway, lessThan(1.0));

    await tester.pumpAndSettle();
    expect(_progress(tester), 1.0);
  });

  testWidgets('it reverses back, not forward round again', (tester) async {
    await tester.pumpWidget(_wrap(const PlayPauseIcon(playing: true)));
    await tester.pumpWidget(_wrap(const PlayPauseIcon(playing: false)));

    await tester.pump(const Duration(milliseconds: 90));
    expect(_progress(tester), lessThan(1.0));

    await tester.pumpAndSettle();
    expect(_progress(tester), 0.0);
  });

  testWidgets('the semantic label follows the state', (tester) async {
    await tester.pumpWidget(_wrap(const PlayPauseIcon(playing: false)));
    expect(
      tester.widget<AnimatedIcon>(find.byType(AnimatedIcon)).semanticLabel,
      'Play',
    );

    await tester.pumpWidget(_wrap(const PlayPauseIcon(playing: true)));
    expect(
      tester.widget<AnimatedIcon>(find.byType(AnimatedIcon)).semanticLabel,
      'Pause',
    );
  });
}
