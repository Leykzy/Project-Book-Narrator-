import 'dart:io';

import 'package:book_narrator/desktop/engine_client.dart';
import 'package:book_narrator/desktop/engine_launcher.dart';
import 'package:dio/dio.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:path/path.dart' as p;

void makeEngine(String root) {
  File(EngineLauncher.pythonIn(root)).createSync(recursive: true);
  Directory(
    p.join(root, 'engine', 'book_narrator_engine'),
  ).createSync(recursive: true);
}

class FakeLauncher extends EngineLauncher {
  FakeLauncher(this.root) : super(notePath: 'unused', executable: 'unused');
  final String? root;
  int launches = 0;

  @override
  String? locate() => root;

  @override
  Future<void> launch(String root) async => launches++;
}

/// Refuses connections until [up] says otherwise.
class FakeEngine extends Interceptor {
  FakeEngine(this.up);
  bool Function() up;

  @override
  void onRequest(RequestOptions options, RequestInterceptorHandler handler) {
    if (!up()) {
      return handler.reject(
        DioException(
          requestOptions: options,
          type: DioExceptionType.connectionError,
        ),
      );
    }
    handler.resolve(
      Response(
        requestOptions: options,
        statusCode: 200,
        data: <String, dynamic>{},
      ),
    );
  }
}

void main() {
  late Directory tmp;
  setUp(() => tmp = Directory.systemTemp.createTempSync('bn_launcher'));
  tearDown(() => tmp.deleteSync(recursive: true));

  test('finds the engine from the note it left', () {
    final root = p.join(tmp.path, 'repo');
    makeEngine(root);
    final note = p.join(tmp.path, 'note', 'engine.json');
    final launcher = EngineLauncher(
      notePath: note,
      executable: p.join(tmp.path, 'Programs', 'book_narrator.exe'),
    );
    expect(launcher.locate(), isNull);
    expect(launcher.remember(root), isTrue);
    expect(launcher.locate(), root);
  });

  test('a note pointing at a moved engine is not believed', () {
    final root = p.join(tmp.path, 'repo');
    makeEngine(root);
    final launcher = EngineLauncher(
      notePath: p.join(tmp.path, 'engine.json'),
      executable: p.join(tmp.path, 'app.exe'),
    )..remember(root);
    Directory(root).deleteSync(recursive: true);
    expect(launcher.locate(), isNull);
  });

  test('finds the engine above a development build', () {
    makeEngine(tmp.path);
    final launcher = EngineLauncher(
      notePath: p.join(tmp.path, 'nothing.json'),
      executable: p.join(tmp.path, 'app', 'build', 'Release', 'app.exe'),
    );
    expect(launcher.locate(), tmp.path);
  });

  test('refuses a folder without an engine in it', () {
    final note = p.join(tmp.path, 'engine.json');
    expect(
      EngineLauncher(notePath: note, executable: 'x').remember(tmp.path),
      isFalse,
    );
    expect(File(note).existsSync(), isFalse);
  });

  test('the button starts the engine and waits for it to answer', () async {
    final launcher = FakeLauncher('repo');
    final dio = Dio()
      ..interceptors.add(FakeEngine(() => launcher.launches > 0));
    final client = EngineClient(dio: dio, launcher: launcher);

    final pressed = client.startEngine();
    final pressedAgain = client.startEngine();
    expect(client.starting, isTrue);
    await Future.wait([pressed, pressedAgain]);

    expect(launcher.launches, 1, reason: 'two presses must not start two');
    expect(client.connected, isTrue);
    expect(client.starting, isFalse);
    client.dispose();
  });

  test('asks for the folder when the engine cannot be found', () async {
    final launcher = FakeLauncher(null);
    final dio = Dio()..interceptors.add(FakeEngine(() => false));
    final client = EngineClient(dio: dio, launcher: launcher);
    await client.startEngine();
    expect(client.needsFolder, isTrue);
    expect(client.startProblem, contains('Choose'));
    expect(launcher.launches, 0);
    client.dispose();
  });
}
