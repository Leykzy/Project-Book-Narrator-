/// Phones & sync — UI design page 25.
///
/// The pairing code lives in the engine process, shared with the sync server
/// the phone actually redeems it against. This screen only displays it, which
/// is why `book-narrator engine` runs both servers.
library;

import 'dart:async';

import 'package:flutter/material.dart';

import '../../theme.dart';
import '../engine_client.dart';
import '../responsive.dart';

class PhonesPage extends StatefulWidget {
  const PhonesPage({super.key, required this.engine});
  final EngineClient engine;

  @override
  State<PhonesPage> createState() => _PhonesPageState();
}

class _PhonesPageState extends State<PhonesPage> {
  Timer? _tick;
  int _left = 0;

  @override
  void dispose() {
    _tick?.cancel();
    super.dispose();
  }

  Future<void> _newCode() async {
    await widget.engine.openPairing();
    _tick?.cancel();
    setState(() => _left = 180);
    _tick = Timer.periodic(const Duration(seconds: 1), (t) {
      if (!mounted) {
        t.cancel();
        return;
      }
      setState(() => _left -= 1);
      if (_left <= 0) {
        t.cancel();
        widget.engine.closePairing();
      }
    });
  }

  String get _codeText {
    final code = widget.engine.pairingCode;
    if (code == null || code.length != 6) return '— — —';
    return '${code.substring(0, 3)} ${code.substring(3)}';
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final engine = widget.engine;
    final open = engine.pairingCode != null;
    final mins = _left ~/ 60;
    final secs = (_left % 60).toString().padLeft(2, '0');

    return ListView(
      padding: const EdgeInsets.fromLTRB(28, 24, 28, 32),
      children: [
        Text('Phones & sync', style: theme.textTheme.headlineMedium),
        const SizedBox(height: 18),
        TwoPanels(
          leftFlex: 3,
          rightFlex: 4,
          left: Card(
            child: Padding(
              padding: const EdgeInsets.all(26),
              child: Column(
                children: [
                  Text(
                    'Pair a phone',
                    style: theme.textTheme.titleMedium?.copyWith(
                      fontWeight: FontWeight.w800,
                    ),
                  ),
                  const SizedBox(height: 8),
                  Text(
                    'On your phone, open Book Narrator, then Sync, then '
                    'Pair with your PC, and enter this code.',
                    textAlign: TextAlign.center,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: AppColors.muted,
                      height: 1.45,
                    ),
                  ),
                  const SizedBox(height: 22),
                  Text(
                    _codeText,
                    style: theme.textTheme.displaySmall?.copyWith(
                      fontWeight: FontWeight.w800,
                      letterSpacing: 4,
                    ),
                  ),
                  const SizedBox(height: 8),
                  Text(
                    open ? 'Code changes in $mins:$secs' : 'No code open',
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: AppColors.muted,
                    ),
                  ),
                  const SizedBox(height: 16),
                  OutlinedButton(
                    onPressed: engine.connected ? _newCode : null,
                    child: Text(open ? 'New code' : 'Show a code'),
                  ),
                ],
              ),
            ),
          ),
          right: Column(
            children: [
              _PairedPhones(
                engine: engine,
                onUnpair: () => _confirmUnpair(context),
              ),
              const SizedBox(height: 14),
              const _SyncMethods(),
            ],
          ),
        ),
      ],
    );
  }

  Future<void> _confirmUnpair(BuildContext context) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Unpair every phone?'),
        content: const Text(
          'Each one has to be paired again with a new code. Books already on '
          'a phone stay there, and so does your place in them.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancel'),
          ),
          TextButton(
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(
              'Unpair all',
              style: TextStyle(color: Theme.of(ctx).colorScheme.error),
            ),
          ),
        ],
      ),
    );
    if (ok == true) await widget.engine.unpairAll();
  }
}

class _PairedPhones extends StatelessWidget {
  const _PairedPhones({required this.engine, required this.onUnpair});
  final EngineClient engine;
  final VoidCallback onUnpair;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Paired phones',
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w800,
              ),
            ),
            const SizedBox(height: 12),
            if (engine.devices.isEmpty)
              Text(
                'None yet.',
                style: theme.textTheme.bodySmall?.copyWith(
                  color: AppColors.muted,
                ),
              )
            else
              for (final d in engine.devices)
                Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Row(
                    children: [
                      Container(
                        width: 8,
                        height: 8,
                        decoration: BoxDecoration(
                          color: theme.colorScheme.primary,
                          shape: BoxShape.circle,
                        ),
                      ),
                      const SizedBox(width: 10),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              d['name']?.toString() ?? 'Phone',
                              style: const TextStyle(
                                fontWeight: FontWeight.w700,
                              ),
                            ),
                            Text(
                              'last seen ${_when(d['last_seen'])}',
                              style: theme.textTheme.labelSmall?.copyWith(
                                color: AppColors.muted,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),
            if (engine.devices.isNotEmpty)
              Align(
                alignment: Alignment.centerRight,
                child: TextButton(
                  onPressed: onUnpair,
                  child: Text(
                    'Unpair all',
                    style: TextStyle(color: theme.colorScheme.error),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }

  String _when(Object? iso) {
    if (iso == null) return 'never';
    final at = DateTime.tryParse(iso.toString());
    if (at == null) return 'never';
    final d = DateTime.now().toUtc().difference(at.toUtc());
    if (d.inMinutes < 2) return 'just now';
    if (d.inMinutes < 60) return '${d.inMinutes} min ago';
    if (d.inHours < 24) return '${d.inHours} h ago';
    return '${d.inDays} d ago';
  }
}

class _SyncMethods extends StatelessWidget {
  const _SyncMethods();

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    Widget row(String title, String subtitle, bool on) => Row(
      children: [
        Expanded(
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(
                title,
                style: TextStyle(
                  fontWeight: FontWeight.w700,
                  color: on ? null : AppColors.muted,
                ),
              ),
              Text(
                subtitle,
                style: theme.textTheme.labelSmall?.copyWith(
                  color: AppColors.muted,
                ),
              ),
            ],
          ),
        ),
        Icon(
          on ? Icons.check_box : Icons.check_box_outline_blank,
          color: on ? theme.colorScheme.primary : AppColors.muted,
        ),
      ],
    );

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Sync method',
              style: theme.textTheme.titleSmall?.copyWith(
                fontWeight: FontWeight.w800,
              ),
            ),
            const SizedBox(height: 12),
            row(
              'Home Wi-Fi',
              'Phones on this network can download finished books',
              true,
            ),
            const SizedBox(height: 12),
            row('Google Drive', 'Comes in a later phase', false),
          ],
        ),
      ),
    );
  }
}
