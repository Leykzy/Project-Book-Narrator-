/// Processing — UI design page 24.
///
/// The six-card stage board is the whole point of this screen: it makes
/// README §4's pipeline visible, so a book that is going to take all night is
/// at least legible about where it is and why.
library;

import 'package:flutter/material.dart';

import '../../theme.dart';
import '../engine_client.dart';

/// The stage names as the engine reports them, in order.
const _stages = [
  ('ingest', 'Ingest'),
  ('extract', 'Extract'),
  ('segment', 'Clean'),
  ('figures', 'Figures'),
  ('voice', 'Voice'),
  ('package', 'Package'),
];

class ProcessingPage extends StatelessWidget {
  const ProcessingPage({super.key, required this.engine});
  final EngineClient engine;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final jobs = engine.jobs;
    final active = engine.active;
    final finished = jobs.where((j) => j.isFinished).toList();

    return ListView(
      padding: const EdgeInsets.fromLTRB(28, 24, 28, 32),
      children: [
        Text('Processing', style: theme.textTheme.headlineMedium),
        const SizedBox(height: 18),
        if (active.isEmpty && finished.isEmpty)
          Padding(
            padding: const EdgeInsets.symmetric(vertical: 40),
            child: Text(
              'Nothing in the queue. Drop a book on the Library page.',
              style: theme.textTheme.bodyMedium?.copyWith(
                color: AppColors.muted,
              ),
            ),
          ),
        for (final job in active) ...[
          _JobCard(job: job, engine: engine),
          const SizedBox(height: 18),
        ],
        if (finished.isNotEmpty) ...[
          const SizedBox(height: 6),
          Text(
            'Finished',
            style: theme.textTheme.titleSmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          const SizedBox(height: 10),
          for (final job in finished) JobRow(job: job, engine: engine),
        ],
      ],
    );
  }
}

/// The full card for a book being worked on: header, stage board, detail.
class _JobCard extends StatelessWidget {
  const _JobCard({required this.job, required this.engine});
  final JobView job;
  final EngineClient engine;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final current = _stages.indexWhere((s) => s.$1 == job.stage);

    return Card(
      child: Padding(
        padding: const EdgeInsets.all(18),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        job.title,
                        style: theme.textTheme.titleLarge?.copyWith(
                          fontWeight: FontWeight.w800,
                        ),
                      ),
                      const SizedBox(height: 3),
                      Text(
                        'voice: ${job.voice}',
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: AppColors.muted,
                        ),
                      ),
                    ],
                  ),
                ),
                _JobActions(job: job, engine: engine),
              ],
            ),
            const SizedBox(height: 16),
            Row(
              children: [
                for (final (i, stage) in _stages.indexed) ...[
                  Expanded(
                    child: _StageCard(
                      number: i + 1,
                      label: stage.$2,
                      state: i < current
                          ? _StageState.done
                          : i == current
                          ? (job.status == 'failed'
                                ? _StageState.failed
                                : _StageState.current)
                          : _StageState.waiting,
                      detail: i == current ? job.detail : '',
                    ),
                  ),
                  if (i < _stages.length - 1) const SizedBox(width: 8),
                ],
              ],
            ),
            const SizedBox(height: 16),
            if (job.error != null)
              _Problem(job: job, engine: engine)
            else
              _Progress(job: job),
          ],
        ),
      ),
    );
  }
}

enum _StageState { done, current, waiting, failed }

class _StageCard extends StatelessWidget {
  const _StageCard({
    required this.number,
    required this.label,
    required this.state,
    required this.detail,
  });

  final int number;
  final String label;
  final _StageState state;
  final String detail;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final (border, tint, word) = switch (state) {
      _StageState.done => (
        theme.colorScheme.outlineVariant,
        Colors.transparent,
        'Done',
      ),
      _StageState.current => (
        theme.colorScheme.primary,
        theme.colorScheme.primary.withValues(alpha: 0.06),
        'In progress',
      ),
      _StageState.failed => (
        theme.colorScheme.error,
        theme.colorScheme.error.withValues(alpha: 0.06),
        'Failed',
      ),
      _StageState.waiting => (
        theme.colorScheme.outlineVariant,
        Colors.transparent,
        'Next',
      ),
    };

