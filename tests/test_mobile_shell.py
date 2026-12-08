# -*- coding: utf-8 -*-
"""Страж мобильной оболочки портала: нижний бар разделов вместо бокового меню.

На телефоне навигация устроена иначе, чем на компьютере: четыре верхних раздела
стоят баром у нижней грани, пятая кнопка — аватар — выдвигает шторку со всеми
разделами, колокол висит в правом верхнем углу экрана, а при повороте бар
остаётся у той же грани КОРПУСА, становясь вертикальной полосой у края.

ПОЧЕМУ ЭТО СТЕРЕЖЁТ PYTHON, А НЕ ГЛАЗ. Половина решений здесь невидима на
рабочем месте: разработчик сидит за широким монитором, где оболочка выключена
целиком. Отвалившееся правило заметит только человек с телефоном в руках — и,
как правило, молча, потому что «меню не открывается» люди списывают на связь.

Границы, за которыми правка перестаёт быть косметической.

  * ОДНО УСЛОВИЕ «МЫ НА ТЕЛЕФОНЕ». Признак сложнее ширины окна: телефон боком —
    это 844×390, то есть настольная ширина при телефонной высоте. Условие живёт
    одной строкой в src/utils/mobileShell.js и попадает в CSS классом на <body>.
    Вторая копия (медиазапрос в стилях) разъезжается с первой и даёт либо бар
    без места под него, либо место под бар без бара.

  * ТОЧКА ОТСЧЁТА ШТОРКИ. Внутри сайдбара живут выпадающие подменю с
    посчитанными координатами (position: fixed). transform у шторки делает её
    точкой отсчёта для них: сдвинутый угол увёл бы подменю мимо своих пунктов.
    Поэтому лист прибит к (0,0) экрана, а место под бар вычитается отступом.

  * ОДИН СПИСОК РАЗДЕЛОВ. Шторка показывает ТОТ ЖЕ сайдбар, а не копию меню:
    забытый в одной из копий пункт пропадает у роли молча (см. «Бот опозданий»).

  * МЕСТО ПОД БАР. Оно нужно во всех трёх поворотах — иначе последняя строка
    раздела оказывается под кнопками и до неё нельзя дотянуться.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

APP = (ROOT / 'src' / 'App.jsx').read_text(encoding='utf-8')
SHELL_CSS = (ROOT / 'src' / 'components' / 'common' / 'mobile-shell.css').read_text(encoding='utf-8')
TAB_BAR = (ROOT / 'src' / 'components' / 'common' / 'MobileTabBar.jsx').read_text(encoding='utf-8')
SHELL_JS = (ROOT / 'src' / 'utils' / 'mobileShell.js').read_text(encoding='utf-8')
STYLES = (ROOT / 'src' / 'styles.css').read_text(encoding='utf-8')


def css_block(source, selector, size=600):
    """Кусок правил от селектора — читать целиком незачем, решения короткие."""
    at = source.index(selector)
    return source[at:at + size]


class ShellSwitchTests(unittest.TestCase):
    """Одно условие на разметку, стили и геометрию помощника."""

    def test_media_query_lives_in_one_place(self):
        self.assertIn("MOBILE_SHELL_QUERY = '(max-width: 768px), (orientation: landscape) and (max-height: 540px)'", SHELL_JS)
        # В стилях оболочки медиазапроса по ширине быть не должно: там класс.
        self.assertNotIn('max-width: 768px', SHELL_CSS)
        self.assertIn('body.mobile-shell', SHELL_CSS)

    def test_body_class_is_set_by_the_hook(self):
        """Класс ставит тот же хук, что отдаёт состояние разметке: иначе бар и
        место под него могут разойтись на кадр — заметная дрожь при входе."""
        self.assertIn('body.classList.toggle(MOBILE_SHELL_CLASS, state.shell);', TAB_BAR)
        self.assertIn("body.dataset.tabbarSide = state.shell ? state.side : '';", TAB_BAR)
        self.assertIn('body.classList.remove(MOBILE_SHELL_CLASS);', TAB_BAR)

    def test_rotation_is_watched_separately_from_the_query(self):
        """Поворот меняет сторону бара, не трогая сам факт «мы на телефоне»:
        на один change медиазапроса бар остался бы висеть у прежней грани."""
        self.assertIn("win.addEventListener('orientationchange', handle);", SHELL_JS)
        self.assertIn("win.screen?.orientation?.addEventListener?.('change', handle);", SHELL_JS)
        self.assertIn("win.addEventListener('resize', handle);", SHELL_JS)
        # И снимаются все три — иначе слушатели копятся на каждом входе.
        self.assertIn("win.removeEventListener('orientationchange', handle);", SHELL_JS)
        self.assertIn("win.screen?.orientation?.removeEventListener?.('change', handle);", SHELL_JS)
        self.assertIn("win.removeEventListener('resize', handle);", SHELL_JS)

    def test_legacy_media_listener_is_kept(self):
        """addListener — для Safari старше 14: там addEventListener у
        MediaQueryList ещё нет, а портал открывают и с таких телефонов."""
        self.assertIn('media.addListener', SHELL_JS)


class TabBarTests(unittest.TestCase):
    """Сам бар: где стоит, что показывает, как ведёт себя при повороте."""

    def test_bar_is_a_sibling_of_the_content(self):
        """Внутри main-content на части разделов стоит overflow-hidden, а в вики
        на нём живёт zoom — position: fixed считался бы от него."""
        at = APP.index('<MobileTabBar')
        self.assertLess(APP.index('<AssistantOrb'), APP.index('</div>', at) + 4000)
        self.assertIn('{isMobileShell && (\n                        <MobileTabBar', APP)

    def test_bar_carries_four_sections_and_the_avatar(self):
        self.assertIn('items={mobileTabItems}', APP)
        self.assertIn('side={mobileTabSide}', APP)
        # Пятая кнопка — вход в шторку, и это единственный вход: без неё часть
        # разделов становится недостижимой.
        self.assertIn('mtb-item--profile', TAB_BAR)
        self.assertIn('onClick={onToggleMenu}', TAB_BAR)
        self.assertIn('aria-expanded={menuOpen}', TAB_BAR)

    def test_navigation_goes_through_the_sidebar_handler(self):
        """У перехода в раздел должен быть один путь: у сайдбара он умеет и
        открытие в новой вкладке, и побочные действия отдельных разделов."""
        self.assertIn('onSelect={handleSidebarViewNavigation}', APP)
        self.assertIn('onSelect?.(event, item.view);', TAB_BAR)

    def test_bar_stays_visible_above_the_sheet(self):
        """Шторка выезжает ПОД баром, как в Telegram: бар — постоянная опора."""
        bar_z = int(re.search(r'z-index:\s*(\d+);', css_block(SHELL_CSS, '.mobile-tabbar {')).group(1))
        sheet_z = int(re.search(r'z-index:\s*(\d+);', css_block(SHELL_CSS, 'body.mobile-shell .sidebar {')).group(1))
        overlay_z = int(re.search(r'z-index:\s*(\d+);', css_block(SHELL_CSS, 'body.mobile-shell .sidebar-overlay {')).group(1))
        self.assertGreater(bar_z, sheet_z, 'бар уехал под шторку — навигация пропала')
        self.assertGreater(sheet_z, overlay_z, 'шторка оказалась под собственным затемнением')

    def test_safe_areas_are_respected_in_every_rotation(self):
        for side, inset in (('bottom', 'bottom'), ('right', 'right'), ('left', 'left')):
            block = css_block(SHELL_CSS, f'.mobile-tabbar[data-side="{side}"] {{')
            self.assertIn(f'env(safe-area-inset-{inset})', block,
                          f'бар у грани {side} налезает на безопасную зону')

    def test_toasts_do_not_sit_on_the_bar(self):
        """ВСПЛЫВАЮЩЕЕ СООБЩЕНИЕ ГЛОТАЛО НАЖАТИЯ ПО ВКЛАДКАМ.

        Контейнер прибит к нижнему правому углу и лежит выше всего на странице
        (z-index 9999) — ровно там, где на телефоне стоит бар разделов. Пока
        сообщение видно (пять секунд), нажатия по двум-трём вкладкам уходили в
        никуда: человек жмёт «Задачи», а ничего не открывается. Поймано
        замером: elementFromPoint в середине вкладки отдавал карточку
        сообщения, а не кнопку."""
        toasts = (ROOT / 'src' / 'components' / 'common' / 'ToastContainer.jsx').read_text(encoding='utf-8')
        self.assertIn('className="otp-toasts fixed bottom-4 right-4', toasts)
        self.assertIn('bottom: calc(var(--mtb-thickness) + env(safe-area-inset-bottom) + 12px);',
                      css_block(SHELL_CSS, 'body.mobile-shell .otp-toasts {'))
        # Поворот: бар у боковой грани — отступ переезжает туда же.
        self.assertIn('right: calc(var(--mtb-thickness) + env(safe-area-inset-right) + 12px);',
                      css_block(SHELL_CSS, 'body[data-tabbar-side="right"].mobile-shell .otp-toasts {'))
        self.assertIn('left: calc(var(--mtb-thickness) + env(safe-area-inset-left) + 12px);',
                      css_block(SHELL_CSS, 'body[data-tabbar-side="left"].mobile-shell .otp-toasts {'))

    def test_content_gets_room_for_the_bar(self):
        """Без отступа последняя строка раздела прячется под кнопками."""
        self.assertIn('padding-bottom: calc(var(--mtb-thickness) + env(safe-area-inset-bottom));',
                      css_block(SHELL_CSS, 'body.mobile-shell .main-content {'))
        self.assertIn('padding-right: calc(var(--mtb-thickness) + env(safe-area-inset-right));',
                      css_block(SHELL_CSS, 'body[data-tabbar-side="right"].mobile-shell .main-content {'))
        self.assertIn('padding-left: calc(var(--mtb-thickness) + env(safe-area-inset-left));',
                      css_block(SHELL_CSS, 'body[data-tabbar-side="left"].mobile-shell .main-content {'))


class SheetTests(unittest.TestCase):
    """Шторка со всеми разделами — тот же сайдбар, выехавший снизу."""

    def test_sheet_is_the_same_sidebar(self):
        """Второй список разделов для телефона завёл бы вторую копию меню —
        пункт, забытый в одной из них, пропадает у роли молча."""
        self.assertEqual(APP.count('<ul ref={sidebarMenuScrollRef}'), 1)
        self.assertNotIn('MobileMenuList', APP)

    def test_sheet_is_anchored_to_the_screen_corner(self):
        """Лист прибит к (0,0), а место под бар вычитается отступом: в открытом
        состоянии у него transform: none, потому что ЛЮБОЙ transform делает его
        точкой отсчёта для position: fixed внутри — а там выпадающие подменю с
        посчитанными координатами."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .sidebar {', 1400)
        self.assertIn('top: 0;', block)
        self.assertIn('left: 0;', block)
        self.assertIn('transform: none;', css_block(SHELL_CSS, 'body.mobile-shell .sidebar.mobile-open {'))
        inner = css_block(SHELL_CSS, 'body.mobile-shell .sidebar > div {')
        # Плюс свес листа за нижнюю грань (стекло iOS 26, tests/test_mobile_status_bar_glass.py).
        self.assertIn('calc(var(--mtb-thickness) + env(safe-area-inset-bottom) + var(--sheet-overhang))', inner)

    def test_sheet_appears_instead_of_flying_from_the_bottom(self):
        """Лист занимает весь экран, и поездка от нижнего края читалась как
        «страница прилетела откуда-то издалека» (решение владельца)."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .sidebar {', 1400)
        self.assertNotIn('translateY(100%)', block)
        self.assertIn('opacity: 0;', block)
        self.assertIn('transform: scale(0.97);', block)

    def test_exit_sits_at_the_very_bottom(self):
        """«Выйти» — под всеми разделами: так его не нажимают случайно,
        разыскивая раздел."""
        exit_at = APP.index('mobile-sheet-row--exit')
        list_end = APP.index('<ul className="sidebar-footer-menu')
        menu_start = APP.index('<ul ref={sidebarMenuScrollRef}')
        self.assertTrue(menu_start < exit_at < list_end, '«Выйти» не в хвосте листа')
        self.assertIn('.mobile-sheet-account--tail', SHELL_CSS)

    def test_sheet_closes_on_navigation(self):
        """Иначе выбранный раздел открывается за шторкой, и её приходится
        закрывать вручную — на каждый переход."""
        at = APP.index('const navigateToView = useCallback((nextView) => {')
        self.assertIn('setMobileMenuOpen(false);', APP[at:at + 600])

    def test_hidden_logo_does_not_take_away_four_you(self):
        """Логотип над портретом убран (решение владельца), а вход в «4 You» на
        компьютере есть ТОЛЬКО через него: отдельного пункта меню у раздела нет
        (он был лишь у «читателя», снятого 25.09.2026). Значит тем, кто раздел
        ведёт, нужна своя строка в шапке — иначе раздел пропадает молча."""
        self.assertIn('display: none;', css_block(SHELL_CSS, 'body.mobile-shell .sidebar h1 {', 200))
        at = APP.index('{canManageFourYouSection && (')
        block = APP[at:at + 700]
        self.assertIn("handleSidebarViewNavigation(e, 'four_you')", block)
        self.assertIn('<span>4 You</span>', block)

    def test_orb_is_off_on_a_phone(self):
        """Плавающий помощник на экране 390 px закрывает собой раздел и
        читается как случайно прилипший пузырь."""
        # Стажёру шарика нет вовсе (08.12.2026): в вики у него только тренажёры.
        self.assertIn('{!isMobileShell && !isRestrictedTrainee(user) && (\n                    <AssistantOrb', APP)

    def test_desktop_sidebar_lift_is_off_on_a_phone(self):
        """Подъём сайдбара над окном «Задач» (z 100) на телефоне поднял бы
        шторку и над баром — вход в разделы пропал бы под ней."""
        self.assertIn('body:not(.mobile-shell).sheet-beside-sidebar .sidebar {', STYLES)


class SheetAccountTests(unittest.TestCase):
    """Шапка шторки: портрет, имя и действия над своей учёткой."""

    def test_account_actions_live_in_the_header(self):
        """Пункт «Аккаунт» раскрывался ВБОК, а вбок на всю ширину экрана
        раскраваться некуда: на телефоне за сменой пароля пришлось бы
        прокручивать меню до низа и открывать панель, которой не видно."""
        at = APP.index('<div className="mobile-sheet-account">')
        # До хвоста листа, а не окном на глаз: блок растёт вместе с пояснениями.
        block = APP[at:APP.index('mobile-sheet-account--tail')]
        # «Выйти» переехал в хвост листа — его проверяет test_exit_sits_at_the_very_bottom.
        for label in ('Сменить логин', 'Сменить пароль'):
            self.assertIn(f'<span>{label}</span>', block, f'действие «{label}» пропало из шапки')
        # Установка портала на телефон — там же, своим пунктом.
        self.assertIn('<InstallAppMenuItem onPicked={() => setMobileMenuOpen(false)} />', block)
        # Смена фото — только тем, кому она разрешена; условие то же, что в меню.
        # Строка ОДНА на оба состояния (правка 11.09.2026): подпись меняется, а
        # открывает она один и тот же лист — и когда фотография есть, и когда её
        # ещё нет. Две ветки разметки различались только словом в подписи.
        self.assertIn('{canChangeAccountAvatar && (', block)
        self.assertIn(
            "<span>{user?.avatar_url ? 'Сменить фотографию' : 'Добавить фотографию'}</span>",
            block,
        )

    def test_actions_keep_the_sheet_open(self):
        """ПРАВИЛО ПЕРЕВЁРНУТО 11.09.2026. Раньше каждая строка закрывала
        шторку: формы рисовались в разделе, под ней. Теперь у логина, пароля и
        фотографии свои экраны, они выезжают ПОВЕРХ профиля, и шторка обязана
        остаться открытой — иначе «назад» снимает не экран, а переход между
        разделами. Владелец: «делаю назад, а он перекидывает меня в раздел учет
        сотрудников, а нужно было снова в профиль».

        Шторку по-прежнему закрывает один пункт — установка портала: там
        дальше идёт системное окно, и профиль под ним не нужен."""
        at = APP.index('<div className="mobile-sheet-group">')
        block = APP[at:at + 6500]
        # Без точки с запятой: единственное упоминание живёт в стрелке пункта.
        self.assertEqual(block.count('setMobileMenuOpen(false)'), 1)
        self.assertIn('<InstallAppMenuItem onPicked={() => setMobileMenuOpen(false)} />', block)

    def test_footer_is_hidden_and_not_duplicated(self):
        """Два места жизни у одних и тех же действий — это два места, где их
        забудут обновить. Футер сайдбара на телефоне не рисуется вовсе."""
        self.assertIn('display: none;', css_block(SHELL_CSS, 'body.mobile-shell .sidebar-footer-menu {', 120))

    def test_avatar_still_switches_the_dark_theme(self):
        """Тап по портрету — переключатель тёмного режима у тех, кому он выдан;
        на телефоне это единственное место, где он остался."""
        at = APP.index('<div className="mobile-sheet-account">')
        block = APP[at:at + 1500]
        self.assertIn('onClick={darkThemeAllowed ? toggleDarkTheme : undefined}', block)


class DeptPickerTests(unittest.TestCase):
    """Выбор отдела в шторке: выпадашка, но в языке телефона."""

    def test_picker_stays_a_dropdown(self):
        """Решение владельца 11.09.2026: список отделов остаётся ВЫПАДАШКОЙ —
        лист снизу он назвал нелогичным. Разметка одна на оба вида, телефонным
        её делают стили; отдельной мобильной ветки в JSX нет."""
        at = APP.index('className="sidebar-dept-filter mb-2 relative"')
        block = APP[at:at + 3000]
        self.assertIn('{(showSidebarDeptFilter || isDeptFilterClosing) && (', block)
        self.assertNotIn('MobileActionSheet', block)

    def test_dropdown_is_opaque_and_rounded(self):
        """На видео 11.09.2026 панель просвечивала: сквозь полупрозрачную
        карточку читались чужие названия разделов под ней. Всплывающее меню
        телефона — глухое полотно, крупное скругление, мягкая тень и волосяная
        обводка вместо рамки."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .sidebar-dept-filter > div:not(:first-child) {', 700)
        self.assertIn('background: var(--sheet-card) !important', block)
        self.assertIn('backdrop-filter: none !important', block)
        self.assertIn('border-radius: 16px !important', block)
        self.assertIn('border: none !important', block)
        # Во всю ширину строки, а не 224 px из настольной разметки.
        self.assertIn('width: auto !important', block)
        self.assertIn('right: 0', block)

    def test_dropdown_shows_what_is_chosen(self):
        """Выбранное в списке выбора находится взглядом, а не чтением: синий
        текст и галочка справа. Серую заливку настольного вида снимаем."""
        self.assertIn("data-selected={!activeDeptCode ? 'true' : undefined}", APP)
        self.assertIn("data-selected={activeDeptCode === code ? 'true' : undefined}", APP)
        self.assertIn('button[data-selected]::after', SHELL_CSS)
        check = css_block(SHELL_CSS, 'button[data-selected]::after {', 400)
        self.assertIn('var(--sheet-accent)', check)

    def test_row_arrow_sits_at_the_right_edge(self):
        """Уголок селектора носит тот же класс sidebar-text, что и подпись (на
        компьютере он прячется вместе с ней при свёрнутом сайдбаре), а правило
        шторки делает sidebar-text растяжкой — уголок вставал ПО СЕРЕДИНЕ
        строки. Владелец 11.09.2026: «стрелка находится по середине, а не
        справа». Замер после правки: 14 px от правого края строки."""
        self.assertIn('body.mobile-shell .sidebar svg.sidebar-text {', SHELL_CSS)
        block = css_block(SHELL_CSS, 'body.mobile-shell .sidebar svg.sidebar-text {', 200)
        self.assertIn('flex: none', block)
        self.assertIn('margin-left: auto', block)


