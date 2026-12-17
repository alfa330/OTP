# -*- coding: utf-8 -*-
"""Стажёрская учётка кандидата «Воронки найма».

Владелец 04.12.2026: «в момент перевода карточки… стажеру должен создаться стажерский аккаунт согласно задаче IC-355 и
прикрепиться»; «стажерские аккаунты потом должна быть возможность их перевести на обычный операторский аккаунт что бы
привязка к расчет кол-во отработанных дней была правильная». Срок учётки — его же решение: «пока идёт обучение».

Одна учётка на человека от обучения до линии:
- создаётся при переводе карточки на обучение (роль «Стажёр») и прикрепляется к карточке
  (hiring_cards.employee_user_id);
- отказ, отсев и возврат карточки в пул закрывают вход, повторное приглашение открывает его снова;
- «Вышел на линию» переводит её в операторскую — учётка та же, поэтому смены на линии («Отработал 7 / 10 дней»)
  считаются по ней, без поиска сотрудника по телефону;
- группу, супервайзера, направление и SIP ей даёт СВ — в «Учёте сотрудников», «Добавить оператора» → выбрать стажёра
  (владелец 17.12.2026, employees/trainees.py). Пока он этого не сделал, отдел учётки — отдел вакансии карточки.

Здесь — работа с учётками портала поверх Database монолита (db.create_user, db.update_user, …): воронка сама таблицу
users не заполняет. Телефон стажёрской учётке не ставится — до выхода на линию человек не сотрудник, и правило приёма
откликов «действующий сотрудник с таким телефоном — карточка не создаётся» его касаться не должно; телефон появляется у
учётки вместе с ролью оператора.

Какие разделы портала стажёр видит и как их открывает тренер (QR из IC-355) — отдельная часть задачи, здесь её нет.
"""

import logging
import secrets

log = logging.getLogger(__name__)

ROLE_TRAINEE, ROLE_OPERATOR = 'trainee', 'operator'
STATUS_WORKING = 'working'
CLOSED_STATUSES = ('fired', 'dismissal')
# Пароль диктуют и переписывают с экрана: без знаков, которые путают (0 и o, 1 и l, i).
PASSWORD_ALPHABET = 'abcdefghjkmnpqrstuvwxyz23456789'
PASSWORD_LENGTH = 8


