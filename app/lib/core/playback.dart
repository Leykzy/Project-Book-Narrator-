/// One playback session, shared by every screen that shows it.
///
/// The Player (design page 3) and the Reader (pages 4 and 7) are two views of
/// the SAME audio, and the mini player is a third. Each owning its own
/// AudioPlayer would mean two decoders fighting over one file, so there is one
/// controller and the screens observe it.
///
/// Every transport command goes through [NarratorAudioHandler] rather than
/// straight to the player, so the notification and the lock screen always
/// agree with what is on screen.
library;

import 'dart:async';

import 'package:flutter/foundation.dart';
import 'package:just_audio/just_audio.dart';

import '../narr.dart';
import 'audio_handler.dart';
import 'library.dart';

class PlaybackController extends ChangeNotifier {
  PlaybackController(this._library, this._handler) {
    _handler.onNextChapter = nextChapter;
    _handler.onPreviousChapter = previousChapter;
    _completionSub = _player.processingStateStream.listen((state) {
      if (state == ProcessingState.completed) _onChapterFinished();
    });
  }

  final Library _library;
  final NarratorAudioHandler _handler;

  AudioPlayer get _player => _handler.player;
  AudioPlayer get player => _player;

  LibraryEntry? _entry;
  ChapterRef? _chapter;
  ChapterContent? _content;
  TimingIndex? _timings;
  String? _currentSid;
  Timer? _saveTimer;
  StreamSubscription<Duration>? _positionSub;
  StreamSubscription<ProcessingState>? _completionSub;

  LibraryEntry? get entry => _entry;
  ChapterRef? get chapter => _chapter;
  ChapterContent? get content => _content;
  TimingIndex? get timings => _timings;
  String? get currentSid => _currentSid;
  bool get hasChapter => _content != null;

  Duration get position => _player.position;
  Duration get duration => _player.duration ?? Duration.zero;
  bool get playing => _player.playing;

  Stream<Duration> get positionStream => _player.positionStream;
  Stream<PlayerState> get playerStateStream => _player.playerStateStream;

  // ---- speed ---------------------------------------------------------------

  /// This book's own speed, or null to follow [defaultSpeed].
  ///
  /// Null is not the same as 1.0. A book you have never adjusted should follow
  /// whatever default you later choose in Settings; a book you set to 0.9
  /// because it is dense should stay at 0.9 regardless. Storing the override
  /// separately from the effective value is what keeps those apart — see
  /// `speed` in progress.schema.json.
  double? _speedOverride;

  double _defaultSpeed = 1.0;

  /// The speed actually in effect.
  double get speed => _speedOverride ?? _defaultSpeed;

  /// Whether the current book is pinned to its own speed.
  bool get speedIsPerBook => _speedOverride != null;

  double get defaultSpeed => _defaultSpeed;

  /// Applied by [AppShell] from the preference, like [skip].
  set defaultSpeed(double value) {
    if (value == _defaultSpeed) return;
    _defaultSpeed = value;
    // A book with its own speed is unaffected; one without should start
    // playing at the new default immediately rather than at the next chapter.
    if (_speedOverride == null && _content != null) {
      _handler.setSpeed(value);
    }
    notifyListeners();
  }

  /// How far the replay/forward buttons jump, from the Skip setting on design
  /// page 18. The notification's buttons use the same number.
  Duration _skip = defaultSkipInterval;
  Duration get skip => _skip;
  set skip(Duration value) {
    // The guard is not an optimisation. AppShell applies this from
    // didChangeDependencies, which runs inside the build phase, so notifying
    // unconditionally meant every dependency change called setState() on the
    // Library while it was building.
    if (value == _skip) return;
    _skip = value;
    _handler.skipInterval = value;
    notifyListeners();
  }

  /// Sleep timer. The designs promise it "stops at the end of a sentence,
  /// never mid-word", which is why this waits for a unit boundary rather than
  /// pausing the instant the clock runs out.
  DateTime? _sleepAt;
  bool _sleepAtChapterEnd = false;
  DateTime? get sleepAt => _sleepAt;
  bool get sleepAtChapterEnd => _sleepAtChapterEnd;

