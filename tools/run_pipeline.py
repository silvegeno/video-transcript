"""Run the stage-2 pipeline and save inspectable artifacts."""
import argparse
import json
import os
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from dotenv import load_dotenv
from app import storage
from app.processing import process_video
from app.stt import STTError


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('video', type=Path)
    parser.add_argument('--out', type=Path, default=Path('reports/stage2'))
    parser.add_argument('--keep-json', action='store_true', help='сохранить JSON встречи также рядом с отчётом')
    args = parser.parse_args()
    load_dotenv(ROOT / '.env', override=False)
    meeting = storage.create_meeting(args.video.name)
    started = time.monotonic()
    try:
        result = process_video(args.video)
        meeting.update(result, status='done')
        storage.save(meeting)
    except Exception as exc:
        code = exc.code if isinstance(exc, STTError) else 'provider_error'
        detail = str(exc).replace(os.environ.get('OPENROUTER_API_KEY', '\0'), '[скрыто]')
        meeting.update(status='error', error={'code': code, 'message': detail, 'detail': detail})
        storage.save(meeting)
        print(f'{code}: {detail}', file=sys.stderr)
        return 2
    elapsed = time.monotonic() - started
    target = args.out / args.video.stem
    target.mkdir(parents=True, exist_ok=True)
    transcript, summary = result['transcript'], result['summary']
    for name, data in [('transcript', transcript), ('summary', summary)]:
        (target / f'{name}.json').write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    if args.keep_json:
        (target / 'meeting.json').write_text(json.dumps(meeting, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    total_cost = transcript['usage']['cost'] + summary['usage']['cost']
    lines = [f"Файл: {args.video.name}", f"Длительность: {transcript['audio_duration']:.2f} с",
             f"Кусков: {len(transcript['chunks'])}", f"Модель STT: {transcript['model_used']}",
             f"Реплик: {len(transcript['utterances'])}", f"Говорящих: {len(transcript['speakers'])}",
             f"Стоимость STT: ${transcript['usage']['cost']:.8f}",
             f"Стоимость конспекта: ${summary['usage']['cost']:.8f}", f'Всего: ${total_cost:.8f}',
             f'Время: {elapsed:.2f} с', f"ID встречи: {meeting['id']}"]
    lines += [f"Кусок {c['index']}: offset={c['offset']:.2f}, model={c['model']}, cost=${c['cost']:.8f}, local={c['speakers_local']}, global={c['speakers_global']}" for c in transcript['chunks']]
    lines += ['', 'КОНСПЕКТ', json.dumps(summary, ensure_ascii=False, indent=2)]
    (target / 'report.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines))
    print(f'Артефакты: {target}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
