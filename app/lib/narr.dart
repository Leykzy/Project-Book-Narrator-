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
    required this.packageVersion,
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

  /// Bumped by the PC whenever a book is packaged again - re-voiced, or with
  /// more chapters synthesised. Sync downloads a book again when the PC's
  /// number is higher than the phone's, which is the whole update rule.
  final int packageVersion;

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
      packageVersion: j['package_version'] as int? ?? 1,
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
  DisplayUnit({
    required this.id,
    required this.text,
    required this.isHeading,
    required this.blockId,
  });
  final String id;
  final String text;
  final bool isHeading;

  /// The block this unit came out of. Sentences of one paragraph share it,
  /// which is the whole basis of paragraph-at-a-time skipping: sentence ids
  /// run chapter-wide (s1..s200) and carry no grouping of their own.
  final String blockId;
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

/// One figure, as `figures/figures.json` describes it.
///
/// Mirrors shared/schemas/figures.schema.json. The phone only reads this:
/// descriptions are written on the PC by Stage 4 and baked into the audio by
/// Stage 5, so nothing here can be changed from the phone without the book
/// being made again.
class FigureInfo {
  const FigureInfo({
    required this.id,
    required this.chapter,
    required this.file,
    required this.status,
    this.caption,
    this.description,
    this.model,
    this.edited = false,
  });

  final String id;
  final int chapter;

  /// File name inside `figures/`.
  final String file;

  /// `done`, `pending` or `skipped`.
  final String status;
  final String? caption;
  final String? description;

  /// Which model wrote it, for the credit line on designs 5 and 17.
  final String? model;
  final bool edited;

  /// Described, and with something to say.
  bool get isDescribed =>
      status == 'done' && (description ?? '').trim().isNotEmpty;

  /// What the voice says, and so what the Reader must show.
  String get spoken => (description ?? '').trim();

  factory FigureInfo.fromJson(Map<String, dynamic> j) => FigureInfo(
    id: j['id'] as String,
    chapter: j['chapter'] as int? ?? 1,
    file: j['file'] as String? ?? '',
    status: j['status'] as String? ?? 'pending',
    caption: j['caption'] as String?,
    description: j['description'] as String?,
    model: j['model'] as String?,
    edited: j['edited'] as bool? ?? false,
  );
}

class ChapterContent {
  ChapterContent({required this.title, required this.units});
  final String title;
  final List<DisplayUnit> units;

  /// [figures] maps figure_id to the description Stage 4 wrote, read from
  /// figures/figures.json. Passed in rather than read here, because one file
  /// serves the whole book while this parses a single chapter.
  factory ChapterContent.fromJson(
    Map<String, dynamic> j, {
    Map<String, String> figures = const {},
  }) {
    final units = <DisplayUnit>[];
    for (final raw in (j['blocks'] as List? ?? const [])) {
      final block = (raw as Map).cast<String, dynamic>();
      // A figure block is identified by figure_id rather than id.
      final blockId = (block['id'] ?? block['figure_id'] ?? '') as String;
      switch (block['type']) {
        case 'heading':
          units.add(
            DisplayUnit(
              id: block['id'] as String,
              text: block['text'] as String? ?? '',
              isHeading: true,
              blockId: blockId,
            ),
          );
        case 'paragraph':
        case 'footnote':
          for (final s in (block['sentences'] as List? ?? const [])) {
            final sentence = (s as Map).cast<String, dynamic>();
            units.add(
              DisplayUnit(
                id: sentence['id'] as String,
                text: sentence['text'] as String? ?? '',
                isHeading: false,
                blockId: blockId,
              ),
            );
          }
        case 'table':
          for (final r in (block['rows'] as List? ?? const [])) {
            final row = (r as Map).cast<String, dynamic>();
            units.add(
              DisplayUnit(
                id: row['id'] as String,
                text: row['text'] as String? ?? '',
                isHeading: false,
                blockId: blockId,
              ),
            );
          }
        case 'figure':
          final figureId = block['figure_id'] as String;
          units.add(
            DisplayUnit(
              id: figureId,
              // The description Stage 4 wrote, which is also what Stage 5
              // baked into the audio. Showing "[figure]" while the voice
              // reads a real description would put the read-along highlight
              // on text that is not being spoken.
              text: figures[figureId] ?? '[figure]',
              isHeading: false,
              blockId: blockId,
            ),
          );
      }
    }
    return ChapterContent(title: j['title'] as String? ?? '', units: units);
  }
}

/// Where the Skip button would take you from a chapter outside the main text.
///
/// The engine records and packages front and back matter (prefaces, a
/// Gutenberg header, its licence, an index) like any other chapter, because
/// sometimes you want to hear them. The phone only offers a way past them.
sealed class SkipTarget {
  const SkipTarget();

  /// Identifies the target, so dismissing the button once keeps it hidden for
  /// the rest of the same stretch: closing it in a book's first preface should
  /// not bring it back at the second.
  String get key;
}

/// Jump to the first chapter of the main text.
class SkipToChapter extends SkipTarget {
  const SkipToChapter(this.chapter);
  final ChapterRef chapter;
  @override
  String get key => chapter.id;
}

/// Nothing but more matter lies ahead (licence, index): skip to the end.
class SkipToEnd extends SkipTarget {
  const SkipToEnd();
  @override
  String get key => '<end>';
}

