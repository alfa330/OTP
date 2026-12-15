# -*- coding: utf-8 -*-
"""Статья вики текстом Markdown (wiki/markdown_export.py).

Запрос Syntony 15.12.2026: «весь текст статьи в md, как его видит оператор
СЗоВ». Тесты чистые: ни базы, ни сети. Сторожится то, на чём перевод HTML →
Markdown теряет смысл молча:

  * крестик и галочку списка рисует CSS — без знака в тексте «так не говорим»
    читается как указание;
  * «<strong>Оператор: </strong>» с пробелом внутри Markdown жирным не считает;
  * объединённая клетка, таблица без шапки, вложенный список, второй
    нумерованный список подряд, продолжение счёта (start);
  * картинка, ролик, тренажёр — пометкой на своём месте, без адреса файла;
  * знаки разметки в самом тексте: экранируются, только когда их приняли бы за
    разметку, — «[имя водителя]» и номера телефонов остаются как написаны.

Тексты выдуманы.
"""

import re
import unittest

from wiki.markdown_export import article_markdown

PRIVATE = re.compile(r'https?://192\.168\.\S*')


def md(content, summary='', **options):
    return article_markdown({'content': content, 'summary': summary}, **options)


def items(*texts):
    return ''.join('<li><p>%s</p></li>' % text for text in texts)


class TextTests(unittest.TestCase):
    def test_headings_paragraphs_and_breaks(self):
        self.assertEqual(
            md('<h1>Раздел</h1><p>Первая<br>вторая</p><p></p><h2><strong>Подраздел</strong></h2><p>Текст</p>'),
            '# Раздел\n\nПервая  \nвторая\n\n## Подраздел\n\nТекст')

    def test_signs_pair_up_across_a_line_break(self):
        self.assertEqual(md('<p>*сноска<br>конец*</p>'), '\\*сноска  \nконец\\*')

    def test_two_breaks_in_a_row_are_a_new_paragraph(self):
        self.assertEqual(md('<p>Здравствуйте!<br><br>Ваш АВР готов.</p>'), 'Здравствуйте!\n\nВаш АВР готов.')

    def test_the_space_goes_out_of_bold(self):
        # Так написаны все фразы оператора; «**Оператор: **» Markdown не закроет.
        self.assertEqual(md('<p><strong>Оператор: </strong>Здравствуйте</p>'), '**Оператор:** Здравствуйте')
        self.assertEqual(md('<p>цена<strong> 500 ₸ </strong>сегодня</p>'), 'цена **500 ₸** сегодня')

    def test_bold_glued_to_a_word_after_punctuation_stays_plain_text(self):
        # «**Тариф:**10» Markdown покажет со звёздочками — лучше без выделения.
        self.assertEqual(md('<p><strong>Тариф:</strong>10 %</p>'), 'Тариф:10 %')
        self.assertEqual(md('<p><strong>Тариф</strong>: 10 %</p>'), '**Тариф**: 10 %')

    def test_marks_glued_to_each_other_keep_only_the_first(self):
        self.assertEqual(md('<p><strong>Итог</strong><em>сразу</em> дальше</p>'), '**Итог**сразу дальше')
        self.assertEqual(md('<p>🚗<strong>(важно)</strong></p>'), '🚗(важно)')

    def test_neighbours_of_one_kind_are_one_piece(self):
        self.assertEqual(md('<p><strong>Подпи</strong><b>сать</b></p>'), '**Подписать**')

    def test_marks_that_carry_meaning(self):
        self.assertEqual(md('<p><s>500 ₸</s> 300 ₸</p>'), '~~500 ₸~~ 300 ₸')
        self.assertEqual(md('<p><span style="text-decoration: line-through">старое</span></p>'), '~~старое~~')
        self.assertEqual(md('<p>10 м<sup>3</sup></p>'), '10 м<sup>3</sup>')
        self.assertEqual(md('<p><em>важно</em> и <code>a_b*c</code></p>'), '*важно* и `a_b*c`')

    def test_colour_and_underline_leave_the_text(self):
        self.assertEqual(md('<p><mark data-color="#fef08a">Ждёт</mark> <u>подписи</u></p>'), 'Ждёт подписи')

    def test_spaces_collapse_as_in_the_browser(self):
        self.assertEqual(md('<p>  11 000 ₸\n   за​ месяц </p>'), '11 000 ₸ за месяц')

    def test_summary_is_the_first_paragraph_unless_the_text_repeats_it(self):
        self.assertEqual(md('<p>Шаг 1.</p>', summary='Как подписать АВР.'), 'Как подписать АВР.\n\nШаг 1.')
        self.assertEqual(md('<p>Как <b>подписать</b> АВР.</p>', summary='Как подписать АВР'),
                         'Как **подписать** АВР.')
        self.assertEqual(md('', summary='Первая строка\nвторая'), 'Первая строка  \nвторая')

    def test_empty_article(self):
        self.assertEqual(md('<p></p><p><br></p>'), '')
        self.assertEqual(article_markdown({'content': None, 'summary': None}), '')

    def test_service_markup_is_not_text(self):
        self.assertEqual(md('<p>видно</p><!-- заметка --><script>alert(1)</script><style>p{}</style>'), 'видно')


