/// Book Narrator.
///
/// Phase 3: the phone player. Packages arrive by USB; sync is Phase 4.
/// Screens follow docs/ui-designs.pdf - see docs/ui-audit.md for which of the
/// 22 designed screens belong to this phase and which are waiting on a PC.
library;

import 'package:flutter/material.dart';

import 'core/library.dart';
import 'features/shell.dart';
import 'theme.dart';

const sampleAsset =
    'assets/aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa.narr';

void main() => runApp(const BookNarratorApp());

class BookNarratorApp extends StatelessWidget {
  const BookNarratorApp({super.key});

  @override
  Widget build(BuildContext context) => MaterialApp(
        title: 'Book Narrator',
        debugShowCheckedModeBanner: false,
        theme: lightTheme(),
        darkTheme: darkTheme(),
        themeMode: ThemeMode.system,
        home: const _Boot(),
      );
}

class _Boot extends StatefulWidget {
  const _Boot();
  @override
  State<_Boot> createState() => _BootState();
}

class _BootState extends State<_Boot> {
  late final Future<Library> _library = _load();

  Future<Library> _load() async {
    final library = await Library.open();
    // Until sync exists there has to be something to open.
    await library.installSampleIfEmpty(sampleAsset);
    await library.load();
    return library;
  }

  @override
  Widget build(BuildContext context) => FutureBuilder<Library>(
        future: _library,
        builder: (context, snap) {
          if (snap.hasError) {
            return Scaffold(
              body: Center(
                child: Padding(
                  padding: const EdgeInsets.all(28),
                  child: Text('Could not open the library:\n\n${snap.error}'),
                ),
              ),
            );
          }
          if (!snap.hasData) {
            return const Scaffold(
                body: Center(child: CircularProgressIndicator()));
          }
          return AppShell(library: snap.data!);
        },
      );
}
