/// Reading a .narr package.
///
/// These models mirror shared/schemas/. They are hand-written for now; once the
/// real UI goes in they should be GENERATED from the schemas, which is the whole
/// point of that directory - it is the contract between Python and Dart, and two
/// hand-maintained copies will drift.
library;

import 'dart:convert';
import 'dart:io';

import 'package:archive/archive.dart';

/// How far before a sentence to seek when you tap it.
///
/// Stage 5 leaves 150ms of silence between spoken units precisely so a seek has
/// somewhere safe to land. Seeking slightly early means an overshoot lands in
/// that gap instead of clipping the first word. Verified against decoded audio:
/// the gaps are ~1000x quieter than speech and this lands in silence every time.
const seekLeadMs = 120;

class ChapterRef {
  ChapterRef({
    required this.n,
    required this.id,
    required this.title,
    required this.kind,
    required this.durationMs,
  });

  final int n;
  final String id;
  final String title;
  final String kind; // front_matter | body | back_matter
  final int durationMs;

  bool get isBody => kind == 'body';

  factory ChapterRef.fromJson(Map<String, dynamic> j) => ChapterRef(
        n: j['n'] as int,
        id: j['id'] as String,
        title: j['title'] as String? ?? '',
        kind: j['kind'] as String? ?? 'body',
        durationMs: j['duration_ms'] as int? ?? 0,
      );
}

class Manifest {
  Manifest({
    required this.bookId,
    required this.title,
    required this.author,
    required this.chapters,
    required this.hasPageNumbers,
    required this.voiceLabel,
    required this.paletteSeed,
    required this.segmenterVersion,
    required this.footnotes,
  });

  final String bookId;
  final String title;
  final String? author;
  final List<ChapterRef> chapters;

  /// Chooses the generated cover's colour. Derived from book_id by the engine,
  /// so a book looks the same on every device and after reprocessing.
  final int paletteSeed;

  /// Stamped on saved progress. If a re-processed book carries a different
  /// value its sentence ids have moved and the saved sid cannot be trusted.
  final String segmenterVersion;

  /// 'read' or 'skip'. Baked into the audio, so the book detail screen shows it
  /// as a fact about this package rather than a setting you can change here.
  final String footnotes;

  /// False for EPUB. The reader hides page chrome rather than inventing a number.
  final bool hasPageNumbers;
  final String voiceLabel;

  /// What the library shows as the chapter count: front and back matter are kept
  /// and playable, but they are not what a reader means by "13 chapters".
  int get bodyChapterCount => chapters.where((c) => c.isBody).length;

  factory Manifest.fromJson(Map<String, dynamic> j) {
    final source = (j['source'] as Map?)?.cast<String, dynamic>() ?? const {};
    final voice = (j['voice'] as Map?)?.cast<String, dynamic>() ?? const {};
    final cover = (j['cover'] as Map?)?.cast<String, dynamic>() ?? const {};
    final options = (j['options'] as Map?)?.cast<String, dynamic>() ?? const {};
    return Manifest(
      bookId: j['book_id'] as String,
      title: j['title'] as String? ?? 'Untitled',
      author: j['author'] as String?,
      hasPageNumbers: source['has_page_numbers'] as bool? ?? false,
      voiceLabel: (voice['label'] ?? voice['id'] ?? '') as String,
      paletteSeed: cover['palette_seed'] as int? ?? 0,
      segmenterVersion: j['segmenter_version'] as String? ?? '',
      footnotes: options['footnotes'] as String? ?? 'read',
      chapters: ((j['chapters'] as List?) ?? const [])
          .map((c) => ChapterRef.fromJson((c as Map).cast<String, dynamic>()))
          .toList(),
    );
  }
}

/// One unit of text as it appears on the page, in READING order.
class DisplayUnit {
  DisplayUnit({required this.id, required this.text, required this.isHeading});
  final String id;
  final String text;
  final bool isHeading;
}

/// One unit as it is SPOKEN, in playback order, with its offsets.
///
/// The two orders differ: a footnote sits at the foot of the page but is read
/// immediately after the sentence that references it. They are joined by id.
class Timing {
  Timing({
    required this.sid,
    required this.kind,
    required this.startMs,
    required this.endMs,
  });

  final String sid;
  final String kind;
  final int startMs;
  final int endMs;

  factory Timing.fromJson(Map<String, dynamic> j) => Timing(
        sid: j['sid'] as String,
        kind: j['kind'] as String? ?? 'sentence',
        startMs: j['start_ms'] as int,
        endMs: j['end_ms'] as int,
      );
}