class SheetLooksTests(unittest.TestCase):
    """Вид шторки — список настроек телефона, а не тёмный сайдбар.

    Разметка пунктов приходит из общего дерева меню и рассчитана на тёмную
    полосу слева (белый текст, синяя подсветка). Перекрашивает её оболочка,
    поэтому проверяем именно те решения, без которых список рассыпается.
    """

    def test_sheet_is_a_light_settings_list(self):
        block = css_block(SHELL_CSS, 'body.mobile-shell .sidebar {', 1500)
        self.assertIn('background-color: var(--sheet-bg) !important;', block)
        self.assertIn('background-image: none !important;', block)
        self.assertIn('color: var(--sheet-text);', block)

    def test_rows_are_grouped_into_cards(self):
        """Группы задают те же <hr>, что и в сайдбаре: своей разметки под
        телефон нет, иначе список пришлось бы поддерживать дважды."""
        self.assertIn('body.mobile-shell .sidebar-menu-scroll > hr + li > button', SHELL_CSS)
        self.assertIn('body.mobile-shell .sidebar-menu-scroll > li:has(+ hr) > button', SHELL_CSS)
        self.assertIn('border-top-left-radius: var(--sheet-radius);', SHELL_CSS)

    def test_icon_tile_wins_over_inline_size(self):
        """Размер значка приходит инлайном (FaIcon ставит width/height в 1em),
        а ширину в сайдбаре держит ещё и flex-basis — без обоих перебиваний
        плитка остаётся 18-пиксельной точкой."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .sidebar-menu-scroll button > svg:first-child,', 900)
        self.assertIn('width: 29px !important;', block)
        self.assertIn('flex: 0 0 29px !important;', block)
        self.assertIn('border-radius: 9px;', block)

    def test_whole_sheet_scrolls(self):
        """Портрет с именем должен уезжать вверх вместе со списком — иначе он
        занимает треть экрана всегда."""
        self.assertIn('overflow-y: auto;', css_block(SHELL_CSS, 'body.mobile-shell .sidebar > div {', 400))
        self.assertIn('overflow: visible !important;', css_block(SHELL_CSS, 'body.mobile-shell .sidebar-menu-scroll {', 300))
        # Подменю позиционируются посчитанными координатами и обязаны ехать следом:
        # «Учет сотрудников», «Расчет ресурсов» и «Аукцион смен» суперадмина (#124).
        self.assertEqual(APP.count("sheetScrollEl?.addEventListener('scroll', scheduleUpdatePos, { passive: true });"), 3)
        self.assertEqual(APP.count("sheetScrollEl?.removeEventListener('scroll', scheduleUpdatePos);"), 3)

    def test_every_row_gets_the_same_chevron(self):
        """Собственная стрелка есть только у пунктов с подменю, и рисуется она
        значком в 16 px против уголка в 7 px у остальных строк: двумя разными
        стрелками список выглядит собранным из кусков."""
        self.assertIn('body.mobile-shell .sidebar-menu-scroll button > svg:not(:first-child) {\n    display: none;', SHELL_CSS)
        self.assertIn('body.mobile-shell .sidebar-menu-scroll > li > button::after,', SHELL_CSS)

    def test_dark_theme_has_its_own_palette(self):
        block = css_block(SHELL_CSS, 'html[data-otp-theme="dark"] {', 700)
        self.assertIn('--sheet-bg: #000000;', block)
        self.assertIn('--sheet-card: #1c1c1e;', block)
        self.assertIn('--sheet-text: #ffffff;', block)


class SectionLayoutTests(unittest.TestCase):
    """Общий слой, приводящий содержимое разделов к телефонному формату.

    Разделы свёрстаны под окно компьютера: заголовки в 30–36 px, поля по 32 px,
    таблицы на восемь колонок, каркасы «панель слева — рабочая область справа».
    Ловить это в каждом разделе по отдельности — значит пропустить половину.
    """

    def test_page_scrolls_instead_of_the_section(self):
        """Внутренняя прокрутка раздела давала полосу сбоку, не давала браузеру
        прятать адресную строку и обрывала инерцию пальца."""
        self.assertIn('overflow: visible !important;',
                      css_block(SHELL_CSS, 'body.mobile-shell .flex.h-screen.overflow-hidden {', 300))
        # Правил с этим селектором два (место под бар и прокрутка) — ищем по файлу.
        self.assertIn('overflow: visible !important;\n    height: auto !important;', SHELL_CSS)
        self.assertIn('width: 0 !important;', css_block(SHELL_CSS, 'body.mobile-shell ::-webkit-scrollbar {', 200))

    def test_section_frame_is_dropped(self):
        """Карточка раздела на телефоне занимает весь экран, и её обводка
        превращается в лишнюю линию вдоль краёв."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .main-content > div,', 400)
        self.assertIn('border-width: 0 !important;', block)
        self.assertIn('box-shadow: none !important;', block)

    def test_bell_does_not_cover_the_first_row(self):
        """Колокол висит в правом верхнем углу экрана: без отступа он накрывал
        бы заголовок раздела и кнопку рядом с ним."""
        self.assertIn('padding-top: calc(46px + max(10px, env(safe-area-inset-top))) !important;', SHELL_CSS)

    def test_two_column_screens_stack(self):
        """Иначе правая колонка ужимается до восьмидесяти пикселей, а её
        содержимое торчит за экран (планировщик смен, учёт часов)."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .main-content .flex.items-start:has(> .flex-1),', 400)
        self.assertIn('flex-direction: column;', block)

    def test_wide_tables_scroll_inside_their_block(self):
        """Иначе вбок едет весь раздел вместе с шапкой и кнопками."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .main-content *:has(> table) {', 300)
        self.assertIn('overflow-x: auto;', block)

    def test_button_rows_wrap(self):
        """flex-wrap срабатывает только при нехватке места, поэтому правило
        безопасно для рядов, которые и так помещаются."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .main-content .flex[class*="gap-"]', 400)
        self.assertIn('flex-wrap: wrap;', block)

    def test_tab_strips_scroll_instead_of_wrapping(self):
        """Полосу вкладок («Обзор · Бэклог · Доска») переносом рвать нельзя."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .main-content .inline-flex[class*="rounded-"],', 900)
        self.assertIn('overflow-x: auto;', block)
        self.assertIn('flex-wrap: nowrap;', block)

    def test_tab_strips_cover_every_way_they_are_written(self):
        """Один и тот же приём в разделах написан по-разному, и правило,
        знающее лишь про bg-gray, оставляло полосу «Курсов» (bg-slate-100) на
        13 px шире экрана, а вкладки «Мои смены» (белая полоса с обводкой и
        overflow-hidden) переносило на вторую строку."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .main-content .inline-flex[class*="rounded-"],', 900)
        self.assertIn('.flex[class*="rounded-"][class*="bg-slate"]', block)
        self.assertIn('.flex[class*="rounded-"][class*="overflow-hidden"]', block)

    def test_tab_strips_leave_alone_rows_that_ask_for_wrapping(self):
        """Полосам, у которых перенос прописан в разметке, запрещать его
        нельзя: в «Отметках» и «Учете часов» такой ряд из десятка кнопок
        растянулся бы на 790 px — вдвое шире экрана, и половина ушла бы за
        край недосягаемой."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .main-content .inline-flex[class*="rounded-"],', 900)
        for selector in block.split('{')[0].split(','):
            selector = selector.strip()
            if 'bg-gray' in selector or not selector.startswith('body'):
                continue
            if '.flex[class*="rounded-"]' in selector:
                self.assertIn(':not([class*="flex-wrap"])', selector)

    def test_page_clips_sideways_without_becoming_a_scrollport(self):
        """Поперечную прокрутку обрезает старый мобильный блок в styles.css, и
        обрезать он обязан через clip, а не hidden.

        hidden по одной оси заставляет вторую посчитаться как auto, то есть
        делает страницу окном прокрутки, — и это ломало position: sticky во
        ВСЕХ разделах на телефоне: липкая шапка списка («Отделы», «Настройки
        SIP») начинала отсчитывать своё top: 0 от body, а тот ростом со всё
        содержимое и потому не прокручивается. Измерено на стенде: при
        прокрутке на 98 px шапка уезжала с 0 на −42 вместо того, чтобы
        остаться наверху. С clip — остаётся."""
        at = STYLES.index('@media (max-width: 640px) {')
        block = STYLES[at:at + 1400]
        self.assertIn('body, html {', block)
        self.assertIn('overflow-x: clip !important;', block)
        head = block[:block.index('body, html {') + block[block.index('body, html {'):].index('}')]
        self.assertNotIn('overflow-x: hidden', head)

    def test_shell_does_not_add_a_second_clip(self):
        """Двух обрезок быть не должно: разъехавшись, они дают ту же путаницу,
        ради ухода от которой условие «мы на телефоне» держат в одном месте.
        И внутри .main-content обрезки нет — она сделала бы раздел собственным
        окном прокрутки, то есть вернула бы то, от чего уходили страничной
        прокруткой."""
        content = css_block(SHELL_CSS, 'body.mobile-shell .main-content {\n    overflow: visible', 400)
        self.assertNotIn('overflow-x: hidden', content)
        self.assertNotIn('overflow-x: clip', content)
        # Голое правило body.mobile-shell завести можно (в нём живут жесты
        # страницы), но обрезки в нём быть не должно: она и есть та самая
        # вторая копия. Раньше запрет стоял на сам селектор — он оказался шире
        # своей причины и не пускал touch-action.
        if 'body.mobile-shell {' in SHELL_CSS:
            self.assertNotIn('overflow', css_block(SHELL_CSS, 'body.mobile-shell {', 200))

    def test_screen_height_rule_ignores_breakpoint_prefixes(self):
        """Правило «высота в экран → авто» отбирает классы по НАЧАЛУ имени.
        Поиск подстроки ловил и sm:max-h-[calc(...)] — ограничение, которое на
        телефоне не действует вовсе (брейкпоинт sm начинается с 640 px), но в
        атрибуте класса присутствует. Так модальному окну «Запроса на замену»
        сносило height у каркаса flex h-full flex-col: шапка и подвал
        переставали быть липкими, и кнопка «Отправить» уезжала за нижний край
        экрана — с этой жалобы правка и началась."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .main-content [class^="h-[calc"],', 600)
        self.assertIn('[class*=" h-[calc"]', block)
        self.assertIn('[class^="max-h-[calc"]', block)
        self.assertNotIn('[class*="h-[calc"],', block.split('{')[0].replace('[class*=" h-[calc"],', ''))

    def test_modal_covers_the_bar_and_hides_the_bell(self):
        """Окно на телефоне — отдельный экран, а не карточка посреди раздела.
        Настольные z-index'ы (SimpleModal 50, IosModal 90) писались, когда ни
        бара (70), ни углового колокола (71) не было: бар срезал подвал окна с
        главной кнопкой, а колокол висел поверх шапки, ровно на крестике."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root {', 120)
        modal_z = int(re.search(r'z-index:\s*(\d+);', block).group(1))
        slot_z = int(re.search(r'z-index:\s*(\d+);', css_block(SHELL_CSS, '.mobile-bell-slot {', 400)).group(1))
        bar_z = int(re.search(r'z-index:\s*(\d+);', css_block(SHELL_CSS, '.mobile-tabbar {', 400)).group(1))
        self.assertGreater(modal_z, slot_z)
        self.assertGreater(modal_z, bar_z)
        self.assertIn('body.mobile-shell:has(.otp-modal-root) .mobile-bell-slot', SHELL_CSS)
        # Метку ставят все три примитива окон, иначе правило знает не про все.
        for path in ('src/App.jsx', 'src/components/ui/ios.jsx', 'src/components/common/FullscreenSheet.jsx'):
            self.assertIn('otp-modal-root', (ROOT / path).read_text(encoding='utf-8'), path)

    def test_homemade_overlay_moves_the_shell_aside(self):
        """САМОДЕЛЬНОЕ ОКНО НЕ ПОДНИМАЛОСЬ НАД БАРОМ И КОЛОКОЛОМ.

        Окон `fixed inset-0` без метки otp-modal-root в портале шесть десятков.
        В «Аукционе смен» инструкция открывается сама, и её «Назад» и «Далее»
        (778-й пиксель) целиком лежали под баром (с 780-го), а крестик — под
        колоколом: из окна нельзя было ни выйти, ни пролистать его. Поймано
        замером elementFromPoint по каждой кнопке на стенде 390×844."""
        rule = css_block(SHELL_CSS, 'body.mobile-shell:has([class~="fixed"][class~="inset-0"]', 400)
        head = rule.split('{')[0]
        self.assertIn(':is(.mobile-tabbar, .mobile-bell-slot)', head)
        self.assertIn('display: none;', rule)
        # Лексемы — целиком (~=): подстрока ловила бы варианты брейкпоинтов.
        self.assertNotIn('[class*="fixed"]', head)
        # Закрытые окна, оставшиеся в дереве, бар прятать не должны: иначе он
        # пропал бы в разделе насовсем (мониторинговая шкала так и сделана).
        for skip in ('.otp-modal-root', '[class~="hidden"]', '[class~="opacity-0"]',
                     '[class~="pointer-events-none"]', '[aria-hidden="true"]'):
            self.assertIn(skip, head, skip)
        self.assertIn('fixed inset-0 z-[70] transition-opacity', APP)
        self.assertIn("'opacity-0 pointer-events-none'", APP)
        # Случай, с которого всё началось, — окно инструкции аукциона.
        auction = (ROOT / 'src' / 'components' / 'resources' / 'ShiftAuctionView.jsx').read_text(encoding='utf-8')
        self.assertIn('className="fixed inset-0 z-[70] flex items-stretch', auction)

    def test_bottom_panels_rise_above_the_bar(self):
        """ПАНЕЛИ РАЗДЕЛОВ У НИЖНЕЙ ГРАНИ УХОДИЛИ ПОД БАР.

        `fixed bottom-2` у полосы дней в аукционе, `fixed bottom-4 right-4` у
        переключателя вкладок в «Отделах»: на компьютере внизу пусто, на
        телефоне там бар — пропадали все 14 кнопок дней и 4 кнопки вкладок."""
        start = SHELL_CSS.index('body.mobile-shell:not(:has(.otp-modal-root))')
        rule = SHELL_CSS[start:SHELL_CSS.index('}', start)]
        head = rule.split('{')[0]
        # Начало лексемы: пробел отсекает sm:bottom-3 и отрицательные -bottom-4.
        self.assertIn('[class^="bottom-"]', head)
        self.assertIn('[class*=" bottom-"]', head)
        self.assertNotIn('[class*="bottom-"]', head)
        # Сообщения подняты своим правилом — второе подняло бы их дважды.
        self.assertIn('.otp-toasts', head)
        # Панели во всю высоту поле сжало бы, а не подвинуло.
        for skip in ('[class~="inset-0"]', '[class~="inset-y-0"]', '[class~="top-0"]'):
            self.assertIn(skip, head, skip)
        # Под открытым окном бара нет — и поднимать нечего.
        self.assertIn(':not(:has([class~="fixed"][class~="inset-0"]', head)
        self.assertIn('margin-bottom: var(--mtb-lift-bottom);', rule)
        self.assertIn('margin-right: var(--mtb-lift-right);', rule)
        self.assertIn('margin-left: var(--mtb-lift-left);', rule)
        self.assertIn('--mtb-lift-bottom: calc(var(--mtb-thickness) + env(safe-area-inset-bottom));',
                      css_block(SHELL_CSS, 'body.mobile-shell {\n    --mtb-lift-bottom', 200))
        self.assertIn('--mtb-lift-right: calc(var(--mtb-thickness) + env(safe-area-inset-right));',
                      css_block(SHELL_CSS, 'body[data-tabbar-side="right"].mobile-shell {\n    --mtb-lift', 200))
        self.assertIn('--mtb-lift-left: calc(var(--mtb-thickness) + env(safe-area-inset-left));',
                      css_block(SHELL_CSS, 'body[data-tabbar-side="left"].mobile-shell {\n    --mtb-lift', 200))
        auction = (ROOT / 'src' / 'components' / 'resources' / 'ShiftAuctionView.jsx').read_text(encoding='utf-8')
        self.assertIn('"fixed bottom-2 left-3 right-3', auction)

    def test_hover_only_buttons_are_shown_on_a_phone(self):
        """КНОПКИ, ПРОЯВЛЯВШИЕСЯ ТОЛЬКО ПОД КУРСОРОМ, НА ТЕЛЕФОНЕ НЕ ВИДНЫ.

        opacity-0 + group-hover:opacity-100 — на телефоне наведения нет, и в
        «Сессиях» пропадали все «Прервать все», в «Отделах» — «три точки»."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .main-content [class^="group-hover:opacity-100"]', 400)
        head = block.split('{')[0]
        self.assertIn('[class*=" group-hover:opacity-100"]', head)
        # Подсказки по наведению сквозные — показывать их незачем.
        self.assertEqual(head.count(':not([class~="pointer-events-none"])'), 2)
        self.assertIn('opacity: 1;', block)
        self.assertIn("'opacity-0 group-hover:opacity-100'", APP)

    def test_modal_footer_clears_the_home_bar(self):
        """Подвал окна прижат к нижней грани экрана, и без отступа кнопка
        попадала бы прямо под домашнюю полосу."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root .otp-modal-footer {', 200)
        self.assertIn('padding-bottom: max(0.75rem, env(safe-area-inset-bottom));', block)
        self.assertIn('otp-modal-footer', APP)

    def test_negative_side_margins_are_zeroed(self):
        """Липкие шапки списков («Отделы», «Настройки SIP») вылезали на 4 px
        за правый край: -mx-1 растягивает их до кромки карточки, а на телефоне
        карточка и так во весь экран."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .main-content [class^="-mx-"],', 250)
        self.assertIn('margin-left: 0 !important;', block)
        self.assertIn('margin-right: 0 !important;', block)

    def test_layer_is_locked_to_the_shell(self):
        """Ни одно правило слоя не должно действовать на компьютере."""
        start = SHELL_CSS.index('/* ── Содержимое разделов под телефонный формат')
        end = SHELL_CSS.index('/* Переключение раздела с бара')
        for rule in SHELL_CSS[start:end].split('}'):
            selector = rule.split('{')[0].strip()
            if not selector or selector.startswith(('/*', '@', '*')):
                continue
            for part in selector.split(','):
                part = part.strip()
                if not part or part.startswith(('/*', '@')):
                    continue
                self.assertTrue(
                    part.startswith('body.mobile-shell') or part.startswith('body[data-tabbar-side'),
                    f'правило «{part}» действует и на компьютере',
                )


class SubmenuTests(unittest.TestCase):
    """Подменю пунктов («Учет сотрудников», «Расчет ресурсов») в шторке."""

    def test_submenu_opens_below_the_item_on_a_phone(self):
        """В шторке пункт занимает ВСЮ ширину экрана, и привычное «вправо от
        пункта» уводит панель за край: снаружи это выглядит как «нажал, а
        ничего не открылось» — с этого и началась правка."""
        for ref in ('sidebarEmployeesRef', 'sidebarResourceRef', 'sidebarAuctionRef'):
            at = APP.index(f'const rect = {ref}.current?.getBoundingClientRect();')
            block = APP[at:at + 700]
            self.assertIn('const nextTop = isMobileShell ? rect.bottom + 4 : rect.top;', block, ref)
            self.assertIn('const nextLeft = isMobileShell ? rect.left : rect.right + 8;', block, ref)

    def test_submenu_recalculates_when_the_shell_switches(self):
        """Иначе панель, открытая до поворота, осталась бы висеть по старым
        координатам — за краем экрана."""
        self.assertIn('}, [showSidebarEmployeesDropdown, isEmployeesClosing, isMobileShell]);', APP)
        self.assertIn('}, [showSidebarResourceDropdown, isResourceClosing, isMobileShell]);', APP)
        self.assertIn('}, [showSidebarAuctionDropdown, isAuctionClosing, isMobileShell]);', APP)

    def test_submenu_width_is_freed_in_the_shell(self):
        """В разметке у панели фиксированные 14rem — размер под выпадение сбоку
        от узкого сайдбара; на телефоне она тянется до края экрана."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .sidebar .animate-dropdown,', 400)
        self.assertIn('width: auto !important;', block)
        self.assertIn('right: max(12px, env(safe-area-inset-right));', block)


