"""Собирает учебные записи для испытаний: русский диалог двух голосов и монолог.

Синтез локальный (piper), голоса лежат в models/. Скачать один раз:

  curl -L -o models/ru_RU-irina-medium.onnx \
    https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx
  curl -L -o models/ru_RU-irina-medium.onnx.json \
    https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/irina/medium/ru_RU-irina-medium.onnx.json
  curl -L -o models/ru_RU-dmitri-medium.onnx \
    https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/dmitri/medium/ru_RU-dmitri-medium.onnx
  curl -L -o models/ru_RU-dmitri-medium.onnx.json \
    https://huggingface.co/rhasspy/piper-voices/resolve/main/ru/ru_RU/dmitri/medium/ru_RU-dmitri-medium.onnx.json

Запуск: python tools/make_sample.py
Результат: samples/meeting_dialog.mp4, samples/meeting_dialog.webm, samples/monologue.mp4
"""

from __future__ import annotations

import pathlib
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"
MODELS = ROOT / "models"

VOICE_A = MODELS / "ru_RU-irina-medium.onnx"
VOICE_B = MODELS / "ru_RU-dmitri-medium.onnx"

# Диалог двух участников: содержание, решения, задачи и открытые вопросы звучат
# явно, чтобы конспект можно было сверить с эталоном в docs/samples.md.
DIALOG: list[tuple[str, str]] = [
    ("A", "Привет. Давай обсудим запуск нового сайта, у нас встреча на двадцать минут."),
    ("B", "Привет. Я посмотрел прототип главной страницы, в целом структура устраивает, но нет блока с ценами."),
    ("A", "Согласна, блок с ценами нужен. Там три тарифа: базовый, расширенный и корпоративный."),
    ("B", "Хорошо. Тогда я добавлю блок с ценами до пятницы, а тексты для тарифов кто готовит?"),
    ("A", "Тексты на мне, я подготовлю описания тарифов к четвергу."),
    ("B", "Договорились. Ещё вопрос по домену: оставляем старый адрес или регистрируем новый?"),
    ("A", "Домен пока оставляем старый, у него есть история и поисковые позиции. Это решение фиксируем."),
    ("B", "Принято. Тогда по аналитике: подключаем Яндекс Метрику сразу или после запуска?"),
    ("A", "Метрику ставим сразу, до запуска, иначе не увидим первые переходы. Это тоже решение."),
    ("B", "Логично. По бюджету: смета на дизайн и вёрстку была сорок тысяч, в неё укладываемся?"),
    ("A", "Пока да, но если понадобится дополнительный баннер, это ещё пять тысяч. Пока это открытый вопрос, решим после макетов."),
    ("B", "Понял, вопрос по баннеру оставляем открытым. Что с мобильной версией?"),
    ("A", "Мобильная версия входит в вёрстку, отдельно платить не нужно."),
    ("B", "Тогда я к среде проверю вёрстку на телефоне и напишу, что поехало. Это моя задача."),
    ("A", "Отлично. И ещё: нужно решить, кто пишет письмо клиенту о дате запуска."),
    ("B", "Давай ты напишешь, у тебя лучше получается формулировать сроки. Отправляем в понедельник."),
    ("A", "Хорошо, письмо напишу и отправлю в понедельник."),
    ("B", "Тогда подведу итог. Решили: домен оставляем старый, Метрику ставим до запуска, цены добавляем в прототип."),
    ("A", "Задачи: тебе цены до пятницы и проверка мобильной вёрстки к среде, мне тексты тарифов к четвергу и письмо клиенту в понедельник."),
    ("B", "Открытым остаётся только вопрос с баннером и пятью тысячами. Созваниваемся в понедельник после письма."),
    ("A", "Договорились, до понедельника."),
]