/// The skip offered while [currentId] plays, or null when there is none.
///
/// [playable] is the chapters that have audio, in reading order. Nothing is
/// offered in the main text, nor in a book where the engine found no main text
/// at all: if every chapter is matter, the classification failed and the
/// button would skip the whole book.
SkipTarget? skipPast(List<ChapterRef> playable, String? currentId) {
  final i = playable.indexWhere((c) => c.id == currentId);
  if (i < 0 || playable[i].isBody) return null;
  if (!playable.any((c) => c.isBody)) return null;
  for (final c in playable.skip(i + 1)) {
    if (c.isBody) return SkipToChapter(c);
  }
  return const SkipToEnd();
}

/// What a sentence or paragraph step resolved to.
sealed class Step {
  const Step();
}

/// Seek to this unit.
class StepTo extends Step {
  const StepTo(this.unit);
  final Timing unit;
}

/// Ran off the end of the chapter; the caller should advance.
class StepToNextChapter extends Step {
  const StepToNextChapter();
}

/// Nothing to do — no timings, or nothing is loaded.
class StepNowhere extends Step {
  const StepNowhere();
}

/// Sentence- and paragraph-at-a-time navigation — README §8's "skip sentence
/// or paragraph".
///
/// Pure arithmetic over PLAYBACK order, deliberately separate from the player
/// so it can be tested without a device. Playback order, not reading order,
/// because what you are stepping through is what you hear: a footnote is read
/// right after the sentence referencing it, so in playback order it is simply
/// the next unit.
class UnitSteps {
  UnitSteps({required this.entries, required this.blockOf});

  final List<Timing> entries;

  /// sid -> the block the unit came out of. Sentences of one paragraph share
  /// a block id; sentence ids run chapter-wide and carry no grouping.
  final Map<String, String> blockOf;

  /// Past this far into a unit, "previous" restarts it rather than stepping
  /// back — the same rule as the previous-chapter button, and the reason
  /// tapping back once replays the line you just missed.
  static const restartThresholdMs = 1500;

  int indexOf(String? sid) =>
      sid == null ? -1 : entries.indexWhere((e) => e.sid == sid);

  Step nextSentence(String? sid) {
    if (entries.isEmpty) return const StepNowhere();
    final i = indexOf(sid);
    if (i < 0) return StepTo(entries.first);
    if (i + 1 < entries.length) return StepTo(entries[i + 1]);
    return const StepToNextChapter();
  }

  Step previousSentence(String? sid, int positionMs) {
    if (entries.isEmpty) return const StepNowhere();
    final i = indexOf(sid);
    if (i < 0) return StepTo(entries.first);
    final into = positionMs - entries[i].startMs;
    if (i == 0 || into > restartThresholdMs) return StepTo(entries[i]);
    return StepTo(entries[i - 1]);
  }

  Step nextParagraph(String? sid) {
    if (entries.isEmpty) return const StepNowhere();
    final i = indexOf(sid);
    if (i < 0) return StepTo(entries.first);
    final here = blockOf[entries[i].sid];
    for (var j = i + 1; j < entries.length; j++) {
      if (blockOf[entries[j].sid] != here) return StepTo(entries[j]);
    }
    return const StepToNextChapter();
  }

  Step previousParagraph(String? sid, int positionMs) {
    if (entries.isEmpty) return const StepNowhere();
    final i = indexOf(sid);
    if (i < 0) return StepTo(entries.first);

    final start = blockStart(i);
    final into = positionMs - entries[start].startMs;
    if (start == 0 || into > restartThresholdMs) return StepTo(entries[start]);
    return StepTo(entries[blockStart(start - 1)]);
  }

  /// First unit of the block that [i] belongs to, walking back in playback
  /// order.
  int blockStart(int i) {
    final block = blockOf[entries[i].sid];
    var start = i;
    while (start > 0 && blockOf[entries[start - 1].sid] == block) {
      start--;
    }
    return start;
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
      jsonDecode(await file.readAsString()) as Map<String, dynamic>,
      figures: {
        for (final f in (await figures()).values)
          if (f.isDescribed) f.id: f.spoken,
      },
    );
  }

  Map<String, FigureInfo>? _figures;

  /// Every figure in the book, by figure_id, from figures/figures.json.
  ///
  /// Cached: one file serves the whole book, and it would otherwise be read
  /// once per chapter opened. A package made before Phase 5, or one whose
  /// figures were never described, simply has none — and the Reader falls
  /// back to "[figure]", which is what the audio does too.
  Future<Map<String, FigureInfo>> figures() async {
    final cached = _figures;
    if (cached != null) return cached;

    final file = File('${dir.path}/figures/figures.json');
    final out = <String, FigureInfo>{};
    if (file.existsSync()) {
      try {
        final raw = jsonDecode(await file.readAsString());
        for (final f in ((raw as Map)['figures'] as List? ?? const [])) {
          final figure = FigureInfo.fromJson((f as Map).cast<String, dynamic>());
          out[figure.id] = figure;
        }
      } catch (_) {
        // A malformed figures.json costs the descriptions, not the book.
      }
    }
    return _figures = out;
  }

  /// Where a figure's picture lives inside the unpacked package.
  File figureImage(FigureInfo figure) =>
      File('${dir.path}/figures/${figure.file}');

  Future<TimingIndex> timings(String chapterId) async {
    final file = File('${dir.path}/audio/$chapterId.timings.json');
    if (!file.existsSync()) return TimingIndex(const []);
    final raw = jsonDecode(await file.readAsString()) as List;
    return TimingIndex(
      raw
          .map((e) => Timing.fromJson((e as Map).cast<String, dynamic>()))
          .toList(),
    );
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
        jsonDecode(await manifestFile.readAsString()) as Map<String, dynamic>,
      ),
    );
  }
}