  Duration? get sleepRemaining {
    final at = _sleepAt;
    if (at == null) return null;
    final left = at.difference(DateTime.now());
    return left.isNegative ? Duration.zero : left;
  }

  Future<void> open(
    LibraryEntry entry,
    ChapterRef chapter, {
    bool autoplay = false,
  }) async {
    if (_entry?.manifest.bookId == entry.manifest.bookId &&
        _chapter?.id == chapter.id &&
        _content != null) {
      if (autoplay && !playing) play();
      return;
    }

    // Defence in depth. Both chapter lists already disable chapters without
    // audio, and chapter navigation now steps over them, but loading one
    // leaves the player showing 0:00 / -0:00 with no way out — so refuse
    // before any state is touched rather than half-opening it.
    if (!entry.book.audioFile(chapter.id).existsSync()) return;

    // Computed BEFORE _entry is replaced: whether this is a new book decides
    // whether the speed override is re-read, and the override belongs to the
    // book rather than the chapter.
    final sameBook = _entry?.manifest.bookId == entry.manifest.bookId;
    if (!sameBook) _dismissedSkip = null;

    await _positionSub?.cancel();
    _saveTimer?.cancel();

    _entry = entry;
    _chapter = chapter;
    _recomputeChapters();
    _content = await entry.book.content(chapter.id);
    _timings = await entry.book.timings(chapter.id);
    // After both, not between them: the steps need this chapter's timings for
    // playback order and this chapter's content for the paragraph grouping.
    _steps = UnitSteps(
      entries: _timings?.entries ?? const [],
      blockOf: {for (final u in _content!.units) u.id: u.blockId},
    );
    _currentSid = null;
    _pinnedSid = null;
    // Only when the book changes, and before the player is told anything so
    // the first audio out is already at the right speed rather than sliding
    // into it a moment later.
    //
    // NOT on every open. A chapter advance calls open() with `_entry`, which
    // is the LibraryEntry captured when the book was first opened — its
    // `progress` is a snapshot and does not carry a speed set since. Re-reading
    // it per chapter silently reset the speed at every chapter boundary.
    if (!sameBook) _speedOverride = entry.progress?.speed;
    notifyListeners();

    await _player.setFilePath(entry.book.audioFile(chapter.id).path);
    await _player.setSpeed(speed);
    _publishItem();

    final p = entry.progress;
    if (p != null && p.chapterId == chapter.id) {
      final resume = _resumePosition(p);
      if (resume > 0) await _player.seek(Duration(milliseconds: resume));
    }

    _positionSub = _player.positionStream.listen(_onPosition);
    _saveTimer = Timer.periodic(const Duration(seconds: 5), (_) => save());
    if (autoplay) play();
    notifyListeners();
  }

  void _publishItem() {
    final entry = _entry;
    final chapter = _chapter;
    if (entry == null || chapter == null) return;
    _handler.setItem(
      bookId: entry.manifest.bookId,
      chapterId: chapter.id,
      bookTitle: entry.manifest.title,
      author: entry.manifest.author,
      chapterTitle: chapter.title,
      // The player's own duration is not known yet at this point; the
      // manifest's is what the PC measured, which is the same number.
      duration: Duration(milliseconds: chapter.durationMs),
      // Playable chapters, not manifest chapters: offering next/previous to a
      // headset for chapters that have no audio is the same bug one layer out.
      hasSiblings: _chapters.length > 1,
    );
  }

  /// Prefer the saved SENTENCE over the saved timestamp: re-voicing a book
  /// changes every millisecond but keeps the sentence ids. Falls back to the
  /// timestamp when the book has been re-segmented since, because then the ids
  /// have moved and the sid would land somewhere arbitrary.
  int _resumePosition(Progress p) {
    final t = _timings;
    if (t != null && p.trustsSid(_entry!.manifest.segmenterVersion)) {
      final hit = t.forSid(p.sid);
      if (hit != null) return (hit.startMs - seekLeadMs).clamp(0, 1 << 30);
    }
    return p.positionMs;
  }