class NotificationsSheetTests(unittest.TestCase):
    """Колокол на телефоне — лист у нижнего края, а не выпадающее меню."""

    BELL = (ROOT / 'src' / 'components' / 'notifications' / 'NotificationsBell.jsx').read_text(encoding='utf-8')

    def test_panel_is_a_bottom_sheet(self):
        """Вправо от колокола выпадать некуда, а до списка под самым верхом
        экрана не дотянуться большим пальцем.

        ЛИСТ ОПИРАЕТСЯ НА НИЖНЮЮ ГРАНЬ ЭКРАНА и накрывает бар разделов
        (решение владельца 10.09.2026: прежний вид он назвал плохим). До этого
        лист висел карточкой над баром — со скруглением по всем четырём углам,
        полоской полотна под ним и ярким баром поверх затемнения; читалось это
        как всплывшее сообщение, которое сейчас исчезнет, а не как лист.
        Скругление только сверху — то, чем лист отличается от карточки."""
        block = css_block(SHELL_CSS, '.mobile-bell-slot .notifications-dropdown {', 1200)
        self.assertIn('position: fixed;', block)
        self.assertIn('top: auto;', block)
        self.assertIn('bottom: 0;', block)
        self.assertIn('border-radius: 22px 22px 0 0;', block)
        self.assertIn('padding-bottom: env(safe-area-inset-bottom);', block)
        self.assertIn('backdrop-filter: blur(30px) saturate(180%);', block)

    def test_sheet_leaves_the_same_way_it_arrived(self):
        """Общий animate-dropdown-reverse — это сжатие по вертикали: лист
        складывался бы гармошкой у нижней грани вместо того, чтобы уехать
        вниз, откуда пришёл."""
        self.assertIn('@keyframes mtb-sheet-out', SHELL_CSS)
        block = css_block(SHELL_CSS, '.mobile-bell-slot .notifications-dropdown.animate-dropdown-reverse {', 300)
        self.assertIn('mtb-sheet-out', block)

    def test_mark_read_moves_out_of_the_head_on_a_phone(self):
        """В шапке листа уже стоит «Готово», и вторая ссылка рядом с
        заголовком не помещалась в строку: длинная подпись переносилась на
        второй ряд и рвала высоту шапки. На телефоне она уходит вниз листа
        отдельной строкой — как «Очистить» в системном центре уведомлений."""
        self.assertIn('{!isNarrow && clearable.length > 0 && (', self.BELL)
        self.assertIn('notifications-clear-all', self.BELL)
        self.assertIn('.mobile-bell-slot .notifications-clear-all', SHELL_CSS)

    def test_desktop_dropdown_keeps_its_own_row_markup(self):
        """Правка мобильной оболочки не должна менять настольный вид —
        прямое указание владельца 10.09.2026. Телефонная раскладка строки
        (заголовок в две строки, подпись раздела обычным регистром) живёт под
        isNarrow, а под ним прежняя настольная остаётся дословно."""
        self.assertIn('{isNarrow ? (', self.BELL)
        self.assertIn('notifications-item-title', self.BELL)
        self.assertIn('uppercase tracking-wide text-slate-400', self.BELL)
        self.assertIn('truncate text-[13.5px] font-medium text-slate-900', self.BELL)

    def test_sheet_moves_aside_from_a_side_bar(self):
        """Боком бар занимает край экрана — лист обязан отойти от него."""
        self.assertIn('body[data-tabbar-side="right"] .mobile-bell-slot .notifications-dropdown', SHELL_CSS)
        self.assertIn('body[data-tabbar-side="left"] .mobile-bell-slot .notifications-dropdown', SHELL_CSS)

    def test_backdrop_and_done_button_exist(self):
        """Лист занимает почти весь экран: без подложки непонятно, что портал
        под ним жив, а без «Готово» — как закрыть список."""
        self.assertIn("const backdrop = isNarrow && (open || closing)", self.BELL)
        self.assertIn('createPortal(', self.BELL)
        self.assertIn('className={`notifications-backdrop${open && !closing ? \' is-open\' : \'\'}`}', self.BELL)
        self.assertIn('{isNarrow && (', self.BELL)
        self.assertIn('Готово', self.BELL)

    def test_dark_sheet_repaints_the_light_markup(self):
        """Разметка панели написана под светлую подложку (text-slate-900,
        text-slate-500): на чёрном листе «Всё прочитано» становилось чёрным на
        чёрном."""
        self.assertIn('html[data-otp-theme="dark"] .mobile-bell-slot .notifications-dropdown [class*="text-slate-9"]', SHELL_CSS)
        self.assertIn('color: var(--sheet-text) !important;', SHELL_CSS)
        self.assertIn('color: var(--sheet-muted) !important;', SHELL_CSS)

    def test_bell_can_be_dragged_away(self):
        """Колокол висит ПОВЕРХ содержимого, и правый верхний угол занимает не
        только он: у инструкции аукциона смен там крестик, и закрыть её на
        телефоне было нельзя вовсе — тап приходил колоколу. Поэтому колокол
        двигается; подробности жеста стережёт tests/mobile_bell_drag.test.mjs."""
        self.assertIn('<MobileBellSlot userId={user?.id} side={mobileTabSide}>{bell}</MobileBellSlot>', APP)
        self.assertNotIn('<div className="mobile-bell-slot">', APP)
        # Запрет прокрутки — только под кнопкой: лист уведомлений лежит внутри
        # того же слота, и запрет на слоте убил бы прокрутку списка.
        self.assertIn('.mobile-bell-slot > div > button *', SHELL_CSS)
        self.assertNotIn('touch-action', css_block(SHELL_CSS, '.mobile-bell-slot {', 200))

    def test_backdrop_sits_under_the_sheet_and_over_the_bar(self):
        backdrop_z = int(re.search(r'z-index:\s*(\d+);', css_block(SHELL_CSS, '.notifications-backdrop {', 400)).group(1))
        slot_z = int(re.search(r'z-index:\s*(\d+);', css_block(SHELL_CSS, '.mobile-bell-slot {', 400)).group(1))
        bar_z = int(re.search(r'z-index:\s*(\d+);', css_block(SHELL_CSS, '.mobile-tabbar {', 400)).group(1))
        self.assertLess(backdrop_z, slot_z, 'подложка накрыла бы сам колокол')
        self.assertLess(bar_z, slot_z, 'лист уехал бы под бар разделов')


