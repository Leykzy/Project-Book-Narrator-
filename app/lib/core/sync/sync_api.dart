/// The phone's half of README §7.1 — the only API it is allowed to call.
///
/// The engine's own API stays on the PC's localhost; this talks to the LAN
/// sync server on 8766 and nothing else.
library;

import 'dart:io';

import 'package:dio/dio.dart';

class SyncException implements Exception {
  SyncException(this.message);
  final String message;
  @override
  String toString() => message;
}

/// One book as the PC describes it. Not the same thing as a local book: this
/// is what is available, which may be newer than what is on the phone.
class RemoteBook {
  RemoteBook({
    required this.bookId,
    required this.title,
    required this.author,
    required this.packageVersion,
    required this.chapters,
    required this.chaptersWithAudio,
    required this.sizeBytes,
  });

  final String bookId;
  final String title;
  final String? author;
  final int packageVersion;
  final int chapters;
  final int chaptersWithAudio;
  final int sizeBytes;

  factory RemoteBook.fromJson(Map<String, dynamic> j) => RemoteBook(
    bookId: j['book_id'] as String,
    title: j['title'] as String? ?? 'Untitled',
    author: j['author'] as String?,
    packageVersion: j['package_version'] as int? ?? 1,
    chapters: j['chapters'] as int? ?? 0,
    chaptersWithAudio: j['chapters_with_audio'] as int? ?? 0,
    sizeBytes: j['size_bytes'] as int? ?? 0,
  );
}

/// The PC's answer to "here is a book, please process it".
class SentBook {
  SentBook({
    required this.bookId,
    required this.duplicate,
    required this.title,
    required this.status,
  });

  final String bookId;

  /// The PC already had this exact file — finished or still in the queue.
  /// Not an error: it is what makes re-sending after a dropped connection
  /// cost nothing.
  final bool duplicate;
  final String title;
  final String status;

  factory SentBook.fromJson(Map<String, dynamic> j) => SentBook(
    bookId: j['book_id'] as String,
    duplicate: j['duplicate'] as bool? ?? false,
    title: j['title'] as String? ?? 'Untitled',
    status: j['status'] as String? ?? 'queued',
  );
}

/// Where a book the phone sent has got to on the PC.
class BookStatus {
  BookStatus({
    required this.bookId,
    required this.status,
    required this.title,
    this.stageNumber,
    this.stageLabel,
    this.stageDetail,
    this.doneUnits,
    this.totalUnits,
    this.error,
  });

  final String bookId;

  /// `queued`, `running`, `pausing`, `paused`, `done`, `failed`, or `ready`
  /// once a finished package exists for it.
  final String status;
  final String title;
  final int? stageNumber;
  final String? stageLabel;
  final String? stageDetail;
  final int? doneUnits;
  final int? totalUnits;
  final String? error;

  bool get isReady => status == 'ready';
  bool get isFailed => status == 'failed';
  bool get isFinished => isReady || isFailed;

  /// How far through the current stage, or null when the stage has not said.
  double? get fraction {
    final done = doneUnits, total = totalUnits;
    if (done == null || total == null || total <= 0) return null;
    return (done / total).clamp(0.0, 1.0);
  }

  factory BookStatus.fromJson(Map<String, dynamic> j) => BookStatus(
    bookId: j['book_id'] as String,
    status: j['status'] as String? ?? 'queued',
    title: j['title'] as String? ?? 'Untitled',
    stageNumber: j['stage_number'] as int?,
    stageLabel: j['stage_label'] as String?,
    stageDetail: j['stage_detail'] as String?,
    doneUnits: j['done_units'] as int?,
    totalUnits: j['total_units'] as int?,
    error: j['error'] as String?,
  );
}

class ServerInfo {
  ServerInfo({required this.name, required this.version, required this.books});
  final String name;
  final String version;
  final int books;

  factory ServerInfo.fromJson(Map<String, dynamic> j) => ServerInfo(
    name: j['name'] as String? ?? 'Book Narrator',
    version: j['version'] as String? ?? '?',
    books: j['books'] as int? ?? 0,
  );
}

class SyncApi {
  SyncApi({required this.baseUrl, this.token, Dio? dio})
    : _dio =
          dio ??
          Dio(
            BaseOptions(
              // Generous, because a 9 MB package over a tired home router is
              // not a failure. The connect timeout is short because an
              // unreachable PC should be reported quickly, not waited out.
              connectTimeout: const Duration(seconds: 4),
              receiveTimeout: const Duration(minutes: 10),
              sendTimeout: const Duration(minutes: 10),
            ),
          );

  final String baseUrl;
  final String? token;
  final Dio _dio;

  String get _api => '$baseUrl/api/v1';

  Options get _authed {
    final t = token;
    if (t == null) throw SyncException('This phone is not paired yet.');
    return Options(headers: {'Authorization': 'Bearer $t'});
  }

  /// Unauthenticated, so the phone can confirm what it found over mDNS before
  /// asking anyone to type a code.
  Future<ServerInfo> info() async {
    final r = await _guard(() => _dio.get<Map<String, dynamic>>('$_api/info'));
    return ServerInfo.fromJson(r.data!);
  }

  Future<String> pair({
    required String code,
    required String deviceName,
  }) async {
    final r = await _guard(
      () => _dio.post<Map<String, dynamic>>(
        '$_api/pair',
        data: {'code': code, 'device_name': deviceName},
      ),
    );
    return r.data!['token'] as String;
  }