class EscapeTests(unittest.TestCase):
    def test_ordinary_text_is_left_alone(self):
        for text in ('Здравствуйте, [имя водителя], вы из [название]?', '+7 707 555 00 01',
                     'почта test_park@example.kz или second_park@example.kz', 'ждать ~30 минут', 'рейтинг 4,5 * и выше',
                     'наберите *100#', '1. Назначение', '- устно'):
            self.assertEqual(md('<p>%s</p>' % text), text)

    def test_what_markdown_would_take_for_markup_is_escaped(self):
        for text, expected in (
                ('*важно* слово', r'\*важно\* слово'),
                ('30~40 или 50~60', r'30\~40 или 50\~60'),
                ('# не раздел', r'\# не раздел'),
                ('&gt; 5 лет стажа', r'\> 5 лет стажа'),
                ('+ 77075550001', r'\+ 77075550001'),
                ('* сноска', r'\* сноска'),
                ('[имя]: Иван', r'\[имя]: Иван'),
                ('[дата](время)', r'[дата\](время)'),
                ('&lt;b&gt; и `код`', r'\<b> и \`код\`'),
                ('~~~', r'\~~~')):
            self.assertEqual(md('<p>%s</p>' % text), expected, text)

    def test_a_dashed_line_does_not_turn_the_text_above_into_a_heading(self):
        self.assertEqual(md('<p>Итог<br>---</p>'), 'Итог  \n\\---')

    def test_a_star_next_to_bold_is_escaped(self):
        self.assertEqual(md('<p><strong>7075550001*</strong></p>'), r'**7075550001\***')

    def test_a_backslash_does_not_escape_the_wrapper(self):
        self.assertEqual(md('<p><strong>Anytime \\</strong> парк, C:\\Temp</p>'), '**Anytime \\\\** парк, C:\\Temp')

    def test_addresses_are_never_escaped(self):
        url = 'https://docs.example.kz/d/1B_x_y*z/edit?gid=0#gid=0'
        self.assertEqual(md('<p>*см.* %s</p>' % url), r'\*см.\* ' + url)


