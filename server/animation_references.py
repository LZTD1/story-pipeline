"""Curated visual-only animation references; never accept arbitrary file paths."""
from pathlib import Path

import prompts

REFERENCE_ID = 'voice-from-train'


def normalize(value):
    value = value or ''
    if value not in ('', REFERENCE_ID):
        raise ValueError('Неизвестный референс анимации')
    return value


def prompt(value):
    if not normalize(value):
        return ''
    code = (Path(__file__).parent / 'references' / 'voice-from-train.js').read_text(encoding='utf-8')
    return '\n' + prompts.render('animationReferencePrompt', code=code)