class ChapterContent {
  ChapterContent({required this.title, required this.units});
  final String title;
  final List<DisplayUnit> units;

  factory ChapterContent.fromJson(Map<String, dynamic> j) {
    final units = <DisplayUnit>[];
    for (final raw in (j['blocks'] as List? ?? const [])) {
      final block = (raw as Map).cast<String, dynamic>();
      switch (block['type']) {
        case 'heading':
          units.add(DisplayUnit(
            id: block['id'] as String,
            text: block['text'] as String? ?? '',
            isHeading: true,
          ));
        case 'paragraph':
        case 'footnote':
          for (final s in (block['sentences'] as List? ?? const [])) {
            final sentence = (s as Map).cast<String, dynamic>();
            units.add(DisplayUnit(
              id: sentence['id'] as String,
              text: sentence['text'] as String? ?? '',
              isHeading: false,
            ));
          }
        case 'table':
          for (final r in (block['rows'] as List? ?? const [])) {
            final row = (r as Map).cast<String, dynamic>();
            units.add(DisplayUnit(
              id: row['id'] as String,
              text: row['text'] as String? ?? '',
              isHeading: false,
            ));
          }
        case 'figure':
          units.add(DisplayUnit(
            id: block['figure_id'] as String,
            text: '[figure]',
            isHeading: false,
          ));
      }
    }
    return ChapterContent(title: j['title'] as String? ?? '', units: units);
  }
}

/// Finds which spoken unit is playing at a given moment.
///
/// Binary search, which is only valid because Stage 5 guarantees the entries are
/// sorted and never overlap - there is a test asserting exactly that.
class TimingIndex {
  TimingIndex(this.entries);
  final List<Timing> entries;

  /// The unit playing at [positionMs], or null while in a gap between units.
  Timing? at(int positionMs) {
    var lo = 0, hi = entries.length - 1;
    while (lo <= hi) {
      final mid = (lo + hi) ~/ 2;
      final e = entries[mid];
      if (positionMs < e.startMs) {
        hi = mid - 1;
      } else if (positionMs >= e.endMs) {
        lo = mid + 1;
      } else {
        return e;
      }
    }
    return null;
  }

  /// The last unit that started at or before [positionMs].
  ///
  /// Used for the highlight, so that landing in an inter-unit gap keeps showing
  /// the sentence just spoken rather than flickering off 150ms at a time.
  Timing? nearestAtOrBefore(int positionMs) {
    Timing? best;
    var lo = 0, hi = entries.length - 1;
    while (lo <= hi) {
      final mid = (lo + hi) ~/ 2;
      if (entries[mid].startMs <= positionMs) {
        best = entries[mid];
        lo = mid + 1;
      } else {
        hi = mid - 1;
      }
    }
    return best;
  }

  Timing? forSid(String sid) {
    for (final e in entries) {
      if (e.sid == sid) return e;
    }
    return null;
  }
}

/// A .narr unpacked onto disk.
class UnpackedBook {
  UnpackedBook({required this.dir, required this.manifest});
  final Directory dir;
  final Manifest manifest;

  File audioFile(String chapterId) => File('${dir.path}/audio/$chapterId.opus');

  Future<ChapterContent> content(String chapterId) async {
    final file = File('${dir.path}/content/$chapterId.json');
    return ChapterContent.fromJson(
        jsonDecode(await file.readAsString()) as Map<String, dynamic>);
  }

  Future<TimingIndex> timings(String chapterId) async {
    final file = File('${dir.path}/audio/$chapterId.timings.json');
    if (!file.existsSync()) return TimingIndex(const []);
    final raw = jsonDecode(await file.readAsString()) as List;
    return TimingIndex(raw
        .map((e) => Timing.fromJson((e as Map).cast<String, dynamic>()))
        .toList());
  }

  /// Unpack a .narr into [target], skipping the work if it is already there.
  static Future<UnpackedBook> open(List<int> bytes, Directory target) async {
    final manifestFile = File('${target.path}/manifest.json');
    if (!manifestFile.existsSync()) {
      final archive = ZipDecoder().decodeBytes(bytes);
      for (final entry in archive) {
        if (!entry.isFile) continue;
        final out = File('${target.path}/${entry.name}');
        await out.parent.create(recursive: true);
        await out.writeAsBytes(entry.content as List<int>);
      }
    }
    return UnpackedBook(
      dir: target,
      manifest: Manifest.fromJson(
          jsonDecode(await manifestFile.readAsString()) as Map<String, dynamic>),
    );
  }
}
