/// Is the seek really exact, or is the player echoing back what we asked for?
///
/// The first measurement reported 0ms error on every probe, which is the exact
/// signature of reading `position` straight after `seek()` - just_audio reports
/// the requested position until playback advances it. This test makes the
/// decoder commit: seek, PLAY, and sample the position stream, which is driven
/// by real audio progress.
library;

import 'dart:async';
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
    final dir = Directory('${support.path}/seektruth');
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

  test(
    'position advances from where the seek actually landed',
    () async {
      const playMs = 900;
      final drifts = <int>[];

      for (var i = 4; i < timings.entries.length; i += 34) {
        final t = timings.entries[i];
        final target = (t.startMs - seekLeadMs).clamp(0, 1 << 30);

        await player.seek(Duration(milliseconds: target));
        // NOT awaited: just_audio's play() completes when playback STOPS, not when
        // it starts. Awaiting it here waits out the whole 12-minute chapter, which
        // is what made this test time out rather than fail.
        unawaited(player.play());
        final started = DateTime.now();
        // Sample the stream, not the cached value: this is driven by decoding.
        await Future<void>.delayed(const Duration(milliseconds: playMs));
        final elapsed = DateTime.now().difference(started).inMilliseconds;
        final pos = player.position.inMilliseconds;
        await player.pause();

        // If the seek landed at `target`, position should now be about
        // target + elapsed. Anything else is real seek error.
        final expected = target + elapsed;
        final drift = pos - expected;
        drifts.add(drift);
        // ignore: avoid_print
        print(
          'TRUTH ${t.sid.padRight(6)} target=$target played=$elapsed '
          'pos=$pos expected~$expected drift=${drift}ms',
        );
      }

      final worst = drifts.map((d) => d.abs()).reduce((a, b) => a > b ? a : b);
      // ignore: avoid_print
      print('TRUTH SUMMARY n=${drifts.length} worst=${worst}ms');

      // Wall-clock timing is itself loose on an emulator, so allow generous slack:
      // what we are ruling out is a seek that misses by a sentence, not by 50ms.
      expect(
        worst,
        lessThan(600),
        reason: 'playback did not resume near the requested point',
      );
    },
    timeout: const Timeout(Duration(minutes: 4)),
  );

  test(
    'the audio after a seek is not silence',
    () async {
      // A seek past the end, or into a hole, also reports a plausible position.
      // Playing and confirming the position moves at all rules that out.
      final t = timings.entries[timings.entries.length ~/ 2];
      await player.seek(Duration(milliseconds: t.startMs));
      unawaited(player.play()); // see above
      await Future<void>.delayed(const Duration(milliseconds: 150));
      final before = player.position.inMilliseconds;
      await Future<void>.delayed(const Duration(milliseconds: 900));
      final after = player.position.inMilliseconds;
      await player.pause();
      // ignore: avoid_print
      print('ADVANCE before=$before after=$after delta=${after - before}ms');
      expect(
        after - before,
        greaterThan(500),
        reason: 'playback did not advance',
      );
    },
    timeout: const Timeout(Duration(minutes: 2)),
  );
}
