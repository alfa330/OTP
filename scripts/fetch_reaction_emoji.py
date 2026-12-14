# -*- coding: utf-8 -*-
"""Картинки и анимации реакций «Доски почёта» — в public/reactions.

Набор реакций — honor_board/reactions.py (стандартные реакции Telegram, кроме 🖕).
Анимации Telegram — его собственность, их не берём: здесь открытый набор
Google Noto Emoji —
  * анимация (Lottie JSON) — Noto Emoji Animation, CC BY 4.0;
  * картинка (SVG) — Noto Emoji, Apache License 2.0.
Источник и лицензии записаны рядом с файлами, в public/reactions/LICENSE.txt.

Файлы лежат в репозитории, а не грузятся у сотрудника с серверов Google: доска
не зависит от чужого сервера, а браузер не сообщает ему, кто её открыл.

Числа анимации округляются до трёх знаков: холст анимации — 1024 точки, тысячная
доля точки на экране не видна, а файл становится заметно меньше.

Запуск (нужен интернет):  python3 scripts/fetch_reaction_emoji.py
"""

import json
import os
import re
import sys
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from honor_board.reactions import REACTIONS, STATIC_ONLY  # noqa: E402

OUT = os.path.join(ROOT, 'public', 'reactions')
BASE = 'https://fonts.gstatic.com/s/e/notoemoji/latest/{code}/{name}'

LICENSE = """Картинки и анимации реакций «Доски почёта» iCORE.

Анимации (*.json, Lottie): Noto Emoji Animation, Google — CC BY 4.0
  https://googlefonts.github.io/noto-emoji-animation/
  https://creativecommons.org/licenses/by/4.0/
  Изменения: числа округлены до трёх знаков после запятой; у 🕊️ ссылки
  масок на контуры перьев (выражения After Effects) заменены копией контуров.

Картинки (*.svg): Noto Emoji, Google — Apache License 2.0
  https://github.com/googlefonts/noto-emoji
  https://www.apache.org/licenses/LICENSE-2.0

Набор реакций повторяет стандартные реакции Telegram; анимации и картинки
Telegram здесь не используются. Скачивает scripts/fetch_reaction_emoji.py.
"""


def _get(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'icore-reactions-fetch'})
    with urllib.request.urlopen(request, timeout=30) as response:
        return response.read()


def _round(value):
    if isinstance(value, float):
        rounded = round(value, 3)
        return int(rounded) if rounded == int(rounded) else rounded
    if isinstance(value, list):
        return [_round(item) for item in value]
    if isinstance(value, dict):
        return {key: _round(item) for key, item in value.items()}
    return value


_PATH_LINK = re.compile(
    r"^var \$bm_rt;\s*\$bm_rt = thisComp\.layer\('([^']*)'\)\.content\('([^']*)'\)\.content\('([^']*)'\)\.path;?\s*$")


def _shape_path(layer, group_name, path_name):
    for group in layer.get('shapes') or []:
        if group.get('nm') == group_name and group.get('ty') == 'gr':
            for item in group.get('it') or []:
                if item.get('nm') == path_name and item.get('ty') == 'sh':
                    return item.get('ks')
    return None


def _bake_path_links(data):
    """Плеер берёт облегчённую сборку lottie-web — без выражений After Effects
    (они исполняются через eval). У голубя 🕊️ выражения только ссылаются на
    контур другого слоя: «маска пера = контур пера». Такую ссылку можно запечь —
    положить на место выражения копию кадров того контура. Другое выражение —
    ошибка: скрипт не выпустит анимацию, которая сломается в плеере."""
    def comps():
        yield data.get('layers') or []
        for asset in data.get('assets') or []:
            if 'layers' in asset:
                yield asset['layers']

    def walk(node, layers):
        if isinstance(node, list):
            for item in node:
                walk(item, layers)
            return
        if not isinstance(node, dict):
            return
        expression = node.get('x')
        if isinstance(expression, str):
            match = _PATH_LINK.match(expression)
            source = None
            if match:
                layer = next((item for item in layers if item.get('nm') == match.group(1)), None)
                source = _shape_path(layer, match.group(2), match.group(3)) if layer else None
            if source is None:
                raise SystemExit(f'Неизвестное выражение в анимации: {expression[:120]!r}')
            node.clear()
            node.update(json.loads(json.dumps(source)))
            return
        for value in node.values():
            walk(value, layers)

    for layers in comps():
        walk(layers, layers)
    return data


def main():
    os.makedirs(OUT, exist_ok=True)
    total = 0
    for code, emoji in REACTIONS:
        svg = _get(BASE.format(code=code, name='emoji.svg'))
        with open(os.path.join(OUT, f'{code}.svg'), 'wb') as handle:
            handle.write(svg)
        total += len(svg)
        if code not in STATIC_ONLY:
            data = _round(_bake_path_links(json.loads(_get(BASE.format(code=code, name='lottie.json')))))
            body = json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
            with open(os.path.join(OUT, f'{code}.json'), 'wb') as handle:
                handle.write(body)
            total += len(body)
        print(code, emoji)
    with open(os.path.join(OUT, 'LICENSE.txt'), 'w', encoding='utf-8') as handle:
        handle.write(LICENSE)
    print(f'{len(REACTIONS)} реакций, {total / 1024 / 1024:.1f} МБ → {OUT}')


if __name__ == '__main__':
    main()
