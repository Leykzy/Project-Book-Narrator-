/// Pair with the PC — UI design page 9.
///
/// Finds servers over mDNS and asks for the 6-digit code the PC is showing.
/// Typing an address by hand is offered as the fallback the design calls
/// "Can't find your PC? Enter its address", because mDNS is the first thing
/// to fail on a guest network or a router with client isolation on.
library;

import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

import '../../core/sync/discovery.dart';
import '../../core/sync/sync_api.dart';
import '../../core/sync/sync_service.dart';
import '../../theme.dart';

class PairScreen extends StatefulWidget {
  const PairScreen({super.key, required this.sync});
  final SyncService sync;

  @override
  State<PairScreen> createState() => _PairScreenState();
}

class _PairScreenState extends State<PairScreen> {
  final _code = TextEditingController();
  final _manual = TextEditingController();

  List<FoundServer> _found = const [];
  FoundServer? _selected;
  bool _searching = true;
  bool _pairing = false;
  String? _error;
  String? _manualUrl;

  @override
  void initState() {
    super.initState();
    _search();
  }

  @override
  void dispose() {
    _code.dispose();
    _manual.dispose();
    super.dispose();
  }

  Future<void> _search() async {
    setState(() {
      _searching = true;
      _error = null;
    });
    try {
      await for (final servers in discover()) {
        if (!mounted) return;
        setState(() {
          _found = servers;
          _selected ??= servers.isEmpty ? null : servers.first;
        });
      }
    } catch (e) {
      if (mounted) setState(() => _error = 'Could not search the network: $e');
    }
    if (mounted) setState(() => _searching = false);
  }

  String? get _target => _manualUrl ?? _selected?.baseUrl;

  Future<void> _pair() async {
    final url = _target;
    if (url == null || _code.text.length != 6) return;
    setState(() {
      _pairing = true;
      _error = null;
    });
    try {
      await widget.sync.pair(
        baseUrl: url,
        code: _code.text,
        deviceName: 'Phone',
        serverName: _manualUrl != null ? url : _selected?.name,
      );
      if (mounted) Navigator.of(context).pop(true);
    } on SyncException catch (e) {
      if (mounted) setState(() => _error = e.message);
    } finally {
      if (mounted) setState(() => _pairing = false);
    }
  }