class ScrollTitleTests(unittest.TestCase):
    """Шапка «Профиля», проявляющаяся при прокрутке (решение владельца
    10.09.2026: «как у телеграмма — прокручиваешь вниз, и твоё имя
    показывается сверху»)."""

    TITLE = (ROOT / 'src' / 'components' / 'common' / 'MobileScrollTitle.jsx').read_text(encoding='utf-8')
    TOPBAR = (ROOT / 'src' / 'components' / 'common' / 'MobilePageChrome.jsx').read_text(encoding='utf-8')

    def test_trigger_is_reachable_at_all(self):
        """Первая версия ждала, когда крупное имя уедет ПОД шапку, — и не
        срабатывала НИ РАЗУ: у «Профиля» вся страница на телефоне 1011 px при
        экране 844, прокрутить её можно на 167 px, а крупное имя стоит на
        435-м. Владелец так и сказал: «имя не прокручивается». Признак теперь
        один и достижимый — страница сдвинулась больше чем на дрожь пальца."""
        self.assertNotIn('IntersectionObserver', self.TITLE)
        self.assertIn('const SCROLLED_AT = ', self.TOPBAR)
        threshold = int(re.search(r'const SCROLLED_AT = (\d+);', self.TOPBAR).group(1))
        self.assertLessEqual(threshold, 60, 'порог выше сотни пикселей у «Профиля» недостижим')

    def test_one_passive_listener_for_the_whole_shell(self):
        """onscroll на телефоне зовётся на каждый кадр движения пальца.
        Слушатель один на всю оболочку, пассивный, и трогает состояние только
        на ПЕРЕХОДЕ через порог; само имя подписки не имеет вовсе и читает
        признак стилями."""
        self.assertIn("window.addEventListener('scroll', sync, { passive: true });", self.TOPBAR)
        self.assertIn('if (next === scrolled) return;', self.TOPBAR)
        self.assertNotIn("addEventListener('scroll'", self.TITLE)
        # Своё стекло у имени: полосы под ним больше нет, а читаться поверх
        # содержимого раздела оно обязано.
        self.assertIn('backdrop-filter: blur(', css_block(SHELL_CSS, '\n.mobile-scroll-title {', 900))
        self.assertNotIn('useState', self.TOPBAR)
        self.assertIn('body[data-mobile-scrolled] .mobile-scroll-title', SHELL_CSS)

    def test_bar_goes_through_a_portal(self):
        """Внутри .main-content шапке мешают двое: свой overflow-x у раздела
        (обрезал бы размытие по краям) и верхний отступ под колокол — полоса
        встала бы на 56 px ниже, чем нужно."""
        self.assertIn('createPortal(', self.TITLE)
        self.assertIn('document.body,', self.TITLE)

    def test_bar_is_mobile_only(self):
        """На компьютере имя и так на виду, а раздел не прокручивается
        страницей — показывать нечего."""
        self.assertIn('if (!active', self.TITLE)
        self.assertIn('active={isMobileShell}', APP)

    def test_bar_leaves_room_for_the_corner_bell(self):
        """Колокол висит в том же углу: без запаса длинное имя заезжало бы
        прямо под него, а сам колокол обязан оставаться нажимаемым."""
        block = css_block(SHELL_CSS, '\n.mobile-scroll-title {', 900)
        bar_z = int(re.search(r'z-index:\s*(\d+);', block).group(1))
        slot_z = int(re.search(r'z-index:\s*(\d+);', css_block(SHELL_CSS, '.mobile-bell-slot {', 400)).group(1))
        self.assertLess(bar_z, slot_z)
        self.assertIn('pointer-events: none;', block)
        self.assertIn('62px', block)


class PageChromeTests(unittest.TestCase):
    """Обвес страницы: цвет СИСТЕМНОЙ полосы состояния и признак «прокручено».

    Владелец 10.09.2026: «убрать прозрачную полоску сверху, я имел в виду вот
    есть же чёлка телефона, где отображается заряд и т.д., данную полоску
    сделать адаптивной». То есть своей полосы поверх раздела быть не должно, а
    подстраиваться обязана системная — та, до которой CSS не достаёт вовсе.
    """

    CHROME = (ROOT / 'src' / 'components' / 'common' / 'MobilePageChrome.jsx').read_text(encoding='utf-8')

    def test_no_bar_of_our_own_is_drawn(self):
        """Компонент ничего не рисует: полосу поверх раздела убрали."""
        self.assertIn('return null;', self.CHROME)
        self.assertNotIn('createPortal', self.CHROME)
        self.assertNotIn('mobile-top-bar', SHELL_CSS)
        self.assertNotIn('MobileTopBar', APP)

    def test_system_status_bar_follows_the_page(self):
        """Цвет системной полосы берётся из meta[theme-color], и его надо
        менять на каждую смену раздела — стилями туда не дотянуться."""
        self.assertIn("document.querySelector('meta[name=\"theme-color\"]')", self.CHROME)
        self.assertIn("meta?.setAttribute('content', color)", self.CHROME)
        self.assertIn('<meta name="theme-color"', (ROOT / 'index.html').read_text(encoding='utf-8'))

    def test_page_colour_is_read_from_the_section_itself(self):
        """Списка «какой раздел какого цвета» быть не должно: у разделов
        разные классы (bg-white, bg-slate-50, градиент), и список разъедется
        с разметкой на первой же правке. Читаем вычисленный стиль.

        Корень — первый ВИДИМЫЙ ребёнок .main-content: скрытый фрейм «Журнала
        оценок» стоит в разметке раньше разделов и красил полосу своим фоном
        (замер 14.10.2026). Раздел, приехавший отдельным чанком, встаёт уже
        после заглушки Suspense — цвет перечитывается, когда у .main-content
        меняются дети."""
        self.assertIn("document.querySelector('.main-content')", self.CHROME)
        self.assertIn("getComputedStyle(child).display !== 'none'", self.CHROME)
        self.assertIn('getComputedStyle(root).backgroundColor', self.CHROME)
        self.assertIn('observer?.observe(main, { childList: true });', self.CHROME)
        self.assertIn('observer?.disconnect();', self.CHROME)
        self.assertIn("body.style.setProperty('--mobile-page-bg', color)", self.CHROME)
        self.assertIn('background: var(--mobile-page-bg, transparent);', SHELL_CSS)

    def test_transparent_section_keeps_the_old_colour(self):
        """У раздела с прозрачным корнем шва и так не будет: под вырезом и под
        ним один и тот же цвет. Красить полосу цветом карточки внутри раздела
        было бы хуже, чем не красить вовсе."""
        self.assertIn('const isOpaque = (color) =>', self.CHROME)
        self.assertIn("body.style.removeProperty('--mobile-page-bg')", self.CHROME)

    def test_scrolled_flag_is_one_passive_listener(self):
        self.assertIn("window.addEventListener('scroll', sync, { passive: true });", self.CHROME)
        self.assertIn('if (next === scrolled) return;', self.CHROME)
        self.assertNotIn('useState', self.CHROME)

    def test_chrome_is_mobile_only(self):
        self.assertIn('if (!active', self.CHROME)
        self.assertIn('<MobilePageChrome active={isMobileShell}', APP)


