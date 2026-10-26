# CS2 Grenade Finder — прототип

Прототип Workshop-карты для поиска новых раскидок:

1. игрок включает режим `grenade_finder_start`;
2. призрачная граната управляется перед игроком клавишами движения;
3. точка фиксируется командой `grenade_finder_target`;
4. скрипт перебирает позиции, углы, движение и jumpthrow;
5. найденные варианты показываются линиями и текстом;
6. `grenade_finder_test` запускает настоящий projectile с найденными параметрами.

## Установка

Создай addon в:

```text
Counter-Strike Global Offensive/content/csgo_addons/grenade_finder/
```

Скопируй `scripts/grenade_finder.js` в его `maps/scripts/`, добавь в Hammer:

- `point_script` с `cs_script = maps/scripts/grenade_finder.js`;
- сущность-модель с именем `gf_ghost_grenade`;
- `custom_hud_layout` (опционально) с именем `gf_hud`.

Модель-призрак нужна только для визуализации. Если её нет, скрипт всё равно работает и рисует debug-сферу/траекторию.

Запусти карту с `sv_cheats 1`. Команды:

```text
grenade_finder_start
grenade_finder_target
grenade_finder_search flash
grenade_finder_test 0
grenade_finder_reset
```

В режиме полёта граната перемещается относительно взгляда игрока: `W/S`, `A/D`, `Space/CTRL`.
Точка, где она находится, считается желаемой точкой детонации. Поиск пока намеренно ограничен
радиусом 768 units вокруг цели — это быстрый первый прототип, а не готовый промышленный solver.

## Ограничения прототипа

- Для автоматического поиска используется собственная ballistics-модель и `TraceLine`.
- Реальный projectile после теста является источником истины: физика CS2 может отличаться от модели.
- Если ошибка больше 48 units, результат помечается как приблизительный.
- Типы гранат: `flash`, `he`, `smoke`, `molotov`, `incendiary`, `decoy`.
- Управление HUD оставлено через команды, потому что конкретный набор Panorama-панелей зависит от карты.

После проверки алгоритма следующим шагом будет добавить полноценный HUD и сохранение найденных lineups через `SetSaveData`.
