/// Starts the engine, so nobody has to open a terminal.
///
/// The engine is a Python stack that lives in the repository; this app is
/// installed somewhere else entirely. Three ways of finding it, in order:
///
/// 1. `%LOCALAPPDATA%\Book Narrator\engine.json`, which the engine writes
///    every time it starts.
/// 2. Walking up from this executable, which finds it in a development build.
/// 3. Asking — see [remember].
///
/// The engine is started through `book_narrator_engine.service`, which runs
/// it hidden and belonging to nobody. Closing this window never stops a book.
library;

import 'dart:convert';
import 'dart:io';

import 'package:path/path.dart' as p;

class EngineLauncher {
  EngineLauncher({String? notePath, String? executable})
    : _notePath = notePath ?? _defaultNote(),
      _executable = executable ?? Platform.resolvedExecutable;

  final String _notePath;
  final String _executable;

  static String _defaultNote() {
    final local = Platform.environment['LOCALAPPDATA'];
    final home = Platform.environment['HOME'] ?? '.';
    return p.join(
      local ?? p.join(home, '.local', 'share'),
      'Book Narrator',
      'engine.json',
    );
  }

  /// pythonw, not python: a console program started from a window opens a
  /// console of its own.
  static String pythonIn(String root) => Platform.isWindows
      ? p.join(root, 'engine', '.venv', 'Scripts', 'pythonw.exe')
      : p.join(root, 'engine', '.venv', 'bin', 'python');

  static bool isEngineFolder(String root) =>
      File(pythonIn(root)).existsSync() &&
      Directory(p.join(root, 'engine', 'book_narrator_engine')).existsSync();

  /// The folder holding the engine, or null if it has to be asked for.
  String? locate() {
    try {
      final note = jsonDecode(File(_notePath).readAsStringSync());
      if (note case {'root': final String root} when isEngineFolder(root)) {
        return root;
      }
    } catch (_) {
      // Missing, unreadable or damaged: fall through and look.
    }
    var dir = p.dirname(_executable);
    while (true) {
      if (isEngineFolder(dir)) return dir;
      final up = p.dirname(dir);
      if (up == dir) return null;
      dir = up;
    }
  }

  /// Keep a folder someone chose. False if the engine is not in it.
  bool remember(String root) {
    if (!isEngineFolder(root)) return false;
    File(_notePath)
      ..parent.createSync(recursive: true)
      ..writeAsStringSync(jsonEncode({'root': root}));
    return true;
  }

  /// Launch it and return at once. Throws [ProcessException] if it cannot.
  Future<void> launch(String root) async {
    final done = await Process.run(
      pythonIn(root),
      ['-m', 'book_narrator_engine.service'],
      workingDirectory: root,
      environment: {'PYTHONUTF8': '1'},
    );
    if (done.exitCode != 0) {
      throw ProcessException(
        pythonIn(root),
        const ['-m', 'book_narrator_engine.service'],
        '${done.stderr}'.trim(),
        done.exitCode,
      );
    }
  }

  static String logIn(String root) => p.join(root, 'work', 'engine.log');
}
