"""Curated visual-only animation references; never accept arbitrary file paths."""
from pathlib import Path

REFERENCE_ID = 'voice-from-train'


def normalize(value):
    value = value or ''
    if value not in ('', REFERENCE_ID):
        raise ValueError('Неизвестный референс анимации')
    return value


def prompt(value):
    if not normalize(value):
        return ''
    code = (Path(__file__).parent / 'references' / 'voice-from-train.js').read_text()
    return '''
ВИЗУАЛЬНЫЙ РЕФЕРЕНС: «Голос из поезда».
Используй код ниже как образец качества: слоистые векторные декорации,
параллакс, свет, артикуляция конечностей, мимика, локальные жесты и камера.
Адаптируй эти приёмы к утверждённому сценарию и выбранной палитре.
Не копируй поезд, персонажей, надписи, сюжет и тайминг референса, если их нет
в сценарии. Это образец, не новый контракт: возвращай только запрошенный
план или Canvas-функцию сцены, без DOM, плеера, озвучки и экспорта.
В ревью оценивай применение приёмов, а не сходство сюжета с референсом.
<visual-reference-code>
''' + code + '\n</visual-reference-code>'