  Future<void> _enterAddress() async {
    final entered = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text("Your PC's address"),
        content: TextField(
          controller: _manual,
          autofocus: true,
          keyboardType: TextInputType.url,
          decoration: const InputDecoration(
            hintText: '192.168.1.20',
            helperText: 'Port 8766 is assumed.',
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('Cancel'),
          ),
          TextButton(
            onPressed: () => Navigator.pop(ctx, _manual.text.trim()),
            child: const Text('Use it'),
          ),
        ],
      ),
    );
    if (entered == null || entered.isEmpty) return;

    final url = entered.startsWith('http')
        ? entered
        : 'http://$entered${entered.contains(':') ? '' : ':8766'}';
    setState(() {
      _manualUrl = url;
      _selected = null;
      _error = null;
    });

    // Confirm something is actually there before asking for a code — a typo
    // should say so now, not after six digits.
    try {
      final info = await SyncApi(baseUrl: url).info();
      if (mounted) {
        setState(() => _error = null);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Found ${info.name} with ${info.books} books.'),
          ),
        );
      }
    } on SyncException catch (e) {
      if (mounted) setState(() => _error = e.message);
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final ready = _target != null && _code.text.length == 6 && !_pairing;

    return Scaffold(
      appBar: AppBar(leading: const BackButton()),
      body: ListView(
        padding: const EdgeInsets.fromLTRB(24, 8, 24, 32),
        children: [
          Center(
            child: Container(
              width: 92,
              height: 92,
              decoration: BoxDecoration(
                color: theme.colorScheme.primary.withValues(alpha: 0.12),
                shape: BoxShape.circle,
              ),
              child: Icon(
                Icons.devices,
                size: 42,
                color: theme.colorScheme.primary,
              ),
            ),
          ),
          const SizedBox(height: 22),
          Text(
            'Pair with your PC',
            textAlign: TextAlign.center,
            style: theme.textTheme.headlineSmall?.copyWith(
              fontWeight: FontWeight.w800,
            ),
          ),
          const SizedBox(height: 10),
          Text(
            // The old copy said to run "book-narrator serve --pair-now",
            // which is not how pairing works any more: the engine runs both
            // servers, and the code is opened from the desktop app's
            // Phones & sync screen. Following the old instructions would
            // have started a second server on the wrong port.
            'On your PC, open Book Narrator and go to Phones & sync, then '
            'tap "Pair a phone" and enter the 6-digit code it shows.',
            textAlign: TextAlign.center,
            style: theme.textTheme.bodyMedium?.copyWith(
              color: AppColors.muted,
              height: 1.45,
            ),
          ),
          const SizedBox(height: 22),
          _ServerList(
            found: _found,
            searching: _searching,
            selected: _selected,
            manualUrl: _manualUrl,
            onPick: (s) => setState(() {
              _selected = s;
              _manualUrl = null;
            }),
            onRetry: _search,
          ),
          const SizedBox(height: 22),
          Text(
            'Pairing code',
            style: theme.textTheme.labelLarge?.copyWith(color: AppColors.muted),
          ),
          const SizedBox(height: 8),
          // One field styled as six boxes rather than six fields: six focus
          // nodes is a lot of machinery for something a keyboard already does.
          TextField(
            controller: _code,
            autofocus: true,
            keyboardType: TextInputType.number,
            maxLength: 6,
            textAlign: TextAlign.center,
            style: theme.textTheme.headlineMedium?.copyWith(
              letterSpacing: 18,
              fontWeight: FontWeight.w700,
            ),
            inputFormatters: [FilteringTextInputFormatter.digitsOnly],
            decoration: const InputDecoration(
              counterText: '',
              hintText: '------',
              border: OutlineInputBorder(),
            ),
            onChanged: (_) => setState(() {}),
            onSubmitted: (_) => ready ? _pair() : null,
          ),
          if (_error != null) ...[
            const SizedBox(height: 14),
            Text(
              _error!,
              style: TextStyle(color: theme.colorScheme.error, height: 1.4),
            ),
          ],
          const SizedBox(height: 26),
          FilledButton(
            style: FilledButton.styleFrom(
              minimumSize: const Size.fromHeight(54),
            ),
            onPressed: ready ? _pair : null,
            child: _pairing
                ? const SizedBox(
                    width: 20,
                    height: 20,
                    child: CircularProgressIndicator(strokeWidth: 2.4),
                  )
                : const Text('Pair'),
          ),
          const SizedBox(height: 10),
          Center(
            child: TextButton(
              onPressed: _enterAddress,
              child: const Text("Can't find your PC? Enter its address"),
            ),
          ),
          const SizedBox(height: 6),
          Text(
            'Works only on your home Wi-Fi. Nothing is sent to the internet.',
            textAlign: TextAlign.center,
            style: theme.textTheme.bodySmall?.copyWith(color: AppColors.muted),
          ),
        ],
      ),
    );
  }
}

class _ServerList extends StatelessWidget {
  const _ServerList({
    required this.found,
    required this.searching,
    required this.selected,
    required this.manualUrl,
    required this.onPick,
    required this.onRetry,
  });

  final List<FoundServer> found;
  final bool searching;
  final FoundServer? selected;
  final String? manualUrl;
  final ValueChanged<FoundServer> onPick;
  final VoidCallback onRetry;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);

    if (manualUrl != null) {
      return Card(
        child: ListTile(
          leading: Icon(Icons.lan_outlined, color: theme.colorScheme.primary),
          title: Text(manualUrl!),
          subtitle: const Text('Typed in by hand'),
          trailing: Text(
            'Selected',
            style: TextStyle(color: theme.colorScheme.primary),
          ),
        ),
      );
    }

    if (found.isEmpty) {
      return Card(
        child: Padding(
          padding: const EdgeInsets.all(18),
          child: Row(
            children: [
              if (searching)
                const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(strokeWidth: 2.2),
                )
              else
                Icon(Icons.search_off, color: AppColors.muted),
              const SizedBox(width: 14),
              Expanded(
                child: Text(
                  searching
                      ? 'Looking for your PC on this Wi-Fi…'
                      : 'No PC found. Check the server is running, or enter '
                            'its address below.',
                  style: theme.textTheme.bodyMedium?.copyWith(height: 1.4),
                ),
              ),
              if (!searching)
                TextButton(onPressed: onRetry, child: const Text('Retry')),
            ],
          ),
        ),
      );
    }

    return Card(
      child: Column(
        children: [
          for (final s in found)
            ListTile(
              onTap: () => onPick(s),
              leading: Icon(
                s == selected
                    ? Icons.radio_button_checked
                    : Icons.radio_button_unchecked,
                color: s == selected
                    ? theme.colorScheme.primary
                    : AppColors.muted,
              ),
              title: Text(
                s.name,
                style: const TextStyle(fontWeight: FontWeight.w700),
              ),
              subtitle: Text('Found on your Wi-Fi · ${s.host}'),
              trailing: s == selected
                  ? Text(
                      'Selected',
                      style: TextStyle(color: theme.colorScheme.primary),
                    )
                  : null,
            ),
        ],
      ),
    );
  }
}