class ListTests(unittest.TestCase):
    def test_crosses_and_checks_are_written_out(self):
        self.assertEqual(md('<ul data-variant="crosses">%s</ul>' % items('Мы не сможем вас зарегистрировать')),
                         '- ✕ Мы не сможем вас зарегистрировать')
        self.assertEqual(md('<ul data-variant="checks">%s</ul>' % items('Паспорт', 'Права')),
                         '- ✓ Паспорт\n- ✓ Права')
        # Знак — только у своих пунктов, как в wiki-blocks.css.
        self.assertEqual(md('<ul data-variant="crosses"><li><p>А</p><ul>%s</ul></li></ul>' % items('Б')),
                         '- ✕ А\n  - Б')

    def test_the_mark_is_the_one_of_the_word_export(self):
        from wiki import docx_export, markdown_export
        source = open(docx_export.__file__, encoding='utf-8').read()
        self.assertIn("'bullet', '%s'" % markdown_export.CHECK, source)
        self.assertIn("'bullet', '%s'" % markdown_export.CROSS, source)

    def test_steps_numbers_and_continued_count(self):
        self.assertEqual(md('<ol data-variant="steps">%s</ol>' % items('Открыть', 'Нажать')),
                         '1. Открыть\n2. Нажать')
        self.assertEqual(md('<ol start="9">%s</ol>' % items('Девять', 'Десять')), '9. Девять\n10. Десять')

    def test_a_second_numbered_list_starts_its_own_count(self):
        # Иначе Markdown продолжил бы счёт первого: 1, 2, 3, 4.
        self.assertEqual(md('<ol>%s</ol><ol>%s</ol><ol>%s</ol>' % (items('а', 'б'), items('в', 'г'), items('д'))),
                         '1. а\n2. б\n\n1) в\n2) г\n\n1. д')

    def test_nested_list_and_a_picture_inside_an_item(self):
        self.assertEqual(
            md('<ol><li><p>Открыть</p><ul>%s</ul></li><li><p>Нажать</p><img src="/api/wiki/file/x"></li></ol>'
               % items('сайт', 'приложение')),
            '1. Открыть\n   - сайт\n   - приложение\n\n2. Нажать\n\n   [Изображение]')

    def test_heading_inside_an_item_is_not_a_section(self):
        self.assertEqual(md('<ul><li><h4>Шаг</h4><p>текст</p></li></ul>'), '- **Шаг**\n\n  текст')

    def test_stray_text_and_a_bare_nested_list_are_kept(self):
        self.assertEqual(md('<ul>\n<li>а</li>\n<ul><li>б</li></ul>\n</ul>'), '- а\n  - б')
        self.assertEqual(md('<ul>без пункта<!-- x --><li>а</li></ul>'), '- без пункта\n- а')

    def test_empty_items_do_not_shift_the_numbers(self):
        self.assertEqual(md('<ol>%s<li><p></p></li>%s</ol>' % (items('а'), items('в'))), '1. а\n3. в')


class BlockTests(unittest.TestCase):
    def test_note_is_a_quote_with_a_bold_title(self):
        self.assertEqual(
            md('<div data-wiki-block="note" data-tone="warn"><h4>Важно</h4><p>Не оплачивайте.</p>'
               '<ul>%s</ul></div><p>Дальше</p>' % items('раз')),
            '> **Важно**\n>\n> Не оплачивайте.\n>\n> - раз\n\nДальше')

    def test_one_cell_table_is_a_frame_too(self):
        table = '<table><tbody><tr><td><p><strong>⚠ ВАЖНО</strong></p><p>Проверьте.</p></td></tr></tbody></table>'
        self.assertEqual(md(table), '> **⚠ ВАЖНО**\n>\n> Проверьте.')
        # Рамка в рамке — одна рамка.
        self.assertEqual(md('<div data-wiki-block="note">%s</div>' % table), '> **⚠ ВАЖНО**\n>\n> Проверьте.')

    def test_collapsible_shows_its_title_and_its_content(self):
        body = '<div class="wiki-collapsible-content"><p>Текст внутри</p></div>'
        self.assertEqual(
            md('<details data-wiki-collapsible="true" data-title="Вопрос"><summary>Вопрос</summary>%s</details>' % body),
            '> **Вопрос**\n>\n> Текст внутри')
        # Без <summary> заголовок — в data-title.
        self.assertEqual(md('<div data-wiki-collapsible="true" data-title="Вопрос">%s</div>' % body),
                         '> **Вопрос**\n>\n> Текст внутри')

    def test_lead_is_ordinary_text(self):
        self.assertEqual(md('<div data-wiki-block="lead"><p>О чём статья.</p></div>'), 'О чём статья.')

    def test_cards_are_a_list_and_numbered_cards_keep_numbers(self):
        cards = ('<div data-wiki-block="card"><h4>Промокод</h4><p>12 часов</p></div>'
                 '<div data-wiki-block="card"><h4>По делам</h4><ul>%s</ul></div>' % items('14 поездок'))
        self.assertEqual(md('<div data-wiki-block="cards" data-cols="2">%s</div>' % cards),
                         '- **Промокод**\n\n  12 часов\n\n- **По делам**\n  - 14 поездок')
        self.assertTrue(md('<div data-wiki-block="cards" data-numbered="true">%s</div>' % cards)
                        .startswith('1. **Промокод**'))

    def test_a_figure_stays_with_its_caption(self):
        self.assertEqual(md('<div data-wiki-block="stats">'
                            '<div data-wiki-block="stat"><h4>10 минут</h4><p>бесплатное ожидание</p></div>'
                            '<div data-wiki-block="stat"><h4>4,75</h4><p>минимальный рейтинг</p></div></div>'),
                         '- **10 минут** — бесплатное ожидание\n- **4,75** — минимальный рейтинг')

    def test_quote_code_and_rule(self):
        self.assertEqual(md('<blockquote><p>Цитата</p></blockquote><hr><pre><code>a\n  ``` b</code></pre>'),
                         '> Цитата\n\n---\n\n````\na\n  ``` b\n````')