class BackGestureTests(unittest.TestCase):
    """Системное «назад»: свайп от края в iOS и кнопка в Android.

    Владелец 10.09.2026: «управление жестами не работает, на телефоне просто
    делаю назад, а оно не идёт назад». Причина — портал одна страница: разделы
    и окна живут состоянием, записей в истории не заводит ни одно из них (во
    всём App.jsx был только replaceState), и жест уводил ИЗ приложения.
    """

    STACK = (ROOT / 'src' / 'utils' / 'mobileBackStack.js').read_text(encoding='utf-8')
    HOOK = (ROOT / 'src' / 'components' / 'common' / 'useScreenBackGesture.js').read_text(encoding='utf-8')
    IOS = (ROOT / 'src' / 'components' / 'ui' / 'ios.jsx').read_text(encoding='utf-8')

    def test_one_stack_for_every_screen(self):
        """Экраны вкладываются друг в друга, и «назад» обязано снимать ровно
        верхний: слушатели, разложенные по компонентам, сработали бы все разом
        и закрыли бы весь стопкой."""
        self.assertIn("window.addEventListener('popstate', handlePop)", self.STACK)
        self.assertIn('const stack = [];', self.STACK)
        self.assertIn('const top = stack[stack.length - 1];', self.STACK)
        self.assertIn('stack.pop();', self.STACK)

    def test_entries_never_outgrow_the_open_layers(self):
        """ЗАПИСЕЙ РОВНО СТОЛЬКО, СКОЛЬКО ОТКРЫТЫХ СЛОЁВ.

        Публикация на Pages подменяет сборку разом, у открытого приложения
        остаётся прежняя, и портал лечится перезагрузкой; записи, положенные ДО
        неё, принадлежат ПРЕЖНЕМУ документу, и шаг назад в них грузит приложение
        заново. Но это про записи НИЖЕ дна — а дно кладётся сразу после
        перезагрузки, и ниже него жест не пускает. Наши записи всегда выше дна и
        всегда принадлежат живому документу.

        Расти им тоже некуда: сверка кладёт запись только на слой, которого ещё
        нет, а лишние срезает следующий pushState — он отбрасывает всё, что было
        впереди. Замер 11.09.2026: восемь кругов «открыл профиль → мах» держат
        history.length на четырёх записях."""
        self.assertIn('if (guards.length >= stack.length) return;', self.STACK)
        self.assertIn('const entry = { close, section: Boolean(options?.section) };', self.STACK)
        # Снятую жестом запись кладём заново, если внизу что-то осталось.
        pop = self.STACK[self.STACK.index('const handlePop'):self.STACK.index('const listen')]
        self.assertIn('scheduleSync();', pop)

    def test_frame_is_reconciled_once(self):
        """Один кадр закрывает шторку разделов и открывает «Сменить логин»:
        сначала ВСЕ уборки, потом ВСЕ подписки — порядок задаёт React. Правя
        историю на месте, мы сняли бы сторожевую запись и положили заново, а
        history.back() отложен, тогда как pushState мгновенен: шаг назад уводил
        бы уже из-под новой записи. Поэтому сверка одна на кадр."""
        self.assertIn('Promise.resolve().then(sync);', self.STACK)
        self.assertIn('if (syncScheduled', self.STACK)

    def test_floor_is_armed_before_the_first_screen(self):
        """Иначе самый первый свайп уходит мимо нас — в то, что лежит в истории
        ниже. После аварийной перезагрузки там записи прежнего документа."""
        self.assertIn('export const armBackFloor = (urlProvider) => {', self.STACK)
        self.assertIn('armBackFloor(() => buildAppViewUrl(backViewRef.current));', APP)
        # Ниже дна лежит адрес ещё без ?view= (экран входа). Восстановив дно
        # молча, мы оставили бы человека с адресом без раздела — и следующая
        # перезагрузка, а её приносит каждая публикация, открыла бы ему раздел
        # по умолчанию вместо того, где он стоит.
        self.assertIn('url || window.location.href', self.STACK)

    def test_screen_may_refuse_to_close(self):
        """Обязательную новость не закрывает ни крестик, ни Esc — и «назад» не
        должно. Но провалиться мимо неё жест тоже не вправе: под окном сменился
        бы раздел. Поэтому close возвращает false, а экран кладётся обратно."""
        self.assertIn('if (top.close() === false) stack.push(top);', self.STACK)
        news = (ROOT / 'src' / 'components' / 'news' / 'NewsOfDayModal.jsx').read_text(encoding='utf-8')
        self.assertIn('if (!current || current.is_mandatory) return false;', news)
        events = (ROOT / 'src' / 'components' / 'events' / 'EventsView.jsx').read_text(encoding='utf-8')
        self.assertIn('if (submitting) return false;', events)

    def test_back_never_leaves_the_document(self):
        """ПУСТОЙ СТЕК — ЭТО ДНО, И УХОДИТЬ С НЕГО НЕКУДА.

        Портал — одно приложение на одной странице, и «назад» ниже его корня
        выводит из ДОКУМЕНТА: человек остаётся на белом экране. В браузере
        оттуда есть выход адресной строкой, а в установленном портале нет ни
        строки, ни кнопки «вперёд» — только закрыть приложение и открыть
        заново. Владелец описал это как «при входе на разделы и назад сайт
        просто зависает»; воспроизводилось с двух нажатий (вход в раздел,
        «назад», «назад» → about:blank)."""
        self.assertIn('const armRoot = () => {', self.STACK)
        # На дне «назад» возвращает указатель на место, а не отпускает наружу.
        at = self.STACK.index('const handlePop = () => {')
        block = self.STACK[at:self.STACK.index('const listen = () => {')]
        self.assertIn('armRoot();', block)
        # Дно кладётся ДО первой своей записи, иначе первый же «назад» его снял бы.
        listen = self.STACK[self.STACK.index('const listen = () => {'):]
        self.assertIn('if (!rooted) armRoot();', listen)

    def test_root_entry_is_pushed_not_replaced(self):
        """replaceState затёр бы адрес, с которого человек в портал пришёл."""
        at = self.STACK.index('const armRoot = () => {')
        block = self.STACK[at:at + 400]
        self.assertIn('window.history.pushState(', self.STACK[self.STACK.index('const armRoot'):self.STACK.index('const sync')])
        self.assertNotIn('replaceState', block)

    def test_one_entry_per_layer_because_of_the_ios_snapshot(self):
        """У КАЖДОГО СЛОЯ СВОЯ ЗАПИСЬ ИСТОРИИ, И РЕШАЕТ ЭТО НЕ УДОБСТВО, А iOS.

        Во время маха пальцем от края система показывает не живую страницу, а
        СНИМОК той записи, куда человек возвращается. Снимок делается в момент
        ухода с записи и больше не обновляется.

        Пока запись была одна на все слои, снимок у неё был один — сделанный
        тогда, когда открылся ПЕРВЫЙ слой, то есть с разделом. Владелец
        11.09.2026 прислал видео: экран «Пароль» уезжает вправо, из-под него
        выезжает раздел «Супервайзеры», и лишь через треть секунды появляется
        живой профиль. Со стороны — «свайп перекидывает в другой раздел и
        обратно в профиль». В замерах состояния этого не видно ВООБЩЕ: DOM и
        адрес всё это время правильные, потому что показанное системой к DOM
        отношения не имеет.

        С записью на слой снимок берётся когда надо: открывая экран поверх
        профиля, мы уходим с записи профиля — её снимком и становится профиль."""
        self.assertIn('if (guards.length >= stack.length) return;', self.STACK)
        self.assertIn('let guards = [];', self.STACK)
        # ЗА РАЗ — ОДНА ЗАПИСЬ: положенные пачкой в одном кадре живут доли
        # миллисекунды и не успевают быть снятыми, снимок у них ПУСТОЙ, и мах
        # вытягивает на экран белое полотно (видео владельца IMG_4308: белый
        # экран БЕЗ бара разделов, то есть не приложение, а снимок).
        self.assertIn('if (guards.length < stack.length) scheduleSync(true);', self.STACK)
        self.assertIn('window.requestAnimationFrame(() => window.requestAnimationFrame(sync));', self.STACK)
        # Своих шагов назад по-прежнему нет: лишние записи срезает следующий push.
        self.assertNotIn('window.history.back()', self.STACK)
        self.assertNotIn('history.go(', self.STACK)

    def test_counter_decides_not_the_state_of_the_entry(self):
        """СЧИТАЕМ СВОИ ЗАПИСИ, А НЕ ЧИТАЕМ ИХ СОСТОЯНИЕ.

        Метку в history.state читать нельзя: роутер «Курсов» переписывает
        состояние ТЕКУЩЕЙ записи своим, и наша метка на ней гаснет. Замер
        11.09.2026: после захода в «Курсы» первый шаг назад приходил «на чужую
        запись», мы возвращали дно и не закрывали ничего — «назад» из Курсов
        переставал работать с первого раза. Прод в тот же момент возвращал в
        «Задачи» с первого нажатия, то есть это был бы регресс.

        Счёт живёт в переменной модуля: его не сотрёт никто."""
        pop = self.STACK[self.STACK.index('const handlePop'):self.STACK.index('const listen')]
        self.assertIn('if (!guards.length) {', pop)
        self.assertIn('guards.pop();', pop)
        self.assertNotIn('otpSeq ===', pop)

    def test_floor_survives_a_two_step_swipe(self):
        """НИЖЕ ДНА ЖЕСТ НЕ ПУСКАЕТ.

        Портал — одно приложение на одной странице, и шаг ниже его корня выводит
        из ДОКУМЕНТА: в установленном портале нет ни адресной строки, ни кнопки
        «вперёд» — только закрыть приложение и открыть заново. Владелец
        11.09.2026: «при входе на разделы и назад сайт просто зависает».

        Признак «мы ниже дна» — свои записи кончились."""
        pop = self.STACK[self.STACK.index('const handlePop'):self.STACK.index('const listen')]
        self.assertIn('if (!guards.length) {', pop)
        self.assertIn('armRoot();', pop)
        # И дно под записями обязано быть заведено до первой из них.
        self.assertIn('if (!guards.length && !standingOnFloor()) armRoot();', self.STACK)

    def test_pop_never_lets_a_foreign_address_through(self):
        """АДРЕС В НАШИХ ЗАПИСЯХ ЗАМЕРЗАЕТ, И ЭТО ОН «ПЕРЕКИДЫВАЛ В ДРУГОЙ РАЗДЕЛ».

        Наши записи держат тот адрес, который был в строке в момент их
        появления: сменив раздел, портал правит адрес только у ТЕКУЩЕЙ записи,
        до лежащих ниже ему не дотянуться. Плёнка history с самого входа
        (замер 11.09.2026): дно получает `?view=wiki` в ту секунду, когда
        человек первый раз уходит из стартового раздела, и держит его весь
        сеанс; дальше любой шаг назад приземляется на дно, браузер
        восстанавливает его адрес, роутер читает и уводит портал в Вики."""
        self.assertIn('const restoreOwnUrl = () => {', self.STACK)
        pop = self.STACK[self.STACK.index('const handlePop'):self.STACK.index('const listen')]
        self.assertIn('restoreOwnUrl();', pop)
        # ПЕРВОЙ строкой обработчика: следующим адрес читает роутер.
        self.assertLess(pop.index('restoreOwnUrl();'), pop.index('if (!guards.length)'))
        self.assertIn("window.history.replaceState(window.history.state, '', url);", self.STACK)

    def test_window_never_swaps_the_section_under_itself(self):
        """ПОД ОТКРЫТЫМ ОКНОМ РАЗДЕЛ НЕ МЕНЯЕТСЯ.

        Окно обязано само проситься в стек (useScreenBackGesture), но забыть об
        этом легко: на 11.09.2026 так было у девяти окон, пять из них в
        «Задачах». Жест перешагивал через окно и снимал запись перехода между
        разделами: человек свайпал, чтобы закрыть окно, а получал чужой раздел.

        Страховка общая и на всё, что напишут дальше."""
        self.assertIn("const hasOpenScreen = () => {", self.STACK)
        self.assertIn(".otp-modal-root:not(.is-leaving)", self.STACK)
        pop = self.STACK[self.STACK.index('const handlePop'):self.STACK.index('const listen')]
        self.assertIn('if (top?.section && hasOpenScreen()) {', pop)
        self.assertIn('}, { section: true });', APP)
        self.assertIn("section: Boolean(options?.section)", self.STACK)

    def test_every_window_asks_the_gesture_to_close_it(self):
        """КАЖДОЕ ОКНО ОБЯЗАНО ПРОСИТЬСЯ В СТЕК.

        Метка otp-modal-root делает окно экраном (въезд, уход, место над баром),
        но жест «назад» она не подключает — его подключает хук. Забытый хук не
        виден никак: окно открывается, закрывается крестиком, и только на
        телефоне свайп молча меняет раздел вместо закрытия."""
        skip = {
            # Разметка трёх экранов учётки живёт в разделе App, и запись за них
            # кладёт он же — одним хуком на все три (closeAccountScreens).
            'MobileAccountScreen.jsx',
        }
        forgotten = []
        for path in sorted((ROOT / 'src').rglob('*.jsx')):
            if path.name in skip:
                continue
            text = path.read_text(encoding='utf-8')
            if 'otp-modal-root' not in text:
                continue
            if 'useScreenBackGesture' in text:
                continue
            # Окно, у которого телефонная ветка — IosModal, запись кладёт сам
            # примитив: свой хук рядом с ним дал бы ВТОРУЮ запись, и один жест
            # снимал бы два слоя (так устроен «Запрос на переоценку»).
            if 'IosModal' in text and 'isMobileShell' in text:
                continue
            forgotten.append(str(path.relative_to(ROOT)))
        self.assertEqual(forgotten, [], f'окна без записи в стеке: {forgotten}')

    def test_marks_do_not_blur_into_each_other(self):
        """Состояние копируется с текущей записи, поэтому метки ставятся обе:
        иначе сторожевая унаследовала бы otpRoot и стала бы неотличима от дна —
        а отличать их приходится."""
        self.assertIn('otpRoot: true, otpBack: false', self.STACK)
        self.assertIn('otpRoot: false, otpBack: true', self.STACK)

    def test_stack_never_steps_back_on_its_own(self):
        """Своих шагов назад у стека нет ни одного.

        Раньше сверка снимала лишнюю сторожевую запись шагом назад. Этот шаг
        складывался с жестом человека в ОДИН переход на две записи, а пришедший
        popstate счётчик засчитывал как наш — шаг человека пропадал, и указатель
        оставался на чужой записи. Замер 11.09.2026: «назад» на дне уводило в
        раздел, открытый двумя шагами раньше. Цена: после закрытия последнего
        экрана крестиком первый «назад» ничего не делает — но закрывать в этот
        момент и правда нечего."""
        self.assertNotIn('pendingBacks', self.STACK)

    def test_stack_subscribes_before_the_router(self):
        """Порядок слушателей popstate решает. Роутер заводит свой в
        layout-эффекте; эффекты React выполняет снизу вверх, поэтому App —
        ребёнок BrowserRouter — успевает подписаться первым ТОЛЬКО из
        layout-эффекта. С обычным useEffect роутер читал адрес чужой записи
        раньше, чем мы возвращали свой, и «назад» на дне меняло раздел."""
        at = APP.index('armBackFloor(() => buildAppViewUrl(backViewRef.current));')
        block = APP[at - 900:at]
        self.assertIn('useLayoutEffect(() => {', block)

    def test_gesture_is_mobile_only(self):
        """На компьютере «назад» означает «предыдущая страница»: закрывать им
        окно значило бы менять поведение браузера."""
        self.assertIn('if (!active) return undefined;', self.HOOK)
        self.assertIn('useScreenBackGesture(isNarrow && open, onClose);', self.IOS)
        self.assertIn('useScreenBackGesture(isNarrowModal && open, onClose);', APP)
        sheet = (ROOT / 'src' / 'components' / 'common' / 'FullscreenSheet.jsx').read_text(encoding='utf-8')
        self.assertIn('useScreenBackGesture(isNarrowShell && open, onClose);', sheet)

    def test_sections_are_walked_back_too(self):
        """Без записи на раздел жест с первого же экрана уводил бы из портала."""
        self.assertIn('const backViewRef = useRef(view);', APP)
        self.assertIn('const restoringViewRef = useRef(false);', APP)
        self.assertIn('navigateToView(from);', APP)

    def test_restore_does_not_push_again(self):
        """Иначе на каждый жест ложилась бы новая запись, и «назад» перестало
        бы уводить дальше первого шага."""
        self.assertIn('const wasRestoring = restoringViewRef.current;', APP)
        self.assertIn('if (wasRestoring || wasRedirect) return;', APP)
        self.assertIn('restoringViewRef.current = false;', APP)

    def test_flags_are_cleared_on_every_run(self):
        """Поднятый флаг, который некому опустить, съел бы запись у следующего
        перехода — и «назад» шагнуло бы ЧЕРЕЗ раздел.

        Так и выходило бы: возврат в раздел, где мы уже стоим, React до рендера
        не доводит, эффект не срабатывает, и флаг доживал бы до настоящего
        перехода."""
        at = APP.index('const from = backViewRef.current;')
        block = APP[at:at + 900]
        # Снятие флагов идёт ДО любого раннего выхода из эффекта.
        self.assertLess(block.index('redirectViewRef.current = false;'), block.index('if (!isMobileShell'))
        self.assertIn('if (backViewRef.current !== from) restoringViewRef.current = true;', APP)
        self.assertIn('if (!nextView || nextView === backViewRef.current) return;', APP)

    def test_gate_redirects_leave_no_entry(self):
        """ПЕРЕБРОС — НЕ ПЕРЕХОД. Раздел меняет гейт, а не человек: вход
        открывает раздел по умолчанию роли, стражи уводят из закрытого раздела,
        выход возвращает к началу. Владелец 11.09.2026: «перекидывает вообще в
        другой раздел, а не оттуда, откуда ты начинал» — «назад» с первого же
        раздела уходило в «Мои часы», где человек не был.

        Замерено в браузере: после входа админа история была на запись длиннее,
        чем разделов он открыл."""
        self.assertIn('const redirectToView = useCallback((nextView) => {', APP)
        for anchor, end in (
            ('// Persist and restore view (after user is loaded', 'requestedViewFromLocation]);'),
            ('// Do not touch view while authentication is still initializing', 'canAccessFourYouSection]);'),
            ('// Гард видимости разделов по отделу (Этап 10)', 'wikiSectionEnabled, view]);'),
        ):
            at = APP.index(anchor)
            block = APP[at:APP.index(end, at)]
            self.assertNotIn('setView(', block, f'переброс кладёт запись: {anchor}')
            self.assertIn('redirectToView(', block)

    def test_logout_drops_the_entries_of_the_session(self):
        """Иначе «назад» с экрана входа уводило бы в разделы ушедшего человека,
        а следующего вошедшего первое же нажатие выбрасывало бы в чужой."""
        self.assertIn('export const clearBackStack = ', self.STACK)
        self.assertIn('clearBackStack();', APP)

    def test_sheet_and_bell_are_screens_too(self):
        """Без своей записи жест снимал верхнюю чужую — запись перехода между
        разделами: человек открывал шторку, жал «назад» и оказывался в соседнем
        разделе, а лист уведомлений при этом оставался открытым."""
        self.assertIn('useScreenBackGesture(isMobileShell && mobileMenuOpen, closeMobileMenu);', APP)
        bell = (ROOT / 'src' / 'components' / 'notifications' / 'NotificationsBell.jsx').read_text(encoding='utf-8')
        self.assertIn('useScreenBackGesture(isNarrow && open, close);', bell)

    def test_own_overlays_are_screens_too(self):
        """Окна, свёрстанные внутри разделов, жест не видел вовсе: «назад» над
        ними снимало верхнюю чужую запись — переход между разделами, — и
        человек, закрыв окно, оказывался не там, откуда пришёл.

        Здесь — те, что на телефоне открываются каждый день. Окна аукциона
        смен намеренно не трогаем: они оставлены второй машине."""
        cases = (
            ('wiki/WikiSearch.jsx', 'useScreenBackGesture(isMobileShell && sheetOpen, close);'),
            ('common/InstallGuideSheet.jsx', 'useScreenBackGesture(isMobileShell && open, onClose);'),
            ('c2d_eval/MyLowRatings.jsx', 'useScreenBackGesture(isMobileShell && open, () => setOpen(false));'),
            ('events/EventsView.jsx', 'useScreenBackGesture(isMobileShell, onClose);'),
        )
        for path, call in cases:
            source = (ROOT / 'src' / 'components' / path).read_text(encoding='utf-8')
            self.assertIn(call, source, f'{path}: окно не слышит «назад»')
            self.assertIn('useIsMobileShell', source, f'{path}: жест не заперт на телефон')

    def test_screen_keeps_no_stale_callback(self):
        """onClose приходит заново на каждом рендере раздела: новая функция в
        зависимостях снимала бы и клала запись на каждый чужой рендер."""
        self.assertIn('const closeRef = useRef(onClose);', self.HOOK)
        self.assertIn('}, [active]);', self.HOOK)


