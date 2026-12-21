/// The database, against a real SQLite in memory.
///
/// These are not tests of drift. They pin the two behaviours the move to
/// SQLite was made for — that one book's write cannot disturb another's, and
/// that a pre-drift `progress.json` is carried across rather than discarded —
/// plus the speed semantics that per-book speed depends on.
library;

import 'dart:convert';
import 'dart:io';

import 'package:book_narrator/core/db.dart';
import 'package:book_narrator/core/library.dart';
import 'package:drift/drift.dart' show Value;
import 'package:drift/native.dart';
import 'package:flutter_test/flutter_test.dart';

Progress _p(
  String bookId, {
  String chapter = 'ch_001',
  String sid = 's1',
  int positionMs = 0,
  DateTime? at,
  double? speed,
  bool finished = false,
}) => Progress(
  bookId: bookId,
  chapterId: chapter,
  sid: sid,
  positionMs: positionMs,
  updatedAt: at ?? DateTime.utc(2026, 1, 1),
  segmenterVersion: '1.0.0',
  finished: finished,
  speed: speed,
);

void main() {
  late AppDatabase db;

  setUp(() => db = AppDatabase(NativeDatabase.memory()));
  tearDown(() => db.close());

  group('progress rows', () {
    test('a write to one book leaves the others alone', () async {
      await db.upsertProgress(_p('a' * 64, positionMs: 1000).toRow());
      await db.upsertProgress(_p('b' * 64, positionMs: 2000).toRow());

      // The whole point of the table. The JSON file this replaced rewrote
      // every book's record on every save, so a truncated write lost them all.
      await db.upsertProgress(_p('a' * 64, positionMs: 9999).toRow());

      final rows = {for (final r in await db.allProgress()) r.bookId: r};
      expect(rows['a' * 64]!.positionMs, 9999);
      expect(rows['b' * 64]!.positionMs, 2000);
    });

    test('upsert replaces rather than duplicates', () async {
      await db.upsertProgress(_p('a' * 64, sid: 's1').toRow());
      await db.upsertProgress(_p('a' * 64, sid: 's7').toRow());

      final rows = await db.allProgress();
      expect(rows, hasLength(1));
      expect(rows.single.sid, 's7');
    });

    test('a round trip through the row keeps every field', () async {
      final original = _p(
        'c' * 64,
        chapter: 'ch_012',
        sid: 'fig_0003',
        positionMs: 6820,
        at: DateTime.utc(2026, 10, 26, 1, 14, 5),
        speed: 1.15,
        finished: true,
      );
      await db.upsertProgress(original.toRow());

      final back = Progress.fromRow((await db.allProgress()).single);
      expect(back.bookId, original.bookId);
      expect(back.chapterId, 'ch_012');
      expect(back.sid, 'fig_0003');
      expect(back.positionMs, 6820);
      expect(back.updatedAt.toUtc(), original.updatedAt);
      expect(back.segmenterVersion, '1.0.0');
      expect(back.finished, isTrue);
      expect(back.speed, 1.15);
      expect(back.device, 'phone');
    });
  });

  group('speed', () {
    test('setSpeed reports false when the book has no row', () async {
      // Nothing to hang the value on: speed borrows the progress record's
      // timestamp to reach the PC, so it cannot be stored on its own.
      expect(await db.setSpeed('d' * 64, 1.2, DateTime.utc(2026, 2, 2)), false);
      expect(await db.allProgress(), isEmpty);
    });

    test('setSpeed moves updated_at so the PC adopts it', () async {
      final written = DateTime.utc(2026, 1, 1);
      await db.upsertProgress(_p('e' * 64, at: written).toRow());

      final changed = DateTime.utc(2026, 3, 4, 5, 6, 7);
      expect(await db.setSpeed('e' * 64, 0.9, changed), true);

      final row = (await db.allProgress()).single;
      expect(row.speed, 0.9);
      expect(row.updatedAt.toUtc(), changed);
      // Position untouched: changing speed is not progress.
      expect(row.positionMs, 0);
    });

    test('null speed is storable and means "follow the default"', () async {
      await db.upsertProgress(_p('f' * 64, speed: 1.5).toRow());
      expect(await db.setSpeed('f' * 64, null, DateTime.utc(2026, 4, 4)), true);
      expect((await db.allProgress()).single.speed, isNull);
    });

    test('a row can be written with no speed at all', () async {
      await db.upsertProgress(
        ProgressRowsCompanion.insert(
          bookId: 'g' * 64,
          chapterId: 'ch_001',
          sid: 's1',
          positionMs: 0,
          updatedAt: DateTime.utc(2026, 1, 1),
          segmenterVersion: const Value('1.0.0'),
        ),
      );
      expect((await db.allProgress()).single.speed, isNull);
    });
  });

  group('migration from progress.json', () {
    late Directory tmp;

    setUp(() => tmp = Directory.systemTemp.createTempSync('bn_migrate'));
    tearDown(() => tmp.deleteSync(recursive: true));

    Library library() => Library(Directory('${tmp.path}/books'), db);

    File legacy(Map<String, dynamic> content) =>
        File('${tmp.path}/progress.json')
          ..writeAsStringSync(jsonEncode(content));

    test('every record is carried across and the file is kept', () async {
      final file = legacy({
        'a' * 64: _p('a' * 64, positionMs: 111).toJson(),
        'b' * 64: _p('b' * 64, positionMs: 222, finished: true).toJson(),
      });

      await library().migrateLegacyProgress(file);

      final rows = {for (final r in await db.allProgress()) r.bookId: r};
      expect(rows, hasLength(2));
      expect(rows['a' * 64]!.positionMs, 111);
      expect(rows['b' * 64]!.finished, isTrue);

      // Renamed, not deleted: it is the only record of where someone had got
      // to, and if this import is ever wrong the evidence should survive.
      expect(file.existsSync(), isFalse);
      expect(File('${file.path}.migrated').existsSync(), isTrue);
    });

    test('a database that already has rows is left alone', () async {
      await db.upsertProgress(_p('a' * 64, positionMs: 9000).toRow());
      final file = legacy({'a' * 64: _p('a' * 64, positionMs: 1).toJson()});

      await library().migrateLegacyProgress(file);

      expect((await db.allProgress()).single.positionMs, 9000);
      // Not renamed either — nothing was imported, so nothing is spent.
      expect(file.existsSync(), isTrue);
    });

    test('a truncated file leaves the database empty and the file in place',
        () async {
      // Exactly the corruption that motivated the move: the old code answered
      // this with `catch (_) { return {}; }` and silently reset every book.
      final file = File('${tmp.path}/progress.json')
        ..writeAsStringSync('{"aaa": {"book_id": "aaa", "positi');

      await library().migrateLegacyProgress(file);

      expect(await db.allProgress(), isEmpty);
      expect(file.existsSync(), isTrue);
      expect(File('${file.path}.migrated').existsSync(), isFalse);
    });

    test('nothing happens when there was never a legacy file', () async {
      await library().migrateLegacyProgress(File('${tmp.path}/nope.json'));
      expect(await db.allProgress(), isEmpty);
    });
  });

  group('the wire format', () {
    test('optional fields are absent, never null', () {
      // progress.schema.json types segmenter_version as a string and speed as
      // a number, with additionalProperties false. Neither permits null.
      final json = Progress(
        bookId: 'a' * 64,
        chapterId: 'ch_001',
        sid: 's1',
        positionMs: 0,
        updatedAt: DateTime.utc(2026, 1, 1),
      ).toJson();

      expect(json.containsKey('segmenter_version'), isFalse);
      expect(json.containsKey('speed'), isFalse);
      expect(json['device'], 'phone');
    });

    test('speed survives a JSON round trip', () {
      final json = _p('a' * 64, speed: 1.25).toJson();
      expect(json['speed'], 1.25);
      expect(Progress.fromJson(json).speed, 1.25);
    });

    test('a record from a PC that has never heard of speed reads as null', () {
      final json = _p('a' * 64).toJson()..remove('speed');
      expect(Progress.fromJson(json).speed, isNull);
    });
  });
}
