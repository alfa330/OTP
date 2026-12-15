# -*- coding: utf-8 -*-
"""Права раздела «Шаттл». Чистая логика: ни базы, ни Flask.

Кто есть кто (владелец, 15.12.2026):

    кто заводит обращение   оператор СЗоК — в «Обращениях», тематикой
                            «Регистрация в тарифе «Шаттл»»; сюда он не ходит
    кто ведёт учёт          супервайзеры СЗоК и глава отдела: видят новые и
                            обработанные, нажимают «Выгрузить» — новые уходят
                            файлом тому, кто нажал, и становятся обработанными
    кто правит учёт         суперадмин: журнал выгрузок и откат выгрузки

СЗоК — бывший СЗоВ (переименован 10.12.2026), код отдела в базе прежний: szov.

Глобальный админ (admin без назначения главой) входит, как во все разделы
отдела, и выгружает наравне с СВ. Журнал и откат — только super_admin: так
сказано в постановке, и откат меняет то, что СВ уже отдали в работу.

Роли и «глобальный админ» — функции «Обращений» (crm/access.py): правило
«назначение главой заменяет базовую роль admin» в портале одно. Зеркало для
пункта меню — canAccessShuttleSectionForUser в App.jsx; тест сверяет оба места.
"""

from crm import access as crm_access

SECTION_DEPARTMENT_CODE = 'szov'

normalize_role = crm_access.normalize_role
is_global_admin = crm_access.is_global_admin
is_supervisor = crm_access.is_supervisor


def _codes(values):
    return {str(code).strip().lower() for code in (values or []) if code}


def _own_code(ctx):
    return str(ctx.get('department_code') or '').strip().lower()


def is_super_admin(ctx):
    return normalize_role(ctx.get('role')) == 'super_admin'


def heads_section_department(ctx):
    return SECTION_DEPARTMENT_CODE in _codes(ctx.get('headed_department_codes'))


def can_open_section(ctx):
    """Пускать ли в раздел и к выгрузке. Проверяется на каждом роуте: пункт
    меню — не доступ, раздел открывается и прямым адресом ?view=shuttle.

    Оператор и тренер СЗоК сюда не ходят: обращение они заводят в
    «Обращениях» и ответ видят там же.
    """
    if is_global_admin(ctx) or heads_section_department(ctx):
        return True
    return is_supervisor(ctx) and _own_code(ctx) == SECTION_DEPARTMENT_CODE


def can_export(ctx):
    return can_open_section(ctx)


def can_view_journal(ctx):
    return is_super_admin(ctx)


def can_rollback(ctx):
    return is_super_admin(ctx)


def capabilities(ctx):
    return {
        'export': can_export(ctx),
        'journal': can_view_journal(ctx),
        'rollback': can_rollback(ctx),
    }
