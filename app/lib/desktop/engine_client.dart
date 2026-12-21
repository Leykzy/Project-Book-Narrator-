/// The desktop app's only way of doing anything.
///
/// README §3: "The desktop app never touches models or files directly. It only
/// talks to the engine's API, so the UI stays responsive and the engine can
/// run without the UI open." Everything on every desktop screen comes through
/// here.
library;

import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:dio/dio.dart';
import 'package:flutter/foundation.dart';
import 'package:path/path.dart' as p;
import 'package:web_socket_channel/web_socket_channel.dart';

import 'engine_launcher.dart';

const engineBase = 'http://127.0.0.1:8765';

class EngineException implements Exception {
  EngineException(this.message);
  final String message;
  @override
  String toString() => message;
}

/// One book in the processing queue.
class JobView {
  JobView(this.raw);
  final Map<String, dynamic> raw;

  int get id => raw['id'] as int;
  String get title => raw['title'] as String? ?? 'Untitled';
  String? get bookId => raw['book_id'] as String?;
  String get voice => raw['voice'] as String? ?? '';
  String get status => raw['status'] as String? ?? 'queued';
  int get stageNumber => raw['stage_number'] as int? ?? 1;
  String get stageLabel => raw['stage_label'] as String? ?? 'Ingest';
  String get stage => raw['stage'] as String? ?? 'ingest';
  String get detail => raw['stage_detail'] as String? ?? '';
  double get fraction => (raw['fraction'] as num?)?.toDouble() ?? 0;
  String? get error => raw['error'] as String?;

  bool get isRunning => status == 'running' || status == 'pausing';
  bool get isPausing => status == 'pausing';
  bool get isFinished => status == 'done' || status == 'failed';

  /// What the row says while it waits, in the design's voice.
  String get summary => switch (status) {
    'queued' => detail.isEmpty ? 'Waiting' : 'Waiting · $detail',
    'pausing' => 'Pausing · finishing this chapter',
    'paused' => 'Paused',
    'failed' => error ?? 'Failed',
    'done' => detail.isEmpty ? 'Ready' : detail,
    _ => detail.isEmpty ? stageLabel : detail,
  };
}

class ReadyBook {
  ReadyBook(this.raw);
  final Map<String, dynamic> raw;

  String get bookId => raw['book_id'] as String;
  String get title => raw['title'] as String? ?? 'Untitled';
  String? get author => raw['author'] as String?;
  int get chapters => raw['chapters'] as int? ?? 0;
  int get chaptersWithAudio => raw['chapters_with_audio'] as int? ?? 0;
  int get sizeBytes => raw['size_bytes'] as int? ?? 0;
  Map<String, dynamic>? get progress =>
      (raw['progress'] as Map?)?.cast<String, dynamic>();

  bool get isPartial => chaptersWithAudio < chapters;
}

class EngineVoice {
  EngineVoice(this.id, this.label, this.accent, this.engine, this.available);
  final String id;
  final String label;
  final String accent;

  /// Which engine reads this voice: `kokoro`, `pocket` or `nano`.
  ///
  /// Not cosmetic. A cloned clip is offered under BOTH expressive engines as
  /// `pk:<id>` and `cb:<id>`, with the same label and the same accent — so
  /// without this the two are indistinguishable in the list.
  final String engine;

  /// False when the engine that reads this voice is not installed, or the
  /// clip behind it is missing, or it is too short for that engine. Shown
  /// rather than hidden, so a voice does not silently vanish.
  final bool available;

  /// How it reads in the UI. `pocket` is Kyutai Pocket TTS; `nano` is
  /// Chatterbox Nano.
  String get engineLabel => switch (engine) {
    'kokoro' => 'KOKORO',
    'pocket' => 'POCKET TTS',
    'nano' => 'CHATTERBOX NANO',
    _ => engine.toUpperCase(),
  };

