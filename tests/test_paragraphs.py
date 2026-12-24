"""Разбиение расшифровки на абзацы: границы расставляются, текст не меняется."""
import re

from app import paragraphs


def _words(text):
    return re.findall(r"[0-9a-zа-я]+", text.casefold())


def test_split_sentences_keeps_abbreviations_and_initials():
    text = 'Срок, т. е. три года. А. Иванов считает иначе. Дальше — проект.'
    sentences = paragraphs.split_sentences(text)
    assert sentences[0].startswith('Срок, т. е. три года.')
    assert sentences[1].startswith('А. Иванов')


def test_short_text_is_single_paragraph():
    text = 'Первое предложение. Второе предложение. Третье.'
    assert paragraphs.split_paragraphs(text) == [text]


def test_split_keeps_every_word_and_punctuation():
    text = ('У нас есть информационная система, которая работает. '
            'Она защищена по требованиям приказа. Категория вторая, объект значимый. '
            'На этапе аттестации работает отдельная комиссия, она проверяет документы. '
            'А теперь поговорим про эксплуатацию. Её ведёт дежурная смена, у смены есть инструкции. '
            'Смена делает обходы и пишет журнал, журнал хранится в сейфе. '
            'Отдельно обсудим модернизацию, это другая история. Модернизация меняет состав системы. '
            'После модернизации нужна повторная аттестация, иначе объект уязвим. '
            'Так что сроки опять сдвигаются вправо.')
    result = paragraphs.split_paragraphs(text, min_chars=80, max_chars=300)
    assert len(result) > 1
    assert _words(' '.join(result)) == _words(text)
    assert all(len(part) <= 300 for part in result)


def test_punctuation_free_text_is_split_into_paragraphs():
    """Whisper large-v3 иногда возвращает текст без точек: абзацы всё равно нужны."""
    text = ' '.join(['слово'] * 2000)
    result = paragraphs.split_paragraphs(text, min_chars=80, max_chars=300)
    assert len(result) > 1
    assert _words(' '.join(result)) == _words(text)
    assert all(len(part) <= 300 for part in result)


def test_audience_question_starts_paragraph():
    text = ('Мы разобрали категорирование и сроки, теперь смотрим дальше. '
            'Акт подписан, сведения ушли во ФСТЭК, ответ получен. '
            'Уважаемые слушатели, как вы считаете, сколько времени даётся на создание системы? '
            'Напишите, пожалуйста, в чат, у нас есть разные мнения. '
            'Потом разберём, что отвечает регулятор, и сверим позиции. '
            'Позиция регулятора в этом году стала жёстче, сроки сжались. '
            'Это касается и тех, кто ещё не создал систему, и тех, кто её переделывает.')
    result = paragraphs.split_paragraphs(text, min_chars=80, max_chars=400)
    assert any(part.startswith('Уважаемые слушатели') for part in result)


def test_split_blocks_joins_same_speaker_and_respects_blank_lines():
    blocks = [
        {'speaker': 0, 'text': 'Первая часть лекции про сроки и категорирование объектов. ' * 10},
        {'speaker': 0, 'text': 'Продолжение той же лекции, теперь про аттестацию и приказы. ' * 10},
        {'speaker': 1, 'text': 'Вопрос из зала: когда аттестация?'},
        {'speaker': 0, 'text': 'После аттестации объект вводят в эксплуатацию.\n\nОтдельно про модернизацию: она требует новых документов.'},
    ]
    result = paragraphs.split_blocks(blocks)
    speakers = [p['speaker'] for p in result]
    assert speakers[0] == 0 and speakers[-1] == 0
    assert 1 in speakers
    question = next(i for i, p in enumerate(result) if p['speaker'] == 1)
    assert result[question]['text'] == 'Вопрос из зала: когда аттестация?'
    assert sum(1 for p in result if p['speaker'] == 1) == 1
    assert all(p['text'] for p in result)
    assert all(len(p['text']) <= paragraphs.MAX_CHARS for p in result)
