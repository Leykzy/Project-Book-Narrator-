/// The phone's own database.
///
/// This replaces a single `progress.json` that was rewritten in full every
/// five seconds. That was not merely untidy: the write was
/// `writeAsString(jsonEncode(everything))`, so losing power during one of
/// them truncated the file and took your place in EVERY book with it. The
/// recovery path was `catch (_) { return {}; }` — a silent reset of the whole
/// library's progress. One row per book, written on its own, cannot do that.
///
/// What is NOT here is just as deliberate. The books themselves stay a
/// directory of unpacked packages, and `manifest.json` inside each one stays
/// the only description of a book. A `books` table would be a second source
/// of truth that could disagree with the package it describes — the exact
/// drift `shared/schemas/` exists to prevent, and the same reasoning the
/// engine's own [SyncStore] follows on the PC side.
///
/// So the database holds state ABOUT books, keyed by `book_id`, and nothing
/// that could contradict a manifest.
library;

import 'package:drift/drift.dart';

part 'db.g.dart';

/// Mirrors `shared/schemas/progress.schema.json`, one row per book.
///
/// Column names are the schema's snake_case, not Dart's camelCase, so that
/// reading the table in `sqlite3` looks like reading the contract. `speed` is
/// the one addition, and it is in the schema too — see the note there about
/// why a preference rides along inside a progress record.
@DataClassName('ProgressRow')
class ProgressRows extends Table {
  @override
  String get tableName => 'progress';

  TextColumn get bookId => text().named('book_id')();
  TextColumn get chapterId => text().named('chapter_id')();
  TextColumn get sid => text()();
  IntColumn get positionMs => integer().named('position_ms')();
  DateTimeColumn get updatedAt => dateTime().named('updated_at')();

  /// Copied from the manifest when the row was written. If the book has since
  /// been re-segmented the sids have moved, so [sid] can no longer be trusted
  /// and playback resumes from [positionMs] instead.
  TextColumn get segmenterVersion =>
      text().named('segmenter_version').nullable()();

  BoolColumn get finished => boolean().withDefault(const Constant(false))();

  /// Which device last wrote this. Display and debugging only; conflicts
  /// resolve purely on [updatedAt].
  TextColumn get device => text().withDefault(const Constant('phone'))();

  /// Per-book playback speed, or null to use the global default.
  ///
  /// Null genuinely means "not set" rather than 1.0: a book you have never
  /// adjusted should follow the default you chose in Settings, and start
  /// following a new one if you change your mind.
  RealColumn get speed => real().nullable()();

  @override
  Set<Column<Object>> get primaryKey => {bookId};
}

@DriftDatabase(tables: [ProgressRows])
class AppDatabase extends _$AppDatabase {
  AppDatabase(super.e);

  /// Version 1. The migration that matters is not between schema versions but
  /// out of the old JSON file, and that lives in [Library.open] because it is
  /// a one-off data import rather than a shape change.
  @override
  int get schemaVersion => 1;

  Future<List<ProgressRow>> allProgress() => select(progressRows).get();

  Future<ProgressRow?> progressFor(String bookId) =>
      (select(progressRows)..where((r) => r.bookId.equals(bookId)))
          .getSingleOrNull();

  /// Write one book's row, leaving every other book's alone.
  Future<void> upsertProgress(ProgressRowsCompanion row) =>
      into(progressRows).insertOnConflictUpdate(row);

  /// Set a book's speed without disturbing its position.
  ///
  /// Returns false when the book has no row yet, which the caller handles by
  /// writing a full row instead — speed cannot be stored on its own, because
  /// it has no timestamp of its own and relies on the record's [updatedAt] to
  /// be carried across to the PC.
  Future<bool> setSpeed(String bookId, double? speed, DateTime at) async {
    final changed =
        await (update(progressRows)..where((r) => r.bookId.equals(bookId)))
            .write(
              ProgressRowsCompanion(
                speed: Value(speed),
                updatedAt: Value(at),
              ),
            );
    return changed > 0;
  }
}
