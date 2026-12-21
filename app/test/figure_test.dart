/// Figures on the phone — UI designs 5 and 17.
///
/// The phone only ever READS figures: Stage 4 writes the descriptions on the
/// PC and Stage 5 records them into the audio. So what matters here is that
/// the Reader shows exactly the words the voice is saying, and says nothing
/// where the voice says nothing.
library;

import 'package:book_narrator/narr.dart';
import 'package:flutter_test/flutter_test.dart';

Map<String, dynamic> _figureJson({
  String id = 'fig_0001',
  String status = 'done',
  String? description = 'A branching tree over horizontal lines.',
  String? model = 'qwen3-vl:2b',
  String? caption,
  bool edited = false,
}) => {
  'id': id,
  'chapter': 4,
  'file': '$id.png',
  'status': status,
  if (description != null) 'description': description,
  if (model != null) 'model': model,
  if (caption != null) 'caption': caption,
  'edited': edited,
};

Map<String, dynamic> _chapterJson() => {
  'title': 'Natural Selection',
  'blocks': [
    {
      'type': 'paragraph',
      'id': 'b1',
      'sentences': [
        {'id': 's1', 'text': 'The accompanying diagram will aid us.'},
      ],
    },
    {'type': 'figure', 'id': 'b2', 'figure_id': 'fig_0001'},
    {
      'type': 'paragraph',
      'id': 'b3',
      'sentences': [
        {'id': 's2', 'text': 'Let A to L represent the species of a genus.'},
      ],
    },
  ],
};

void main() {
  group('FigureInfo', () {
    test('reads every field the designs show', () {
      final f = FigureInfo.fromJson(_figureJson(caption: 'Figure 4.1'));
      expect(f.id, 'fig_0001');
      expect(f.chapter, 4);
      expect(f.file, 'fig_0001.png');
      expect(f.status, 'done');
      expect(f.caption, 'Figure 4.1');
      // Design 5 prints "Described by ..." and design 17 credits the model.
      expect(f.model, 'qwen3-vl:2b');
      expect(f.isDescribed, isTrue);
      expect(f.spoken, 'A branching tree over horizontal lines.');
    });

    test('a pending figure is not described', () {
      final f = FigureInfo.fromJson(
        _figureJson(status: 'pending', description: null),
      );
      expect(f.isDescribed, isFalse);
      expect(f.spoken, '');
    });

    test('a skipped figure is not described', () {
      expect(
        FigureInfo.fromJson(_figureJson(status: 'skipped', description: null))
            .isDescribed,
        isFalse,
      );
    });

    test('done but blank is not described either', () {
      // Stage 4 should never write this, but a blank description read aloud
      // would be a figure announced and then silence.
      expect(
        FigureInfo.fromJson(_figureJson(description: '   ')).isDescribed,
        isFalse,
      );
    });

    test('a package made before Phase 5 has no model or edited flag', () {
      final f = FigureInfo.fromJson({
        'id': 'fig_0002',
        'chapter': 1,
        'file': 'fig_0002.png',
        'status': 'skipped',
      });
      expect(f.model, isNull);
      expect(f.edited, isFalse);
      expect(f.description, isNull);
    });
  });

  group('the Reader text', () {
    test('a figure shows the words the voice is saying', () {
      final content = ChapterContent.fromJson(
        _chapterJson(),
        figures: {'fig_0001': 'A branching tree over horizontal lines.'},
      );
      final figure = content.units.firstWhere((u) => u.id == 'fig_0001');
      // Not "[figure]": the audio says the description, so the read-along
      // highlight has to sit on the description.
      expect(figure.text, 'A branching tree over horizontal lines.');
    });

    test('an undescribed figure falls back to the placeholder', () {
      final content = ChapterContent.fromJson(_chapterJson());
      final figure = content.units.firstWhere((u) => u.id == 'fig_0001');
      expect(figure.text, '[figure]');
    });

    test('the figure keeps its place in reading order', () {
      final content = ChapterContent.fromJson(
        _chapterJson(),
        figures: {'fig_0001': 'A described figure.'},
      );
      expect(content.units.map((u) => u.id), ['s1', 'fig_0001', 's2']);
    });

    test('a figure id that is not in figures.json is harmless', () {
      final content = ChapterContent.fromJson(
        _chapterJson(),
        figures: {'fig_9999': 'Some other figure.'},
      );
      expect(
        content.units.firstWhere((u) => u.id == 'fig_0001').text,
        '[figure]',
      );
    });
  });
}
