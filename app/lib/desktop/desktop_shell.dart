/// The desktop window — UI designs pages 23 to 28.
///
/// A fixed sidebar and one pane, as drawn. The sidebar's "Engine running" box
/// is the honest bit: the engine is a separate process that the window does
/// not own, so the app has to show whether it is actually there rather than
/// assume it.
library;

import 'package:flutter/material.dart';

import '../theme.dart';
import 'engine_client.dart';
import 'pages/library_page.dart';
import 'pages/phones_page.dart';
import 'pages/processing_page.dart';
import 'pages/settings_page.dart';
import 'pages/voices_page.dart';

class DesktopShell extends StatefulWidget {
  const DesktopShell({super.key, required this.engine});
  final EngineClient engine;

  @override
  State<DesktopShell> createState() => _DesktopShellState();
}

class _DesktopShellState extends State<DesktopShell> {
  int _page = 0;

  @override
  Widget build(BuildContext context) {
    return AnimatedBuilder(
      animation: widget.engine,
      builder: (context, _) {
        final theme = Theme.of(context);
        return Scaffold(
          body: Row(
            children: [
              _Sidebar(
                engine: widget.engine,
                selected: _page,
                onSelect: (i) => setState(() => _page = i),
              ),
              Expanded(
                child: Container(
                  color: theme.scaffoldBackgroundColor,
                  child: switch (_page) {
                    0 => LibraryPage(engine: widget.engine),
                    1 => ProcessingPage(engine: widget.engine),
                    2 => VoicesPage(engine: widget.engine),
                    3 => PhonesPage(engine: widget.engine),
                    _ => SettingsPage(engine: widget.engine),
                  },
                ),
              ),
            ],
          ),
        );
      },
    );
  }
}

class _Sidebar extends StatelessWidget {
  const _Sidebar({
    required this.engine,
    required this.selected,
    required this.onSelect,
  });

  final EngineClient engine;
  final int selected;
  final ValueChanged<int> onSelect;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final busy = engine.active.length;

    return Container(
      width: 196,
      color: theme.colorScheme.surfaceContainerHighest.withValues(alpha: 0.5),
      padding: const EdgeInsets.fromLTRB(14, 22, 14, 14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Padding(
            padding: EdgeInsets.only(left: 10, bottom: 20),
            child: Text(
              'Book Narrator',
              style: TextStyle(fontWeight: FontWeight.w800, fontSize: 15),
            ),
          ),
          for (final (i, label) in const [
            (0, 'Library'),
            (1, 'Processing'),
            (2, 'Voices'),
            (3, 'Phones & sync'),
            (4, 'Settings'),
          ])
            _NavItem(
              label: label,
              selected: i == selected,
              badge: i == 1 && busy > 0 ? busy : null,
              onTap: () => onSelect(i),
            ),
          const Spacer(),
          _EngineBox(engine: engine),
        ],
      ),
    );
  }
}

class _NavItem extends StatelessWidget {
  const _NavItem({
    required this.label,
    required this.selected,
    required this.onTap,
    this.badge,
  });

  final String label;
  final bool selected;
  final VoidCallback onTap;
  final int? badge;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Padding(
      padding: const EdgeInsets.only(bottom: 4),
      child: Material(
        color: selected ? theme.colorScheme.surface : Colors.transparent,
        borderRadius: BorderRadius.circular(10),
        child: InkWell(
          borderRadius: BorderRadius.circular(10),
          onTap: onTap,
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 11),
            child: Row(
              children: [
                Expanded(
                  child: Text(
                    label,
                    style: theme.textTheme.bodyMedium?.copyWith(
                      fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                    ),
                  ),
                ),
                if (badge != null)
                  Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 7,
                      vertical: 2,
                    ),
                    decoration: BoxDecoration(
                      color: theme.colorScheme.primary,
                      borderRadius: BorderRadius.circular(10),
                    ),
                    child: Text(
                      '$badge',
                      style: const TextStyle(
                        color: Colors.white,
                        fontSize: 11,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}

class _EngineBox extends StatelessWidget {
  const _EngineBox({required this.engine});
  final EngineClient engine;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final up = engine.connected;
    final phones = engine.devices.length;

    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: theme.colorScheme.surface,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Container(
                width: 8,
                height: 8,
                decoration: BoxDecoration(
                  color: up ? const Color(0xFF2E9E5B) : theme.colorScheme.error,
                  shape: BoxShape.circle,
                ),
              ),
              const SizedBox(width: 8),
              Text(
                up
                    ? 'Engine running'
                    : engine.starting
                    ? 'Engine starting…'
                    : 'Engine stopped',
                style: theme.textTheme.bodySmall?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            up
                ? '$phones phone${phones == 1 ? '' : 's'} · Wi-Fi sync on'
                : engine.starting
                ? 'This can take a minute'
                : 'Start it from Library',
            // maxLines, because this box sits hard against the bottom of the
            // window and a third line was being clipped.
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: theme.textTheme.labelSmall?.copyWith(
              color: AppColors.muted,
              height: 1.3,
            ),
          ),
        ],
      ),
    );
  }
}