class ModalScreenTests(unittest.TestCase):
    """Окна на телефоне — экраны с плавным переходом, а не карточки.

    Решение владельца 10.09.2026: «убрать все модалки и вместо них сделать
    плавное переключение 1 в 1 как в телеграмме, так как модалка на мобильном
    устройстве выглядит не очень». Карточка посреди затемнённого экрана —
    приём настольный: на телефоне она и так во весь экран, и от окна остаются
    только приметы — затемнение по краям, скругление, тень.
    """

    IOS = (ROOT / 'src' / 'components' / 'ui' / 'ios.jsx').read_text(encoding='utf-8')

    def test_screen_slides_in_and_out(self):
        block = css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root {', 400)
        self.assertIn('animation: otp-screen-in', block)
        self.assertIn('padding: 0 !important;', block)
        leaving = css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root.is-leaving {', 300)
        self.assertIn('animation: otp-screen-out', leaving)
        self.assertIn('@keyframes otp-screen-in', SHELL_CSS)
        self.assertIn('@keyframes otp-screen-out', SHELL_CSS)

    def test_exit_timing_matches_the_unmount_delay(self):
        """Разойдясь, они дадут либо обрубленную анимацию, либо застывший на
        кадр пустой экран."""
        js_ms = int(re.search(r'const SCREEN_LEAVE_MS = (\d+);', self.IOS).group(1))
        css_s = float(re.search(r'animation: otp-screen-out ([\d.]+)s', SHELL_CSS).group(1))
        self.assertEqual(js_ms, round(css_s * 1000))

    def test_markup_stays_while_the_screen_leaves(self):
        """Иначе анимировать нечего: разметку снимают в тот же кадр."""
        self.assertIn('if (!open && !leaving) return null;', self.IOS)
        self.assertIn("${leaving ? ' is-leaving' : ''}", self.IOS)

    def test_leaving_delay_is_per_device(self):
        """Телефон — уход экраном (SCREEN_LEAVE_MS), компьютер — короткое угасание
        окна (WINDOW_LEAVE_MS; просьба владельца 09.10.2026 — «слишком резкое
        закрытие и открытие»). При «Уменьшить движение» окно снимается сразу."""
        self.assertIn("const delay = embedded ? 0 : (isNarrow ? SCREEN_LEAVE_MS : (prefersReducedMotion() ? 0 : WINDOW_LEAVE_MS));", self.IOS)
        self.assertIn('if (!wasOpen.current || !delay)', self.IOS)

    def test_desktop_window_motion_matches_the_unmount_delay(self):
        """Угасание окна на компьютере и задержка его снятия — одно число: иначе
        окно либо обрубается посреди движения, либо висит лишний кадр пустым."""
        js_ms = int(re.search(r'export const WINDOW_LEAVE_MS = (\d+);', self.IOS).group(1))
        config = (ROOT / 'tailwind.config.cjs').read_text(encoding='utf-8')
        out_s = float(re.search(r"'window-out': 'windowOut ([\d.]+)s", config).group(1))
        dim_s = float(re.search(r"'window-dim-out': 'windowDimOut ([\d.]+)s", config).group(1))
        self.assertEqual(js_ms, round(out_s * 1000))
        self.assertEqual(js_ms, round(dim_s * 1000))
        # Движение полотна — только на компьютере: на телефоне оно ехало бы внутри экрана.
        self.assertIn("const panelMotion = isNarrow ? '' :", self.IOS)
        self.assertIn("const dimMotion = isNarrow ? '' :", self.IOS)

    def test_window_height_follows_content_only_when_asked_and_only_on_desktop(self):
        """Смена высоты окна по sizeKey (жалоба владельца 12.10.2026: «мини
        карточка загрузка и резко она увеличивается»). Окно без sizeKey не
        трогаем — движения в нём нет; на телефоне окно — экран во всю высоту,
        расти ему некуда; при «Уменьшить движение» рамка встаёт сразу. Высота
        «было» берётся при отрисовке, пока содержимое ещё прежнее: после
        подмены мерить уже нечего. Сам расчёт движения — в utils/windowResize.js
        под своим тестом (tests/window_resize.test.mjs)."""
        self.assertIn('embedded = false, headerActions = null, sizeKey }) => {', self.IOS)
        self.assertIn('if (sizeKeySeen.current !== sizeKey) {', self.IOS)
        self.assertIn('if (!open || sizeKey === undefined) return undefined;', self.IOS)
        self.assertIn("if (!from || !panel || isNarrow || embedded || prefersReducedMotion() "
                      "|| typeof panel.animate !== 'function') return forget;", self.IOS)
        self.assertIn('}, [sizeKey, open]);', self.IOS)
        # Отправная высота — только та, что побыла на экране: форма заявки заполняет себя
        # эффектом после первого кадра, и без этого окно «подрастало» бы при каждом открытии.
        self.assertIn('sizeFrom.current = panelRef.current && (sizeShown.current || resizing.current) '
                      '? panelRef.current.offsetHeight : null;', self.IOS)
        self.assertIn('second = requestAnimationFrame(() => { sizeShown.current = true; });', self.IOS)
        self.assertIn("import { windowResizeMotion } from '../../utils/windowResize';", self.IOS)
        # Меряется панель окна, а полоса прокрутки на время движения прячется у его тела.
        self.assertIn('<div ref={panelRef} className={embedded ?', self.IOS)
        self.assertIn('<div ref={bodyRef} className={bodyClassName}>', self.IOS)

    def test_dim_is_off_and_panel_fills_the_screen(self):
        self.assertIn('body.mobile-shell .otp-modal-dim', SHELL_CSS)
        panel = css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root .otp-modal-panel {', 600)
        self.assertIn('border-radius: 0 !important;', panel)
        self.assertIn('box-shadow: none !important;', panel)
        self.assertIn('height: 100% !important;', panel)

    def test_bespoke_windows_get_a_gentler_rule(self):
        """У окон разделов внутреннее устройство разное: где карточка на
        flex-колонке со своей полосой прокрутки, где обычный блок с
        overflow-hidden. Жёсткое height: 100% срезало бы содержимое второго без
        всякой возможности прокрутить."""
        card = css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root .otp-modal-card {', 600)
        self.assertIn('min-height: 100%;', card)
        self.assertNotIn('height: 100% !important;', card)
        # Смена логина и пароля свёрстана прямо в App: «модалка нам не нужна».
        self.assertIn('otp-modal-card pointer-events-auto', APP)
        self.assertIn('otp-modal-back order-first', APP)
        for name in ('AccountAvatarModal', 'UserEditModal', 'HistoryModal', 'DisputeModal'):
            source = (ROOT / 'src' / 'components' / 'modals' / f'{name}.jsx').read_text(encoding='utf-8')
            self.assertIn('otp-modal-root', source, name)
            self.assertIn('otp-modal-card', source, name)

    def test_bespoke_screens_scroll_instead_of_the_section_under_them(self):
        """ЭКРАН ПРОКРУЧИВАЕТСЯ САМ — и это держится на трёх правилах разом.

        Корню оболочка ставит `align-items: stretch`, а карточка — элемент его
        flex-строки: растяжка ЗАДАЁТ ей высоту экрана, и расти по содержимому
        `min-height: 100%` уже нечему. У карточки с overflow-hidden (экран
        «Изменить данные» в «Учете сотрудников») лишнее при этом срезалось
        совсем: прокручивать экрану было нечего, палец увозил РАЗДЕЛ ПОД НИМ, а
        нижние поля формы были недостижимы вовсе.

        Обрезка мешает и липким шапкам: обрезающий предок сам становится
        «прокручиваемым» для потомков с position: sticky, а карточка не
        прокручивается никогда — стеклянная полоса со стрелкой уезжала вместе с
        содержимым. Кадр фотографии — единственное исключение: там снимок
        обязан оставаться в границах экрана.
        """
        root = css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root {', 400)
        self.assertIn('align-items: stretch !important;', root)
        card = css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root .otp-modal-card {', 1400)
        self.assertIn('align-self: flex-start;', card)
        self.assertIn(
            'body.mobile-shell .otp-modal-root .otp-modal-card:not(.mobile-crop__card) {',
            SHELL_CSS,
        )
        clip = css_block(
            SHELL_CSS,
            'body.mobile-shell .otp-modal-root .otp-modal-card:not(.mobile-crop__card) {',
            120,
        )
        self.assertIn('overflow: visible;', clip)
        self.assertIn('overflow: hidden;', css_block(SHELL_CSS, 'body.mobile-shell .mobile-crop__card {', 300))
        # Докрутив экран до конца, палец продолжал движение — и увозил раздел
        # под экраном: закрыв окно, человек оказывался в другом месте списка.
        screen = css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root:has(.otp-modal-card) {', 700)
        self.assertIn('overflow-y: auto;', screen)
        self.assertIn('overscroll-behavior: contain;', screen)
        # Шапки этих экранов липкие — ради них обрезку и снимали.
        for path, selector in (
            ('src/components/modals/user-edit-mobile.css', 'body.mobile-shell .uem-bar {'),
            ('src/components/modals/history-mobile.css', 'body.mobile-shell .hist-m-bar {'),
        ):
            block = css_block((ROOT / path).read_text(encoding='utf-8'), selector, 200)
            self.assertIn('position: sticky;', block, path)

    def test_back_chevron_replaces_the_cross_on_a_phone(self):
        """Крестик в правом углу читается как «отменить»; уход с экрана в
        мессенджере делают шевроном слева. Двух кнопок «закрыть» в одной шапке
        быть не должно."""
        # shown — то, что окно показывает (при уходе — то, что было в момент закрытия).
        self.assertIn('{(shown.onBack || isNarrow) && (', self.IOS)
        # Подпись «Назад» рядом со стрелкой убрана 10.09.2026: это вторая
        # подпись к тому же действию, а место в шапке телефона дороже всего.
        self.assertNotIn('<span>Назад</span>', self.IOS)
        self.assertIn('aria-label="Назад"', self.IOS)
        self.assertIn('{!isNarrow && (', self.IOS)
        self.assertIn('otp-modal-back', APP)
        self.assertIn('{!isNarrowShell && (', APP)

    def test_head_clears_the_notch(self):
        """Шапка экрана начинается от самой верхней грани, а там вырез."""
        block = css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root .otp-modal-head {', 200)
        self.assertIn('env(safe-area-inset-top)', block)

    def test_shell_flag_comes_from_the_single_query(self):
        """Второй копии условия «мы на телефоне» быть не должно, а звать
        useMobileShell из примитива нельзя: тот ещё и ставит класс оболочки на
        <body> и гасил бы её на чужих размонтированиях."""
        hook = (ROOT / 'src' / 'components' / 'common' / 'useIsMobileShell.js').read_text(encoding='utf-8')
        self.assertIn('MOBILE_SHELL_QUERY', hook)
        self.assertNotIn('MOBILE_SHELL_CLASS', hook)
        self.assertIn("import useIsMobileShell from '../common/useIsMobileShell';", self.IOS)


class GestureTests(unittest.TestCase):
    """Жесты страницы: приближение выключено, прокрутка ведёт себя как в
    мобильном приложении.

    Обе поломки видны только с телефоном в руках. Наезд на поле при фокусе
    уводит экран в масштаб, из которого он сам не возвращается: бар разделов
    оказывается за краем, колокол повисает посреди содержимого. А фон,
    проезжающий под открытым листом, человек замечает только после закрытия —
    он оказывается в другом месте раздела и не понимает почему."""

    INDEX = (ROOT / 'index.html').read_text(encoding='utf-8')
    BELL = (ROOT / 'src' / 'components' / 'notifications' / 'NotificationsBell.jsx').read_text(encoding='utf-8')
    LOCK = (ROOT / 'src' / 'utils' / 'pageScrollLock.js').read_text(encoding='utf-8')

    def test_page_zoom_is_off(self):
        """Решение владельца 10.09.2026: портал на телефоне работает как
        приложение. maximum-scale снимает наезд iOS на поле при фокусе (в
        портале десятки полей по 12–14px), touch-action — двойной тап."""
        meta = re.search(r'<meta name="viewport" content="([^"]+)"', self.INDEX).group(1)
        self.assertIn('maximum-scale=1', meta)
        self.assertIn('user-scalable=no', meta)
        # Безопасная зона остаётся: без неё содержимое залезет под чёлку.
        self.assertIn('viewport-fit=cover', meta)
        self.assertIn('touch-action: manipulation;', css_block(SHELL_CSS, 'body.mobile-shell {', 200))

    def test_page_is_frozen_under_an_open_sheet(self):
        """Шторка разделов и лист уведомлений — оба."""
        self.assertIn('useEffect(() => holdPageScroll(isMobileShell && mobileMenuOpen), [isMobileShell, mobileMenuOpen]);', APP)
        self.assertIn('useEffect(() => holdPageScroll(isNarrow && (open || closing)), [isNarrow, open, closing]);', self.BELL)

    def test_lock_pins_the_body_and_counts_holders(self):
        """overflow: hidden на <body> в Safari на iOS прокрутку не
        останавливает вовсе — там прокручивается сам документ. И счётчик, а не
        флаг: колокол открывается поверх шторки, и первый же закрывшийся снял
        бы замок у обоих."""
        self.assertIn("style.position = 'fixed';", self.LOCK)
        self.assertIn('style.top = `${-savedScrollY}px`;', self.LOCK)
        self.assertNotIn("overflow = 'hidden'", self.LOCK)
        self.assertIn('depth += 1;', self.LOCK)
        self.assertIn('if (depth > 1) return;', self.LOCK)
        # Вернуть страницу на прежнее место обязательно: иначе закрытие листа
        # выбрасывает человека в начало раздела.
        self.assertIn('window.scrollTo(0, savedScrollY);', self.LOCK)

    def test_scroll_does_not_leak_between_layers(self):
        """Докрутив список листа или таблицу до края, палец не должен качнуть
        то, что под ними, — и не должен выполнить жест «назад» браузера."""
        self.assertIn('overscroll-behavior: contain;', css_block(SHELL_CSS, 'body.mobile-shell .sidebar > div {', 900))
        self.assertIn('overscroll-behavior-x: contain;', SHELL_CSS)


class ViewSwitchTests(unittest.TestCase):
    """Переключение раздела с бара — движение, а не подмена картинки."""

    def test_switch_animation_is_restarted_on_every_change(self):
        at = APP.index("el.classList.remove('mobile-view-switch');")
        block = APP[at:at + 900]
        # Чтение offsetWidth — не мусор: без него снятие и возврат класса
        # схлопываются в один кадр, и анимация не проигрывается заново.
        self.assertIn('void el.offsetWidth;', block)
        self.assertIn("el.classList.add('mobile-view-switch');", block)
        self.assertIn("el.addEventListener('animationend', done, { once: true });", block)
        self.assertIn("el.removeEventListener('animationend', done);", block)

    def test_switch_is_mobile_only(self):
        """На компьютере разделы открывают из сайдбара — содержимое там не
        «переключается», и лишняя анимация выглядела бы дрожью."""
        at = APP.index("previousViewRef.current = view;")
        self.assertIn('if (!isMobileShell) return undefined;', APP[at:at + 200])
        self.assertIn('body.mobile-shell .main-content.mobile-view-switch {', SHELL_CSS)

    def test_reduced_motion_is_respected(self):
        """Системная настройка «меньше движения» отменяет поездки, а не саму
        возможность попасть в раздел."""
        at = SHELL_CSS.index('@media (prefers-reduced-motion: reduce)')
        block = SHELL_CSS[at:at + 1200]
        self.assertIn('animation: none;', block)
        self.assertIn('transition: none;', block)
        # Экраны тоже: въезд справа — это движение, а не проявление.
        self.assertIn('body.mobile-shell .otp-modal-root,', block)
        self.assertIn('animation: none !important;', block)


class RouterAddressTests(unittest.TestCase):
    """Адрес раздела обязан лежать ВНУТРИ basename роутера.

    Владелец 11.09.2026: «иногда после кнопки назад или свайпа, так же в
    некоторых разделах ловит белый экран». Экран был именно белый — не окно
    ошибки: React-дерево не падало, его просто не рисовали.

    Механизм, замеренный в браузере на собранной версии с базой /OTP/ (на
    стенде с базой «/» он не воспроизводится ВОВСЕ — там basename равен «/», и
    роутер пропускает любой адрес):

      1. адрес раздела портал пишет сам — `/OTP?view=…`, без слэша перед «?»
         (resolveAppPathname);
      2. react-router 6.30 сверяет `location.pathname` с basename в
         `stripBasename`; «/OTP» с «/OTP/» не начинается, и `<Router>`
         ВОЗВРАЩАЕТ NULL — вместе с ним исчезает всё приложение. Предупреждение
         об этом в сборке для людей вырезано, поэтому в консоли пусто;
      3. пока адрес меняет наш `history.replaceState`, роутер о подмене не
         знает и держит прежнее место. Но первый же `popstate` — кнопка
         «назад», свайп от края или наша же сторожевая запись — заставляет его
         перечитать адрес, и портал гаснет до перезагрузки.

    Замер: `#root` без единого потомка, `document.body.innerText` пуст, ни
    одной ошибки в консоли; после правки в том же месте 381 знак текста.
    """

    MAIN = (ROOT / 'src' / 'main.jsx').read_text(encoding='utf-8')

    def test_router_basename_has_no_trailing_slash(self):
        """Basename без слэша принимает ОБА вида адреса: «/OTP» (следующего
        знака нет) и «/OTP/lms/...» (следующий знак — слэш). Это не косметика:
        записи вида «/OTP?view=…» уже лежат в историях у людей на телефонах, и
        починка одного лишь адреса их не спасла бы."""
        self.assertIn(
            "const routerBase = (import.meta.env.BASE_URL || '/').replace(/\\/+$/, '') || '/';",
            self.MAIN,
        )
        self.assertIn('<BrowserRouter basename={routerBase}>', self.MAIN)

    def test_section_address_keeps_the_trailing_slash(self):
        """А сам адрес пишем канонический — «/OTP/?view=…»: он совпадает с тем,
        по которому портал открывают, и Pages не отвечает на него
        перенаправлением."""
        at = APP.index('const resolveAppPathname = ')
        block = APP[at:at + 1200]
        self.assertIn("return basePath ? `${basePath}/` : '/';", block)
        self.assertNotIn("return basePath || '/';", block)

    def test_url_view_is_read_from_the_live_address(self):
        """Снимок роутера отстаёт от адресной строки на всё время, пока человек
        ходит по разделам: раздел портал пишет своим replaceState, мимо роутера.
        Поэтому раздел из адреса читаем ЖИВОЙ строкой, а снимок служит поводом
        перечитать её."""
        at = APP.index('const requestedViewFromLocation = useMemo(')
        block = APP[at:at + 220]
        self.assertIn('() => readAppViewFromUrl(),', block)
        self.assertIn('[location.pathname, location.search]', block)

    def test_back_fixes_the_address_before_the_router_reads_it(self):
        """«Курсы» живут по адресу и, входя, ПЕРЕПИСЫВАЮТ запись под собой
        (navigate с replace) — адрес раздела, откуда человек пришёл, пропадает.
        Без правки адреса прямо в обработчике жеста возврат подменялся обратно
        «Курсами»: снаружи — «назад не работает вовсе»."""
        at = APP.index('pushBackEntry(() => {')
        block = APP[at:at + 800]
        self.assertIn('syncAppViewWithUrl(from);', block)
        self.assertIn('navigateToView(from);', block)
        self.assertLess(block.index('syncAppViewWithUrl(from);'), block.index('navigateToView(from);'))


class AccountScreenTests(unittest.TestCase):
    """Свои экраны учётки на телефоне: логин, пароль, фотография.

    Владелец 11.09.2026, две просьбы в одной: «захожу в профиль… далее в
    сменить пароль, делаю назад, а он перекидывает меня в раздел учет
    сотрудников, а нужно было снова в профиль» и «разделы сменить логин, пароль
    и фото сделай под телефон максимально удобными, аккуратными, в стиле
    ios/macos без каких либо дёрганий, применить только для мобильной версии».
    """

    SCREEN = (ROOT / 'src' / 'components' / 'common' / 'MobileAccountScreen.jsx').read_text(encoding='utf-8')
    AVATAR = (ROOT / 'src' / 'components' / 'modals' / 'AccountAvatarModal.jsx').read_text(encoding='utf-8')

    def test_profile_stays_open_under_the_screen(self):
        """Строки профиля шторку НЕ ЗАКРЫВАЮТ: экран выезжает поверх неё, и
        «назад» снимает верхний экран, возвращая в профиль. Закрывали — и жест
        уводил в раздел, который лежал под шторкой."""
        at = APP.index('<div className="mobile-sheet-group">')
        block = APP[at:at + 6500]
        for flag in ('setShowChangeLoginForm(true);', 'setShowChangePasswordForm(true);'):
            self.assertIn(flag, block)
        # Фотография открывается своим путём — листом действий (камера,
        # галерея, удаление), и он тоже лежит поверх шторки.
        self.assertIn('setPhotoActionsOpen(true);', block)
        self.assertIn('setPhotoActionsOpen(true);', block)
        self.assertIn('setShowChangeAvatarForm(true);', APP[APP.index('const handlePickedAvatarFile'):APP.index('const handlePickedAvatarFile') + 700])
        opens = block[:block.index('<InstallAppMenuItem')]
        self.assertNotIn('setMobileMenuOpen(false)', opens)

    def test_phone_markup_is_separate_from_the_desktop_one(self):
        """«Применить только для мобильной версии» — дословное указание.
        Настольное окно осталось прежним и теперь прямо заперто на !isMobileShell."""
        self.assertIn('{isMobileShell && showChangeLoginForm && (', APP)
        self.assertIn('{isMobileShell && showChangePasswordForm && (', APP)
        self.assertIn('{!isMobileShell && (showChangeLoginForm || showChangePasswordForm) && (', APP)
        # Экран фотографии — тем же приёмом, ранним возвратом внутри окна.
        self.assertIn('const isMobileShell = useIsMobileShell();', self.AVATAR)
        self.assertIn('if (isMobileShell) {', self.AVATAR)

    def test_screen_moves_once(self):
        """«Без каких либо дёрганий». Полотно окна везло себя само
        (animate-scale-in, 0.2 с) ПОВЕРХ въезда экрана справа — два движения в
        одном кадре."""
        self.assertIn('animation: none !important;', css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root .otp-modal-card {', 400))

    def test_focus_waits_for_the_screen_to_arrive(self):
        """Клавиатура, поднятая посреди въезда, дёргает экран на середине.
        Курсор ставим, когда экран встал (0.38 с у otp-screen-in)."""
        self.assertIn('const SCREEN_SETTLE_MS = 420;', self.SCREEN)
        self.assertIn('setTimeout(() => ref.current?.focus(), SCREEN_SETTLE_MS)', self.SCREEN)
        slide = css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root {', 500)
        self.assertIn('otp-screen-in 0.38s', slide)

    def test_own_message_instead_of_the_browser_bubble(self):
        """minLength не даёт форме отправиться и показывает пузырь браузера, а
        наше сообщение в отведённой под него строке не доходит вовсе."""
        start = APP.index('{isMobileShell && showChangeLoginForm && (')
        end = APP.index('{!isMobileShell && (showChangeLoginForm || showChangePasswordForm) && (')
        self.assertNotIn('minLength=', APP[start:end])
        self.assertNotIn('minLength={minLength}', self.SCREEN)

    def test_error_line_keeps_its_place(self):
        """Появление ошибки не должно сдвигать кнопку ровно в момент нажатия."""
        self.assertIn('min-height: 18px;', css_block(SHELL_CSS, 'body.mobile-shell .mobile-account__error {', 300))

    def test_look_comes_from_the_settings_tokens(self):
        """Вид — список настроек телефона, теми же токенами, что и шторка: у них
        есть тёмная пара, и свой набор цветов разъехался бы с ней."""
        group = css_block(SHELL_CSS, 'body.mobile-shell .mobile-account__group {', 300)
        self.assertIn('var(--sheet-card)', group)
        self.assertIn('var(--sheet-radius)', group)
        self.assertIn('var(--sheet-bg) !important', css_block(SHELL_CSS, 'body.mobile-shell .mobile-account__card {', 400))
        self.assertIn('var(--sheet-accent)', css_block(SHELL_CSS, 'body.mobile-shell .mobile-account__action {', 400))
        # 17 px — строка настроек и порог, ниже которого iOS наезжает на поле.
        self.assertIn('font-size: 17px;', css_block(SHELL_CSS, 'body.mobile-shell .mobile-account__input {', 500))

    def test_crop_is_the_only_photo_screen(self):
        """ПЕРЕДЕЛАНО 11.09.2026 по видео владельца. Было: экран «Фотография» с
        кнопкой «Загрузить», под ним второй экран — кадр. Стало как в образце:
        строка профиля открывает галерею сама, а единственный экран — кадр.
        Поэтому «назад» здесь одно и уводит сразу в профиль."""
        self.assertIn('useScreenBackGesture(isMobileShell && isOpen, handleClose);', self.AVATAR)
        self.assertIn('if (isMobileShell) {', self.AVATAR)
        self.assertIn('mobile-crop__area', self.AVATAR)

    def test_name_stays_in_the_sheet_header_on_scroll(self):
        """Образец — настройки Telegram (видео владельца 11.09.2026): прокрутив
        список, человек теряет всякий признак того, чей это профиль.

        ПЕРЕДЕЛАНО 17.09.2026 (снимки Telegram на iOS 26: «имя переливалось в
        бокс плавно»). Раньше полоса проявлялась разом по наблюдателю за
        пересечением; теперь крупное имя ПЕРЕТЕКАЕТ в строку одним движением,
        привязанным к пальцу. Доля пути нужна на каждом кадре — поэтому
        пассивный слушатель прокрутки, не чаще кадра и без React-состояния:
        перерисовок нет."""
        title = (ROOT / 'src' / 'components' / 'common' / 'MobileSheetTitle.jsx').read_text(encoding='utf-8')
        self.assertIn(".mobile-sheet-hero__name", title)
        self.assertIn("scroller.addEventListener('scroll', schedule, { passive: true });", title)
        self.assertIn('if (!frame) frame = requestAnimationFrame(paint);', title)
        self.assertIn("style.setProperty('--sheet-title', title.toFixed(3));", title)
        self.assertNotIn('useState', title)
        self.assertIn('<MobileSheetTitle name={user?.name', APP)
        self.assertIn('open={mobileMenuOpen} />', APP)
        bar = css_block(SHELL_CSS, 'body.mobile-shell .mobile-sheet-topbar {', 1100)
        # Прибита к листу, а не липкая: липкая во всю ширину у верхней грани
        # гасит стекло iOS 26 (tests/test_mobile_status_bar_glass.py).
        self.assertIn('position: absolute;', bar)
        self.assertNotIn('sticky', bar)
        self.assertIn('pointer-events: none;', bar)
        name = css_block(SHELL_CSS, 'body.mobile-shell .mobile-sheet-topbar__name {', 900)
        self.assertIn('opacity: var(--sheet-title, 0);', name)
        self.assertIn('transform: translateY(calc(var(--sheet-title-y, 0) * 1px)) scale(var(--sheet-title-scale, 0.81));', name)
        hero = css_block(SHELL_CSS, 'body.mobile-shell .mobile-sheet-hero__name {', 300)
        self.assertIn('opacity: calc(1 - var(--sheet-title, 0));', hero)
        # Одно имя, а не два: маленькое стоит на месте крупного и в его размере,
        # сменяют друг друга, когда совпали (кадры 17.09.2026 — двоение).
        self.assertIn("style.setProperty('--sheet-title-y', Math.max(0, below).toFixed(1));", title)
        self.assertIn('const nameScale = 1 - (1 - endScale) * travel;', title)
        # Одним кеглем: набранные разными, слова расходились по ширине.
        self.assertIn('font-size: 21px;', name)

    def test_photo_lives_behind_one_row(self):
        """ПЕРЕДЕЛАНО 11.09.2026 по второму видео. Было две строки подряд —
        «Сменить фотографию» и красная «Удалить фотографию»; владелец: «удалить
        фото находится отдельно от смены фото профиля». В образце вход ОДИН, а
        способы взять снимок и удаление лежат в листе, который он открывает.

        ДОРАБОТАНО в тот же день: лист открывается и когда фотографии ещё нет.
        Раньше строка в этом случае открывала галерею сама (label с настоящим
        input), и снять себя было нечем — а в образце камера первым пунктом."""
        at = APP.index('{/* ОДИН ВХОД НА ВСЁ, ЧТО С ФОТОГРАФИЕЙ')
        block = APP[at:at + 2200]
        self.assertIn('{canChangeAccountAvatar && (', block)
        self.assertIn('setPhotoActionsOpen(true);', block)
        # Ни галереи, ни камеры прямо в строке: их открывают пункты листа.
        self.assertNotIn('type="file"', block)
        self.assertNotIn('mobile-sheet-row--danger', APP)

    def test_action_sheet_holds_pick_and_delete(self):
        """Лист действий: выбор снимка и красное удаление вместе, отдельной
        карточкой «Отмена» — как системный. Поднимается снизу, а не въезжает
        справа: общий слой окон везёт экраны сбоку, и для двух строк выбора это
        слишком большой ход."""
        sheet = (ROOT / 'src' / 'components' / 'common' / 'MobileActionSheet.jsx').read_text(encoding='utf-8')
        self.assertIn('useScreenBackGesture(open, onClose);', sheet)
        self.assertIn('mobile-actions__cancel', sheet)
        # Камера первым пунктом, галерея вторым: снять себя на телефоне проще,
        # чем искать готовый файл. Оба — label с настоящим input: и камеру, и
        # галерею браузер открывает только по живому нажатию.
        self.assertLess(APP.index("key: 'camera'"), APP.index("key: 'pick'"))
        self.assertIn('capture="user"', APP)
        # accept именно image/* : с перечислением типов iOS открывает выбор
        # файла вместо камеры.
        camera = APP[APP.index("key: 'camera'"):APP.index("key: 'pick'")]
        self.assertIn('accept="image/*"', camera)
        self.assertIn("label: 'Удалить фотографию',", APP)
        self.assertIn('danger: true,', APP)
        # Состояния «Удаляем…» у строки нет: лист закрывается тем же нажатием,
        # и подпись, которую никто не увидит, — мёртвая ветка.
        self.assertNotIn("isRemovingAvatar ? 'Удаляем…'", APP)
        # Удаление показывается только когда есть что удалять.
        self.assertIn("...(user?.avatar_url ? [{", APP)
        block = css_block(SHELL_CSS, 'body.mobile-shell .mobile-actions {', 700)
        self.assertIn('justify-content: flex-end !important;', block)
        # Выше всплывающих сообщений: иначе они закрывают собой выбор.
        self.assertIn('z-index: 10000;', block)

    def test_sheet_does_not_ride_in_like_a_screen(self):
        """ДЕФЕКТ, ПОЙМАННЫЙ 11.09.2026. Слой моторики даёт анимацию
        otp-screen-in ВСЕМ окнам селектором `body.mobile-shell .otp-modal-root`
        — вес тот же, что у `.mobile-actions`, а лежит он в сборке НИЖЕ, и при
        равном весе выигрывал он. Лист действий въезжал СПРАВА, как раздел:
        серая пелена шла шторой через весь экран (замер по кадрам: левый край
        слоя 390 → 199 → 54 → 0 за 380 мс), и выбор приходил уже за ней.
        Владелец: «выходит серое затемнение, а затем уже выбор способа».

        Лечится ВЕСОМ: третий класс в селекторе, и порядок в сборке больше
        ничего не решает. Затемнение после этого проявляется НА МЕСТЕ, а
        карточки поднимаются снизу — и то и другое одним движением."""
        kill = css_block(SHELL_CSS, 'body.mobile-shell .otp-modal-root.mobile-actions,', 300)
        self.assertIn('.mobile-actions.is-leaving', kill)
        self.assertIn('animation: none;', kill)
        dim = css_block(SHELL_CSS, 'body.mobile-shell .mobile-actions__dim {', 900)
        self.assertIn('animation: mobile-actions-dim', dim)
        # Пелена НЕ ездит: у неё только прозрачность.
        self.assertIn('from { opacity: 0; }', css_block(SHELL_CSS, '@keyframes mobile-actions-dim {', 200))
        rise = css_block(SHELL_CSS, 'body.mobile-shell .mobile-actions__sheet {', 400)
        self.assertIn('animation: mobile-actions-rise', rise)
        self.assertIn('translateY(calc(100% + 24px))', css_block(SHELL_CSS, '@keyframes mobile-actions-rise {', 400))
        # Уход есть вовсе: разметка держится, пока лист уезжает.
        sheet = (ROOT / 'src' / 'components' / 'common' / 'MobileActionSheet.jsx').read_text(encoding='utf-8')
        self.assertIn('const LEAVE_MS = 240;', sheet)
        self.assertIn("data-leaving={leaving ? '' : undefined}", sheet)
        self.assertIn('if (!mounted) return null;', sheet)

    def test_leaving_has_its_own_animation_names(self):
        """ЛОВУШКА, ПОЙМАННАЯ ЗАМЕРОМ. Уход сначала был сделан теми же
        анимациями с `reverse` и другой длительностью — и не проигрывался
        вовсе: браузер НЕ начинает анимацию заново от смены длительности и
        направления, он продолжает уже идущую, а она давно доиграна. Замер в
        браузере: на 2-й миллисекунде лист уже стоял за нижним краем (y 860),
        пелена была нулевой, и все 240 мс экран просто ждал снятия разметки.

        С отдельными именами уход идёт как надо: y 600 → 776 → 841 → 859,
        пелена 1.00 → 0.65 → 0.25 → 0.00, разметка снимается на 246-й мс."""
        leave_dim = css_block(SHELL_CSS, 'body.mobile-shell .mobile-actions[data-leaving] .mobile-actions__dim {', 200)
        self.assertIn('animation: mobile-actions-fade', leave_dim)
        leave_sheet = css_block(SHELL_CSS, 'body.mobile-shell .mobile-actions[data-leaving] .mobile-actions__sheet {', 200)
        self.assertIn('animation: mobile-actions-sink', leave_sheet)
        # Именно РАЗНЫЕ имена, а не reverse у входных.
        self.assertNotIn('reverse', leave_dim)
        self.assertNotIn('reverse', leave_sheet)
        self.assertIn('@keyframes mobile-actions-fade', SHELL_CSS)
        self.assertIn('@keyframes mobile-actions-sink', SHELL_CSS)
        # Пока лист уезжает, нажатия сквозь него не проходят в профиль.
        self.assertIn('pointer-events: none;', css_block(SHELL_CSS, 'body.mobile-shell .mobile-actions[data-leaving] {', 150))

    def test_sheet_has_only_one_dimming(self):
        """ВТОРАЯ ПОЛОВИНА ЖАЛОБЫ, НАЙДЕННАЯ РАЗБОРОМ. Слой моторики красит
        `body::before` под ЛЮБОЕ окно (`:has(.otp-modal-root:not(.is-leaving))`)
        — а у листа действий есть СВОЁ затемнение, и вместе получалось два слоя
        серого поверх светло-серой шторки профиля. Хуже того, эта заливка гаснет
        по --ios-screen-out: ещё 0.3 с она висела серым над УЖЕ ПУСТЫМ профилем,
        когда листа на экране давно нет. Замер на стенде после правки:
        body::before остаётся opacity 0 и visibility hidden всё время, пока лист
        открыт.

        Экраны (кадр фотографии, смена логина и пароля) правилу подчиняются
        по-прежнему — у них своего затемнения нет."""
        motion = (ROOT / 'src' / 'components' / 'common' / 'mobile-motion.css').read_text(encoding='utf-8')
        self.assertIn(
            'body.mobile-shell:has(.otp-modal-root:not(.is-leaving, .mobile-actions))::before',
            motion,
            'лист действий снова получает вторую заливку от слоя моторики',
        )

    def test_sheet_wears_the_same_glass_as_the_bell(self):
        """Материал — не выдуманный: ровно тот, что у листа колокола
        (.notifications-dropdown), чтобы лист выбора читался как родной, а не
        как белая плашка, наклеенная поверх размытой страницы."""
        glass = css_block(SHELL_CSS, 'body.mobile-shell .mobile-actions__group,', 500)
        self.assertIn('background: var(--sheet-glass);', glass)
        self.assertIn('backdrop-filter: blur(30px) saturate(180%);', glass)
        # Строка своего фона не имеет — иначе плотная краска перекрыла бы стекло.
        self.assertIn('background: transparent;', css_block(SHELL_CSS, 'body.mobile-shell .mobile-actions__row {', 200))

    def test_dim_is_blurred_page_not_grey_paint(self):
        """«Серое затемнение» — вторая половина той же жалобы: плоская краска
        поверх светло-серого списка профиля превращала экран в один кусок
        серого. Теперь фон РАЗМЫТ и остаётся собой: видно портрет и цвета
        значков, а краски — волос, только чтобы белые карточки не слились."""
        dim = css_block(SHELL_CSS, 'body.mobile-shell .mobile-actions__dim {', 1100)
        self.assertIn('backdrop-filter: blur(12px)', dim)
        self.assertIn('-webkit-backdrop-filter: blur(12px)', dim)
        self.assertIn('background: rgba(0, 0, 0, 0.14);', dim)
        # Карточки приподняты тенью — на светлом размытом фоне без неё они
        # лежат вровень со страницей.
        self.assertIn('box-shadow: 0 8px 34px', css_block(SHELL_CSS, 'body.mobile-shell .mobile-actions__group,', 400))

    def test_photo_screen_is_the_dark_frame(self):
        """Кадр как в образце: чёрное поле во весь экран, снимок под круглой
        маской, внизу стрелка и синяя галочка. Галочка делает всё разом —
        обрезает, сжимает и сохраняет: второй кнопки «Сохранить» в образце нет."""
        self.assertIn('const handleCropConfirm = async () => {', self.AVATAR)
        self.assertIn('await onSave?.({', self.AVATAR)
        self.assertIn('mobile-crop__round--go', self.AVATAR)
        card = css_block(SHELL_CSS, 'body.mobile-shell .mobile-crop__card {', 800)
        self.assertIn('background: #000000 !important;', card)
        ring = css_block(SHELL_CSS, 'body.mobile-shell .mobile-crop__ring {', 700)
        self.assertIn('border-radius: 50%;', ring)
        self.assertIn('box-shadow: 0 0 0 9999px', ring)

    def test_frame_fills_the_page_and_listens_everywhere(self):
        """ПЕРЕДЕЛАНО 11.09.2026 («переделай смену фото профиля, как в
        телеграме, аккуратно»). Было: снимок в квадратике посреди чёрного поля,
        подпись и панель под ним — кадра целиком не видно, и экран читался как
        картинка на подложке.

        Стало как в образце: снимок во всю страницу, круг — окно в нём, вокруг
        окна тот же снимок, только притушенный. Подсказка и панель лежат ПОВЕРХ
        снимка, поэтому пальцы слушает вся страница: часть снимка уходит под
        панель, и нажатие там раньше попадало в пустоту."""
        stage = css_block(SHELL_CSS, 'body.mobile-shell .mobile-crop__stage {', 400)
        self.assertIn('position: absolute;', stage)
        self.assertIn('inset: 0;', stage)
        self.assertIn('touch-action: none;', stage)
        # Квадрат кадра больше НЕ обрезает: снимок обязан выходить за круг.
        area = css_block(SHELL_CSS, 'body.mobile-shell .mobile-crop__area {', 400)
        self.assertIn('overflow: visible;', area)
        # Обработчики висят на поле кадра, а не на квадрате со снимком.
        at = self.AVATAR.index('className="mobile-crop__stage"')
        self.assertIn('onPointerDown={handleCropPointerDown}', self.AVATAR[at:at + 400])
        # Подсказка — наверху и насквозь для пальца; внизу только кнопки.
        hint = css_block(SHELL_CSS, 'body.mobile-shell .mobile-crop__hint {', 800)
        self.assertIn('top: 0;', hint)
        self.assertIn('pointer-events: none;', hint)
        self.assertIn("'Перемещайте и масштабируйте'", self.AVATAR)

    def test_guides_show_up_only_while_the_frame_is_moved(self):
        """Сетка по третям — как в образце: в покое она расчерчивает лицо без
        всякой нужды, поэтому включается, ПОКА кадр ведут."""
        self.assertIn('const [isCropMoving, setIsCropMoving] = useState(false);', self.AVATAR)
        self.assertIn("data-on={isCropMoving ? '' : undefined}", self.AVATAR)
        # Гаснет, когда с экрана ушёл ПОСЛЕДНИЙ палец, а не любой из двух:
        # иначе щипок снимал бы сетку на середине движения.
        self.assertIn('if (pointersRef.current.size === 0) setIsCropMoving(false);', self.AVATAR)
        self.assertIn('[data-on] {', css_block(SHELL_CSS, 'body.mobile-shell .mobile-crop__guides {', 900))

    def test_pinch_zooms_the_frame(self):
        """Щипок двумя пальцами — первое, что делают со снимком на телефоне."""
        self.assertIn('const pinchRef = useRef(null);', self.AVATAR)
        self.assertIn('Math.hypot(a.x - b.x, a.y - b.y)', self.AVATAR)

    def test_frame_photo_may_be_wider_than_the_screen(self):
        """Общий слой оболочки ужимает картинки разделов до ширины экрана, а
        снимок в кадре обязан быть шире — иначе кадр показывает часть снимка."""
        rule = css_block(SHELL_CSS, 'body.mobile-shell .mobile-crop__area .mobile-crop__photo {', 300)
        self.assertIn('max-width: none;', rule)

    def test_delete_goes_through_the_latest_handler(self):
        """Ссылка на удаление СТАБИЛЬНАЯ, а свежие handleChangeAvatar и showToast
        берутся из узла «последнее»: замыкание, снятое один раз, звало бы их
        версию с первого рендера — с ещё пустым user. Ровно так строка и молчала
        при первой попытке: нажатие доходило, а удаление не начиналось."""
        at = APP.index('const handleRemoveAccountAvatar = useCallback(')
        block = APP[at:at + 1200]
        self.assertIn('sidebarLatestRef.current.changeAvatar?.({ avatar_remove: true })', block)
        self.assertIn('}, []);', block)
        self.assertIn('changeAvatar: handleChangeAvatar,', APP)

    def test_sheet_bar_is_page_coloured_glass(self):
        """«Эта плашка белая выглядит убого» — владелец 11.09.2026. В образце
        полоса это размытая СТРАНИЦА: сквозь неё видно уезжающие строки, и
        линии снизу у неё нет. Белое стекло поверх серого листа читалось как
        чужая плашка."""
        self.assertIn('--sheet-bar: rgba(242, 242, 247, 0.72);', SHELL_CSS)
        self.assertIn('--sheet-bar: rgba(0, 0, 0, 0.7);', SHELL_CSS)
        glass = css_block(SHELL_CSS, 'body.mobile-shell .mobile-sheet-topbar__glass {', 700)
        self.assertIn('background: var(--sheet-bar);', glass)
        self.assertNotIn('border-bottom-color', glass)
        # Книзу стекло растворяется, а не обрывается линией (край прокрутки iOS 26).
        self.assertIn('mask-image: linear-gradient(to bottom, #000', glass)
        self.assertIn('background: var(--sheet-bar);', css_block(SHELL_CSS, 'body.mobile-shell .mobile-account__head {', 700))

    def test_sheet_bar_does_not_widen_the_list(self):
        """«Имеется боковой скролл в профиле, он не нужен». Полоса выносилась за
        края листа отрицательными полями, и лист начинал ездить вбок; замер:
        scrollWidth 404 при ширине 390."""
        bar = css_block(SHELL_CSS, 'body.mobile-shell .mobile-sheet-topbar {', 1100)
        self.assertNotIn('calc(var(--sheet-gutter) * -1)', bar)
        self.assertNotIn('margin', bar.split('}')[0])
        self.assertIn('left: 0;', bar)
        self.assertIn('right: 0;', bar)

    def test_account_layer_is_locked_to_the_shell(self):
        """Ни одно правило этих экранов не должно действовать на компьютере."""
        start = SHELL_CSS.index('/* ── Экраны своей учётки')
        end = SHELL_CSS.index('/* ── Тёмная тема')
        for rule in SHELL_CSS[start:end].split('}'):
            selector = rule.split('{')[0].strip()
            if not selector or selector.startswith(('/*', '@', '*')):
                continue
            for part in selector.split(','):
                part = part.strip()
                if not part or part.startswith(('/*', '@')):
                    continue
                # Шаги анимации (from/to/50%) — не селекторы страницы.
                if part in ('from', 'to') or part.rstrip('%').isdigit():
                    continue
                self.assertTrue(part.startswith('body.mobile-shell'), f'правило «{part}» действует и на компьютере')


if __name__ == '__main__':
    unittest.main()
