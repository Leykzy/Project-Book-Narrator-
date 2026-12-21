/// The books on this device.
///
/// Two different kinds of truth live here, and keeping them apart is the whole
/// design:
///
/// * **Which books exist** is a directory of unpacked packages. A scan, not a
///   table — the `manifest.json` inside a package is the only description of
///   that book, so nothing can fall out of step with it.
/// * **Where you are in them** is SQLite, via drift. It is written during
///   playback, it has to survive a crash, and it syncs. See `db.dart` for why
///   it stopped being a JSON file.
library;

import 'dart:convert';
import 'dart:io';

import 'package:drift/drift.dart' show Value;
import 'package:flutter/services.dart';
import 'package:path_provider/path_provider.dart';

import '../narr.dart';
import 'db.dart';
import 'db_connection.dart';
import 'import.dart';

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
    this.speed,
    this.device = 'phone',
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

  /// This book's own playback speed, or null to follow the global default.
  final double? speed;

  final String device;

  bool trustsSid(String manifestVersion) =>
      segmenterVersion == null || segmenterVersion == manifestVersion;

  Progress withSpeed(double? value) => Progress(
    bookId: bookId,
    chapterId: chapterId,
    sid: sid,
    positionMs: positionMs,
    updatedAt: updatedAt,
    segmenterVersion: segmenterVersion,
    finished: finished,
    speed: value,
    device: device,
  );

  /// Absent, not null, for the optional fields.
  ///
  /// `progress.schema.json` types `segmenter_version` and `speed` as a string
  /// and a number with `additionalProperties: false`; it does not permit null.
  /// Writing `"speed": null` validated on the PC only because Pydantic is
  /// more forgiving than the schema it was written from, which is precisely
  /// the kind of quiet divergence the shared schemas exist to catch.
  Map<String, dynamic> toJson() => {
    'book_id': bookId,
    'chapter_id': chapterId,
    'sid': sid,
    'position_ms': positionMs,
    'updated_at': updatedAt.toUtc().toIso8601String(),
    if (segmenterVersion != null) 'segmenter_version': segmenterVersion,
    'finished': finished,
    if (speed != null) 'speed': speed,
    'device': device,
  };

  factory Progress.fromJson(Map<String, dynamic> j) => Progress(
    bookId: j['book_id'] as String,
    chapterId: j['chapter_id'] as String,
    sid: j['sid'] as String,
    positionMs: j['position_ms'] as int,
    updatedAt: DateTime.parse(j['updated_at'] as String),
    segmenterVersion: j['segmenter_version'] as String?,
    finished: j['finished'] as bool? ?? false,
    speed: (j['speed'] as num?)?.toDouble(),
    device: j['device'] as String? ?? 'phone',
  );

  factory Progress.fromRow(ProgressRow r) => Progress(
    bookId: r.bookId,
    chapterId: r.chapterId,
    sid: r.sid,
    positionMs: r.positionMs,
    updatedAt: r.updatedAt,
    segmenterVersion: r.segmenterVersion,
    finished: r.finished,
    speed: r.speed,
    device: r.device,
  );

  ProgressRowsCompanion toRow() => ProgressRowsCompanion.insert(
    bookId: bookId,
    chapterId: chapterId,
    sid: sid,
    positionMs: positionMs,
    // Stored as UTC so that a row written either side of a DST change still
    // compares correctly against one that arrived from the PC.
    updatedAt: updatedAt.toUtc(),
    segmenterVersion: Value(segmenterVersion),
    finished: Value(finished),
    device: Value(device),
    speed: Value(speed),
  );
}

class LibraryEntry {
  LibraryEntry({required this.book, this.progress});
  final UnpackedBook book;
  final Progress? progress;

  Manifest get manifest => book.manifest;

  int get totalMs => manifest.chapters.fold(0, (sum, c) => sum + c.durationMs);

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
  Library(this._root, this._db);

  final Directory _root;
  final AppDatabase _db;

  AppDatabase get db => _db;

  final _entries = <String, LibraryEntry>{};
  List<LibraryEntry> get entries => _entries.values.toList();

  static Future<Library> open() async {
    final support = await getApplicationSupportDirectory();
    final root = Directory('${support.path}/books');
    await root.create(recursive: true);
    final library = Library(
      root,
      openDatabase(File('${support.path}/booknarrator.sqlite')),
    );
    await library.migrateLegacyProgress(File('${support.path}/progress.json'));
    return library;
  }

