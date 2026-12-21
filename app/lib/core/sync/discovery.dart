/// Finding the PC on the home network, so nobody has to type an IP address.
///
/// README §7.1 step 1. A laptop's address changes whenever the router feels
/// like it, which is exactly the sort of thing a personal app should never
/// ask its owner to keep track of. Typing an address is the fallback, offered
/// on the pairing screen as "Can't find your PC? Enter its address".
library;

import 'dart:async';

import 'package:nsd/nsd.dart';

const serviceType = '_booknarrator._tcp';

class FoundServer {
  FoundServer({required this.name, required this.host, required this.port});

  final String name;
  final String host;
  final int port;

  String get baseUrl => 'http://$host:$port';

  @override
  bool operator ==(Object other) =>
      other is FoundServer && other.baseUrl == baseUrl;

  @override
  int get hashCode => baseUrl.hashCode;
}

/// Watch the network for Book Narrator servers.
///
/// Yields the full list each time it changes, rather than individual events,
/// because the pairing screen wants to render a list and not maintain one.
Stream<List<FoundServer>> discover({
  Duration timeout = const Duration(seconds: 8),
}) async* {
  final found = <FoundServer>[];
  final controller = StreamController<List<FoundServer>>();
  Discovery? discovery;

  void publish() {
    if (!controller.isClosed) controller.add(List.unmodifiable(found));
  }

  void onEvent() {
    final services = discovery?.services ?? const <Service>[];
    found
      ..clear()
      ..addAll(
        services
            .where((s) => s.host != null && s.port != null)
            .map(
              (s) => FoundServer(
                name: s.name ?? 'Book Narrator',
                host: s.host!,
                port: s.port!,
              ),
            ),
      );
    publish();
  }

  unawaited(() async {
    try {
      discovery = await startDiscovery(
        serviceType,
        ipLookupType: IpLookupType.v4,
      );
      discovery!.addListener(onEvent);
      onEvent();
    } catch (e) {
      if (!controller.isClosed) controller.addError(e);
    }
  }());

  final stop = Timer(timeout, () {
    if (!controller.isClosed) controller.close();
  });

  try {
    yield* controller.stream;
  } finally {
    stop.cancel();
    final d = discovery;
    if (d != null) {
      d.removeListener(onEvent);
      // Best effort: the OS releases the browser anyway when the app dies,
      // and a failure here must not mask whatever ended the stream.
      try {
        await stopDiscovery(d);
      } catch (_) {}
    }
    await controller.close();
  }
}
