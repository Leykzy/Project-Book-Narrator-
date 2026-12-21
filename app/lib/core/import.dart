/// Getting a `.narr` off the phone's storage and into the library.
///
/// This is the first half of the Phase 3 goal — "copy a package to the phone
/// by USB; it plays with live highlight in the background". Until now the only
/// book in the app was one bundled into the APK, so there was no door into the
/// player at all.
///
/// Two things it is careful about:
///
/// * **Memory.** A package is audio, so it can be hundreds of megabytes.
///   Nothing here holds the whole archive: the zip directory is read from the
///   file, then each entry is streamed to disk one at a time. (Stage 5 learned
///   this the hard way on the PC side — see CONTEXT.md §7.)
/// * **The main isolate.** Unzipping a long book takes seconds, so it runs in
///   its own isolate and the UI keeps painting.
library;

import 'dart:convert';
import 'dart:io';
import 'dart:isolate';

import 'package:archive/archive_io.dart';
import 'package:path/path.dart' as p;

/// Why an import did not happen, in words worth showing someone.
class ImportException implements Exception {
  ImportException(this.message);
  final String message;
  @override
  String toString() => message;
}

class ImportResult {
  ImportResult({
    required this.bookId,
    required this.title,
    required this.replaced,
  });

  final String bookId;
  final String title;

  /// True when this book_id was already on the phone. Re-importing is the
  /// normal way to pick up a re-voiced book, and because progress lives
  /// outside the package your place survives it.
  final bool replaced;
}

/// Unpack [sourcePath] into `<booksRoot>/<book_id>`.
///
/// Runs the work in a separate isolate; only strings cross the boundary.
Future<ImportResult> importNarr({
  required String sourcePath,
  required String booksRoot,
}) async {
  final source = File(sourcePath);
  if (!source.existsSync()) {
    throw ImportException('That file is no longer there.');
  }

  final existingIds = Directory(
    booksRoot,
  ).listSync().whereType<Directory>().map((d) => p.basename(d.path)).toSet();

  final bookId = await Isolate.run(
    () => _extract(sourcePath: sourcePath, booksRoot: booksRoot),
  );

  final manifest =
      jsonDecode(
            await File(
              p.join(booksRoot, bookId, 'manifest.json'),
            ).readAsString(),
          )
          as Map<String, dynamic>;

  return ImportResult(
    bookId: bookId,
    title: (manifest['title'] as String?) ?? 'Untitled',
    replaced: existingIds.contains(bookId),
  );
}

/// The isolate body. Returns the book_id it unpacked.
String _extract({required String sourcePath, required String booksRoot}) {
  final input = InputFileStream(sourcePath);
  try {
    final Archive archive;
    try {
      // Reads the zip's central directory, not its contents.
      archive = ZipDecoder().decodeStream(input);
    } catch (_) {
      throw ImportException('That file is not a .narr package.');
    }

    final manifestEntry = archive.files.where((f) => f.name == 'manifest.json');
    if (manifestEntry.isEmpty) {
      throw ImportException(
        'That package has no manifest.json, so it is not a book.',
      );
    }

    final Map<String, dynamic> manifest;
    try {
      manifest =
          jsonDecode(utf8.decode(manifestEntry.first.readBytes()!))
              as Map<String, dynamic>;
    } catch (_) {
      throw ImportException('The package manifest could not be read.');
    }

    final bookId = manifest['book_id'] as String?;
    if (bookId == null || bookId.isEmpty) {
      throw ImportException('The package manifest has no book_id.');
    }

    // Unpack beside the real folder and swap at the end, so an import that
    // dies halfway cannot leave a half-written book that the library would
    // then try to open.
    final target = Directory(p.join(booksRoot, bookId));
    final staging = Directory(p.join(booksRoot, '.importing-$bookId'));
    if (staging.existsSync()) staging.deleteSync(recursive: true);
    staging.createSync(recursive: true);

    try {
      for (final entry in archive.files) {
        if (!entry.isFile) continue;
        final safe = _safeJoin(staging.path, entry.name);
        if (safe == null) continue; // refuses to escape the staging folder
        final out = File(safe);
        out.parent.createSync(recursive: true);
        final sink = OutputFileStream(safe);
        try {
          entry.writeContent(sink);
        } finally {
          sink.closeSync();
        }
      }

      if (!File(p.join(staging.path, 'manifest.json')).existsSync()) {
        throw ImportException('The package unpacked without a manifest.');
      }

      if (target.existsSync()) target.deleteSync(recursive: true);
      staging.renameSync(target.path);
    } catch (e) {
      if (staging.existsSync()) staging.deleteSync(recursive: true);
      rethrow;
    }

    return bookId;
  } finally {
    input.closeSync();
  }
}

/// Join that refuses to climb out of [root].
///
/// Zip entries carry whatever path the writer put in them, and `../../` in a
/// name would otherwise write anywhere the app can reach. Our own packages are
/// fine; a file picked off the device is not automatically our own.
String? _safeJoin(String root, String name) {
  final normalised = p.normalize(p.join(root, name));
  if (!p.isWithin(root, normalised)) return null;
  return normalised;
}