  static EngineVoice fromJson(Map<String, dynamic> j) => EngineVoice(
    j['id'] as String,
    j['label'] as String? ?? j['id'] as String,
    j['accent'] as String? ?? '',
    j['engine'] as String? ?? 'kokoro',
    j['available'] as bool? ?? true,
  );
}

/// Live state of the engine, kept current by the WebSocket.
///
/// A [ChangeNotifier] rather than a stream per screen: every desktop page
/// shows some slice of the same thing, and one socket feeding one object is
/// both simpler and the only way the sidebar badge stays honest.
class EngineClient extends ChangeNotifier {
  EngineClient({Dio? dio, EngineLauncher? launcher})
    : _launcher = launcher ?? EngineLauncher(),
      _dio =
          dio ??
          Dio(
            BaseOptions(
              baseUrl: '$engineBase/api/v1',
              connectTimeout: const Duration(seconds: 3),
              receiveTimeout: const Duration(seconds: 30),
            ),
          );

  final Dio _dio;
  final EngineLauncher _launcher;

  List<JobView> _jobs = const [];
  List<ReadyBook> _books = const [];
  List<EngineVoice> _voices = const [];
  Map<String, dynamic> _status = const {};
  List<Map<String, dynamic>> _devices = const [];
  String? _pairingCode;

  List<JobView> get jobs => _jobs;
  List<JobView> get active => _jobs.where((j) => !j.isFinished).toList();
  List<ReadyBook> get books => _books;
  List<EngineVoice> get voices => _voices;
  Map<String, dynamic> get status => _status;
  List<Map<String, dynamic>> get devices => _devices;
  String? get pairingCode => _pairingCode;

  bool _connected = false;
  bool get connected => _connected;

  String? _lastError;
  String? get lastError => _lastError;

  WebSocketChannel? _socket;
  StreamSubscription? _socketSub;
  Timer? _retry;
  bool _disposed = false;

  bool _starting = false;

  /// True from pressing Start until the engine answers or gives up.
  bool get starting => _starting;

  bool _needsFolder = false;

  /// The engine could not be found, so someone has to say where it is.
  bool get needsFolder => _needsFolder;

  String? _startProblem;

  /// Why the last attempt to start it failed, in words.
  String? get startProblem => _startProblem;

  // ---- lifecycle -------------------------------------------------------

  Future<void> start() async {
    await refreshAll();
    _listen();
    // Opening the app is asking for it to work. Only here, once: an engine
    // stopped from Settings stays stopped until it is asked for again.
    if (!_connected) await startEngine();
  }

  /// Start the engine and wait for it to answer.
  ///
  /// This is what the Retry button should always have done. It used to ask
  /// the engine whether it was running, which it was not.
  Future<void> startEngine() async {
    if (_starting || _connected) return;
    _starting = true;
    _startProblem = null;
    notifyListeners();
    try {
      // It may simply have come back on its own.
      await refreshStatus();
      if (_connected) return;

      final root = _launcher.locate();
      _needsFolder = root == null;
      if (root == null) {
        _startProblem =
            'Book Narrator does not know where its engine is. Choose the '
            'folder you keep it in: the one with "engine" inside.';
        return;
      }
      await _launcher.launch(root);
      // Python, then the book libraries: a few seconds warm, much longer the
      // first time after the PC starts.
      final until = DateTime.now().add(const Duration(seconds: 90));
      while (!_disposed && !_connected && DateTime.now().isBefore(until)) {
        await Future<void>.delayed(const Duration(seconds: 1));
        await refreshStatus();
      }
      if (_connected) {
        await refreshAll();
      } else {
        _startProblem =
            'The engine was started but has not answered. Its log says why: '
            '${EngineLauncher.logIn(root)}';
      }
    } on ProcessException catch (e) {
      _startProblem = 'The engine would not start. ${e.message}';
    } finally {
      _starting = false;
      if (!_disposed) notifyListeners();
    }
  }

