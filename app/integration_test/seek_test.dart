/// Does Ogg Opus seek accurately on ExoPlayer?
///
/// This is the open question from Phase 1. The engine's timings are exact -
/// measured against the encoded audio - but they are only useful if the player
/// can land where it is told. If it cannot, Stage 5 has to re-encode every book
/// to M4A, where MP4's sample table makes seeking an index lookup rather than a
/// search through the stream.
///
/// Runs on a real device:  flutter test integration_test/seek_test.dart
library;

import 'dart:convert';
import 'dart:io';

import 'package:archive/archive.dart';
import 'package:book_narrator/narr.dart';
import 'package:flutter/services.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:integration_test/integration_test.dart';
import 'package:just_audio/just_audio.dart';
import 'package:path_provider/path_provider.dart';

const _asset =
    'assets/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.narr';

void main() {
  IntegrationTestWidgetsFlutterBinding.ensureInitialized();

  late UnpackedBook book;
  late TimingIndex timings;
  late AudioPlayer player;

  setUpAll(() async {
    final support = await getApplicationSupportDirectory();
    final dir = Directory('${support.path}/seektest');
    if (dir.existsSync()) dir.deleteSync(recursive: true);
    await dir.create(recursive: true);

    final bytes = (await rootBundle.load(_asset)).buffer.asUint8List();
    for (final e in ZipDecoder().decodeBytes(bytes)) {
      if (!e.isFile) continue;
      final f = File('${dir.path}/${e.name}');
      await f.parent.create(recursive: true);
      await f.writeAsBytes(e.content as List<int>);
    }
    book = UnpackedBook(
      dir: dir,
      manifest: Manifest.fromJson(
        jsonDecode(await File('${dir.path}/manifest.json').readAsString())
            as Map<String, dynamic>,
      ),
    );
    timings = await book.timings('ch_001');
    player = AudioPlayer();
    await player.setFilePath(book.audioFile('ch_001').path);
  });

  tearDownAll(() => player.dispose());

  test('the package carries timings at all', () {
    expect(timings.entries.length, greaterThan(50));
  });

  test('timings never overlap, so binary search is valid', () {
    for (var i = 1; i < timings.entries.length; i++) {
      expect(
        timings.entries[i].startMs,
        greaterThanOrEqualTo(timings.entries[i - 1].endMs),
        reason: '${timings.entries[i].sid} overlaps its predecessor',
      );
    }
  });

  test('seeking lands close enough that the highlight stays honest', () async {
    // Spread the probes through the file: seek error tends to grow with distance
    // from the start, because an Ogg seek searches rather than indexes.
    final probes = <Timing>[];
    for (
      var i = 2;
      i < timings.entries.length;
      i += (timings.entries.length ~/ 12).clamp(1, 999)
    ) {
      probes.add(timings.entries[i]);
    }

    final errors = <int>[];
    for (final t in probes) {
      final target = (t.startMs - seekLeadMs).clamp(0, 1 << 30);
      await player.seek(Duration(milliseconds: target));
      // Let the player settle; position is reported asynchronously.
      await Future<void>.delayed(const Duration(milliseconds: 350));
      final landed = player.position.inMilliseconds;
      errors.add(landed - target);
      // ignore: avoid_print
      print(
        'SEEK ${t.sid.padRight(6)} target=${target}ms landed=${landed}ms '
        'error=${landed - target}ms',
      );
    }

    final worst = errors.map((e) => e.abs()).reduce((a, b) => a > b ? a : b);
    final mean =
        errors.map((e) => e.abs()).reduce((a, b) => a + b) / errors.length;
    // ignore: avoid_print
    print(
      'SEEK SUMMARY n=${errors.length} mean=${mean.toStringAsFixed(1)}ms '
      'worst=${worst}ms lead=${seekLeadMs}ms',
    );

    // The gap is 150ms and we aim 120ms early, so anything inside ~150ms of the
    // request still lands in silence rather than clipping the next sentence.
    expect(
      worst,
      lessThan(400),
      reason: 'seek error this large would clip words; M4A may be needed',
    );
  });

  test(
    'after seeking, the highlight resolves to the intended sentence',
    () async {
      // What actually matters: not the raw millisecond error, but whether the
      // sentence we highlight after landing is the one the user tapped.
      var correct = 0, total = 0;
      for (var i = 5; i < timings.entries.length; i += 17) {
        final t = timings.entries[i];
        final target = (t.startMs - seekLeadMs).clamp(0, 1 << 30);
        await player.seek(Duration(milliseconds: target));
        await Future<void>.delayed(const Duration(milliseconds: 350));
        // The app highlights by resolving the ACTUAL position, not the requested
        // one - so a missed seek still shows the truth.
        final resolved = timings.nearestAtOrBefore(
          player.position.inMilliseconds,
        );
        total++;
        if (resolved?.sid == t.sid ||
            resolved?.sid == timings.entries[i - 1].sid) {
          correct++;
        } else {
          // ignore: avoid_print
          print('HIGHLIGHT wanted=${t.sid} got=${resolved?.sid}');
        }
      }
      // ignore: avoid_print
      print(
        'HIGHLIGHT SUMMARY $correct/$total landed on the intended sentence '
        'or the gap before it',
      );
      expect(correct, total);
    },
  );
}
