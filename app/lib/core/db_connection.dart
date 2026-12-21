/// Opening the database, kept apart from the schema.
///
/// `db.dart` is pure drift and imports nothing platform-specific, so the
/// generator and the unit tests can use it without pulling in path_provider or
/// sqlite3_flutter_libs. This file is the part that needs a real device.
library;

import 'dart:io';

import 'package:drift/native.dart';

import 'db.dart';

/// Open the database at [file].
///
/// `createInBackground` puts sqlite on its own isolate. That is not a
/// micro-optimisation here: playback writes a row every five seconds for
/// hours, and a synchronous write on the UI isolate is a jank source that
/// would land exactly while a sentence is being highlighted.
AppDatabase openDatabase(File file) =>
    AppDatabase(NativeDatabase.createInBackground(file));
