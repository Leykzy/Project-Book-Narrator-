/// Background playback: the notification, the lock screen and the headset.
///
/// The README's Phase 3 says the phone "plays in the background", which on
/// Android means a foreground service. audio_service provides it; this handler
/// is the bridge between that service and the one [AudioPlayer] the app owns.
///
/// The ownership runs one way: the handler owns the player, and
/// [PlaybackController] drives the player through the handler. If the two
/// owned separate players the notification would show one thing and the screen
/// another, which is the usual way this goes wrong.
library;

import 'dart:async';
import 'package:audio_service/audio_service.dart';
import 'package:just_audio/just_audio.dart';

/// Matches the on-screen replay/forward buttons. Changed by the Skip setting.
const Duration defaultSkipInterval = Duration(seconds: 10);

class NarratorAudioHandler extends BaseAudioHandler with SeekHandler {
  NarratorAudioHandler() {
    _player.playbackEventStream.listen(
      _broadcast,
      // A decode error must not take the service down with it; the screen
      // surfaces the failure, the notification just stops.
      onError: (Object e, StackTrace _) => playbackState.add(
        playbackState.value.copyWith(
          processingState: AudioProcessingState.error,
          playing: false,
        ),
      ),
    );
  }

  final AudioPlayer _player = AudioPlayer();
  AudioPlayer get player => _player;

  /// Set by [PlaybackController]. Null until a book is open, which is also how
  /// the handler knows not to advertise chapter skipping.
  Future<void> Function()? onNextChapter;
  Future<void> Function()? onPreviousChapter;

  /// How far the notification's rewind/forward buttons move. [SeekHandler]
  /// reads AudioService.config for this, which is fixed at init, so the
  /// handler overrides both to honour the live setting instead.
  Duration skipInterval = defaultSkipInterval;

  @override
  Future<void> fastForward() => seek(_player.position + skipInterval);

  @override
  Future<void> rewind() {
    final to = _player.position - skipInterval;
    return seek(to.isNegative ? Duration.zero : to);
  }

  /// Tell the notification which chapter of which book is playing.
  void setItem({
    required String bookId,
    required String chapterId,
    required String bookTitle,
    required String? author,
    required String chapterTitle,
    required Duration duration,
    required bool hasSiblings,
  }) {
    _hasSiblings = hasSiblings;
    mediaItem.add(
      MediaItem(
        // The id has to be unique per playable thing, and the chapter is the
        // playable thing here - one Opus file each.
        id: '$bookId/$chapterId',
        album: bookTitle,
        title: chapterTitle.isEmpty ? bookTitle : chapterTitle,
        artist: (author == null || author.isEmpty) ? null : author,
        duration: duration == Duration.zero ? null : duration,
      ),
    );
  }

  bool _hasSiblings = false;

  void _broadcast(PlaybackEvent event) {
    final playing = _player.playing;
    playbackState.add(
      playbackState.value.copyWith(
        controls: [
          MediaControl.rewind,
          if (playing) MediaControl.pause else MediaControl.play,
          MediaControl.fastForward,
        ],
        // Chapter skipping is offered to headsets and Android Auto rather than
        // the notification itself: on a 40-chapter book the 10-second buttons
        // are what you actually reach for.
        systemActions: {
          MediaAction.seek,
          MediaAction.seekForward,
          MediaAction.seekBackward,
          MediaAction.setSpeed,
          if (_hasSiblings) MediaAction.skipToNext,
          if (_hasSiblings) MediaAction.skipToPrevious,
        },
        androidCompactActionIndices: const [0, 1, 2],
        processingState: switch (_player.processingState) {
          ProcessingState.idle => AudioProcessingState.idle,
          ProcessingState.loading => AudioProcessingState.loading,
          ProcessingState.buffering => AudioProcessingState.buffering,
          ProcessingState.ready => AudioProcessingState.ready,
          ProcessingState.completed => AudioProcessingState.completed,
        },
        playing: playing,
        updatePosition: _player.position,
        bufferedPosition: _player.bufferedPosition,
        speed: _player.speed,
        queueIndex: event.currentIndex,
      ),
    );
  }

  @override
  Future<void> play() async {
    // Not awaited: in just_audio play() completes when playback STOPS.
    unawaited(_player.play());
  }

  @override
  Future<void> pause() => _player.pause();

  @override
  Future<void> seek(Duration position) =>
      _player.seek(position.isNegative ? Duration.zero : position);

  @override
  Future<void> setSpeed(double speed) => _player.setSpeed(speed);

  @override
  Future<void> skipToNext() async => onNextChapter?.call();

  @override
  Future<void> skipToPrevious() async => onPreviousChapter?.call();

  @override
  Future<void> stop() async {
    await _player.stop();
    await super.stop();
  }

  Future<void> shutdown() => _player.dispose();
}