  Map<String, Progress> _progress = {};

  /// Carry a pre-drift `progress.json` into the database, once.
  ///
  /// The file is renamed rather than deleted. It holds how far someone got
  /// through real books; if this import has a bug worth finding later, the
  /// evidence should still be on the phone.
  Future<void> migrateLegacyProgress(File legacy) async {
    if (!legacy.existsSync()) return;
    if ((await _db.allProgress()).isNotEmpty) return;

    Map<String, Progress> records;
    try {
      final raw = jsonDecode(await legacy.readAsString()) as Map;
      records = raw.map(
        (k, v) => MapEntry(
          k as String,
          Progress.fromJson((v as Map).cast<String, dynamic>()),
        ),
      );
    } catch (_) {
      // Unreadable — which is the failure mode that motivated the move. Leave
      // the file in place for inspection and start clean.
      return;
    }

    await _db.batch((b) {
      for (final p in records.values) {
        b.insert(_db.progressRows, p.toRow());
      }
    });
    await legacy.rename('${legacy.path}.migrated');
  }

  Future<void> load() async {
    _progress = {
      for (final row in await _db.allProgress())
        row.bookId: Progress.fromRow(row),
    };
    _entries.clear();
    for (final dir in _root.listSync().whereType<Directory>()) {
      final manifest = File('${dir.path}/manifest.json');
      if (!manifest.existsSync()) continue;
      try {
        final book = UnpackedBook(
          dir: dir,
          manifest: Manifest.fromJson(
            jsonDecode(await manifest.readAsString()) as Map<String, dynamic>,
          ),
        );
        _entries[book.manifest.bookId] = LibraryEntry(
          book: book,
          progress: _progress[book.manifest.bookId],
        );
      } catch (_) {
        // A half-copied package should not take the whole library down.
        continue;
      }
    }
    // Rows for books that are not here are KEPT. Sync adopts the PC's place in
    // a book before the package has finished downloading, so that when it
    // arrives it opens where you left off rather than at chapter one.
  }

  Future<void> saveProgress(Progress p) async {
    _progress[p.bookId] = p;
    final existing = _entries[p.bookId];
    if (existing != null) {
      _entries[p.bookId] = LibraryEntry(book: existing.book, progress: p);
    }
    await _db.upsertProgress(p.toRow());
  }

  /// Change one book's speed without touching its position.
  ///
  /// Returns false when the book has no row yet — there is nothing to attach
  /// the value to, because speed travels to the PC inside a progress record
  /// and borrows its timestamp. The caller keeps the speed in memory and it is
  /// written with the first real save.
  Future<bool> saveSpeed(String bookId, double? speed) async {
    final at = DateTime.now().toUtc();
    final changed = await _db.setSpeed(bookId, speed, at);
    if (!changed) return false;

    final was = _progress[bookId];
    if (was != null) {
      final now = Progress(
        bookId: was.bookId,
        chapterId: was.chapterId,
        sid: was.sid,
        positionMs: was.positionMs,
        updatedAt: at,
        segmenterVersion: was.segmenterVersion,
        finished: was.finished,
        speed: speed,
        device: was.device,
      );
      _progress[bookId] = now;
      final entry = _entries[bookId];
      if (entry != null) {
        _entries[bookId] = LibraryEntry(book: entry.book, progress: now);
      }
    }
    return true;
  }

  Progress? progressFor(String bookId) => _progress[bookId];

  /// Unpack a `.narr` the user copied onto the phone, then reload.
  ///
  /// Re-importing a book you already have replaces it, which is how you pick
  /// up a re-voiced package. Progress lives outside the package and is keyed
  /// by book_id, so your place survives the swap.
  Future<ImportResult> import(String sourcePath) async {
    final result = await importNarr(
      sourcePath: sourcePath,
      booksRoot: _root.path,
    );
    await load();
    return result;
  }

  /// Install the bundled sample so there is something to open before sync exists.
  Future<void> installSampleIfEmpty(String assetPath) async {
    if (_root.listSync().whereType<Directory>().any(
      (d) => File('${d.path}/manifest.json').existsSync(),
    )) {
      return;
    }
    final target = Directory('${_root.path}/sample');
    await target.create(recursive: true);
    final bytes = (await rootBundle.load(assetPath)).buffer.asUint8List();
    await UnpackedBook.open(bytes, target);
  }

  Future<void> close() => _db.close();
}