class MediaTests(unittest.TestCase):
    def test_pictures_videos_and_trainers_leave_a_mark_without_an_address(self):
        text = md('<p>Шаг</p><img src="/api/wiki/file/4420aed8-d77e-45b6-916c-2630acffd2be">'
                  '<div data-wiki-block="gallery"><img src="data:image/png;base64,AAAA" alt="Откройте «Документы»">'
                  '<img src="/api/wiki/file/2" alt="photo_2026-07-01.jpg">'
                  '<img src="/api/wiki/file/2" alt="C:\\Users\\me\\clip_image001"></div>'
                  '<video src="/api/wiki/file/3" data-duration="83.4"></video>'
                  '<div data-wiki-trainer="sapar" data-label="Открыть тренажёр: Сапар"><span>Открыть тренажёр: Сапар'
                  '</span></div>')
        self.assertEqual(text, 'Шаг\n\n[Изображение]\n\n[Изображение: Откройте «Документы»]\n\n[Изображение]\n\n[Изображение]\n\n'
                               '[Видео, 1:23]\n\n[Кнопка «Открыть тренажёр: Сапар»]')
        self.assertNotIn('/api/wiki/file', text)


class LinkTests(unittest.TestCase):
    URL = staticmethod(lambda slug: 'https://icorehub.kz/?view=wiki&article=' + slug)

    def test_outside_links(self):
        self.assertEqual(md('<p>Видео: <a href="https://example.kz/v">смотреть </a>сейчас</p>'),
                         'Видео: [смотреть](https://example.kz/v) сейчас')
        self.assertEqual(md('<p><a href="https://example.kz/a(b)"><strong>Тут</strong></a></p>'),
                         '[**Тут**](https://example.kz/a%28b%29)')

    def test_a_link_after_an_exclamation_mark_is_not_a_picture(self):
        self.assertEqual(md('<p>Важно!<a href="https://example.kz/v">смотреть</a></p>'),
                         'Важно\\![смотреть](https://example.kz/v)')
        self.assertEqual(md('<p>Важно! <a href="https://example.kz/v">смотреть</a></p>'),
                         'Важно! [смотреть](https://example.kz/v)')

    def test_brackets_in_a_label_do_not_break_the_link(self):
        self.assertEqual(md('<p><a href="https://example.kz/v">[парк] и [город](тут)</a></p>'),
                         r'[\[парк\] и \[город\](тут)](https://example.kz/v)')
        self.assertEqual(md('<p><a href="https://example.kz/v">[парк]: адрес</a></p>'),
                         '[[парк]: адрес](https://example.kz/v)')

    def test_an_address_as_its_own_label_is_written_once(self):
        self.assertEqual(md('<p><strong>Сайт: </strong><a href="https://tps.example.kz/">https://tps.example.kz</a></p>'),
                         '**Сайт:** https://tps.example.kz/')
        self.assertEqual(md('<p><a href="mailto:test_park@example.kz">test_park@example.kz</a></p>'),
                         'test_park@example.kz')
        self.assertEqual(md('<p><a href="tel:+77075550001">+7 707 555 00 01</a></p>'), '+7 707 555 00 01')

    def test_article_links_look_like_the_url_of_the_list(self):
        for href in ('?view=wiki&amp;article=tarify', 'https://icorehub.kz/?view=wiki&amp;article=tarify',
                     'https://alfa330.github.io/OTP/?view=wiki&amp;article=tarify&amp;heading=cena'):
            self.assertEqual(md('<p><a href="%s">Тарифы</a></p>' % href, article_url=self.URL),
                             '[Тарифы](https://icorehub.kz/?view=wiki&article=tarify)', href)
        self.assertEqual(md('<p><a href="?view=wiki&amp;article=tarify">Тарифы</a></p>'), 'Тарифы')

    def test_useless_addresses_leave_the_label(self):
        for href in ('', '#', '/api/wiki/file/1', 'javascript:alert(1)'):
            self.assertEqual(md('<p><a href="%s">Файл</a></p>' % href), 'Файл', href)

    def test_the_inner_network_is_not_handed_over(self):
        self.assertEqual(md('<p><a href="http://192.168.1.5:3000/x">Старая вики</a>: http://192.168.1.5/y</p>',
                            private_url=PRIVATE), 'Старая вики:')

    def test_a_link_around_a_block_keeps_its_address(self):
        self.assertEqual(md('<a href="https://example.kz"><p>Сайт</p></a>'), '[Сайт](https://example.kz)')


