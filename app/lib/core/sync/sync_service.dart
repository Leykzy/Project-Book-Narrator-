/// One sync session, owned by the shell and observed by the Sync screen.
///
/// This is the piece that makes Phase 4's goal true — "add a book on the PC;
/// it appears on the phone over Wi-Fi with progress synced". It does three
/// things in order, and reports what it is doing while it does them:
///
///   1. pull every progress record and reconcile, newest wins
///   2. push anything the phone is ahead on
///   3. download books that are new or whose package_version went up
///
/// Progress first, deliberately: a download of a long book takes minutes, and
/// your place in a book you are reading right now matters more than a package
/// you have not opened yet.
library;

import 'dart:async';
import 'dart:io';

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:path_provider/path_provider.dart';
import 'package:shared_preferences/shared_preferences.dart';

import '../library.dart';
import 'sync_api.dart';

enum SyncPhase { idle, progress, downloading, done, failed }

class DownloadProgress {
  DownloadProgress({
    required this.title,
    required this.received,
    required this.total,
  });

  final String title;
  final int received;

  /// -1 when the server did not say, which happens on a resumed request.
  final int total;

  double? get fraction =>
      total <= 0 ? null : (received / total).clamp(0.0, 1.0);
}

/// A book on its way to the PC.
class UploadProgress {
  UploadProgress({
    required this.title,
    required this.sent,
    required this.total,
  });

  final String title;
  final int sent;
  final int total;

  double? get fraction => total <= 0 ? null : (sent / total).clamp(0.0, 1.0);
}

class SyncService extends ChangeNotifier {
  SyncService(this._library);

  final Library _library;

  static const _kBaseUrl = 'sync_base_url';
  static const _kToken = 'sync_token';
  static const _kServerName = 'sync_server_name';
  static const _kLastSync = 'sync_last_at';

  /// The books this phone has sent to the PC, so their progress can still be
  /// followed after the app is closed and reopened. Only the ids are kept —
  /// the PC is the authority on what is happening to them.
  static const _kSent = 'sync_sent_book_ids';

  String? _baseUrl;
  String? _token;
  String? _serverName;
  DateTime? _lastSync;

  String? get baseUrl => _baseUrl;
  String? get serverName => _serverName;
  DateTime? get lastSync => _lastSync;
  bool get isPaired => _token != null && _baseUrl != null;

  SyncPhase _phase = SyncPhase.idle;
  SyncPhase get phase => _phase;

  String? _error;
  String? get error => _error;

  String? _summary;

  /// What the last sync actually did, in a sentence.
  String? get summary => _summary;

  DownloadProgress? _download;
  DownloadProgress? get download => _download;

  UploadProgress? _upload;
  UploadProgress? get upload => _upload;

  List<String> _sentIds = const [];

  /// What the PC is doing with the books this phone sent it.
  List<BookStatus> _onPc = const [];
  List<BookStatus> get onPc => _onPc;

  CancelToken? _cancel;
  bool get isRunning =>
      _phase == SyncPhase.progress || _phase == SyncPhase.downloading;

  Future<void> load() async {
    final p = await SharedPreferences.getInstance();
    _baseUrl = p.getString(_kBaseUrl);
    _token = p.getString(_kToken);
    _serverName = p.getString(_kServerName);
    _sentIds = p.getStringList(_kSent) ?? const [];
    final at = p.getInt(_kLastSync);
    _lastSync = at == null ? null : DateTime.fromMillisecondsSinceEpoch(at);
    notifyListeners();
  }

  // ---- send to PC --------------------------------------------------------

  /// Hand a raw EPUB or PDF to the PC to be processed.
  ///
  /// The phone cannot make a book — Kokoro and PaddleOCR live on the PC — so
  /// this is how a book found on the phone gets into the library at all.
  /// Returns the PC's `book_id`, which is the file's SHA-256 and is therefore
  /// stable across retries.
  Future<SentBook> sendBook(File file) async {
    if (!isPaired) throw SyncException('Pair with your PC first.');

    final name = file.uri.pathSegments.last;
    _upload = UploadProgress(title: name, sent: 0, total: file.lengthSync());
    _error = null;
    notifyListeners();

    try {
      final sent = await api.sendBook(
        file,
        onProgress: (s, t) {
          _upload = UploadProgress(title: name, sent: s, total: t);
          notifyListeners();
        },
      );
      await _remember(sent.bookId);
      await refreshSent();
      return sent;
    } finally {
      _upload = null;
      notifyListeners();
    }
  }