  /// Point the app at the engine, then start it.
  Future<void> useEngineFolder(String folder) async {
    if (!_launcher.remember(folder)) {
      _startProblem =
          'The engine is not in $folder. Choose the folder that has '
          '"engine" inside it.';
      notifyListeners();
      return;
    }
    await startEngine();
  }

  /// Stop it. A chapter being recorded is recorded again next time; the
  /// finished ones are kept.
  Future<void> stopEngine() async {
    try {
      await _dio.post(
        '/shutdown',
        options: Options(headers: {'X-Book-Narrator': '1'}),
      );
    } on DioException catch (e) {
      throw EngineException(_describe(e));
    }
  }

  void _listen() {
    if (_disposed) return;
    try {
      final ws = WebSocketChannel.connect(
        Uri.parse('ws://127.0.0.1:8765/ws/jobs'),
      );
      _socket = ws;
      _socketSub = ws.stream.listen(
        _onMessage,
        onError: (_) => _reconnect(),
        onDone: _reconnect,
      );
    } catch (_) {
      _reconnect();
    }
  }

  void _reconnect() {
    if (_disposed) return;
    _setConnected(false);
    _socketSub?.cancel();
    _socket = null;
    // The engine is a separate process the user can stop and start. Retrying
    // quietly forever is right: the desktop app should reattach by itself
    // rather than asking anyone to restart it.
    _retry?.cancel();
    _retry = Timer(const Duration(seconds: 2), () async {
      await refreshAll();
      _listen();
    });
  }

  void _onMessage(dynamic data) {
    _setConnected(true);
    try {
      final payload = jsonDecode(data as String) as Map<String, dynamic>;
      if (payload['jobs'] case final List all) {
        _jobs = [
          for (final j in all) JobView((j as Map).cast<String, dynamic>()),
        ];
      }
      if (payload['job'] case final Map one) {
        final job = JobView(one.cast<String, dynamic>());
        final next = [..._jobs];
        final at = next.indexWhere((j) => j.id == job.id);
        if (at >= 0) {
          next[at] = job;
        } else {
          next.add(job);
        }
        _jobs = next;
        // A book reaching 'done' is a new row in the Ready grid, which the
        // socket does not carry.
        if (job.status == 'done') unawaited(refreshBooks());
      }
      notifyListeners();
    } catch (_) {
      // A malformed frame is not worth tearing the socket down for.
    }
  }

  void _setConnected(bool value) {
    if (_connected == value) return;
    _connected = value;
    notifyListeners();
  }

  // ---- reads -----------------------------------------------------------

  Future<void> refreshAll() async {
    await Future.wait([
      refreshStatus(),
      refreshBooks(),
      refreshJobs(),
      refreshVoices(),
    ], eagerError: false);
  }

  Future<void> refreshStatus() async {
    try {
      final r = await _dio.get<Map<String, dynamic>>('/status');
      _status = r.data ?? const {};
      _devices = [
        for (final d in (r.data?['devices'] as List? ?? const []))
          (d as Map).cast<String, dynamic>(),
      ];
      _setConnected(true);
      _lastError = null;
    } on DioException catch (e) {
      _setConnected(false);
      _lastError = _describe(e);
    }
    notifyListeners();
  }

  Future<void> refreshBooks() async {
    try {
      final r = await _dio.get<Map<String, dynamic>>('/books');
      _books = [
        for (final b in (r.data?['books'] as List? ?? const []))
          ReadyBook((b as Map).cast<String, dynamic>()),
      ];
      notifyListeners();
    } on DioException catch (_) {
      /* the status call already reported it */
    }
  }

  Future<void> refreshJobs() async {
    try {
      final r = await _dio.get<Map<String, dynamic>>('/jobs');
      _jobs = [
        for (final j in (r.data?['jobs'] as List? ?? const []))
          JobView((j as Map).cast<String, dynamic>()),
      ];
      notifyListeners();
    } on DioException catch (_) {}
  }

