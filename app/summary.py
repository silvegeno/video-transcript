"""Strictly validated meeting notes from an ordered transcript."""
import json
import os
import re

import httpx
from app.stt import STTError


def normalize(value):
    return ' '.join(value.casefold().replace('ё', 'е').split())


def transcript_text(utterances, speaker_labels=None, recording_type='dialog'):
    labels = speaker_labels or {}
    lines = []
    for item in utterances:
        speaker = item['speaker']
        if recording_type == 'lecture' and speaker is None:
            lines.append(item['text'])
            continue
        name = labels.get(str(speaker), f'Спикер {speaker + 1}' if isinstance(speaker, int) else 'Спикер не определён')
        lines.append(f"{name}: {item['text']}")
    return '\n'.join(lines)


def parse_summary(content, transcript):
    content = re.sub(r'^\s*```(?:json)?\s*|\s*```\s*$', '', content, flags=re.I)
    data = json.loads(content)
    if not isinstance(data, dict) or set(data) != {'summary', 'decisions', 'tasks', 'open_questions'}:
        raise ValueError('неверные поля конспекта')
    if not isinstance(data['summary'], str):
        raise ValueError('summary должен быть строкой')
    for name, fields in [('decisions', {'text', 'speaker'}), ('tasks', {'text', 'owner', 'deadline'}),
                         ('open_questions', {'text', 'speaker'})]:
        if not isinstance(data[name], list):
            raise ValueError(f'{name} должен быть массивом')
        for item in data[name]:
            if not isinstance(item, dict) or set(item) != fields or not isinstance(item['text'], str):
                raise ValueError(f'неверный элемент {name}')
            if any(item[field] is not None and not isinstance(item[field], str) for field in fields - {'text'}):
                raise ValueError(f'неверный тип поля {name}')
    dropped = []
    source = normalize(transcript)
    for index, task in enumerate(data['tasks']):
        for field in ('owner', 'deadline'):
            value = task[field]
            if value is not None and (not normalize(value) or normalize(value) not in source):
                dropped.append({'task_index': index, 'field': field, 'value': value})
                task[field] = None
    return data, dropped


def make_summary(utterances, speaker_labels=None, recording_type='dialog'):
    text = transcript_text(utterances, speaker_labels, recording_type)
    lecture = recording_type == 'lecture'
    model = os.environ.get('SUMMARY_MODEL', 'google/gemini-2.5-flash')
    key = os.environ.get('OPENROUTER_API_KEY', '')
    if not key:
        raise STTError('summary_failed', 'Не задан ключ OpenRouter для конспекта.')
    prompt = ('Составь конспект по расшифровке на русском языке. Не добавляй имена, сроки, суммы или факты, '
              'которых нет в расшифровке. Пустой раздел — пустой массив. Верни только JSON: '
              '{"summary":"2-4 абзаца", "decisions":[{"text":"...","speaker":"Спикер 1"}], '
              '"tasks":[{"text":"...","owner":null,"deadline":null}], '
              '"open_questions":[{"text":"...","speaker":"Спикер 1"}]}. '
              'В решения включай все принятые договорённости, включая подтверждённые в ходе обсуждения, '
              'даже если они названы задачами. Объединяй повторные упоминания одного поручения в одну задачу. '
              'Решения — только договорённости участников встречи о совместных действиях; советы, прогнозы и '
              'личные мнения не являются решениями. Открытые вопросы — только оставшиеся без ответа или '
              'явно отложенные; не перечисляй вопросы интервью, на которые был дан ответ. '
              'Для owner используй метку говорящего из расшифровки, если исполнитель явно установлен, '
              'иначе null; не используй местоимения. Для deadline используй точное выражение из расшифровки или null.'
              + (' Это запись лекции: говорит один человек, разметки говорящих нет — в полях speaker всегда null.'
                 if lecture else '')
              + '\n\nРасшифровка:\n' + text)
    usage = {'cost': 0}
    for attempt in (1, 2):
        try:
            response = httpx.post('https://openrouter.ai/api/v1/chat/completions',
                                  headers={'Authorization': f'Bearer {key}'}, timeout=300,
                                  json={'model': model, 'temperature': 0.2, 'max_tokens': 2000,
                                        'response_format': {'type': 'json_object'},
                                        'messages': [{'role': 'user', 'content': prompt}]})
            if response.is_error:
                raise STTError('summary_failed', f'Ошибка конспекта HTTP {response.status_code}: {response.text.replace(key, "[скрыто]")}')
            payload = response.json()
            usage['cost'] += (payload.get('usage') or {}).get('cost') or 0
            parsed, dropped = parse_summary(payload['choices'][0]['message']['content'], text)
            return {**parsed, 'dropped_fields': dropped, 'model': model, 'usage': usage, 'attempts': attempt}
        except (ValueError, KeyError, TypeError, IndexError) as exc:
            if attempt == 2:
                raise STTError('summary_failed', 'Модель дважды вернула некорректный конспект.') from exc
        except httpx.RequestError as exc:
            raise STTError('summary_failed', f'Сервис конспекта недоступен: {exc}') from exc