  void _onPosition(Duration position) {
    final index = _timings;
    if (index == null) return;

    // A deliberate jump to a unit lands SEEK_LEAD_MS inside the silence
    // before it, which is still the PREVIOUS unit as far as
    // nearestAtOrBefore is concerned. While playing that corrects itself in
    // 120ms; while paused it would sit there showing the line you just
    // stepped away from. So the target stays pinned until playback reaches
    // it.
    final pinned = _pinnedSid;
    if (pinned != null) {
      if (position.inMilliseconds < _pinnedStartMs) {
        if (_currentSid != pinned) {
          _currentSid = pinned;
          notifyListeners();
        }
        return;
      }
      // Reached it. The highlight is already on this unit, so the fall-through
      // below will see no change and skip _maybeSleep — run it here instead,
      // or stepping straight onto a chapter's last unit would miss the
      // "sleep at end of chapter" trigger.
      _pinnedSid = null;
      final reached = index.forSid(pinned);
      if (reached != null) _maybeSleep(reached);
    }

    // nearestAtOrBefore, not at(): landing in one of Stage 5's 150ms gaps
    // should keep showing the sentence just spoken rather than blanking.
    final unit = index.nearestAtOrBefore(position.inMilliseconds);
    if (unit != null && unit.sid != _currentSid) {
      _currentSid = unit.sid;
      _maybeSleep(unit);
      notifyListeners();
    }
  }

  /// Set while a jump is aiming at a specific unit; see [_onPosition].
  String? _pinnedSid;
  int _pinnedStartMs = 0;

  /// Jump so that [unit] is what plays next, and show it immediately.
  Future<void> _seekToUnit(Timing unit) async {
    await seek(
      Duration(milliseconds: (unit.startMs - seekLeadMs).clamp(0, 1 << 30)),
    );
    _pinnedSid = unit.sid;
    _pinnedStartMs = unit.startMs;
    _currentSid = unit.sid;
    notifyListeners();
  }

  /// Honour the sleep timer only at a unit boundary, so it never cuts a word.
  void _maybeSleep(Timing justStarted) {
    final at = _sleepAt;
    if (at != null && DateTime.now().isAfter(at)) {
      _sleepAt = null;
      pause();
      return;
    }
    if (_sleepAtChapterEnd) {
      final entries = _timings?.entries;
      if (entries != null &&
          entries.isNotEmpty &&
          justStarted.sid == entries.last.sid) {
        _sleepAtChapterEnd = false;
        // let the last unit finish, then stop
        Future<void>.delayed(
          Duration(milliseconds: justStarted.endMs - justStarted.startMs),
          pause,
        );
      }
    }
  }

  // ---- sentence and paragraph stepping ------------------------------------

  /// Rebuilt with each chapter. The arithmetic lives in [UnitSteps] so it can
  /// be tested without a player; this class only applies the result.
  UnitSteps _steps = UnitSteps(entries: const [], blockOf: const {});

  /// Seek to a unit WITHOUT starting playback.
  ///
  /// [seekToSid] deliberately starts playing, because it backs tapping a
  /// sentence in the Reader. Stepping is different: if you were paused and
  /// reading along, stepping a sentence should not start the voice.
  Future<void> _apply(Step step) async {
    switch (step) {
      case StepTo(:final unit):
        await _seekToUnit(unit);
      case StepToNextChapter():
        await nextChapter();
      case StepNowhere():
        break;
    }
  }

  Future<void> nextSentence() => _apply(_steps.nextSentence(_currentSid));

  Future<void> previousSentence() =>
      _apply(_steps.previousSentence(_currentSid, position.inMilliseconds));

  Future<void> nextParagraph() => _apply(_steps.nextParagraph(_currentSid));

  Future<void> previousParagraph() =>
      _apply(_steps.previousParagraph(_currentSid, position.inMilliseconds));

  // ---- chapter navigation -------------------------------------------------

  /// Only the chapters that actually have an audio file, in reading order.
  ///
  /// NOT `manifest.chapters`. A package can be synthesised a few chapters at a
  /// time, and the Art of War package has audio for 2 of its 23. Stepping
  /// through the manifest walked straight into a chapter with no `.opus`,
  /// which left the player showing 0:00 / -0:00 with a pause button and no
  /// way out. Computed once per [open] rather than per access, because
  /// `hasNextChapter` is read during build.
  List<ChapterRef> _chapters = const [];