  Future<List<RemoteBook>> books() async {
    final r = await _guard(
      () => _dio.get<Map<String, dynamic>>('$_api/books', options: _authed),
    );
    return [
      for (final b in (r.data!['books'] as List))
        RemoteBook.fromJson((b as Map).cast<String, dynamic>()),
    ];
  }

  /// Download a package to [target], resuming if a partial file is there.
  ///
  /// The server supports HTTP Range precisely so a dropped download of a long
  /// book costs the remaining bytes and not all of them.
  Future<void> downloadPackage(
    String bookId,
    File target, {
    void Function(int received, int total)? onProgress,
    CancelToken? cancelToken,
  }) async {
    final already = target.existsSync() ? target.lengthSync() : 0;
    final headers = <String, dynamic>{
      ...(_authed.headers ?? const {}),
      if (already > 0) 'Range': 'bytes=$already-',
    };

    await _guard(
      () => _dio.download(
        '$_api/books/$bookId/package',
        target.path,
        options: Options(
          headers: headers,
          // 206 is the normal answer when resuming; 200 means the server sent
          // the whole file and the partial must be discarded.
          validateStatus: (s) => s == 200 || s == 206,
          responseType: ResponseType.stream,
        ),
        deleteOnError: false,
        fileAccessMode: already > 0
            ? FileAccessMode.append
            : FileAccessMode.write,
        cancelToken: cancelToken,
        onReceiveProgress: (received, total) => onProgress?.call(
          already + received,
          total <= 0 ? -1 : already + total,
        ),
      ),
    );
  }

  /// Send a raw EPUB or PDF to the PC to be processed — README §7.1.
  ///
  /// The PC answers with the `book_id`, which it knows before the upload has
  /// even been queued because `book_id` is the SHA-256 of the file and it is
  /// computed from the bytes as they arrive. `duplicate` is true when the PC
  /// already has this exact book, finished or queued — which makes retrying a
  /// failed send free rather than a second copy.
  Future<SentBook> sendBook(
    File file, {
    String? voice,
    void Function(int sent, int total)? onProgress,
    CancelToken? cancelToken,
  }) async {
    final form = FormData.fromMap({
      'file': await MultipartFile.fromFile(
        file.path,
        filename: file.uri.pathSegments.last,
      ),
      if (voice != null) 'voice': voice,
    });

    final r = await _guard(
      () => _dio.post<Map<String, dynamic>>(
        '$_api/books',
        data: form,
        options: _authed,
        onSendProgress: onProgress,
        cancelToken: cancelToken,
      ),
    );
    return SentBook.fromJson(r.data!);
  }

  /// How a book sent to the PC is getting on. Null when the PC has never
  /// seen it — which is the honest answer after the PC's queue was cleared.
  Future<BookStatus?> statusOf(String bookId) async {
    try {
      final r = await _dio.get<Map<String, dynamic>>(
        '$_api/books/$bookId/status',
        options: _authed,
      );
      return BookStatus.fromJson(r.data!);
    } on DioException catch (e) {
      if (e.response?.statusCode == 404) return null;
      throw _translate(e);
    }
  }

  Future<Map<String, dynamic>?> progressFor(String bookId) async {
    try {
      final r = await _dio.get<Map<String, dynamic>>(
        '$_api/books/$bookId/progress',
        options: _authed,
      );
      return r.data;
    } on DioException catch (e) {
      if (e.response?.statusCode == 404) return null; // never opened on the PC
      throw _translate(e);
    }
  }

  /// Every record in one call, so a sync is one request rather than N.
  Future<List<Map<String, dynamic>>> allProgress() async {
    final r = await _guard(
      () => _dio.get<Map<String, dynamic>>('$_api/progress', options: _authed),
    );
    return [
      for (final p in (r.data!['progress'] as List))
        (p as Map).cast<String, dynamic>(),
    ];
  }

  /// Push a record. Returns whichever record now stands on the PC — if it was
  /// already ahead, that is its copy, and the phone should adopt it.
  Future<({bool accepted, Map<String, dynamic> progress})> putProgress(
    String bookId,
    Map<String, dynamic> record,
  ) async {
    final r = await _guard(
      () => _dio.put<Map<String, dynamic>>(
        '$_api/books/$bookId/progress',
        data: record,
        options: _authed,
      ),
    );
    return (
      accepted: r.data!['accepted'] as bool? ?? false,
      progress: (r.data!['progress'] as Map).cast<String, dynamic>(),
    );
  }

  Future<T> _guard<T>(Future<T> Function() call) async {
    try {
      return await call();
    } on DioException catch (e) {
      throw _translate(e);
    }
  }

  /// Dio's errors are accurate and unreadable. These are the four things that
  /// actually go wrong on a home network, in words worth showing someone.
  SyncException _translate(DioException e) {
    final code = e.response?.statusCode;
    if (code == 401) {
      return SyncException('This phone is no longer paired with that PC.');
    }
    if (code == 403) {
      return SyncException(
        'The PC refused the connection. It only answers your home Wi-Fi.',
      );
    }
    if (code == 404) return SyncException('The PC does not have that book.');
    return switch (e.type) {
      DioExceptionType.connectionTimeout ||
      DioExceptionType.connectionError => SyncException(
        'Could not reach the PC. Is it awake and on the same Wi-Fi?',
      ),
      DioExceptionType.receiveTimeout || DioExceptionType.sendTimeout =>
        SyncException('The PC stopped responding.'),
      DioExceptionType.cancel => SyncException('Cancelled.'),
      _ => SyncException('Sync failed: ${e.message ?? e.type.name}'),
    };
  }
}