  Future<void> refreshVoices() async {
    try {
      final r = await _dio.get<Map<String, dynamic>>('/voices');
      _voices = [
        for (final v in (r.data?['voices'] as List? ?? const []))
          EngineVoice.fromJson((v as Map).cast<String, dynamic>()),
      ];
      notifyListeners();
    } on DioException catch (_) {}
  }

  // ---- writes ----------------------------------------------------------

  Future<void> addBook(File file, {required String voice, String? title}) =>
      _write(
        () => _dio.post(
          '/jobs',
          data: {
            'path': file.path,
            'voice': voice,
            if (title != null) 'title': title,
          },
        ),
      );

  /// Make a voice from a recording. README §5, and CONTEXT §30-31.
  ///
  /// The engine does the real work: it decodes the clip, folds it to mono,
  /// refuses one shorter than 3s or unreadable, and LEVELS it — a quiet
  /// recording would otherwise become a quiet audiobook, because Pocket TTS
  /// reproduces the level of whatever it is given.
  ///
  /// Returns the stored voice. Its id is bare (`karen_savage`); the list
  /// then offers it as `pk:<id>` and `cb:<id>`, one per expressive engine.
  Future<Map<String, dynamic>> cloneVoice(File clip, String label) async {
    try {
      final form = FormData.fromMap({
        'file': await MultipartFile.fromFile(
          clip.path,
          filename: p.basename(clip.path),
        ),
        'label': label,
      });
      // Decoding and levelling a 30s clip is not instant, and the default
      // 3s connect/receive timeout would abandon a request the engine is
      // still happily working on.
      final r = await _dio.post<Map<String, dynamic>>(
        '/voices',
        data: form,
        options: Options(receiveTimeout: const Duration(seconds: 120)),
      );
      await refreshVoices();
      return r.data ?? const {};
    } on DioException catch (e) {
      throw EngineException(_describe(e));
    }
  }

  /// Forget a cloned voice and delete its clip. Takes the BARE id, not a
  /// `pk:`/`cb:` one — those name a reading of the clip, not the clip.
  Future<void> forgetVoice(String voiceId) async {
    try {
      await _dio.delete('/voices/$voiceId');
      await refreshVoices();
    } on DioException catch (e) {
      throw EngineException(_describe(e));
    }
  }

  Future<void> pause(int id) => _write(() => _dio.post('/jobs/$id/pause'));
  Future<void> resume(int id) => _write(() => _dio.post('/jobs/$id/resume'));
  Future<void> retry(int id) => _write(() => _dio.post('/jobs/$id/retry'));
  Future<void> removeJob(int id) => _write(() => _dio.delete('/jobs/$id'));

  Future<void> deleteBook(String bookId) =>
      _write(() => _dio.delete('/books/$bookId'));

  Future<String?> openPairing() async {
    final r = await _dio.post<Map<String, dynamic>>('/pairing');
    _pairingCode = r.data?['code'] as String?;
    notifyListeners();
    return _pairingCode;
  }

  Future<void> closePairing() async {
    await _dio.delete('/pairing');
    _pairingCode = null;
    notifyListeners();
  }

  Future<void> unpairAll() async {
    await _dio.delete('/devices');
    await refreshStatus();
  }

  Future<void> _write(Future<Response> Function() call) async {
    try {
      await call();
      await refreshJobs();
      await refreshStatus();
    } on DioException catch (e) {
      throw EngineException(_describe(e));
    }
  }

  String _describe(DioException e) {
    final detail = (e.response?.data is Map)
        ? (e.response!.data as Map)['detail']?.toString()
        : null;
    if (detail != null) return detail;
    return switch (e.type) {
      DioExceptionType.connectionError ||
      DioExceptionType.connectionTimeout => 'The engine is not running.',
      _ => e.message ?? 'The engine did not answer.',
    };
  }

  @override
  void dispose() {
    _disposed = true;
    _retry?.cancel();
    _socketSub?.cancel();
    _socket?.sink.close();
    super.dispose();
  }
}