  Future<void> _remember(String bookId) async {
    if (_sentIds.contains(bookId)) return;
    _sentIds = [..._sentIds, bookId];
    (await SharedPreferences.getInstance()).setStringList(_kSent, _sentIds);
  }

  Future<void> _forget(Iterable<String> bookIds) async {
    if (bookIds.isEmpty) return;
    _sentIds = [..._sentIds.where((id) => !bookIds.contains(id))];
    (await SharedPreferences.getInstance()).setStringList(_kSent, _sentIds);
  }

  /// Ask the PC how the books this phone sent are getting on.
  ///
  /// Books the PC has never heard of are dropped from the list: the queue may
  /// have been cleared, and a row that can never change is worse than no row.
  Future<void> refreshSent() async {
    if (!isPaired || _sentIds.isEmpty) {
      if (_onPc.isNotEmpty) {
        _onPc = const [];
        notifyListeners();
      }
      return;
    }

    final client = api;
    final found = <BookStatus>[];
    final gone = <String>[];
    for (final id in _sentIds) {
      try {
        final status = await client.statusOf(id);
        if (status == null) {
          gone.add(id);
        } else {
          found.add(status);
        }
      } on SyncException {
        // Unreachable PC is not evidence that a book is gone; keep it and
        // show whatever was known last time.
        return;
      }
    }
    await _forget(gone);
    _onPc = found;
    notifyListeners();
  }

  /// Stop following a book — for one that is finished, or that failed and is
  /// not going to be retried.
  Future<void> stopFollowing(String bookId) async {
    await _forget([bookId]);
    _onPc = [..._onPc.where((b) => b.bookId != bookId)];
    notifyListeners();
  }

  SyncApi get api => SyncApi(baseUrl: _baseUrl ?? '', token: _token);

  /// Pair with a server and remember it. Throws [SyncException] on a bad code.
  Future<void> pair({
    required String baseUrl,
    required String code,
    required String deviceName,
    String? serverName,
  }) async {
    final token = await SyncApi(
      baseUrl: baseUrl,
    ).pair(code: code, deviceName: deviceName);

    final p = await SharedPreferences.getInstance();
    await p.setString(_kBaseUrl, baseUrl);
    await p.setString(_kToken, token);
    if (serverName != null) await p.setString(_kServerName, serverName);

    _baseUrl = baseUrl;
    _token = token;
    _serverName = serverName;
    _error = null;
    notifyListeners();
  }

  Future<void> forget() async {
    final p = await SharedPreferences.getInstance();
    await p.remove(_kBaseUrl);
    await p.remove(_kToken);
    await p.remove(_kServerName);
    _baseUrl = null;
    _token = null;
    _serverName = null;
    _summary = null;
    _phase = SyncPhase.idle;
    notifyListeners();
  }

  void cancel() => _cancel?.cancel('cancelled');

  Future<void> syncNow() async {
    if (isRunning || !isPaired) return;
    _error = null;
    _summary = null;
    _cancel = CancelToken();
    _phase = SyncPhase.progress;
    notifyListeners();

    var adopted = 0;
    var pushed = 0;
    var downloaded = 0;

    try {
      final client = api;
      (adopted, pushed) = await _reconcileProgress(client);

      // Before the downloads: a book this phone sent may have finished on the
      // PC since last time, and knowing that is what turns the next step from
      // "nothing new" into fetching it.
      await refreshSent();

      _phase = SyncPhase.downloading;
      notifyListeners();
      downloaded = await _downloadNewBooks(client);

      _lastSync = DateTime.now();
      (await SharedPreferences.getInstance()).setInt(
        _kLastSync,
        _lastSync!.millisecondsSinceEpoch,
      );
      _phase = SyncPhase.done;
      _summary = _describe(
        adopted: adopted,
        pushed: pushed,
        downloaded: downloaded,
      );
    } on SyncException catch (e) {
      _phase = SyncPhase.failed;
      _error = e.message;
    } catch (e) {
      _phase = SyncPhase.failed;
      _error = 'Sync failed: $e';
    } finally {
      _download = null;
      _cancel = null;
      notifyListeners();
    }
  }