  void _recomputeChapters() {
    final entry = _entry;
    _chapters = entry == null
        ? const []
        : entry.manifest.chapters
              .where((c) => entry.book.audioFile(c.id).existsSync())
              .toList();
  }

  int get _chapterIndex {
    final id = _chapter?.id;
    if (id == null) return -1;
    return _chapters.indexWhere((c) => c.id == id);
  }

  bool get hasNextChapter =>
      _chapterIndex >= 0 && _chapterIndex + 1 < _chapters.length;
  bool get hasPreviousChapter => _chapterIndex > 0;

  Future<void> nextChapter() async {
    if (!hasNextChapter) return;
    final wasPlaying = playing;
    await open(_entry!, _chapters[_chapterIndex + 1], autoplay: wasPlaying);
  }

  // ---- skipping front and back matter -------------------------------------

  /// Set when the Skip button is closed: the [SkipTarget.key] it was offering.
  /// Belongs to one book; a new book starts with it clear.
  String? _dismissedSkip;

  /// The skip to offer on screen now, or null. Null once dismissed for this
  /// stretch of matter.
  SkipTarget? get skipOffer {
    final t = skipPast(_chapters, _chapter?.id);
    if (t == null || t.key == _dismissedSkip) return null;
    // Already there: offering "Skip to the end" at the end is a button that
    // does nothing.
    if (t is SkipToEnd && _atEndOfBook) return null;
    return t;
  }

  void dismissSkip() {
    _dismissedSkip = skipPast(_chapters, _chapter?.id)?.key;
    notifyListeners();
  }

  /// Jump past the matter: to the first main chapter, or to the end of the
  /// book. Keeps playing if it was playing.
  Future<void> skipMatter() async {
    final target = skipPast(_chapters, _chapter?.id);
    switch (target) {
      case null:
        return;
      case SkipToChapter(:final chapter):
        await open(_entry!, chapter, autoplay: playing);
      case SkipToEnd():
        // Done with this stretch: don't offer it again from the end. The
        // position check in [skipOffer] alone is not enough, because the
        // rebuild after the seek can read the position from before it.
        _dismissedSkip = target.key;
        await pause();
        if (_chapters.last.id != _chapter?.id) {
          await open(_entry!, _chapters.last);
        }
        // To the very end, so saved progress reads as finished. Paused
        // first: a completed player would otherwise roll into nothing.
        final end = duration > Duration.zero
            ? duration
            : Duration(milliseconds: _chapter?.durationMs ?? 0);
        await seek(end);
        await save();
    }
  }

  /// Like every audio player: within the first few seconds this goes to the
  /// previous chapter, after that it restarts the current one.
  Future<void> previousChapter() async {
    if (position > const Duration(seconds: 3) || !hasPreviousChapter) {
      await seek(Duration.zero);
      return;
    }
    final wasPlaying = playing;
    await open(_entry!, _chapters[_chapterIndex - 1], autoplay: wasPlaying);
  }

  /// A finished chapter rolls into the next one. Without this the book stops
  /// dead every chapter, which for a 40-chapter book means 40 interruptions.
  Future<void> _onChapterFinished() async {
    await save();
    if (_sleepAtChapterEnd) {
      _sleepAtChapterEnd = false;
      notifyListeners();
      return;
    }
    if (hasNextChapter) {
      await open(_entry!, _chapters[_chapterIndex + 1], autoplay: true);
    } else {
      notifyListeners();
    }
  }

  // ---- transport ----------------------------------------------------------

  // Routed through the handler so the notification sees every command, and
  // never awaited: in just_audio play() completes when playback STOPS.
  void play() {
    _handler.play();
    notifyListeners();
  }

  Future<void> pause() async {
    await _handler.pause();
    await save();
    notifyListeners();
  }

  void toggle() => playing ? pause() : play();

  Future<void> seek(Duration to) async {
    // A plain seek (the scrubber) abandons any pinned jump target.
    _pinnedSid = null;
    await _handler.seek(to < Duration.zero ? Duration.zero : to);
    notifyListeners();
  }

