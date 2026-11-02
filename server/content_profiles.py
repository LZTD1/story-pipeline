"""Story-scoped editorial presets, separate from visual style."""
import prompts

# Названия категорий; инструкции редактируются в настройках (prompts.py).
CATEGORIES = {key: label for key, (label, _) in prompts.PROFILE_INSTRUCTIONS.items()}
TONES = {'engaging': 'Увлекательный', 'funny': 'Смешной', 'serious': 'Серьёзный', 'warm': 'Тёплый', 'tense': 'Тревожный', 'mixed': 'Смешанный'}
DELIVERY = {'you': 'Обращение к зрителю на «вы»', 'hero': 'История героя', 'explain': 'Объяснение явления'}


def validate_interactive(text):
    """The audience prompt must be spoken, not hidden in credits."""
    spoken = text.rsplit('Титры:', 1)[0].strip()
    ending = spoken[-600:].lower()
    if '?' not in ending or 'комментари' not in ending:
        return ['Заверши озвучиваемый текст вопросом о дальнейшем действии и призывом написать в комментариях']
    return []


def normalize(value):
    value = value or {}
    result = {k: str(value.get(k, default)).strip() for k, default in
              [('category', 'whatif'), ('tone', 'engaging'), ('delivery', 'you'), ('topic', '')]}
    for key, choices in [('category', CATEGORIES), ('tone', TONES), ('delivery', DELIVERY)]:
        if result[key] not in choices:
            raise ValueError('Неизвестное значение: ' + key)
    result['topic'] = result['topic'][:2000]
    return result


def prompt(value):
    p = normalize(value)
    return prompts.render('contentProfilePrompt', category=CATEGORIES[p['category']],
                          instruction=prompts.text(prompts.profile_key(p['category'])),
                          tone=TONES[p['tone']], delivery=DELIVERY[p['delivery']],
                          topic=p['topic'] or prompts.text('contentProfileNoTopic'))
