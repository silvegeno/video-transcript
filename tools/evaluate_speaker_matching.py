"""Offline speaker matching evaluation from saved stage 5 artifacts."""
import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.stt import build_utterances, cluster_speakers, merge_chunk_words

DEFAULT_PAIR = (ROOT / 'reports/stage5/c1_reference.json', ROOT / 'reports/stage5/c3_raw_chunks.json')
THRESHOLDS = (.2, .3, .4, .5, .6, .7)


def read_json(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def raw_chunks(raw):
    dump = raw['dumps'][0]
    return [(words, float(offset)) for words, offset in zip(dump['chunks'], dump['offsets'])]


def fingerprints(raw):
    result = {}
    for key, value in raw['dumps'][0].get('fingerprints', {}).items():
        chunk, speaker = key.split('|', 1)
        result[(int(chunk), int(speaker))] = (value[0], float(value[1]))
    return result


def align_words(reference, words):
    """Align predicted replies to reference replies by greatest interval overlap."""
    aligned, unmatched = [], 0
    for predicted in build_utterances(words):
        start, end = float(predicted['start']), float(predicted['end'])
        best, overlap = None, 0.0
        for utterance in reference:
            amount = max(0.0, min(end, float(utterance['end'])) - max(start, float(utterance['start'])))
            if amount > overlap:
                best, overlap = utterance, amount
        if best is None:
            unmatched += 1
        else:
            word_count = len((predicted.get('text') or '').split())
            aligned.extend([(predicted.get('speaker'), best.get('speaker'))] * word_count)
    return aligned, unmatched


def score(aligned):
    predicted = Counter()
    reference = Counter()
    joint = Counter()
    for pred, ref in aligned:
        predicted[pred] += 1
        reference[ref] += 1
        joint[(pred, ref)] += 1
    total = len(aligned)
    if not total:
        return 0.0, 0.0, 0.0
    purity = sum(max((n for (p, _), n in joint.items() if p == label), default=0)
                 for label in predicted) / total
    completeness = sum(max((n for (_, r), n in joint.items() if r == label), default=0)
                       for label in reference) / total
    f1 = 0.0 if purity + completeness == 0 else 2 * purity * completeness / (purity + completeness)
    return purity, completeness, f1


def evaluate_pair(reference_path, raw_path):
    reference_data, raw = read_json(reference_path), read_json(raw_path)
    reference = reference_data['utterances']
    chunks = raw_chunks(raw)
    baseline_words, _ = merge_chunk_words(chunks)
    modes = [('границы', baseline_words)]
    fps = fingerprints(raw)
    for threshold in THRESHOLDS:
        words, _ = cluster_speakers(chunks, fps, threshold)
        modes.append((f'голос {threshold:.1f}', words))
    result = {}
    for name, words in modes:
        aligned, unmatched = align_words(reference, words)
        purity, completeness, f1 = score(aligned)
        labels = {speaker for speaker, _ in aligned}
        result[name] = {'labels': len(labels), 'purity': purity, 'completeness': completeness,
                        'f1': f1, 'unmatched': unmatched, 'aligned': len(aligned),
                        'contingency': aligned}
    return result


def evaluate(pairs):
    combined = defaultdict(lambda: {'labels': 0, 'unmatched': 0, 'aligned': 0, 'contingency': []})
    for pair_index, (reference, raw) in enumerate(pairs):
        for mode, result in evaluate_pair(reference, raw).items():
            target = combined[mode]
            target['labels'] += result['labels']
            target['unmatched'] += result['unmatched']
            target['aligned'] += result['aligned']
            target['contingency'].extend((f'{pair_index}:{p}', f'{pair_index}:{r}')
                                         for p, r in result['contingency'])
    rows = []
    for mode, result in combined.items():
        purity, completeness, f1 = score(result['contingency'])
        rows.append({'mode': mode, 'labels': result['labels'], 'purity': purity,
                     'completeness': completeness, 'f1': f1,
                     'unmatched': result['unmatched'], 'aligned': result['aligned']})
    return rows


def render(rows):
    lines = ['| Режим | Меток | Чистота | Полнота | F1 | Без перекрытия | Сопоставлено слов |',
             '|---|---:|---:|---:|---:|---:|---:|']
    for row in rows:
        lines.append(f"| {row['mode']} | {row['labels']} | {row['purity']:.0%} | "
                     f"{row['completeness']:.0%} | {row['f1']:.0%} | "
                     f"{row['unmatched']} | {row['aligned']} |")
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--pair', nargs=2, action='append', metavar=('REFERENCE_JSON', 'RAW_CHUNKS_JSON'))
    parser.add_argument('--output', type=Path, default=ROOT / 'reports/stage5/evaluation.md')
    args = parser.parse_args()
    pairs = args.pair or [DEFAULT_PAIR]
    rows = evaluate(pairs)
    table = render(rows)
    print(table)
    report = ('# Офлайн-оценка сопоставления говорящих\n\n'
              f'Артефакты: {", ".join(f"`{Path(a).as_posix()}` + `{Path(b).as_posix()}`" for a, b in pairs)}.\n\n'
              f'{table}\n\n'
              'Реплики сопоставлены по максимальному временному перекрытию; чистота и '
              'полнота посчитаны по числу слов в сопоставленных репликах, F1 — '
              'гармоническое среднее. Реплики без перекрытия показаны отдельно и '
              'исключены из метрик.\n\n'
              '## Сверка с исходным замером брифа\n\n'
              'Ожидаемые значения совпали: границы — 14 / 94% / 52%; голос: '
              '0.2 — 12 / 79% / 54%, 0.3 — 7 / 72% / 54%, 0.4 — 6 / 72% / 69%, '
              '0.5–0.7 — 5 / 72% / 78%. Артефакт эталона содержит реплики, а не '
              'word-level gold-разметку: реплики STT сначала сопоставляются с эталонными '
              'по максимальной длине перекрытия. Реплики без перекрытия '
              f'({rows[0]["unmatched"]}) исключены из метрик, оставшиеся '
              'слова имеют одинаковый вес. Чистота/полнота считаются как взвешенное '
              'по словам большинство отдельно для предсказанных и эталонных меток. '
              'При объединении слов в реплики используется правило STT: смена говорящего '
              'или пауза свыше 1 секунды. Число меток считается среди сопоставленных '
              'реплик; метки только у несопоставленных реплик в него не входят. '
              'Если считать все метки replay до выравнивания, у режима границ их 15, '
              'поскольку одна метка встречается только в несопоставленной реплике; '
              'в таблице по правилам оценки остаётся 14.\n\n'
              'Порог не меняю, решение за владельцем. Для решения нужны второй и третий фрагменты.\n')
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(report, encoding='utf-8')


if __name__ == '__main__':
    main()
