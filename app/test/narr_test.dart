/// The highlight logic, which is the part that can silently be wrong.
///
/// Everything else in the test build is visible at a glance; a binary search
/// that is off by one entry just highlights the wrong sentence, and looks fine.
library;

import 'dart:convert';

import 'package:book_narrator/narr.dart';
import 'package:flutter_test/flutter_test.dart';

TimingIndex _index() => TimingIndex([
      Timing(sid: 'b1', kind: 'heading', startMs: 0, endMs: 2240),
      Timing(sid: 's1', kind: 'sentence', startMs: 2390, endMs: 11479),
      Timing(sid: 's2', kind: 'sentence', startMs: 11629, endMs: 20453),
      Timing(sid: 's6', kind: 'footnote', startMs: 20603, endMs: 24000),
      Timing(sid: 's3', kind: 'table_row', startMs: 24150, endMs: 26000),
    ]);

void main() {
  group('TimingIndex.at', () {
    test('finds the unit playing at a position', () {
      final i = _index();
      expect(i.at(0)?.sid, 'b1');
      expect(i.at(2239)?.sid, 'b1');
      expect(i.at(2390)?.sid, 's1');
      expect(i.at(11478)?.sid, 's1');
      expect(i.at(25999)?.sid, 's3');
    });

    test('returns nothing inside the silence between units', () {
      // Stage 5 leaves 150ms gaps; nothing is being spoken there.
      expect(_index().at(2300), isNull);
    });

    test('returns nothing past the end', () {
      expect(_index().at(999999), isNull);
    });

    test('handles an empty chapter', () {
      expect(TimingIndex(const []).at(0), isNull);
    });
  });

  group('TimingIndex.nearestAtOrBefore', () {
    test('keeps the last spoken unit while inside a gap', () {
      // Otherwise the highlight flickers off for 150ms between every sentence.
      final i = _index();
      expect(i.nearestAtOrBefore(2300)?.sid, 'b1');
      expect(i.nearestAtOrBefore(11500)?.sid, 's1');
    });

    test('returns nothing before the first unit starts', () {
      final i = TimingIndex([
        Timing(sid: 's1', kind: 'sentence', startMs: 500, endMs: 1000),
      ]);
      expect(i.nearestAtOrBefore(0), isNull);
    });

    test('agrees with at() while a unit is actually playing', () {
      final i = _index();
      for (final ms in [0, 1000, 2400, 5000, 11700, 21000, 25000]) {
        final playing = i.at(ms);
        if (playing != null) {
          expect(i.nearestAtOrBefore(ms)?.sid, playing.sid, reason: 'at $ms ms');
        }
      }
    });
  });

  test('playback order may differ from reading order', () {
    // s6 is a footnote: it sits at the foot of the page but is spoken before the
    // table row that follows it on the page. The index must respect the audio.
    final order = _index().entries.map((e) => e.sid).toList();
    expect(order.indexOf('s6'), lessThan(order.indexOf('s3')));
  });

  test('seeking a sentence aims into the gap before it', () {
    final t = _index().forSid('s1')!;
    final target = t.startMs - seekLeadMs;
    // The lead must land inside the preceding silence, not in the previous unit.
    expect(target, greaterThan(_index().forSid('b1')!.endMs));
    expect(target, lessThan(t.startMs));
  });

  group('ChapterContent', () {
    test('flattens blocks into display units in reading order', () {
      final json = jsonDecode('''
      { "chapter": 1, "id": "ch_001", "title": "A chapter",
        "blocks": [
          { "type": "heading", "id": "b1", "text": "A chapter" },
          { "type": "paragraph", "id": "b2", "sentences": [
              { "id": "s1", "text": "First." }, { "id": "s2", "text": "Second." } ] },
          { "type": "table", "id": "b3", "rows": [
              { "id": "s3", "cells": ["a"], "text": "Row 1. a." } ] },
          { "type": "figure", "id": "b4", "figure_id": "fig_0001" },
          { "type": "footnote", "id": "b5", "marker": "1", "sentences": [
              { "id": "s4", "text": "A note." } ] }
        ] }
      ''') as Map<String, dynamic>;
      final c = ChapterContent.fromJson(json);
      expect(c.units.map((u) => u.id).toList(),
          ['b1', 's1', 's2', 's3', 'fig_0001', 's4']);
      expect(c.units.first.isHeading, isTrue);
      expect(c.units[1].isHeading, isFalse);
    });
  });

  group('Manifest', () {
    test('counts body chapters, not every chapter', () {
      // The Art of War ships 23 chapters of which 13 are the book itself.
      final m = Manifest.fromJson(jsonDecode('''
      { "book_id": "${'a' * 64}", "title": "The Art of War",
        "source": { "type": "epub", "has_page_numbers": false },
        "voice": { "engine": "kokoro", "id": "bm_daniel", "label": "Daniel" },
        "chapters": [
          { "n": 1, "id": "ch_001", "title": "Preface", "kind": "front_matter", "duration_ms": 1 },
          { "n": 2, "id": "ch_002", "title": "Chapter I", "kind": "body", "duration_ms": 2 },
          { "n": 3, "id": "ch_003", "title": "Index", "kind": "back_matter", "duration_ms": 3 }
        ] }
      ''') as Map<String, dynamic>);
      expect(m.chapters.length, 3, reason: 'nothing is discarded');
      expect(m.bodyChapterCount, 1);
      expect(m.hasPageNumbers, isFalse, reason: 'EPUB has no pages');
      expect(m.voiceLabel, 'Daniel');
    });

    test('a chapter with no kind defaults to body', () {
      final m = Manifest.fromJson(jsonDecode('''
      { "book_id": "${'a' * 64}", "title": "x",
        "source": {}, "voice": {},
        "chapters": [ { "n": 1, "id": "ch_001", "title": "t", "duration_ms": 0 } ] }
      ''') as Map<String, dynamic>);
      expect(m.chapters.single.kind, 'body');
    });
  });
}