MONOLOGUE: list[tuple[str, str]] = [
    ("A", "Записываю короткую заметку по вчерашней встрече, чтобы ничего не забыть."),
    ("A", "Мы обсуждали оформление договора с подрядчиком. Юрист посмотрел документ и сказал, что формулировки по срокам нужно уточнить."),
    ("A", "Ещё говорили про цвета в новом фирменном стиле. Мнения разошлись, единого варианта пока нет."),
    ("A", "В целом встреча была ознакомительная, конкретных поручений никому не давали."),
]


def run(cmd: list[str]) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f"{' '.join(cmd)}\n{proc.stderr[-800:]}")


def synth_line(text: str, voice: pathlib.Path, out_wav: pathlib.Path, workdir: pathlib.Path) -> None:
    txt = workdir / f"{out_wav.stem}.txt"
    txt.write_text(text, encoding="utf-8")
    run([sys.executable, "-m", "piper", "-m", str(voice), "-f", str(out_wav),
         "-i", str(txt), "--length-scale", "1.0", "--sentence-silence", "0.15"])
    if not out_wav.exists() or out_wav.stat().st_size < 2000:
        raise RuntimeError(f"piper вернул пустой файл для: {text[:40]!r}")


def join_with_pauses(parts: list[pathlib.Path], workdir: pathlib.Path, sample_rate: int) -> pathlib.Path:
    silence = workdir / "silence.wav"
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r={sample_rate}:cl=mono",
         "-t", "0.45", str(silence)])
    listing = workdir / "concat.txt"
    lines: list[str] = []
    for part in parts:
        lines.append(f"file '{part.as_posix()}'")
        lines.append(f"file '{silence.as_posix()}'")
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
    merged = workdir / "merged.wav"
    run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
         "-c:a", "pcm_s16le", "-ar", str(sample_rate), "-ac", "1", str(merged)])
    return merged


def synth_script(script: list[tuple[str, str]], workdir: pathlib.Path) -> pathlib.Path:
    parts: list[pathlib.Path] = []
    for idx, (who, text) in enumerate(script):
        voice = VOICE_A if who == "A" else VOICE_B
        part = workdir / f"{idx:03d}.wav"
        synth_line(text, voice, part, workdir)
        parts.append(part)
        print(f"  {idx + 1}/{len(script)} ok", flush=True)
    return join_with_pauses(parts, workdir, 22050)


def wrap_video(audio: pathlib.Path, out: pathlib.Path, fmt: str) -> None:
    video_codec = (["-c:v", "libvpx", "-b:v", "200k"] if fmt == "webm"
                   else ["-c:v", "libx264", "-preset", "veryfast"])
    audio_codec = (["-c:a", "libopus", "-b:a", "48k"] if fmt == "webm"
                   else ["-c:a", "aac", "-b:a", "96k"])
    run(["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=0x1e2430:s=640x360:r=10",
         "-i", str(audio), "-shortest", *video_codec, *audio_codec,
         "-pix_fmt", "yuv420p", str(out)])


def main() -> int:
    for voice in (VOICE_A, VOICE_B):
        if not voice.exists():
            print(f"нет модели {voice}. Скачайте голоса по инструкции в docstring.", file=sys.stderr)
            return 2

    SAMPLES.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        work = pathlib.Path(tmp)

        dialog_dir = work / "dialog"
        dialog_dir.mkdir()
        dialog_audio = synth_script(DIALOG, dialog_dir)
        wrap_video(dialog_audio, SAMPLES / "meeting_dialog.mp4", "mp4")
        wrap_video(dialog_audio, SAMPLES / "meeting_dialog.webm", "webm")

        mono_dir = work / "mono"
        mono_dir.mkdir()
        mono_audio = synth_script(MONOLOGUE, mono_dir)
        wrap_video(mono_audio, SAMPLES / "monologue.mp4", "mp4")

    for name in ("meeting_dialog.mp4", "meeting_dialog.webm", "monologue.mp4"):
        path = SAMPLES / name
        probe = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration,size",
             "-of", "csv=p=0", str(path)],
            capture_output=True, text=True,
        )
        print(f"{name}: {probe.stdout.strip()} (duration_s,bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
