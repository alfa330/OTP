"""Какой учёткой кабинета идти в выгрузку.

Учёток у портала в кабинете две: своя у «Провайдера ЭДО» (fleet_edm_session) и
учётка раздела «Рассылки» (driver_mailing_session), которая с 28.10.2026
помогает с карточками. До 12.11.2026 основной могла быть только своя, и когда
Яндекс её разлогинил (401 с 03.11.2026 — и на сервере, и в профиле браузера,
из которого она пришла), раздел встал целиком: «Выгрузки временно недоступны»,
выгрузка на 228 строк упала на первом же запросе. При этом вторая учётка была
жива и видела больше диспетчерских — 89 против 86.

От чьего имени читать, выгрузке ЭДО всё равно: провайдер у водителя один, кто
бы ни спросил, а парк, закрытый для учётки, обход и так помечает «нет
доступа», а не теряет молча. («Рассылки» на чужую учётку как раз НЕ
откатываются: там учётка — это отправитель, см. driver_mailings.routes.choose_session.)

Поэтому основной становится первая ЖИВАЯ по порядку: своя, затем остальные.
Живость проверяется тем же запросом, с которого начинается любой обход, —
списком диспетчерских, — и его ответ уходит в обход, чтобы не спрашивать
дважды. Учётки после выбранной идут в помощницы для карточек, как раньше.

С 27.11.2026 после «Рассылок» идут дополнительные учётки (EXTRA,
fleet_edm_extra_sessions): их заводят ради скорости карточек — лимит у кабинета
на учётку, ~22 карточки в минуту каждая.

С 02.12.2026 учётки «Рассылок» среди кандидатов нет (queries.load_helper_sessions,
решение владельца): это единственная учётка с правом рассылки во всех
диспетчерских, и нагрузка выгрузок грозила её блокировкой. Своей учётки у
раздела с 01.12.2026 тоже нет — выгрузки идут дополнительными. Имя MAILINGS
осталось для строк, которые ещё могут прийти от вызывающего.
"""

from .client import FleetAccessDenied, FleetError, FleetSessionExpired

OWN = 'own'
MAILINGS = 'mailings'
EXTRA = 'extra'
_EXTRA_PREFIX = EXTRA + ':'


def candidate_name(row):
    """Имя учётки-кандидата по строке load_helper_sessions: «Рассылки» — MAILINGS,
    дополнительная — «extra:<логин>» (по имени её отмечают мёртвой в базе)."""
    if (row or {}).get('kind') == EXTRA:
        return _EXTRA_PREFIX + str(row.get('account') or '')
    return MAILINGS


def is_extra(name):
    return str(name or '').startswith(_EXTRA_PREFIX)


def extra_account(name):
    """Логин дополнительной учётки по имени кандидата; не дополнительная — ''."""
    return str(name)[len(_EXTRA_PREFIX):] if is_extra(name) else ''


def title(name):
    """Как назвать учётку в журнале: «Рассылок» / «дополнительной (логин)»."""
    if is_extra(name):
        return 'дополнительной ({})'.format(extra_account(name) or '?')
    return '«Рассылок»' if name == MAILINGS else 'своей'


class Selection:
    """Итог выбора: основной клиент, его диспетчерские и помощницы.

    failures — [(имя, ошибка)] учёток, которые проверили и не взяли: по ним
    вызывающий решает, кого отметить протухшим и что сказать, если не подошёл
    никто (main тогда None)."""

    def __init__(self):
        self.main = None
        self.name = None
        self.account = ''
        self.parks = []
        self.helpers = []
        self.helper_names = []
        # Имена кандидатов помощниц (MAILINGS, «extra:<логин>») — в том же порядке.
        self.helper_keys = []
        self.failures = []

    @property
    def spare(self):
        """Есть ли кем заменить основную, если она протухнет посреди обхода."""
        return bool(self.helpers)

    def expired(self, name):
        return any(failed == name and isinstance(error, FleetSessionExpired)
                   for failed, error in self.failures)


def choose(candidates, make_client):
    """candidates — [(имя, строка сессии)] в порядке старшинства; строки без кук
    пропускаются. make_client(строка) → клиент кабинета.

    Не годится учётка, которая на список диспетчерских ответила 401 (вход
    протух), 403 (нет прав даже на список) или пустотой. Сеть, 5xx и затянувшиеся
    отказы «помедленнее» — НЕ повод менять учётку: это кабинет моргнул, а не
    вход умер, и такая ошибка уходит наружу как есть — выгрузка встанет на
    подхват и попробует позже той же учёткой.

    Список отвечает и учётке, которую кабинет больше никуда не пускает (не
    подтверждён телефон — client.ACCOUNT_BLOCK_CODES), поэтому следом — профиль
    в первой диспетчерской, тот же второй шаг, что у routes._session_alive.
    01.12.2026 без него заблокированная ooz@ проходила выбор основной, первый
    же запрос обхода падал, выгрузка уходила на подхват — и выбор снова брал
    её: №68 и №69 полчаса крутились на 114 строках при пяти живых учётках.
    Отказ профиля без кода блокировки (нет прав в этой диспетчерской, сбой
    сети) учётку не бракует: список ей ответил.
    """
    selection = Selection()
    usable = [(name, row) for name, row in candidates if row and row.get('cookies')]
    for index, (name, row) in enumerate(usable):
        client = make_client(row)
        try:
            parks = client.parks()
        except (FleetSessionExpired, FleetAccessDenied) as error:
            selection.failures.append((name, error))
            continue
        if not parks:
            selection.failures.append((name, FleetSessionExpired(
                'Кабинет не вернул учётке ни одной диспетчерской.')))
            continue
        try:
            client.profile(str(parks[0].get('id') or ''))
        except FleetSessionExpired as error:
            selection.failures.append((name, error))
            continue
        except FleetError:
            pass
        selection.main = client
        selection.name = name
        selection.account = str(row.get('account') or '')
        selection.parks = parks
        rest = usable[index + 1:]
        selection.helpers = [make_client(extra) for _extra_name, extra in rest]
        selection.helper_names = [str(extra.get('account') or extra_name)
                                  for extra_name, extra in rest]
        selection.helper_keys = [extra_name for extra_name, _extra in rest]
        break
    return selection
