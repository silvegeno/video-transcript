"""Живой замер чистки на реальной записи: принимаемость блоков, время, цена."""
import os
import sys
import time

sys.path.insert(0, '.')

for line in open(os.path.expanduser('~/AppData/Local/hermes/.env'), encoding='utf-8'):
    line = line.strip()
    if line.startswith('HERMES_CUSTOM_API_NORMAHUB_CC_API_KEY='):
        os.environ['POLISH_API_KEY'] = line.split('=', 1)[1].strip().strip('"')

from app import polish  # noqa: E402
import json  # noqa: E402

meeting_id = sys.argv[1]
model = sys.argv[2] if len(sys.argv) > 2 else 'glm-5.3-flash'
data = json.load(open(f'data/meetings/{meeting_id}.json', encoding='utf-8'))
utterances = data['transcript']['utterances']
print('reплик', len(utterances), 'тип', data.get('recording_type'))

started = time.time()
result = polish.polish_transcript(utterances, recording_type=data.get('recording_type') or 'dialog',
                                  model=model, timeout=300)
elapsed = time.time() - started
src_words = sum(len(polish.normalize(u.get('text') or '')) for u in utterances)
out_words = sum(len(polish.normalize(b['text'])) for b in result['blocks'])
print(f"blocks {result['chunks']} failed {result['chunks_failed']} time {elapsed:.1f}s")
print('words', src_words, '->', out_words, f"({100 * (src_words - out_words) / max(1, src_words):.1f}% removed)")
print('usage', json.dumps(result['usage']))
print('failures', json.dumps(result['failures'][:6], ensure_ascii=False))
print('--- первые абзацы ---')
for block in result['blocks'][:3]:
    print(block['text'][:700])
    print()