    return Container(
      height: 86,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: tint,
        border: Border.all(color: border),
        borderRadius: BorderRadius.circular(10),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            word,
            style: theme.textTheme.labelSmall?.copyWith(
              fontWeight: FontWeight.w700,
              color: state == _StageState.waiting
                  ? AppColors.muted
                  : state == _StageState.failed
                  ? theme.colorScheme.error
                  : theme.colorScheme.primary,
            ),
          ),
          const SizedBox(height: 3),
          Text(
            '$number · $label',
            style: theme.textTheme.bodySmall?.copyWith(
              fontWeight: FontWeight.w700,
            ),
          ),
          if (detail.isNotEmpty) ...[
            const SizedBox(height: 2),
            Expanded(
              child: Text(
                detail,
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: theme.textTheme.labelSmall?.copyWith(
                  color: AppColors.muted,
                  height: 1.25,
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _Progress extends StatelessWidget {
  const _Progress({required this.job});
  final JobView job;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Text(
              'Step ${job.stageNumber} of 6 · ${job.stageLabel}',
              style: theme.textTheme.bodySmall?.copyWith(
                fontWeight: FontWeight.w700,
              ),
            ),
            const Spacer(),
            Text(
              job.summary,
              style: theme.textTheme.bodySmall?.copyWith(
                color: job.isPausing
                    ? theme.colorScheme.primary
                    : AppColors.muted,
              ),
            ),
          ],
        ),
        const SizedBox(height: 8),
        ClipRRect(
          borderRadius: BorderRadius.circular(3),
          child: LinearProgressIndicator(
            value: job.status == 'queued' ? null : job.fraction,
            minHeight: 6,
            backgroundColor: theme.colorScheme.outlineVariant,
          ),
        ),
      ],
    );
  }
}

class _Problem extends StatelessWidget {
  const _Problem({required this.job, required this.engine});
  final JobView job;
  final EngineClient engine;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: theme.colorScheme.errorContainer,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Row(
        children: [
          Expanded(
            child: Text(
              job.error!,
              style: TextStyle(
                color: theme.colorScheme.onErrorContainer,
                height: 1.4,
              ),
            ),
          ),
          TextButton(
            onPressed: () => engine.retry(job.id),
            child: const Text('Try again'),
          ),
        ],
      ),
    );
  }
}

class _JobActions extends StatelessWidget {
  const _JobActions({required this.job, required this.engine});
  final JobView job;
  final EngineClient engine;

  @override
  Widget build(BuildContext context) {
    return Row(
      children: [
        if (job.status == 'running')
          OutlinedButton(
            onPressed: () => engine.pause(job.id),
            child: const Text('Pause'),
          )
        else if (job.isPausing)
          OutlinedButton(
            onPressed: () => engine.resume(job.id),
            child: const Text('Keep going'),
          )
        else if (job.status == 'paused' || job.status == 'queued')
          OutlinedButton(
            onPressed: job.status == 'paused'
                ? () => engine.resume(job.id)
                : null,
            child: Text(job.status == 'paused' ? 'Resume' : 'Queued'),
          ),
        const SizedBox(width: 8),
        IconButton(
          tooltip: job.isRunning ? 'Pause before removing' : 'Remove',
          icon: const Icon(Icons.close),
          onPressed: job.isRunning ? null : () => engine.removeJob(job.id),
        ),
      ],
    );
  }
}

/// A compact one-line row, used on the Library page and for finished jobs.
class JobRow extends StatelessWidget {
  const JobRow({super.key, required this.job, required this.engine});
  final JobView job;
  final EngineClient engine;

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final failed = job.status == 'failed';

    return Card(
      margin: const EdgeInsets.only(bottom: 8),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 13),
        child: Row(
          children: [
            SizedBox(
              width: 220,
              child: Text(
                job.title,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: theme.textTheme.bodyMedium?.copyWith(
                  fontWeight: FontWeight.w700,
                ),
              ),
            ),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.center,
                children: [
                  Text(
                    job.isFinished
                        ? job.summary
                        : 'Step ${job.stageNumber} of 6 · ${job.stageLabel}'
                              '${job.detail.isEmpty ? '' : ' · ${job.detail}'}',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: theme.textTheme.bodySmall?.copyWith(
                      color: failed ? theme.colorScheme.error : AppColors.muted,
                    ),
                  ),
                  if (!job.isFinished) ...[
                    const SizedBox(height: 6),
                    ClipRRect(
                      borderRadius: BorderRadius.circular(3),
                      child: LinearProgressIndicator(
                        value: job.status == 'queued' ? null : job.fraction,
                        minHeight: 4,
                        backgroundColor: theme.colorScheme.outlineVariant,
                      ),
                    ),
                  ],
                ],
              ),
            ),
            const SizedBox(width: 16),
            SizedBox(
              width: 92,
              child: Align(
                alignment: Alignment.centerRight,
                child: failed
                    ? TextButton(
                        onPressed: () => engine.retry(job.id),
                        child: const Text('Try again'),
                      )
                    : Text(
                        switch (job.status) {
                          'queued' => 'Queued',
                          'pausing' => 'Pausing',
                          'paused' => 'Paused',
                          'done' => 'Ready',
                          _ => 'Working',
                        },
                        style: theme.textTheme.bodySmall?.copyWith(
                          color: AppColors.muted,
                        ),
                      ),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