class TableTests(unittest.TestCase):
    def test_header_row(self):
        self.assertEqual(
            md('<table><colgroup><col></colgroup><tbody><tr><th><p><strong>Город</strong></p></th><th><p>%</p></th></tr>'
               '<tr><td><p>Алматы</p></td><td><p>3</p><p>с НДС</p></td></tr><tr><td><p></p></td><td></td></tr>'
               '</tbody></table>'),
            '| Город | % |\n| --- | --- |\n| Алматы | 3<br>с НДС |')

    def test_first_row_of_data_does_not_become_a_header(self):
        self.assertEqual(md('<table><tr><td>Алматы</td><td>3 %</td></tr><tr><td>Астана</td><td>4 %</td></tr></table>'),
                         '|  |  |\n| --- | --- |\n| Алматы | 3 % |\n| Астана | 4 % |')
        # Шапка слева: <th> стоит в каждой строке.
        self.assertEqual(md('<table><tr><th>Почта</th><td>а</td></tr><tr><th>Сайт</th><td>б</td></tr></table>'),
                         '|  |  |\n| --- | --- |\n| Почта | а |\n| Сайт | б |')

    def test_a_partly_marked_header_is_still_a_header(self):
        self.assertTrue(md('<table><tr><th>№</th><td>Парк</td></tr><tr><td>1</td><td>iTaxi</td></tr></table>')
                        .startswith('| № | Парк |\n| --- | --- |\n| 1 | iTaxi |'))

    def test_merged_cells(self):
        self.assertEqual(
            md('<table><tr><th>Город</th><th>Адрес</th></tr><tr><td rowspan="2">Алматы</td><td>ул. А</td></tr>'
               '<tr><td>ул. Б</td></tr><tr><td colspan="2">Другие города</td></tr></table>'),
            '| Город | Адрес |\n| --- | --- |\n| Алматы | ул. А |\n| Алматы | ул. Б |\n| Другие города |  |')

    def test_cell_stays_one_line(self):
        self.assertEqual(
            md('<table><tr><th>Что</th></tr><tr><td><h4>Документы</h4><ul>%s</ul><p>а | б</p>'
               '<img src="x"></td></tr></table>' % items('паспорт', 'права')),
            '| Что |\n| --- |\n| **Документы**<br>- паспорт<br>- права<br>а \\| б<br>[Изображение] |')

    def test_a_table_inside_a_cell_is_not_lost_or_cut(self):
        long = 'слово ' * 80 + 'конец'
        inner = '<table><tr><td>а</td><td>б | в</td></tr><tr><td>%s</td></tr></table>' % long
        text = md('<table><tr><th>Что</th><th>Где</th></tr><tr><td>%s</td><td>г</td></tr></table>' % inner)
        self.assertEqual(text, '| Что | Где |\n| --- | --- |\n| а — б \\| в<br>%s | г |' % long)

    def test_signs_are_judged_by_the_whole_cell(self):
        # Клетка — одна строка разметки: «*100#» в одном абзаце и жирный в другом.
        self.assertIn(r'| \*100#<br>**да** |', md('<table><tr><td>к</td><td><p>*100#</p><p><b>да</b></p></td></tr></table>'))

    def test_phone_in_a_cell_is_left_as_written(self):
        self.assertIn('| + 77075550001 |', md('<table><tr><td>Номер</td><td>+ 77075550001</td></tr></table>'))


if __name__ == '__main__':
    unittest.main()
