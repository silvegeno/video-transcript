"""Run one transcription and save its result and measurement."""
import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv
from app.stt import STTError, transcribe


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('video', type=Path)
    parser.add_argument('--out', type=Path, default=ROOT / 'reports' / 'stage1')
    args = parser.parse_args()
    load_dotenv(ROOT / '.env', override=False)
    start = time.monotonic()
    try:
        result = transcribe(args.video)
    except (STTError, OSError, ValueError, KeyError, TypeError) as exc:
        print(str(exc), file=sys.stderr)
        return 2
    elapsed = time.monotonic() - start
    args.out.mkdir(parents=True, exist_ok=True)
    transcript = args.out / f'{args.video.stem}.transcript.json'
    report = args.out / f'{args.video.stem}.report.md'
    transcript.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    cost = result['usage'].get('cost', 'не указана')
    lines = ['# Результат распознавания', '', '| Показатель | Значение |', '|---|---|',
             f'| Файл | {args.video.name} |', f"| Длительность, с | {result['audio_duration']:.2f} |",
             f"| Модель | {result['model_used']} |", f"| Реплик | {len(result['utterances'])} |",
             f"| Говорящих | {len(result['speakers'])} |", f'| Стоимость, $ | {cost} |',
             f'| Время обработки, с | {elapsed:.2f} |', '', 'Первые три реплики:', '']
    lines += [f"- {u['speaker']}: {u['text']}" for u in result['utterances'][:3]]
    report.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines))
    print(f'Результат: {transcript}\nОтчёт: {report}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
