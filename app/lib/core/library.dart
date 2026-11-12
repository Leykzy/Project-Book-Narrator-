/// The books on this device.
///
/// Phase 3 copies packages on by USB, so this just reads whatever is in the
/// books directory. The sync client will add to the same directory in Phase 4,
/// which is why discovery is a directory scan rather than anything cleverer.
library;

import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:path_provider/path_provider.dart';

import '../narr.dart';

/// Where we are in a book. Mirrors shared/schemas/progress.schema.json.
///
/// Stored OUTSIDE the package, exactly as the schema intends: re-processing a
/// book with a different voice must not cost you your place.
class Progress {
  Progress({
    required this.bookId,
    required this.chapterId,
    required this.sid,
    required this.positionMs,
    required this.updatedAt,
    this.segmenterVersion,
    this.finished = false,
  });

  final String bookId;
  final String chapterId;
  final String sid;
  final int positionMs;
  final DateTime updatedAt;

  /// Copied from the manifest when saved. If the book is later re-segmented by
  /// different Stage 3 rules the ids will have moved, so the sid can no longer
  /// be trusted and we resume from positionMs instead.
  final String? segmenterVersion;
  final bool finished;

  bool trustsSid(String manifestVersion) =>
      segmenterVersion == null || segmenterVersion == manifestVersion;

  Map<String, dynamic> toJson() => {
        'book_id': bookId,
        'chapter_id': chapterId,
        'sid': sid,
        'position_ms': positionMs,
        'updated_at': updatedAt.toUtc().toIso8601String(),
        'segmenter_version': segmenterVersion,
        'finished': finished,
        'device': 'phone',
      };

  factory Progress.fromJson(Map<String, dynamic> j) => Progress(
        bookId: j['book_id'] as String,
        chapterId: j['chapter_id'] as String,
        sid: j['sid'] as String,
        positionMs: j['position_ms'] as int,
        updatedAt: DateTime.parse(j['updated_at'] as String),
        segmenterVersion: j['segmenter_version'] as String?,
        finished: j['finished'] as bool? ?? false,
      );
}

class LibraryEntry {
  LibraryEntry({required this.book, this.progress});
  final UnpackedBook book;
  final Progress? progress;

  Manifest get manifest => book.manifest;

  int get totalMs =>
      manifest.chapters.fold(0, (sum, c) => sum + c.durationMs);

  /// How far through the whole book, 0..1.
  double get fraction {
    final p = progress;
    if (p == null || totalMs == 0) return 0;
    var before = 0;
    for (final c in manifest.chapters) {
      if (c.id == p.chapterId) break;
      before += c.durationMs;
    }
    return ((before + p.positionMs) / totalMs).clamp(0, 1);
  }

  Duration get remaining =>
      Duration(milliseconds: ((1 - fraction) * totalMs).round());

  bool get started => progress != null;
  bool get finished => progress?.finished ?? false;

  ChapterRef? get currentChapter {
    final p = progress;
    if (p == null) return null;
    for (final c in manifest.chapters) {
      if (c.id == p.chapterId) return c;
    }
    return null;
  }
}

class Library {
  Library(this._root, this._progressFile);

  final Directory _root;
  final File _progressFile;

  final _entries = <String, LibraryEntry>{};
  List<LibraryEntry> get entries => _entries.values.toList();

  static Future<Library> open() async {
    final support = await getApplicationSupportDirectory();
    final root = Directory('${support.path}/books');
    await root.create(recursive: true);
    return Library(root, File('${support.path}/progress.json'));
  }

  Map<String, Progress> _progress = {};

  Future<void> load() async {
    _progress = await _readProgress();
    _entries.clear();
    for (final dir in _root.listSync().whereType<Directory>()) {
      final manifest = File('${dir.path}/manifest.json');
      if (!manifest.existsSync()) continue;
      try {
        final book = UnpackedBook(
          dir: dir,
          manifest: Manifest.fromJson(
              jsonDecode(await manifest.readAsString()) as Map<String, dynamic>),
        );
        _entries[book.manifest.bookId] =
            LibraryEntry(book: book, progress: _progress[book.manifest.bookId]);
      } catch (_) {
        // A half-copied package should not take the whole library down.
        continue;
      }
    }
  }

  Future<Map<String, Progress>> _readProgress() async {
    if (!_progressFile.existsSync()) return {};
    try {
      final raw = jsonDecode(await _progressFile.readAsString()) as Map;
      return raw.map((k, v) => MapEntry(
          k as String, Progress.fromJson((v as Map).cast<String, dynamic>())));
    } catch (_) {
      return {};
    }
  }

  Future<void> saveProgress(Progress p) async {
    _progress[p.bookId] = p;
    final existing = _entries[p.bookId];
    if (existing != null) {
      _entries[p.bookId] = LibraryEntry(book: existing.book, progress: p);
    }
    await _progressFile.writeAsString(
        jsonEncode(_progress.map((k, v) => MapEntry(k, v.toJson()))));
  }

  Progress? progressFor(String bookId) => _progress[bookId];

  /// Install the bundled sample so there is something to open before sync exists.
  Future<void> installSampleIfEmpty(String assetPath) async {
    if (_root.listSync().whereType<Directory>().any(
        (d) => File('${d.path}/manifest.json').existsSync())) {
      return;
    }
    final target = Directory('${_root.path}/sample');
    await target.create(recursive: true);
    final bytes = (await rootBundle.load(assetPath)).buffer.asUint8List();
    await UnpackedBook.open(bytes, target);
  }
}