class AccountError(Exception):
    """Отказ по делу: code — для ответа ручки, message — человеку."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def new_password():
    return ''.join(secrets.choice(PASSWORD_ALPHABET) for _ in range(PASSWORD_LENGTH))


def new_login():
    return 'trainee_%s' % secrets.token_hex(4)


def state(account):
    """Состояние учётки для экрана: closed — вход закрыт, trainee — стажёрская, operator — операторская, other."""
    if not account:
        return None
    if account['status'] in CLOSED_STATUSES:
        return 'closed'
    if account['role'] == ROLE_TRAINEE:
        return 'trainee'
    return 'operator' if account['role'] == ROLE_OPERATOR else 'other'


def _iso(value):
    return value.isoformat() if hasattr(value, 'isoformat') else (str(value) if value else None)


def name_taken(ask_birth_date=False):
    if ask_birth_date:
        return AccountError('HIRING_TRAINEE_NAME_TAKEN',
                            'Стажёр с таким ФИО уже есть в «Учёте сотрудников» — если это он, укажите дату рождения; если '
                            'нет — уточните ФИО, например добавьте отчество')
    return AccountError('HIRING_TRAINEE_NAME_TAKEN',
                        'Стажёр с таким ФИО уже есть в «Учёте сотрудников» — уточните ФИО, например добавьте отчество')


def operator_name_taken():
    return AccountError('HIRING_OPERATOR_NAME_TAKEN',
                        'В «Учёте сотрудников» уже есть оператор с таким ФИО — учётка осталась стажёрской')


def not_trainee():
    return AccountError('HIRING_ACCOUNT_NOT_TRAINEE', 'Учётка уже не стажёрская — её ведут в «Учёте сотрудников»')


def no_account():
    return AccountError('HIRING_NO_ACCOUNT', 'У карточки нет стажёрской учётки')


class TraineeAccounts:
    """Учётки стажёров воронки поверх Database монолита. Каждое действие — своя короткая транзакция базы."""

    def __init__(self, db):
        self._db = db

    # ─── чтение ───────────────────────────────────────────────────────────────

    def get(self, user_id):
        """Учётка: {'id', 'name', 'login', 'role', 'status', 'birth_date', 'department_id'} или None."""
        if not user_id:
            return None
        with self._db._get_cursor() as cursor:
            cursor.execute("""
                SELECT id, name, login, lower(COALESCE(role, '')), lower(COALESCE(status, 'working')), birth_date, department_id
                  FROM users WHERE id = %s
            """, (int(user_id),))
            return self._row(cursor.fetchone())

    def find_trainee(self, full_name):
        """Стажёрская учётка с таким же ФИО (у портала ФИО + роль уникальны) или None."""
        with self._db._get_cursor() as cursor:
            cursor.execute("""
                SELECT id, name, login, lower(COALESCE(role, '')), lower(COALESCE(status, 'working')), birth_date, department_id
                  FROM users
                 WHERE lower(COALESCE(role, '')) = %s
                   AND lower(regexp_replace(btrim(name), '\\s+', ' ', 'g')) = %s
                 ORDER BY id LIMIT 1
            """, (ROLE_TRAINEE, ' '.join(str(full_name or '').lower().split())))
            return self._row(cursor.fetchone())

    def find_employee_by_phone(self, phone_key, exclude_id=None):
        """Действующая учётка сотрудника (не стажёра) с этим телефоном — по последним десяти цифрам — или None."""
        if not phone_key:
            return None
        with self._db._get_cursor() as cursor:
            cursor.execute("""
                SELECT id, name, login, lower(COALESCE(role, '')), lower(COALESCE(status, 'working')), birth_date, department_id
                  FROM users
                 WHERE phone IS NOT NULL AND right(regexp_replace(phone, '\\D', '', 'g'), 10) = %s
                   AND lower(COALESCE(role, '')) <> %s AND lower(COALESCE(status, 'working')) NOT IN %s
                   AND id <> %s
                 ORDER BY id DESC LIMIT 1
            """, (phone_key, ROLE_TRAINEE, CLOSED_STATUSES, int(exclude_id or 0)))
            return self._row(cursor.fetchone())

    @staticmethod
    def _row(row):
        if not row:
            return None
        return {'id': int(row[0]), 'name': row[1], 'login': row[2], 'role': row[3], 'status': row[4] or STATUS_WORKING,
                'birth_date': row[5], 'department_id': row[6]}

    # ─── создание и срок ──────────────────────────────────────────────────────

    def ensure(self, *, account_id, full_name, birth_date, department_id, hire_date, by, in_use=None):
        """Учётка стажёра для карточки, приглашённой на обучение. account_id — учётка, уже прикреплённая к карточке;
        in_use(user_id) — занята ли учётка другой открытой карточкой.

        Возвращает {'id', 'login', 'password', 'created', 'reopened', 'adopted'}: password — только у только что созданной
        (его показывают один раз), reopened — вход прежней учётки открыт заново, adopted — взята учётка стажёра с тем же
        ФИО, которую завели раньше (тренер вручную или прошлое приглашение). Прикреплённая учётка уже не стажёрская
        (человек стал сотрудником) — не трогается. ФИО занято другим человеком — AccountError."""
        current = self.get(account_id)
        if current and current['role'] != ROLE_TRAINEE:
            return {'id': current['id'], 'login': current['login'], 'password': None, 'created': False, 'reopened': False,
                    'adopted': False}
        adopted = False
        if current is None:
            # Стажёр с тем же ФИО уже есть. Та же дата рождения или её нет вовсе (учётку завели вручную, дату не
            # спрашивали) — это он: учётка прикрепляется к карточке. Другая дата рождения или учётка уже у другой
            # открытой карточки — однофамилец: двум стажёрам с одним ФИО портал учётки не даёт. У учётки дата есть, а
            # перевод пришёл без даты (она необязательна с 07.12.2026) — кто это, не узнать: отказ подсказывает вписать её.
            same = self.find_trainee(full_name)
            if same:
                born = _iso(same['birth_date'])
                busy = bool(in_use and in_use(same['id']))
                if busy or (born and born != _iso(birth_date)):
                    raise name_taken(ask_birth_date=not busy and birth_date is None)
                current, adopted = same, True
        if current is None:
            return dict(self._create(full_name, birth_date, department_id, hire_date), adopted=False)
        self.sync(current['id'], full_name=full_name, birth_date=birth_date, by=by)
        # Пригласили снова, а вакансия уже другая — учётка идёт в отдел нынешней.
        self.move_department(current['id'], department_id, by)
        reopened = current['status'] in CLOSED_STATUSES
        if reopened:
            self._db.update_user(current['id'], 'status', STATUS_WORKING, changed_by=by)
        return {'id': current['id'], 'login': current['login'], 'password': None, 'created': False, 'reopened': reopened,
                'adopted': adopted}

    def _create(self, full_name, birth_date, department_id, hire_date):
        login, password = new_login(), new_password()
        user_id = self._db.create_user(
            telegram_id=None, name=full_name, role=ROLE_TRAINEE, rate=1.0, hire_date=_iso(hire_date), login=login,
            password=password, birth_date=_iso(birth_date), department_id=department_id)
        created = self.get(user_id)
        # create_user при занятой паре «ФИО + роль» не падает, а обновляет чужую учётку и отдаёт её id: своя учётка —
        # только та, у которой наш логин.
        if not created or created['login'] != login:
            raise name_taken()
        return {'id': created['id'], 'login': login, 'password': password, 'created': True, 'reopened': False}

    def sync(self, user_id, *, full_name=None, birth_date=None, by=None):
        """ФИО и дата рождения стажёрской учётки — как в карточке. Учётку сотрудника не трогает."""
        current = self.get(user_id)
        if not current or current['role'] != ROLE_TRAINEE:
            return False
        if full_name and current['name'] != full_name:
            try:
                self._db.update_user(current['id'], 'name', full_name, changed_by=by)
            except Exception as exc:  # noqa: BLE001
                if 'unique_name_role' in str(exc):
                    raise name_taken()
                raise
        if birth_date and _iso(current['birth_date']) != _iso(birth_date):
            self._db.update_user(current['id'], 'birth_date', _iso(birth_date), changed_by=by)
        return True

    def move_department(self, user_id, department_id, by):
        """Отдел учётки — отдел вакансии карточки (владелец 17.12.2026: «поменять вакансию на отдел в который стажер
        устроился»): СВ этого отдела находит стажёра, когда заводит оператора, а сам стажёр — разделы своего отдела.
        Только пока учётку не оформили: стажёрская, или операторская, которой СВ ещё не дал ни группы, ни супервайзера.
        Сотрудника между отделами переводят в «Учёте сотрудников». True — отдел сменился."""
        if not user_id or not department_id:
            return False
        with self._db._get_cursor() as cursor:
            cursor.execute("""
                SELECT lower(COALESCE(u.role, '')), u.department_id,
                       u.supervisor_id IS NOT NULL
                       OR EXISTS (SELECT 1 FROM group_operator_memberships m WHERE m.operator_id = u.id)
                  FROM users u WHERE u.id = %s
            """, (int(user_id),))
            row = cursor.fetchone()
        if not row:
            return False
        role, current, settled = row
        if role not in (ROLE_TRAINEE, ROLE_OPERATOR) or (role == ROLE_OPERATOR and settled):
            return False
        if current is not None and int(current) == int(department_id):
            return False
        self._db.update_user(int(user_id), 'department_id', int(department_id), changed_by=by)
        return True

    def close(self, user_id, by):
        """Закрыть вход стажёрской учётки (отказ, отсев, возврат в пул). Учётку сотрудника не трогает."""
        current = self.get(user_id)
        if not current or current['role'] != ROLE_TRAINEE or current['status'] in CLOSED_STATUSES:
            return False
        self._db.update_user(current['id'], 'status', 'fired', changed_by=by)
        self._db.revoke_all_user_sessions(user_id=current['id'])
        return True

    def retire(self, user_id, by):
        """Учётка стажёра лишняя: сотрудником он уже работает под другой (СВ узнал его в окне «Добавить оператора»).
        Стажёрская закрывается, как при отказе. Операторская, которой ещё не дали ни группы, ни супервайзера, перед этим
        снова становится стажёрской и без телефона — иначе закрытие легло бы в отчёты увольнением оператора, а человека
        по телефону находили бы дважды. Учётку сотрудника не трогает. True — закрыта."""
        current = self.get(user_id)
        if not current or current['status'] in CLOSED_STATUSES:
            return False
        if current['role'] == ROLE_OPERATOR:
            with self._db._get_cursor() as cursor:
                cursor.execute("""
                    UPDATE users u SET role = %s
                     WHERE u.id = %s AND u.supervisor_id IS NULL
                       AND NOT EXISTS (SELECT 1 FROM group_operator_memberships m WHERE m.operator_id = u.id)
                """, (ROLE_TRAINEE, int(user_id)))
                if cursor.rowcount != 1:
                    return False
                cursor.execute("""
                    INSERT INTO user_history (user_id, changed_by, field_changed, old_value, new_value)
                    VALUES (%s, %s, 'role', %s, %s)
                """, (int(user_id), by, ROLE_OPERATOR, ROLE_TRAINEE))
            self._db.update_user(int(user_id), 'phone', None, changed_by=by)
        return self.close(user_id, by)

    def issue_password(self, user_id):
        """Новый пароль стажёрской учётки: прежний перестаёт действовать, открытые входы закрываются. Отдаёт
        {'login', 'password'}. Сотруднику пароль отсюда не меняют."""
        current = self.get(user_id)
        if not current:
            raise no_account()
        if current['role'] != ROLE_TRAINEE:
            raise not_trainee()
        if current['status'] in CLOSED_STATUSES:
            raise AccountError('HIRING_ACCOUNT_CLOSED', 'Вход этой учётки закрыт — пароль не выдаётся')
        password = new_password()
        self._db.update_user_password(current['id'], password)
        self._db.revoke_all_user_sessions(user_id=current['id'])
        return {'login': current['login'], 'password': password}

    def to_operator(self, user_id, by, phone=None):
        """Перевести стажёрскую учётку в операторскую (кандидат вышел на линию): та же учётка, роль «Оператор»,
        телефон из карточки. True — переведена, False — уже операторская. Иная роль или занятое ФИО — AccountError."""
        if not user_id:
            raise no_account()
        with self._db._get_cursor() as cursor:
            cursor.execute("SELECT lower(COALESCE(role, '')), lower(COALESCE(status, 'working')) FROM users WHERE id = %s FOR UPDATE",
                           (int(user_id),))
            row = cursor.fetchone()
            if not row:
                raise no_account()
            role, status = row
            if role == ROLE_OPERATOR:
                return False
            if role != ROLE_TRAINEE:
                raise not_trainee()
            cursor.execute("SAVEPOINT hiring_to_operator")
            try:
                cursor.execute("UPDATE users SET role = %s WHERE id = %s", (ROLE_OPERATOR, int(user_id)))
            except Exception as exc:  # noqa: BLE001
                cursor.execute("ROLLBACK TO SAVEPOINT hiring_to_operator")
                if 'unique_name_role' in str(exc):
                    raise operator_name_taken()
                raise
            cursor.execute("RELEASE SAVEPOINT hiring_to_operator")
            cursor.execute("""
                INSERT INTO user_history (user_id, changed_by, field_changed, old_value, new_value)
                VALUES (%s, %s, 'role', %s, %s)
            """, (int(user_id), by, ROLE_TRAINEE, ROLE_OPERATOR))
        # Вход, закрытый на время (кандидата возвращали), сотруднику открыт; телефон — уже как у сотрудника.
        if status in CLOSED_STATUSES:
            self._db.update_user(int(user_id), 'status', STATUS_WORKING, changed_by=by)
        if phone:
            try:
                self._db.update_user(int(user_id), 'phone', phone, changed_by=by)
            except Exception:  # noqa: BLE001
                log.exception('hiring: телефон учётки %s после перевода в операторы не записан', user_id)
        return True