  String _describe({
    required int adopted,
    required int pushed,
    required int downloaded,
  }) {
    final parts = <String>[
      if (downloaded > 0) '$downloaded book${downloaded == 1 ? '' : 's'} added',
      if (adopted > 0) '$adopted place${adopted == 1 ? '' : 's'} updated',
      if (pushed > 0) '$pushed sent to the PC',
    ];
    return parts.isEmpty ? 'Already up to date' : parts.join(' · ');
  }

  /// Newest wins, in both directions, as progress.schema.json intends.
  Future<(int adopted, int pushed)> _reconcileProgress(SyncApi client) async {
    final remote = <String, Progress>{};
    for (final raw in await client.allProgress()) {
      try {
        remote[raw['book_id'] as String] = Progress.fromJson(raw);
      } catch (_) {
        // One malformed record must not stop the sync.
      }
    }

    var adopted = 0;
    var pushed = 0;

    for (final entry in _library.entries) {
      final id = entry.manifest.bookId;
      final mine = entry.progress;
      final theirs = remote[id];

      if (theirs != null &&
          (mine == null || theirs.updatedAt.isAfter(mine.updatedAt))) {
        await _library.saveProgress(theirs);
        adopted++;
      } else if (mine != null &&
          (theirs == null || mine.updatedAt.isAfter(theirs.updatedAt))) {
        final result = await client.putProgress(id, mine.toJson());
        if (result.accepted) {
          pushed++;
        } else {
          // The PC moved while we were deciding. Its copy wins.
          await _library.saveProgress(Progress.fromJson(result.progress));
          adopted++;
        }
      }
    }

    // A book read on the PC that the phone does not have yet still has its
    // place waiting: adopting it now means the download arrives already in
    // the right spot.
    final known = {for (final e in _library.entries) e.manifest.bookId};
    for (final entry in remote.entries) {
      if (!known.contains(entry.key)) {
        await _library.saveProgress(entry.value);
      }
    }

    return (adopted, pushed);
  }

  Future<int> _downloadNewBooks(SyncApi client) async {
    final remote = await client.books();
    final local = {
      for (final e in _library.entries)
        e.manifest.bookId: e.manifest.packageVersion,
    };

    final wanted = remote.where((b) {
      final have = local[b.bookId];
      // New, or the PC re-packaged it (re-voiced, more chapters synthesised).
      return have == null || b.packageVersion > have;
    }).toList();

    if (wanted.isEmpty) return 0;

    final staging = Directory(
      '${(await getApplicationSupportDirectory()).path}/incoming',
    );
    await staging.create(recursive: true);

    var done = 0;
    for (final book in wanted) {
      final target = File('${staging.path}/${book.bookId}.narr');
      _download = DownloadProgress(
        title: book.title,
        received: 0,
        total: book.sizeBytes,
      );
      notifyListeners();

      await client.downloadPackage(
        book.bookId,
        target,
        cancelToken: _cancel,
        onProgress: (received, total) {
          _download = DownloadProgress(
            title: book.title,
            received: received,
            total: total > 0 ? total : book.sizeBytes,
          );
          notifyListeners();
        },
      );

      await _library.import(target.path);
      // Only once it is safely unpacked. A partial file left behind is what
      // makes the next attempt a resume rather than a restart.
      if (target.existsSync()) target.deleteSync();
      done++;
    }
    return done;
  }

  @override
  void dispose() {
    _cancel?.cancel('disposed');
    super.dispose();
  }
}