  Future<void> skipForward() => seek(position + _skip);
  Future<void> skipBack() => seek(position - _skip);

  /// Jump to a sentence, landing in the silence just before it so an overshoot
  /// cannot clip the first word.
  Future<void> seekToSid(String sid) async {
    final t = _timings?.forSid(sid);
    if (t == null) return;
    await _seekToUnit(t);
    if (!playing) play();
  }

  /// Apply a speed to the audio without writing it down.
  ///
  /// For the speed slider, which fires on every one of its thirty divisions.
  /// Persisting each one would write thirty rows during a single drag and, far
  /// worse, bump `updated_at` thirty times — turning one adjustment into
  /// thirty sync-visible changes. The drag's end calls [setSpeed].
  void previewSpeed(double value) {
    _speedOverride = value;
    _handler.setSpeed(value);
    notifyListeners();
  }

  /// Pin the current book to [value]. Persisted, and synced to the PC.
  Future<void> setSpeed(double value) async {
    _speedOverride = value;
    await _handler.setSpeed(value);
    notifyListeners();
    await _persistSpeed(value);
  }

  /// Let the current book follow the global default again.
  Future<void> clearSpeed() async {
    _speedOverride = null;
    await _handler.setSpeed(_defaultSpeed);
    notifyListeners();
    await _persistSpeed(null);
  }

  /// Save a speed against the book, not the session.
  ///
  /// Two paths, because speed has no timestamp of its own and travels inside a
  /// progress record: if the book already has a record, the narrow update is
  /// enough and leaves the saved position alone. If it has none — the speed
  /// was changed in the first second, before any sentence was reached — there
  /// is nothing to attach it to, so it stays in memory and [save] writes it
  /// with the first real record.
  Future<void> _persistSpeed(double? value) async {
    final entry = _entry;
    if (entry == null) return;
    await _library.saveSpeed(entry.manifest.bookId, value);
  }

  void setSleepIn(Duration? d) {
    _sleepAt = d == null ? null : DateTime.now().add(d);
    _sleepAtChapterEnd = false;
    notifyListeners();
  }

  void setSleepAtChapterEnd() {
    _sleepAt = null;
    _sleepAtChapterEnd = true;
    notifyListeners();
  }

  /// The three lines the Player view shows: what was just said, what is being
  /// said, and what comes next.
  (DisplayUnit?, DisplayUnit?, DisplayUnit?) get context {
    final units = _content?.units;
    final sid = _currentSid;
    if (units == null || units.isEmpty) return (null, null, null);
    final i = units.indexWhere((u) => u.id == sid);
    if (i < 0) return (null, units.first, units.length > 1 ? units[1] : null);
    return (
      i > 0 ? units[i - 1] : null,
      units[i],
      i + 1 < units.length ? units[i + 1] : null,
    );
  }

  Future<void> save() async {
    final sid = _currentSid;
    final entry = _entry;
    final chapter = _chapter;
    if (sid == null || entry == null || chapter == null) return;
    await _library.saveProgress(
      Progress(
        bookId: entry.manifest.bookId,
        chapterId: chapter.id,
        sid: sid,
        positionMs: _player.position.inMilliseconds,
        updatedAt: DateTime.now(),
        segmenterVersion: entry.manifest.segmenterVersion,
        speed: _speedOverride,
        finished: _atEndOfBook,
      ),
    );
  }

  /// At the end of the last chapter: by listening, or by "Skip to the end".
  /// Nothing set `finished` before, so the library's Finished shelf was always
  /// empty. Worked out at every save, so playing an earlier part again takes
  /// the book off that shelf by itself.
  bool get _atEndOfBook {
    final total = duration;
    return _chapters.isNotEmpty &&
        _chapters.last.id == _chapter?.id &&
        total > Duration.zero &&
        _player.position >= total - const Duration(seconds: 1);
  }

  @override
  void dispose() {
    _saveTimer?.cancel();
    _positionSub?.cancel();
    _completionSub?.cancel();
    // The player belongs to the handler, which outlives this controller: the
    // service keeps running when the UI is torn down. Disposing it here would
    // kill background playback.
    super.dispose();
  }
}
