/// Which chapter the Skip button jumps to, from front and back matter.
library;

import 'package:book_narrator/narr.dart';
import 'package:flutter_test/flutter_test.dart';

ChapterRef _c(int n, String kind) => ChapterRef(
  n: n,
  id: 'ch_${n.toString().padLeft(3, '0')}',
  title: 'Title $n',
  kind: kind,
  durationMs: 1000,
);

// The Art of War as packaged: 9 front, 13 body, the licence.
final _book = [
  for (var n = 1; n <= 9; n++) _c(n, 'front_matter'),
  for (var n = 10; n <= 22; n++) _c(n, 'body'),
  _c(23, 'back_matter'),
];

void main() {
  test('front matter skips to the first chapter of the main text', () {
    for (final id in ['ch_001', 'ch_005', 'ch_009']) {
      final t = skipPast(_book, id);
      expect(t, isA<SkipToChapter>());
      expect((t as SkipToChapter).chapter.id, 'ch_010');
    }
  });

  test('the whole front stretch shares one key, so closing it once is enough',
      () {
    expect(skipPast(_book, 'ch_001')!.key, skipPast(_book, 'ch_009')!.key);
  });

  test('nothing is offered in the main text', () {
    expect(skipPast(_book, 'ch_010'), isNull);
    expect(skipPast(_book, 'ch_022'), isNull);
  });

  test('back matter with nothing after it skips to the end', () {
    expect(skipPast(_book, 'ch_023'), isA<SkipToEnd>());
  });

  test('matter between body chapters skips to the next body chapter', () {
    final book = [_c(1, 'body'), _c(2, 'back_matter'), _c(3, 'body')];
    expect((skipPast(book, 'ch_002') as SkipToChapter).chapter.id, 'ch_003');
  });

  test('a book with no main text offers nothing', () {
    final book = [_c(1, 'front_matter'), _c(2, 'back_matter')];
    expect(skipPast(book, 'ch_001'), isNull);
    expect(skipPast(book, 'ch_002'), isNull);
  });

  test('only chapters with audio count as targets', () {
    // ch_010 not synthesised yet: the playable list skips it.
    final playable = _book.where((c) => c.id != 'ch_010').toList();
    expect(
      (skipPast(playable, 'ch_003') as SkipToChapter).chapter.id,
      'ch_011',
    );
  });

  test('an unknown or missing chapter offers nothing', () {
    expect(skipPast(_book, null), isNull);
    expect(skipPast(_book, 'ch_999'), isNull);
  });
}
