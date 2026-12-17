import React, { useEffect, useState } from 'react';
import axios from 'axios';
import { createPortal } from 'react-dom';
import FaIcon from '../common/FaIcon';
import useIsMobileShell from '../common/useIsMobileShell';
import useScreenBackGesture from '../common/useScreenBackGesture';
import { headedDepartmentsOf, isAdminLikeRole as isAdminLikeRoleFn, normalizeRole } from '../../utils/roles';
import { departmentCodeHasOptionalEmployeeDirection, departmentCodeHasOptionalEmployeeGroup, departmentCodeHidesEmployeeDirection, departmentCodeHidesEmployeeInternship, departmentCodeHidesEmployeeSipInput, departmentCodeHidesEmployeeTaxiproId, departmentCodeHidesFrontOfficeTraining, departmentCodeHidesOperatorFields, departmentCodeUsesEmployeeCity, departmentCodeAsksEmployeeJobTitle, departmentCodeEmployeeJobTitlePlaceholder, hasFullEmployeeAccounting } from '../../utils/departmentViews';
import { employeeRoleForDepartmentCode } from '../../utils/departmentViews';
import { KAZAKHSTAN_CITY_OPTIONS, isKnownKazakhstanCity } from '../../utils/kazakhstanCities';
import { directionForPickedGroup } from '../../utils/groupDirection';
import CustomSelect from '../ui/CustomSelect';
import InfoHint from '../common/InfoHint';
import { LEGACY_STATUS_OPTIONS, employmentStatusOptions } from '../../utils/employmentStatus';
import { API_BASE_URL } from '../../utils/apiBase';
import './user-edit-mobile.css';

const PERIOD_STATUS_VALUES = new Set(['bs', 'sick_leave', 'annual_leave', 'dismissal']);
const DISMISSAL_REASON_WITH_END_DATE = 'Б/С на летний период';
const DISMISSAL_REASON_OPTIONS = [
    DISMISSAL_REASON_WITH_END_DATE,
    'Мошенничество',
    'Нарушение дисциплины',
    'Не может совмещать с учебой',
    'Не может совмещать с работой',
    'Не нравится работа',
    'Выгорание',
    'Не устраивает доход',
    'Перевод в другой отдел',
    'Переезд',
    'По состоянию здоровья',
    'Пропал',
    'Слабый/не выполняет kpi',
    'Забрали в армию',
    'Нашел работу по профессии',
    'По семейным обстоятельствам'
];

const AVATAR_MAX_DIMENSION = 128;
const AVATAR_TARGET_BYTES = 40 * 1024;
const AVATAR_MAX_BYTES = 512 * 1024;
const AVATAR_CROP_PREVIEW_SIZE = 256;
const AVATAR_MIN_ZOOM = 1;
const AVATAR_MAX_ZOOM_CAP = 6;
const KZ_PHONE_REGEX = /^\+7\d{10}$/;
const KZ_PHONE_PLACEHOLDER = '+7XXXXXXXXXX';
const PROXY_STATUS_OPTIONS = [
    { value: 'lost', label: 'Утерян' },
    { value: 'returned_to_hr', label: 'Сдан в HR' },
    { value: 'not_received', label: 'Не получал' },
    { value: 'on_hand', label: 'На руках' }
];
const PROXY_STATUS_VALUES = new Set(PROXY_STATUS_OPTIONS.map((option) => option.value));

const normalizeProxyStatus = (value) => {
    const normalized = String(value ?? '').trim();
    return PROXY_STATUS_VALUES.has(normalized) ? normalized : '';
};
const getAlmatyDayOfMonth = (date = new Date()) => {
    try {
        const dayValue = new Intl.DateTimeFormat('en-US', {
            timeZone: 'Asia/Almaty',
            day: 'numeric'
        }).format(date);
        const parsed = Number(dayValue);
        return Number.isFinite(parsed) ? parsed : date.getDate();
    } catch (_) {
        return date.getDate();
    }
};

const isValidKzPhone = (value) => {
    const normalized = String(value || '').trim();
    if (!normalized) return true;
    return KZ_PHONE_REGEX.test(normalized);
};

const clampNumber = (value, min, max) => Math.min(max, Math.max(min, value));

const getAvatarMaxZoom = (sourceWidth, sourceHeight) => {
    const minSide = Math.max(1, Math.min(sourceWidth, sourceHeight));
    return clampNumber(minSide / 64, AVATAR_MIN_ZOOM, AVATAR_MAX_ZOOM_CAP);
};

const getAvatarCropMetrics = (sourceWidth, sourceHeight, zoom) => {
    const minSide = Math.max(1, Math.min(sourceWidth, sourceHeight));
    const cropSize = minSide / Math.max(AVATAR_MIN_ZOOM, zoom);
    const halfCrop = cropSize / 2;
    return { minSide, cropSize, halfCrop };
};

const normalizeAvatarCropState = (draft) => {
    if (!draft) return draft;
    const sourceWidth = Math.max(1, Number(draft.sourceWidth) || AVATAR_MAX_DIMENSION);
    const sourceHeight = Math.max(1, Number(draft.sourceHeight) || AVATAR_MAX_DIMENSION);
    const maxZoom = clampNumber(
        Number(draft.maxZoom) || getAvatarMaxZoom(sourceWidth, sourceHeight),
        AVATAR_MIN_ZOOM,
        AVATAR_MAX_ZOOM_CAP
    );
    const zoom = clampNumber(Number(draft.zoom) || AVATAR_MIN_ZOOM, AVATAR_MIN_ZOOM, maxZoom);
    const { cropSize, halfCrop } = getAvatarCropMetrics(sourceWidth, sourceHeight, zoom);
    const minCenterX = halfCrop;
    const maxCenterX = Math.max(halfCrop, sourceWidth - halfCrop);
    const minCenterY = halfCrop;
    const maxCenterY = Math.max(halfCrop, sourceHeight - halfCrop);
    const centerX = clampNumber(
        Number(draft.centerX) || sourceWidth / 2,
        minCenterX,
        maxCenterX
    );
    const centerY = clampNumber(
        Number(draft.centerY) || sourceHeight / 2,
        minCenterY,
        maxCenterY
    );
    return {
        ...draft,
        sourceWidth,
        sourceHeight,
        maxZoom,
        zoom,
        centerX,
        centerY,
        cropSize
    };
};

const canvasToBlob = (canvas, type, quality) => (
    new Promise((resolve, reject) => {
        canvas.toBlob((blob) => {
            if (blob) resolve(blob);
            else reject(new Error("Не удалось обработать изображение"));
        }, type, quality);
    })
);

const loadImageFromFile = (file) => (
    new Promise((resolve, reject) => {
        const objectUrl = URL.createObjectURL(file);
        const image = new Image();
        image.onload = () => {
            URL.revokeObjectURL(objectUrl);
            resolve(image);
        };
        image.onerror = () => {
            URL.revokeObjectURL(objectUrl);
            reject(new Error("Не удалось прочитать изображение"));
        };
        image.src = objectUrl;
    })
);

const detectPrimaryFaceCenter = async (image) => {
    try {
        const FaceDetectorCtor = typeof window !== 'undefined' ? window.FaceDetector : null;
        if (!FaceDetectorCtor) return null;
        const detector = new FaceDetectorCtor({
            fastMode: true,
            maxDetectedFaces: 3
        });
        const faces = await detector.detect(image);
        if (!Array.isArray(faces) || faces.length === 0) return null;
        const primaryFace = faces
            .map((face) => face?.boundingBox || null)
            .filter(Boolean)
            .sort((a, b) => (b.width * b.height) - (a.width * a.height))[0];
        if (!primaryFace) return null;
        return {
            x: primaryFace.x + primaryFace.width / 2,
            y: primaryFace.y + primaryFace.height / 2
        };
    } catch (_) {
        return null;
    }
};

const compressAvatarImageFile = async (sourceFile, cropState = null) => {
    const image = await loadImageFromFile(sourceFile);
    const width = image.naturalWidth || image.width || AVATAR_MAX_DIMENSION;
    const height = image.naturalHeight || image.height || AVATAR_MAX_DIMENSION;
    const normalizedCrop = normalizeAvatarCropState({
        sourceWidth: width,
        sourceHeight: height,
        maxZoom: getAvatarMaxZoom(width, height),
        zoom: cropState?.zoom ?? AVATAR_MIN_ZOOM,
        centerX: cropState?.centerX ?? (width / 2),
        centerY: cropState?.centerY ?? (height / 2)
    });
    const { cropSize } = getAvatarCropMetrics(width, height, normalizedCrop.zoom);
    const maxSx = Math.max(0, width - cropSize);
    const maxSy = Math.max(0, height - cropSize);
    const sx = clampNumber(normalizedCrop.centerX - (cropSize / 2), 0, maxSx);
    const sy = clampNumber(normalizedCrop.centerY - (cropSize / 2), 0, maxSy);

    const canvas = document.createElement('canvas');
    canvas.width = AVATAR_MAX_DIMENSION;
    canvas.height = AVATAR_MAX_DIMENSION;
    const context = canvas.getContext('2d', { alpha: false });
    if (!context) throw new Error("Не удалось подготовить canvas для сжатия");
    context.imageSmoothingEnabled = true;
    context.imageSmoothingQuality = 'high';
    context.drawImage(
        image,
        sx,
        sy,
        cropSize,
        cropSize,
        0,
        0,
        AVATAR_MAX_DIMENSION,
        AVATAR_MAX_DIMENSION
    );

    let quality = 0.9;
    let blob = await canvasToBlob(canvas, 'image/webp', quality);
    while (blob.size > AVATAR_TARGET_BYTES && quality > 0.42) {
        quality = Math.max(0.42, quality - 0.07);
        blob = await canvasToBlob(canvas, 'image/webp', quality);
    }

    const baseName = String(sourceFile.name || 'avatar')
        .replace(/\.[^/.]+$/, '')
        .replace(/[^a-zA-Z0-9_-]/g, '_')
        .slice(0, 64) || 'avatar';
    return new File([blob], `${baseName}.webp`, {
        type: 'image/webp',
        lastModified: Date.now()
    });
};

// onOpenSipSettings(departmentId) — переход в «Настройки SIP» нужного провайдера.
// Приходит из App.jsx только тем, кому раздел вообще открыт; без него кнопки нет.
/* На странице сотрудника (embedded) форма — одна карточка: сверху
   переключатель разделов (head), под ним поля одного раздела сеткой, чтобы
   раздел помещался на экран без прокрутки (владелец 01.10.2026: «всё слишком
   длинное — пусть будет на одной странице, но с селекторами»). Сетку даёт
   employee-card-page.css. В отдельном окне обёрток нет вовсе: дети ложатся
   прямо в .space-y-6, и разметка окна остаётся прежней до элемента. */
const UemFieldsFrame = ({ embedded, head = null, children }) => (
    embedded ? <div className="uem-fields">{head}{children}</div> : children
);

/* Раздел формы — панель переключателя, только на странице сотрудника. */
const UemSection = ({ embedded, id, title, children }) => (
    embedded ? (
        <section className={`uem-section uem-section--${id}`} role="tabpanel" aria-label={title}>
            <div className="uem-section-body">{children}</div>
        </section>
    ) : children
);

const UserEditModal = ({ isOpen, onClose, userToEdit, svList = [], directions = [], departments = [], groups: primaryGroups = [], otherDepartmentGroups = [], managerCandidates = [], onSave, onCreateAnother = null, user, onOpenSipSettings = null, embedded = false, actionsPortalNode = null }) => {
    /* Группы карточки: общий список портала (у главы — группы её первого отдела)
       и, у главы нескольких отделов, группы остальных её отделов. Вторые приходят
       отдельным пропсом: массовый перевод в «Учете сотрудников» читает только
       первый список, и сервер держит его в границе первого отдела. */
    const groups = React.useMemo(() => {
        const base = Array.isArray(primaryGroups) ? primaryGroups : [];
        const extra = Array.isArray(otherDepartmentGroups) ? otherDepartmentGroups : [];
        if (!extra.length) return base;
        const known = new Set(base.map((group) => group?.id));
        return [...base, ...extra.filter((group) => !known.has(group?.id))];
    }, [primaryGroups, otherDepartmentGroups]);
    const [editedUser, setEditedUser] = useState(userToEdit || {});
    const [isLoading, setIsLoading] = useState(false);
    const [modalError, setModalError] = useState("");
    const [createdCredentials, setCreatedCredentials] = useState(null); // { login, password }
    const [activeTab, setActiveTab] = useState("data");
    const nameRef = React.useRef(null);
    const avatarInputRef = React.useRef(null);
    const avatarObjectUrlRef = React.useRef('');
    const avatarCropObjectUrlRef = React.useRef('');
    const avatarCropDragRef = React.useRef(null);
    const [avatarPreviewUrl, setAvatarPreviewUrl] = useState("");
    const [avatarUploadFile, setAvatarUploadFile] = useState(null);
    const [avatarOriginalFile, setAvatarOriginalFile] = useState(null);
    const [avatarRemoveRequested, setAvatarRemoveRequested] = useState(false);
    const [avatarError, setAvatarError] = useState("");
    const [isAvatarProcessing, setIsAvatarProcessing] = useState(false);
    const [avatarCropState, setAvatarCropState] = useState(null);

    /* Один запор на все поля обеих веток формы (создание и правка). До него
       ветки запирались по-разному — `isLoading || createdCredentials` в одной и
       голый `isLoading` в другой, — и расходились при каждой новой строке. */
    const fieldsLocked = isLoading || !!createdCredentials;

    const isMobileShell = useIsMobileShell();
    /* Системное «назад» закрывает окно — на телефоне это главный способ его
       закрыть. Без записи в стеке жест перешагивает через окно и снимает
       переход между разделами: человек свайпает, чтобы закрыть окно, а получает
       чужой раздел (владелец 11.09.2026: «перекидывает в другой раздел»).
       Кадр фотографии — экран ПОВЕРХ карточки, и «назад» снимает сперва его. */
    useScreenBackGesture(isMobileShell && isOpen && !avatarCropState, onClose);
    useScreenBackGesture(isMobileShell && Boolean(avatarCropState), () => setAvatarCropState(null));
    const toDateInputValue = (value) => {
        if (!value) return "";
        const str = String(value).trim();
        if (!str) return "";
        const datePart = str.split("T")[0];
        if (/^\d{4}-\d{2}-\d{2}$/.test(datePart)) return datePart;
        const match = datePart.match(/^(\d{2})[-./](\d{2})[-./](\d{4})$/);
        if (match) return `${match[3]}-${match[2]}-${match[1]}`;
        return "";
    };
    const todayInputDate = () => {
        const d = new Date();
        return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
    };
    const isPeriodStatus = (value) => PERIOD_STATUS_VALUES.has(String(value || ''));
    const isDismissalLikeStatus = (value) => {
        const status = String(value || '').trim();
        return status === 'dismissal' || status === 'fired';
    };
    const usesScheduleStatusPeriodForm = (value) => isPeriodStatus(value) || String(value || '').trim() === 'fired';
    const getRoleValue = (draft) => {
        const resolvedRole = String(draft?.role || userToEdit?.role || '').trim().toLowerCase();
        if (resolvedRole) return resolvedRole;
        const isCreateDraft = !draft?.id && !userToEdit?.id;
        return isCreateDraft ? 'operator' : '';
    };
    const isTrainerDraft = (draft) => getRoleValue(draft) === 'trainer';
    const isOperatorDraft = (draft) => getRoleValue(draft) === 'operator';
    const isTraineeDraft = (draft) => getRoleValue(draft) === 'trainee';
    const canUseProxyCard = (draft) => !isTraineeDraft(draft);
    const requesterRole = normalizeRole(user?.role);
    const requesterHeadedDeptId = user?.headed_department_id ?? user?.headedDepartmentId ?? null;
    const isScopedDepartmentHeadRequester = requesterHeadedDeptId != null && requesterHeadedDeptId !== '' && requesterRole !== 'super_admin';
    const isAdminLikeRequester = isAdminLikeRoleFn(user?.role) && !isScopedDepartmentHeadRequester;
    /* Кадровик ведёт учёт всей компании и заводит людей в ЛЮБОЙ отдел. Без этой
       строки его скоупом становился бы собственный отдел (у роли hr_manager нет
       admin-уровня), поле «Отдел» запиралось бы на «HR», и завести человека на
       линию он не смог бы вовсе. Глава отдела кадров — здесь же: скоуп по
       возглавляемому отделу дал бы ему ту же клетку. И тот, кому раздел выдан
       поимённо (EMPLOYEE_ACCOUNTING_USER_GRANTS), — по той же причине. */
    const managesEmployeeAccountingRequester = hasFullEmployeeAccounting(user);
    const isUnscopedRequester = isAdminLikeRequester || managesEmployeeAccountingRequester;
    const isSupervisorRequester = requesterRole === 'sv';
    const isPureSupervisorRequester = isSupervisorRequester && !isScopedDepartmentHeadRequester;
    // Отдел по умолчанию (СЗоВ) — когда отдел у пользователя не выбран явно.
    const szovDeptId = (departments || []).find((d) => String(d.code || '').toLowerCase() === 'szov')?.id ?? null;
    // Скоуп отдела создающего: супервайзер/глава видят и могут назначать только свой отдел.
    const requesterOwnDeptId = user?.department_id ?? null;
    const requesterScopeDeptId = isUnscopedRequester
        ? null
        : ((requesterHeadedDeptId != null ? requesterHeadedDeptId : requesterOwnDeptId) ?? null);
    const isDeptScoped = !isUnscopedRequester && requesterScopeDeptId != null;
    /* Глава нескольких отделов заводит человека в любой из СВОИХ (решение
       владельца 08.10.2026): при создании поле «Отдел» у неё открыто, а список
       в нём — только возглавляемые. Сервер принимает выбор по тому же правилу
       (add_user: _headed_department_choice) и чужой отдел не возьмёт.

       Только при создании: перевод уже заведённого сотрудника между отделами
       владелец не называл, и в правке поле главе заперто, как было.
       Список приходит с профилем (headed_departments); у профиля, сохранённого
       до появления поля, он пуст — тогда отдел один, и поле заперто. */
    const requesterHeadedDepartments = (isScopedDepartmentHeadRequester && !isUnscopedRequester)
        ? headedDepartmentsOf(user)
        : [];
    const canPickHeadedDepartment = isDeptScoped && !userToEdit?.id && requesterHeadedDepartments.length > 1;
    // Пункты поля «Отдел» у того, кто ограничен отделом. У главы это её отделы
    // из профиля — иначе в карточке сотрудника второго её отдела поле было бы
    // пустым: справочник ей приходит срезанным до одного. У супервайзера и у
    // профиля без списка — прежний справочник.
    const scopedDepartmentOptions = (requesterHeadedDepartments.length
        ? requesterHeadedDepartments
        : (departments || []).filter((dep) => dep?.is_active !== false)
    ).map((dep) => ({ value: dep.id, label: dep.name }));
    // Эффективный отдел сотрудника: выбранный в модалке, иначе — отдел создающего (для скоупа) или СЗоВ.
    const effectiveDeptId = (() => {
        const d = editedUser?.department_id;
        if (d !== '' && d != null) return Number(d);
        return isDeptScoped ? requesterScopeDeptId : szovDeptId;
    })();
    // Набор кадровых полей зависит от отдела сотрудника (не от отдела админа,
    // который его редактирует): у фронт-офисов есть «Город», но нет отметки
    // «Был во фронт офисе на обучении».
    // Супервайзеру /api/admin/departments отдаёт 403, поэтому в скоупе отдела
    // код берём из самого запрашивающего — иначе у СВ поля бы «пропали».
    const requesterScopeDeptCode = isScopedDepartmentHeadRequester
        ? (user?.headed_department_code ?? user?.headedDepartmentCode ?? null)
        : (user?.department_code ?? user?.departmentCode ?? null);
    // Справочник главе режется до одного её отдела (App.jsx: fetchDepartments),
    // поэтому код второго возглавляемого отдела берём из её же профиля — иначе
    // у сотрудника этого отдела карточка собиралась бы как для «отдел неизвестен».
    const effectiveDeptCode = (departments || [])
        .find((d) => Number(d?.id) === Number(effectiveDeptId))?.code
        ?? requesterHeadedDepartments.find((d) => d.id === Number(effectiveDeptId))?.code
        ?? (isDeptScoped && Number(effectiveDeptId) === Number(requesterScopeDeptId) ? requesterScopeDeptCode : null);
    const showEmployeeCity = departmentCodeUsesEmployeeCity(effectiveDeptCode);
    // «Должность» — у бэк-офиса взамен направления и группы: там людей
    // различают именно ею. Свободный ввод, а не справочник: перечня
    // должностей в системе нет и заводить его владелец не просил. У
    // фронт-офисов поле есть ради колонки «Должность» табеля (06.11.2026); у СЗоВ,
    // ОП, IT и финаналитики — с 16.11.2026 (должности по «Списку работников»).
    const showEmployeeJobTitle = departmentCodeAsksEmployeeJobTitle(effectiveDeptCode);
    // «Прием», ТЗ п. 2–3: данные для документов новой учётки и умолчание оформления её отдела.
    const intake = editedUser?.hr_intake || {};
    const setIntake = (key, value) => setEditedUser((prev) => ({ ...prev, hr_intake: { ...(prev?.hr_intake || {}), [key]: value } }));
    /* Пилот «Кадров» (профиль hr_office_features): данные для документов при создании учётки и
       статусы по виду оформления — только его учёткам; остальные видят окно как до ТЗ. */
    const hrFeatures = user?.hr_office_features === true;
    /* ТЗ п. 3: что «Прием» подставит новому сотруднику этого отдела и роли — по правилам вкладки «Настройки»
       «Кадров» (раньше — зашитым в код). Только подсказка: вид и компанию выбирает кадровик. */
    const [createHiring, setCreateHiring] = useState(null);
    const createRole = editedUser?.role || '';
    useEffect(() => {
        if (!hrFeatures || editedUser?.id || effectiveDeptId == null || effectiveDeptId === '') {
            setCreateHiring(null);
            return undefined;
        }
        let alive = true;
        // Пока идёт запрос, под новым отделом или ролью не висит умолчание прежних — нейтральная подсказка.
        setCreateHiring(null);
        axios.get(`${API_BASE_URL}/api/hr_office/defaults`,
                  { params: { department_id: effectiveDeptId, role: createRole || undefined } })
            .then(({ data }) => { if (alive) setCreateHiring(data?.default || null); })
            .catch(() => { if (alive) setCreateHiring(null); });
        return () => { alive = false; };
    }, [hrFeatures, editedUser?.id, effectiveDeptId, createRole]);
    const createHiringText = createHiring
        ? [createHiring.employment_label, createHiring.company,
            createHiring.job_title && `должность «${createHiring.job_title}»`].filter(Boolean).join(', ')
        : '';
    const statusOptions = hrFeatures
        ? employmentStatusOptions(editedUser?.employment_type, editedUser?.status, { withFired: true })
        : LEGACY_STATUS_OPTIONS;
    const employeeJobTitlePlaceholder = departmentCodeEmployeeJobTitlePlaceholder(effectiveDeptCode);
    const showFrontOfficeTraining = !departmentCodeHidesFrontOfficeTraining(effectiveDeptCode);
    // Группа, направление и SIP-номер — поля человека НА ЛИНИИ. У бэк-офиса
    // (Бухгалтерия, HR) ни групп, ни направлений, ни телефонии нет: выпадашки
    // всегда пустые, а валидация требовала выбрать из них значение и не давала
    // завести сотрудника вовсе. Отдел берём у СОТРУДНИКА, не у того, кто его
    // заводит.
    const showOperatorLineFields = !departmentCodeHidesOperatorFields(effectiveDeptCode);
    // IT: группу при заведении можно не выбирать (EMPLOYEE_GROUP_OPTIONAL_DEPARTMENTS).
    // Поле остаётся, выбранная группа сохраняется как обычно.
    const groupMayStayEmpty = departmentCodeHasOptionalEmployeeGroup(effectiveDeptCode);
    const emptyGroupLabel = groupMayStayEmpty ? 'Без группы' : 'Выберите группу';
    // ООЗ: группа у сотрудника есть, а направления, SIP-номера, практики и
    // ID таксипро — нет (см. EMPLOYEE_DIRECTION_HIDDEN_DEPARTMENTS). Направление
    // гасит и свою обязательность в handleSave: у отдела нет ни одного.
    const showDirectionField = showOperatorLineFields && !departmentCodeHidesEmployeeDirection(effectiveDeptCode);
    // Отдел аналитики и IT: поле «Направление» есть, но выбирать его необязательно
    // (см. EMPLOYEE_DIRECTION_OPTIONAL_DEPARTMENTS). Пустым
    // оно может остаться при создании и у сотрудника, у которого направления и
    // так нет. Записанное направление стереть нельзя, как и в других отделах:
    // пустое значение карточка на сервер не отправляет, и проверка не должна
    // обещать того, чего сохранение не сделает.
    const directionMayStayEmpty = departmentCodeHasOptionalEmployeeDirection(effectiveDeptCode)
        && !userToEdit?.direction_id;
    const emptyDirectionLabel = directionMayStayEmpty ? 'Без направления' : 'Выберите направление';
    const showSipField = showOperatorLineFields && !departmentCodeHidesEmployeeSipInput(effectiveDeptCode);
    const showInternshipField = !departmentCodeHidesEmployeeInternship(effectiveDeptCode);
    const showTaxiproIdField = !departmentCodeHidesEmployeeTaxiproId(effectiveDeptCode);
    // Город раньше вводили текстом: значение вне справочника не выбрасываем,
    // а подмешиваем отдельной опцией — иначе сохранение стёрло бы его.
    const currentCity = String(editedUser?.city ?? '').trim();
    const cityOptions = React.useMemo(() => ([
        { value: '', label: 'Не указано' },
        ...(currentCity && !isKnownKazakhstanCity(currentCity)
            ? [{ value: currentCity, label: currentCity, groupLabel: 'Введено вручную' }]
            : []),
        ...KAZAKHSTAN_CITY_OPTIONS,
    ]), [currentCity]);
    const directionDeptOf = (dir) => dir?.department_id ?? dir?.departmentId ?? null;
    // Направления, доступные для выбранного отдела сотрудника (Этап 11):
    // показываем только направления отдела; если отдел не определён — все.
    const directionsForSelectedDept = (effectiveDeptId) => {
        if (effectiveDeptId == null) return directions || [];
        return (directions || []).filter((dir) => Number(directionDeptOf(dir)) === Number(effectiveDeptId));
    };
    // Активные группы отдела сотрудника: при создании оператор зачисляется в группу,
    // а супервайзер наследуется от группы автоматически. Для не-админов /api/groups
    // уже отдаёт только группы их отдела — клиентский фильтр нужен лишь админу,
    // который выбирает отдел в модалке.
    const groupsForSelectedDept = (effectiveDeptId) => {
        const active = (groups || []).filter((g) => g?.status !== 'archived');
        // Глава нескольких отделов получает группы всех своих отделов сразу
        // (App.jsx: fetchUserModalGroups) — показываем группы выбранного.
        if (requesterHeadedDepartments.length > 1 && effectiveDeptId != null) {
            return active.filter((g) => Number(g?.department_id ?? g?.departmentId) === Number(effectiveDeptId));
        }
        if (!isUnscopedRequester || effectiveDeptId == null) return active;
        return active.filter((g) => Number(g?.department_id ?? g?.departmentId) === Number(effectiveDeptId));
    };
    const selectedGroup = (groups || []).find((g) => String(g?.id) === String(editedUser?.group_id));
    const selectedGroupSupervisorName = (selectedGroup?.supervisors || [])
        .map((s) => s?.name)
        .filter(Boolean)
        .join(', ');
    // Сменить отдел: если текущее направление/группа не принадлежат новому отделу — сбрасываем.
    const handleDepartmentChange = (deptValue) => {
        setEditedUser((prev) => {
            const next = { ...prev, department_id: deptValue };
            const effDept = (deptValue !== '' && deptValue != null) ? Number(deptValue) : szovDeptId;
            // При создании роль и обязательные поля должны следовать за отделом
            // сразу: смена роли только при отправке оставляла HR без полей
            // «Группа» и «Направление», которые сервер требует для оператора.
            if (!userToEdit?.id) {
                next.role = employeeRoleForDepartmentCode(
                    prev?.role,
                    (departments || []).find((d) => Number(d.id) === effDept)?.code
                        ?? requesterHeadedDepartments.find((d) => d.id === effDept)?.code,
                );
            }
            if (prev?.direction_id) {
                const dir = (directions || []).find((d) => String(d.id) === String(prev.direction_id));
                if (dir && effDept != null && Number(directionDeptOf(dir)) !== Number(effDept)) {
                    // Направление другого отдела сброшено — выбранным руками оно
                    // больше не считается, иначе группа нового отдела его не подставит.
                    next.direction_id = '';
                    next.direction_picked_by_hand = false;
                }
            }
            if (prev?.group_id) {
                const grp = (groups || []).find((g) => String(g.id) === String(prev.group_id));
                if (grp && effDept != null && Number(grp?.department_id ?? grp?.departmentId) !== Number(effDept)) {
                    next.group_id = '';
                }
            }
            return next;
        });
    };
    // Направление следует за группой: при переводе сервер сам проставит оператору
    // действующее направление группы, а форма показывает его сразу. Правила — в
    // directionForPickedGroup; выбранное руками (direction_picked_by_hand) не трогаем.
    const handleGroupChange = (groupValue) => {
        setEditedUser((prev) => ({
            ...prev,
            group_id: groupValue,
            direction_id: directionForPickedGroup({
                groupId: groupValue,
                groups,
                directions,
                originalGroupId: userToEdit?.group_id,
                originalDirectionId: userToEdit?.direction_id,
                currentDirectionId: prev?.direction_id,
                pickedByHand: !!prev?.direction_picked_by_hand,
            }),
        }));
    };
    const isExistingUserEdit = Boolean(userToEdit?.id);
    /* Руководитель СВ и выше (владелец 03.11.2026): у оператора и стажёра это СВ
       их группы, у тренера руководителя нет, а остальным его указывают здесь —
       по нему «Оплата счетов» выбирает руководителя заявки. Правят админ и
       кадровик, как и на сервере. */
    const canEditManager = isExistingUserEdit && isUnscopedRequester
        && !isOperatorDraft(editedUser) && !isTraineeDraft(editedUser) && !isTrainerDraft(editedUser);
    const managerOptions = React.useMemo(() => {
        const selfId = Number(userToEdit?.id);
        const currentId = Number(userToEdit?.supervisor_id) || null;
        const people = (managerCandidates || [])
            .filter((person) => person && Number(person.id) !== selfId
                && !['operator', 'trainee'].includes(normalizeRole(person.role))
                && String(person.status || '').toLowerCase() !== 'fired')
            .sort((a, b) => String(a.name || '').localeCompare(String(b.name || ''), 'ru'));
        const options = people.map((person) => ({ value: String(person.id), label: person.name || `#${person.id}` }));
        // Записанного руководителя, которого нет в списке (уволен, сменил роль), не теряем.
        if (currentId && !options.some((option) => Number(option.value) === currentId)) {
            options.unshift({ value: String(currentId), label: userToEdit?.supervisor_name || `#${currentId}` });
        }
        return [{ value: '', label: 'Не указан' }, ...options];
    }, [managerCandidates, userToEdit?.id, userToEdit?.supervisor_id, userToEdit?.supervisor_name]);
    const isSupervisorRateEditDay = getAlmatyDayOfMonth() === 1;
    const isSupervisorRateLocked = isPureSupervisorRequester && isOperatorDraft(editedUser) && isExistingUserEdit && !isSupervisorRateEditDay;
    // Глава отдела (scoped head) — админ-подобная роль, но исключена из isAdminLikeRequester
    // ради скоупа отдела. Ставку сотрудника ей менять можно (бэкенд разрешает как админу),
    // поэтому явно включаем её в право показать контрол ставки в режиме редактирования.
    const canShowOperatorRateControls = isOperatorDraft(editedUser) && (isUnscopedRequester || isSupervisorRequester || isScopedDepartmentHeadRequester);
    const normalizeModalStatusValue = (value) => {
        const status = String(value ?? '').trim();
        if (status === 'unpaid_leave') return 'bs';
        if (status === 'dismissal') return 'fired';
        return status || 'working';
    };
    const shouldShowStatusPeriodEndDate = (draft) => {
        if (!usesScheduleStatusPeriodForm(draft?.status)) return false;
        if (!isDismissalLikeStatus(draft?.status)) return true;
        if (draft?.status_period_is_blacklist) return false;
        return String(draft?.status_period_dismissal_reason || '').trim() === DISMISSAL_REASON_WITH_END_DATE;
    };

    const revokeAvatarPreviewUrl = React.useCallback(() => {
        if (avatarObjectUrlRef.current && avatarObjectUrlRef.current.startsWith('blob:')) {
            URL.revokeObjectURL(avatarObjectUrlRef.current);
        }
        avatarObjectUrlRef.current = '';
    }, []);

    const revokeAvatarCropSourceUrl = React.useCallback(() => {
        if (avatarCropObjectUrlRef.current && avatarCropObjectUrlRef.current.startsWith('blob:')) {
            URL.revokeObjectURL(avatarCropObjectUrlRef.current);
        }
        avatarCropObjectUrlRef.current = '';
    }, []);

    const closeAvatarCropEditor = React.useCallback(() => {
        avatarCropDragRef.current = null;
        setAvatarCropState(null);
        revokeAvatarCropSourceUrl();
    }, [revokeAvatarCropSourceUrl]);

    useEffect(() => {
        // Устанавливаем defaults при открытии для режима создания
        const base = userToEdit || {};
        const baseRole = String(base.role || (!base.id ? 'operator' : '')).trim().toLowerCase();
        const isTrainerBase = baseRole === 'trainer';
        const isOperatorBase = baseRole === 'operator';
        const initialStatus = normalizeModalStatusValue(base.status);
        const initialDate = todayInputDate();
        const defaults = {
        rate: base.rate ?? 1.0,
        direction_id: isTrainerBase ? "" : (base.direction_id ?? ""),
        department_id: base.department_id ?? (isDeptScoped ? requesterScopeDeptId : ""),
        supervisor_id: isTrainerBase ? "" : (base.supervisor_id ?? ((isUnscopedRequester || isScopedDepartmentHeadRequester) ? "" : (user?.id ?? ""))),
        group_id: isTrainerBase ? "" : (base.group_id ?? ""),
        status: initialStatus,
        gender: base.gender ?? "",
        birth_date: base.birth_date ?? "",
        status_period_start_date: initialDate,
        status_period_end_date: isDismissalLikeStatus(initialStatus) ? "" : initialDate,
        status_period_dismissal_reason: "",
        status_period_is_blacklist: !!(base.status_period_is_blacklist ?? base.isBlacklist ?? base.is_blacklist),
        status_period_comment: "",
        phone: base.phone ?? "",
        email: base.email ?? "",
        personal_email: base.personal_email ?? "",
        instagram: base.instagram ?? "",
        telegram_nick: base.telegram_nick ?? "",
        study_place: base.study_place ?? "",
        study_specialty: base.study_specialty ?? "",
        study_course: base.study_course ?? "",
        study_completed: !!base.study_completed,
        study_completion_year: base.study_completion_year ?? "",
        card_number: base.card_number ?? "",
        close_contact_1_relation: base.close_contact_1_relation ?? "",
        close_contact_1_full_name: base.close_contact_1_full_name ?? "",
        close_contact_1_phone: base.close_contact_1_phone ?? "",
        close_contact_2_relation: base.close_contact_2_relation ?? "",
        close_contact_2_full_name: base.close_contact_2_full_name ?? "",
        close_contact_2_phone: base.close_contact_2_phone ?? "",
        company_name: base.company_name ?? "",
        employment_type: base.employment_type ?? "",
        city: base.city ?? "",
        job_title: base.job_title ?? "",
        internship_in_company: !!base.internship_in_company,
        front_office_training: !!base.front_office_training,
        front_office_training_date: base.front_office_training_date ?? "",
        taxipro_id: base.taxipro_id ?? "",
        has_proxy: !!base.has_proxy,
        proxy_card_number: base.proxy_card_number ?? "",
        proxy_status: normalizeProxyStatus(base.proxy_status),
        has_driver_license: !!base.has_driver_license,
        sip_number: base.sip_number ?? "",
        use_schedule_status_period: false,
        ...base,
        role: baseRole || String(base.role || '').trim().toLowerCase(),
        };
        if (isTrainerBase) {
            defaults.direction_id = "";
            defaults.supervisor_id = "";
        }
        if (baseRole === 'trainee') {
            defaults.has_proxy = false;
            defaults.proxy_card_number = "";
        }
        defaults.phone = String(defaults.phone ?? '').trim();
        defaults.email = String(defaults.email ?? '').trim();
        defaults.personal_email = String(defaults.personal_email ?? '').trim();
        defaults.instagram = String(defaults.instagram ?? '').trim();
        defaults.telegram_nick = String(defaults.telegram_nick ?? '').trim();
        defaults.study_place = String(defaults.study_place ?? '').trim();
        // Специальность — уточнение к месту учёбы: без места учёбы поля нет
        // на экране, поэтому и в форму его не поднимаем.
        defaults.study_specialty = defaults.study_place
            ? String(defaults.study_specialty ?? '').trim()
            : '';
        defaults.study_course = String(defaults.study_course ?? '').trim();
        defaults.study_completed = !!defaults.study_completed;
        defaults.study_completion_year = String(defaults.study_completion_year ?? '').trim();
        defaults.card_number = String(defaults.card_number ?? '').trim();
        defaults.close_contact_1_relation = String(defaults.close_contact_1_relation ?? '').trim();
        defaults.close_contact_1_full_name = String(defaults.close_contact_1_full_name ?? '').trim();
        defaults.close_contact_1_phone = String(defaults.close_contact_1_phone ?? '').trim();
        defaults.close_contact_2_relation = String(defaults.close_contact_2_relation ?? '').trim();
        defaults.close_contact_2_full_name = String(defaults.close_contact_2_full_name ?? '').trim();
        defaults.close_contact_2_phone = String(defaults.close_contact_2_phone ?? '').trim();
        defaults.company_name = String(defaults.company_name ?? '').trim();
        defaults.employment_type = ['gph', 'of', 'smz'].includes(String(defaults.employment_type || '').trim().toLowerCase())
            ? String(defaults.employment_type || '').trim().toLowerCase()
            : "";
        defaults.city = String(defaults.city ?? '').trim();
        defaults.job_title = String(defaults.job_title ?? '').trim();
        defaults.internship_in_company = !!defaults.internship_in_company;
        defaults.front_office_training = !!defaults.front_office_training;
        defaults.front_office_training_date = defaults.front_office_training
            ? String(defaults.front_office_training_date ?? '').trim()
            : "";
        defaults.taxipro_id = String(defaults.taxipro_id ?? '').trim();
        defaults.has_proxy = baseRole === 'trainee' ? false : !!defaults.has_proxy;
        defaults.proxy_card_number = baseRole === 'trainee' ? "" : String(defaults.proxy_card_number ?? '').trim();
        defaults.proxy_status = normalizeProxyStatus(defaults.proxy_status);
        defaults.has_driver_license = !!defaults.has_driver_license;
        defaults.sip_number = isOperatorBase ? String(defaults.sip_number ?? '').trim() : "";
        if (defaults.status === 'unpaid_leave' || defaults.status === 'dismissal') {
            defaults.status = normalizeModalStatusValue(defaults.status);
            defaults.use_schedule_status_period = true;
            if (!defaults.status_period_start_date) defaults.status_period_start_date = initialDate;
            if (!defaults.status_period_end_date && !isDismissalLikeStatus(defaults.status)) defaults.status_period_end_date = initialDate;
        }
        setEditedUser(defaults);
        setModalError("");
        setCreatedCredentials(null);
        // У стажёра данные уже есть, не хватает группы, направления и ставки — с них и начинаем.
        setActiveTab(!base.id && base.trainee_user_id ? "general" : "data");
        revokeAvatarPreviewUrl();
        closeAvatarCropEditor();
        setAvatarPreviewUrl((base.avatar_url || '').trim());
        setAvatarUploadFile(null);
        setAvatarOriginalFile(null);
        setAvatarRemoveRequested(false);
        setAvatarError("");
        setIsAvatarProcessing(false);
        if (avatarInputRef.current) avatarInputRef.current.value = '';
    }, [userToEdit, user, revokeAvatarPreviewUrl, closeAvatarCropEditor]);

    useEffect(() => {
        if (isOpen) {
        setTimeout(() => {
            // На странице сотрудника форма въезжает сдвигом, а страница сама
            // встаёт к началу: фокус с прокруткой дёрнул бы её посреди въезда.
            nameRef.current?.focus(embedded ? { preventScroll: true } : undefined);
        }, 50);
        }
    }, [isOpen, embedded]);

    useEffect(() => (() => {
        revokeAvatarPreviewUrl();
        revokeAvatarCropSourceUrl();
    }), [revokeAvatarPreviewUrl, revokeAvatarCropSourceUrl]);

    const copyToClipboard = (text) => {
        if (!text) return;
        navigator.clipboard?.writeText(text).then(
        () => {
            // не критично — можно показать toast если есть реализация
        },
        () => {
            // fallback
        }
        );
    };

    const applyAvatarPreviewFromFile = (file) => {
        revokeAvatarPreviewUrl();
        const objectUrl = URL.createObjectURL(file);
        avatarObjectUrlRef.current = objectUrl;
        setAvatarPreviewUrl(objectUrl);
    };

    const handleAvatarSelect = async (event) => {
        const input = event.target;
        const sourceFile = input?.files?.[0];
        if (!sourceFile) return;

        setAvatarError("");
        setIsAvatarProcessing(true);
        try {
            if (!String(sourceFile.type || '').startsWith('image/')) {
                throw new Error("Можно загружать только изображения");
            }
            const image = await loadImageFromFile(sourceFile);
            const sourceWidth = image.naturalWidth || image.width || AVATAR_MAX_DIMENSION;
            const sourceHeight = image.naturalHeight || image.height || AVATAR_MAX_DIMENSION;
            const faceCenter = await detectPrimaryFaceCenter(image);
            const nextCrop = normalizeAvatarCropState({
                sourceFile,
                sourceUrl: URL.createObjectURL(sourceFile),
                sourceWidth,
                sourceHeight,
                maxZoom: getAvatarMaxZoom(sourceWidth, sourceHeight),
                zoom: AVATAR_MIN_ZOOM,
                centerX: faceCenter?.x ?? (sourceWidth / 2),
                centerY: faceCenter?.y ?? (sourceHeight / 2)
            });
            revokeAvatarCropSourceUrl();
            avatarCropObjectUrlRef.current = nextCrop.sourceUrl;
            setAvatarCropState(nextCrop);
        } catch (error) {
            setAvatarError(error?.message || "Не удалось обработать аватар");
        } finally {
            setIsAvatarProcessing(false);
            if (input) input.value = '';
        }
    };

    const handleAvatarCropZoomChange = (event) => {
        const nextZoom = Number(event.target.value);
        if (!Number.isFinite(nextZoom)) return;
        setAvatarCropState((prev) => normalizeAvatarCropState(prev ? { ...prev, zoom: nextZoom } : prev));
    };

    const handleAvatarCropPointerDown = (event) => {
        if (!avatarCropState) return;
        event.preventDefault();
        avatarCropDragRef.current = {
            pointerId: event.pointerId,
            lastX: event.clientX,
            lastY: event.clientY
        };
        event.currentTarget.setPointerCapture?.(event.pointerId);
    };

    const handleAvatarCropPointerMove = (event) => {
        const drag = avatarCropDragRef.current;
        if (!drag || drag.pointerId !== event.pointerId) return;
        setAvatarCropState((prev) => {
            if (!prev) return prev;
            const dx = event.clientX - drag.lastX;
            const dy = event.clientY - drag.lastY;
            drag.lastX = event.clientX;
            drag.lastY = event.clientY;
            const { minSide } = getAvatarCropMetrics(prev.sourceWidth, prev.sourceHeight, prev.zoom);
            const displayScale = (AVATAR_CROP_PREVIEW_SIZE * prev.zoom) / minSide;
            if (!Number.isFinite(displayScale) || displayScale <= 0) return prev;
            return normalizeAvatarCropState({
                ...prev,
                centerX: prev.centerX - (dx / displayScale),
                centerY: prev.centerY - (dy / displayScale)
            });
        });
    };

    const handleAvatarCropPointerUp = (event) => {
        const drag = avatarCropDragRef.current;
        if (!drag || drag.pointerId !== event.pointerId) return;
        avatarCropDragRef.current = null;
        event.currentTarget.releasePointerCapture?.(event.pointerId);
    };

    const handleAvatarCropWheel = (event) => {
        event.preventDefault();
        const zoomStep = event.deltaY < 0 ? 0.08 : -0.08;
        setAvatarCropState((prev) => normalizeAvatarCropState(prev ? { ...prev, zoom: prev.zoom + zoomStep } : prev));
    };

    const handleAvatarCropCancel = () => {
        closeAvatarCropEditor();
    };

    /* На странице сотрудника Escape формы отключён (Escape держит страница, и
       с формы она по нему не уходит) — кадр фото закрывается своим. */
    useEffect(() => {
        if (!embedded || !avatarCropState) return undefined;
        const onKey = (event) => {
            if (event.key !== 'Escape') return;
            event.preventDefault();
            closeAvatarCropEditor();
        };
        window.addEventListener('keydown', onKey);
        return () => window.removeEventListener('keydown', onKey);
    }, [embedded, avatarCropState, closeAvatarCropEditor]);

    const handleAvatarCropApply = async () => {
        if (!avatarCropState?.sourceFile) return;
        setAvatarError("");
        setIsAvatarProcessing(true);
        try {
            const compressedAvatar = await compressAvatarImageFile(avatarCropState.sourceFile, avatarCropState);
            if (compressedAvatar.size > AVATAR_MAX_BYTES) {
                throw new Error("Аватар слишком большой после сжатия");
            }
            setAvatarUploadFile(compressedAvatar);
            setAvatarOriginalFile(avatarCropState.sourceFile);
            setAvatarRemoveRequested(false);
            applyAvatarPreviewFromFile(compressedAvatar);
            closeAvatarCropEditor();
        } catch (error) {
            setAvatarError(error?.message || "Не удалось обработать аватар");
        } finally {
            setIsAvatarProcessing(false);
        }
    };

    const handleAvatarRemove = () => {
        revokeAvatarPreviewUrl();
        closeAvatarCropEditor();
        setAvatarPreviewUrl("");
        setAvatarUploadFile(null);
        setAvatarOriginalFile(null);
        setAvatarRemoveRequested(true);
        setAvatarError("");
        if (avatarInputRef.current) avatarInputRef.current.value = '';
    };

    const resetForCreate = () => {
        const createRole = employeeRoleForDepartmentCode(
            userToEdit?.role || editedUser?.role || "operator", effectiveDeptCode,
        );
        const isTrainerCreateRole = String(createRole || '').trim().toLowerCase() === 'trainer';
        revokeAvatarPreviewUrl();
        closeAvatarCropEditor();
        setEditedUser({
        name: "",
        rate: 1.0,
        hire_date: "",
        birth_date: "",
        gender: "",
        direction_id: "",
        department_id: editedUser?.department_id ?? (isDeptScoped ? requesterScopeDeptId : ""),
        group_id: "",
        supervisor_id: isTrainerCreateRole ? "" : ((isUnscopedRequester || isScopedDepartmentHeadRequester) ? "" : (user?.id ?? "")),
        status: "working",
        role: createRole,
        status_period_start_date: todayInputDate(),
        status_period_end_date: todayInputDate(),
        status_period_dismissal_reason: "",
        status_period_is_blacklist: false,
        status_period_comment: "",
        phone: "",
        email: "",
        personal_email: "",
        instagram: "",
        telegram_nick: "",
        study_place: "",
        study_specialty: "",
        study_course: "",
        study_completed: false,
        study_completion_year: "",
        card_number: "",
        close_contact_1_relation: "",
        close_contact_1_full_name: "",
        close_contact_1_phone: "",
        close_contact_2_relation: "",
        close_contact_2_full_name: "",
        close_contact_2_phone: "",
        company_name: "",
        employment_type: "",
        city: "",
        job_title: "",
        internship_in_company: false,
        front_office_training: false,
        front_office_training_date: "",
        taxipro_id: "",
        has_proxy: false,
        proxy_card_number: "",
        proxy_status: "",
        has_driver_license: false,
        sip_number: "",
        use_schedule_status_period: false,
        });
        setModalError("");
        setCreatedCredentials(null);
        setActiveTab("data");
        setAvatarPreviewUrl("");
        setAvatarUploadFile(null);
        setAvatarOriginalFile(null);
        setAvatarRemoveRequested(false);
        setAvatarError("");
        setIsAvatarProcessing(false);
        if (avatarInputRef.current) avatarInputRef.current.value = '';
        setTimeout(() => nameRef.current?.focus(), 50);
    };

    const handleSave = async () => {
        const isCreateMode = !editedUser?.id;
        const isTrainerUser = isTrainerDraft(editedUser);
        const isOperatorUser = isOperatorDraft(editedUser);
        const canSaveProxyCard = canUseProxyCard(editedUser);

        // Простая локальная валидация
        if (!editedUser || !editedUser.name || editedUser.name.trim().length === 0) {
        setModalError("ФИО обязательно.");
        return;
        }

        if (isCreateMode && isOperatorUser && showOperatorLineFields && !groupMayStayEmpty && !editedUser.group_id) {
        setModalError("Группа обязательна: супервайзер назначается по группе.");
        return;
        }

        if (isOperatorUser && showDirectionField && !directionMayStayEmpty && !editedUser.direction_id) {
        setModalError("Направление обязательно.");
        return;
        }

        if (!editedUser.hire_date) {
        setModalError("Дата найма обязательна.");
        return;
        }

        if (isAvatarProcessing) {
        setModalError("Дождитесь завершения обработки аватара.");
        return;
        }

        if (avatarCropState) {
        setModalError("Завершите обрезку аватара (Применить или Отмена).");
        return;
        }

        const normalizedEmail = String(editedUser?.email || '').trim();
        if (normalizedEmail && !normalizedEmail.includes('@')) {
        setModalError("Введите корректную почту.");
        return;
        }
        const normalizedPersonalEmail = String(editedUser?.personal_email || '').trim();
        if (normalizedPersonalEmail && !normalizedPersonalEmail.includes('@')) {
        setModalError("Введите корректный личный Email.");
        return;
        }

        const normalizedPhone = String(editedUser?.phone || '').trim();
        if (!isValidKzPhone(normalizedPhone)) {
        setModalError(`Номер телефона должен быть в формате ${KZ_PHONE_PLACEHOLDER}`);
        return;
        }
        const normalizedCloseContact1Phone = String(editedUser?.close_contact_1_phone || '').trim();
        if (!isValidKzPhone(normalizedCloseContact1Phone)) {
        setModalError(`Телефон близкого контакта 1 должен быть в формате ${KZ_PHONE_PLACEHOLDER}`);
        return;
        }
        const normalizedCloseContact2Phone = String(editedUser?.close_contact_2_phone || '').trim();
        if (!isValidKzPhone(normalizedCloseContact2Phone)) {
        setModalError(`Телефон близкого контакта 2 должен быть в формате ${KZ_PHONE_PLACEHOLDER}`);
        return;
        }
        // Дату обучения требуем только там, где саму отметку показываем: иначе
        // сотрудника фронт-офиса со старым флагом без даты было бы не сохранить.
        if (showFrontOfficeTraining && editedUser?.front_office_training && !toDateInputValue(editedUser?.front_office_training_date)) {
        setModalError("Если сотрудник был на обучении во фронт офисе, укажите дату.");
        return;
        }
        const studyCompletionYearRaw = String(editedUser?.study_completion_year || '').trim();
        let studyCompletionYear = null;
        if (studyCompletionYearRaw) {
            if (!/^\d{4}$/.test(studyCompletionYearRaw)) {
                setModalError("Год завершения учебы должен состоять из 4 цифр.");
                return;
            }
            const parsedStudyCompletionYear = Number(studyCompletionYearRaw);
            if (!Number.isInteger(parsedStudyCompletionYear) || parsedStudyCompletionYear < 1900 || parsedStudyCompletionYear > 2100) {
                setModalError("Год завершения учебы должен быть в диапазоне 1900-2100.");
                return;
            }
            studyCompletionYear = parsedStudyCompletionYear;
        }

        if (usesScheduleStatusPeriodForm(editedUser?.status) && editedUser?.use_schedule_status_period) {
        const startDate = String(editedUser?.status_period_start_date || "").trim();
        const endDate = String(editedUser?.status_period_end_date || "").trim();
        const isBlacklistDismissal = isDismissalLikeStatus(editedUser?.status) && !!editedUser?.status_period_is_blacklist;
        if (!startDate) {
            setModalError("Для статусного периода укажите дату начала.");
            return;
        }
        if (!isDismissalLikeStatus(editedUser?.status) && !endDate) {
            setModalError("Для статусного периода укажите дату окончания.");
            return;
        }
        if (isBlacklistDismissal && endDate) {
            setModalError("Для ЧС-увольнения дата окончания не используется.");
            return;
        }
        if (isDismissalLikeStatus(editedUser?.status)) {
            if (!String(editedUser?.status_period_dismissal_reason || "").trim()) {
                setModalError("Для увольнения укажите причину.");
                return;
            }
            if (!String(editedUser?.status_period_comment || "").trim()) {
                setModalError("Для увольнения комментарий обязателен.");
                return;
            }
        }
        }

        setModalError("");
        setIsLoading(true);

        try {
        const normalizedUserDraft = {
            ...editedUser,
            phone: String(editedUser?.phone || '').trim(),
            email: normalizedEmail,
            personal_email: normalizedPersonalEmail,
            instagram: String(editedUser?.instagram || '').trim(),
            telegram_nick: String(editedUser?.telegram_nick || '').trim(),
            study_place: String(editedUser?.study_place || '').trim(),
            study_specialty: String(editedUser?.study_place || '').trim()
                ? String(editedUser?.study_specialty || '').trim()
                : '',
            study_course: String(editedUser?.study_course || '').trim(),
            study_completed: !!editedUser?.study_completed,
            study_completion_year: studyCompletionYear,
            card_number: String(editedUser?.card_number || '').trim(),
            close_contact_1_relation: String(editedUser?.close_contact_1_relation || '').trim(),
            close_contact_1_full_name: String(editedUser?.close_contact_1_full_name || '').trim(),
            close_contact_1_phone: String(editedUser?.close_contact_1_phone || '').trim(),
            close_contact_2_relation: String(editedUser?.close_contact_2_relation || '').trim(),
            close_contact_2_full_name: String(editedUser?.close_contact_2_full_name || '').trim(),
            close_contact_2_phone: String(editedUser?.close_contact_2_phone || '').trim(),
            company_name: String(editedUser?.company_name || '').trim(),
            employment_type: ['gph', 'of', 'smz'].includes(String(editedUser?.employment_type || '').trim().toLowerCase())
                ? String(editedUser?.employment_type || '').trim().toLowerCase()
                : '',
            city: String(editedUser?.city || '').trim(),
            job_title: String(editedUser?.job_title || '').trim(),
            internship_in_company: !!editedUser?.internship_in_company,
            front_office_training: !!editedUser?.front_office_training,
            front_office_training_date: !!editedUser?.front_office_training
                ? String(editedUser?.front_office_training_date || '').trim()
                : '',
            taxipro_id: String(editedUser?.taxipro_id || '').trim(),
            has_proxy: canSaveProxyCard ? !!editedUser?.has_proxy : false,
            proxy_card_number: canSaveProxyCard && !!editedUser?.has_proxy ? String(editedUser?.proxy_card_number || '').trim() : '',
            proxy_status: normalizeProxyStatus(editedUser?.proxy_status),
            has_driver_license: !!editedUser?.has_driver_license,
            sip_number: isOperatorUser ? String(editedUser?.sip_number || '').trim() : ''
        };
        const normalizedUser = isTrainerUser
            ? { ...normalizedUserDraft, supervisor_id: null, direction_id: null, sip_number: '' }
            : normalizedUserDraft;
        const result = await onSave({
            ...normalizedUser,
            avatar_file: avatarUploadFile || null,
            avatar_original_file: avatarUploadFile ? (avatarOriginalFile || null) : null,
            avatar_remove: !!avatarRemoveRequested
        }); // ожидаем, что onSave возвращает результат от бэка при создании

        // Если мы в режиме создания (нет id у редактируемого пользователя) — не закрываем модалку,
        // а показываем логин/пароль, если бэк их вернул
        if (!editedUser.id) {
            // Попытки найти креды в разных форматах ответа
            const login =
            result?.login ?? result?.data?.login ?? result?.credentials?.login ?? null;
            const password =
            result?.password ?? result?.data?.password ?? result?.credentials?.password ?? null;

            if (login || password) {
            setActiveTab("account");
            setCreatedCredentials({ login: login || "-", password: password || "-", fromTrainee: !!editedUser.trainee_user_id });
            } else {
            // Если бэк не вернул креды — просто закрываем модалку / или можно показать сообщение
            // Здесь оставим сообщение и позволим админу закрыть вручную
            setModalError("Пользователь создан, но бэк не вернул логин/пароль.");
            // Можно вызвать fetchUsers по внешнему коду; предполагается, что onSave делает это.
            }
        } else {
            // режим редактирования — закрываем модалку после успешного onSave
            closeAvatarCropEditor();
            onClose();
        }
        } catch (error) {
        console.error("Error saving user:", error);
        const serverMsg =
            error?.response?.data?.error || error?.message || "Не удалось сохранить пользователя. Попробуйте ещё раз.";
        setModalError(serverMsg);
        } finally {
        setIsLoading(false);
        }
    };

    if (!isOpen) return null;

    const isCreateMode = !editedUser?.id;
    // Стажёр, выбранный в окне «Добавить оператора» (TraineePicker): учётка та же, поэтому логин и пароль прежние.
    const isTraineeSetup = isCreateMode && !!editedUser?.trainee_user_id;
    // «Наименование специальности» показываем только при заполненном месте
    // учёбы: без места учёбы спрашивать специальность не о чем (задача #279).
    const hasStudyPlace = String(editedUser?.study_place || '').trim().length > 0;
    const tabs = [
        { id: "general", label: "Общее" },
        { id: "data", label: "Данные" },
        { id: "contacts", label: "Контакты" },
        { id: "corporate", label: "Корпоративное" },
        {
            id: "account",
            label: <FaIcon className="fa-solid fa-lock" aria-hidden="true" />,
            title: "Аккаунт"
        }
    ];
    const avatarInitial = String(editedUser?.name || 'U').charAt(0).toUpperCase();
    const avatarDisabled = fieldsLocked || isAvatarProcessing || !!avatarCropState;
    const avatarCropViewStyle = React.useMemo(() => {
        if (!avatarCropState) return null;
        const { minSide } = getAvatarCropMetrics(
            avatarCropState.sourceWidth,
            avatarCropState.sourceHeight,
            avatarCropState.zoom
        );
        const displayScale = (AVATAR_CROP_PREVIEW_SIZE * avatarCropState.zoom) / minSide;
        const width = avatarCropState.sourceWidth * displayScale;
        const height = avatarCropState.sourceHeight * displayScale;
        const left = (AVATAR_CROP_PREVIEW_SIZE / 2) - (avatarCropState.centerX * displayScale);
        const top = (AVATAR_CROP_PREVIEW_SIZE / 2) - (avatarCropState.centerY * displayScale);
        return {
            width: `${width}px`,
            height: `${height}px`,
            left: `${left}px`,
            top: `${top}px`
        };
    }, [avatarCropState]);
    const renderAvatarEditor = () => (
        <div className="rounded-xl border border-slate-200 bg-slate-50 p-3">
            <div className="flex items-center gap-3">
                <div className="h-16 w-16 overflow-hidden rounded-full border border-slate-200 bg-gradient-to-br from-blue-500 to-blue-700">
                    {avatarPreviewUrl ? (
                        <img
                            src={avatarPreviewUrl}
                            alt="Avatar preview"
                            className="h-full w-full object-cover"
                        />
                    ) : (
                        <div className="flex h-full w-full items-center justify-center text-xl font-bold text-white">
                            {avatarInitial}
                        </div>
                    )}
                </div>
                <div className="min-w-0 flex-1">
                    <div className="text-sm font-medium text-slate-800">Аватар</div>
                    <div className="text-xs text-slate-500">
                        JPEG/PNG/WebP. Квадратная обрезка + зум, затем авто-сжатие до ~40 KB (128x128).
                    </div>
                    <div className="mt-2 flex flex-wrap gap-2">
                        <label className={`inline-flex cursor-pointer items-center rounded-md px-3 py-1.5 text-xs font-medium ${avatarDisabled ? 'bg-slate-300 text-slate-600 cursor-not-allowed' : 'bg-blue-600 text-white hover:bg-blue-700'}`}>
                            <input
                                ref={avatarInputRef}
                                type="file"
                                accept="image/png,image/jpeg,image/webp,image/gif"
                                className="hidden"
                                onChange={handleAvatarSelect}
                                disabled={avatarDisabled}
                            />
                            {isAvatarProcessing ? 'Обработка...' : (avatarPreviewUrl ? 'Заменить' : 'Загрузить')}
                        </label>
                        {avatarPreviewUrl && (
                            <button
                                type="button"
                                onClick={handleAvatarRemove}
                                className="inline-flex items-center rounded-md bg-white px-3 py-1.5 text-xs font-medium text-red-600 border border-red-200 hover:bg-red-50"
                                disabled={avatarDisabled}
                            >
                                Удалить
                            </button>
                        )}
                    </div>
                </div>
            </div>
            {avatarUploadFile && (
                <div className="mt-2 text-xs text-emerald-700">
                    Подготовлен файл: {(avatarUploadFile.size / 1024).toFixed(0)} KB (WebP).
                </div>
            )}
            {avatarRemoveRequested && !avatarUploadFile && (
                <div className="mt-2 text-xs text-amber-700">
                    Аватар будет удалён после сохранения.
                </div>
            )}
            {avatarError && (
                <div className="mt-2 text-xs text-red-600">{avatarError}</div>
            )}
        </div>
    );

    /* «Отмена» и «Сохранить» на странице сотрудника — в её липкой шапке, на
       месте «Изменить», как в «Контактах» iOS: к ним не нужно листать форму. */
    const placeDesktopActions = (node) => (
        embedded && actionsPortalNode ? createPortal(node, actionsPortalNode) : node
    );

    /* embedded — форма страницей внутри страницы сотрудника (EmployeeCardPage):
       без своего фона, рамки окна и шапки — шапку «‹ Имя» держит страница, а
       «Отмена» и сохранение возвращают на неё же. Никакого окна поверх. */
    return (
        <>
        {/* Backdrop */}
        {!embedded && (
        <div
            className="otp-modal-dim fixed inset-0 z-40 bg-black/40 backdrop-blur-sm transition-opacity duration-300"
            onClick={() => {
            setModalError("");
            setCreatedCredentials(null);
            closeAvatarCropEditor();
            onClose();
            }}
            aria-hidden="true"
        />
        )}

        {/* Modal container (catch Escape) */}
        <div
            className={embedded ? 'uem-embedded' : 'otp-modal-root fixed inset-0 z-50 flex items-center justify-center p-4'}
            tabIndex={embedded ? undefined : -1}
            onKeyDown={(e) => {
            if (!embedded && e.key === "Escape") {
                    setModalError("");
                    setCreatedCredentials(null);
                    closeAvatarCropEditor();
                    onClose();
                    }
            }}
        >
            <div
            role={embedded ? undefined : 'dialog'}
            aria-modal={embedded ? undefined : 'true'}
            aria-labelledby={embedded ? undefined : 'edit-user-title'}
            className={embedded ? 'uem-embedded-card' : 'otp-modal-card pointer-events-auto w-full max-w-lg bg-white/95 rounded-2xl shadow-2xl overflow-hidden transform transition-all duration-300 animate-scale-in'}
            onClick={(e) => e.stopPropagation()}
            >
            <div className={embedded ? 'uem-embedded-body' : 'px-6 py-5 max-h-[88vh] overflow-y-auto'}>
                {/* Header */}
                {embedded ? null : isMobileShell ? (
                /* Телефон: шапка экрана — стрелка слева и заголовок по центру,
                   как у остальных экранов портала. Карандаш и крестик справа —
                   приметы окна посреди стола; уход с экрана делают стрелкой. */
                <div className="uem-bar">
                    <button
                    type="button"
                    className="otp-modal-back uem-back"
                    onClick={() => {
                    setModalError("");
                    setCreatedCredentials(null);
                    closeAvatarCropEditor();
                    onClose();
                    }}
                    aria-label="Назад"
                    >
                    <svg width="17" height="17" viewBox="0 0 16 16" fill="none" aria-hidden="true"><path d="M10 2.5L4.5 8l5.5 5.5" stroke="currentColor" strokeWidth="1.9" strokeLinecap="round" strokeLinejoin="round" /></svg>
                    </button>
                    <div className="uem-heading">
                    <h2 id="edit-user-title" className="uem-title">{isTraineeSetup ? "Оформить стажёра" : isCreateMode ? "Новый сотрудник" : "Изменить данные"}</h2>
                    {editedUser?.name && (!isCreateMode || isTraineeSetup) && <div className="uem-sub">{editedUser.name}</div>}
                    </div>
                </div>
                ) : (
                <div className="flex items-start justify-between gap-4">
                <div className="flex flex-col gap-0.5">
                    <h2 id="edit-user-title" className="text-2xl font-bold text-gray-800 flex items-center gap-2">
                    {isCreateMode ?  <FaIcon className="fas fa-user-edit text-blue-600"></FaIcon> : <FaIcon className="fas fa-pen text-blue-600"></FaIcon>}
                    {isTraineeSetup ? "Оформить стажёра" : isCreateMode ? "Добавить сотрудника" : "Редактировать сотрудника"}
                    </h2>
                    {editedUser?.name && (!isCreateMode || isTraineeSetup) && (
                    <div className="mt-1 text-lg font-semibold text-blue-700 pl-9">{editedUser.name}</div>
                    )}
                </div>

                <button
                    type="button"
                    onClick={() => {
                    setModalError("");
                    setCreatedCredentials(null);
                    closeAvatarCropEditor();
                    onClose();
                    }}
                    aria-label="Закрыть"
                    className="rounded-md p-2 text-gray-600 hover:bg-gray-100 transition"
                >
                    <FaIcon className="fas fa-times text-lg" />
                </button>
                </div>
                )}

                <div className="mt-4 space-y-6">
                {!createdCredentials && !embedded && (
                    <div className="grid grid-cols-5 gap-2 rounded-xl bg-gray-100 p-1">
                    {tabs.map((tab) => (
                        <button
                        key={tab.id}
                        type="button"
                        onClick={() => setActiveTab(tab.id)}
                        className={`px-3 py-2 rounded-lg text-sm font-medium transition ${
                            activeTab === tab.id
                            ? "bg-white text-blue-700 shadow-sm"
                            : "text-gray-600 hover:text-gray-900"
                        }`}
                        aria-pressed={activeTab === tab.id}
                        aria-label={tab.title || (typeof tab.label === 'string' ? tab.label : undefined)}
                        title={tab.title || undefined}
                        >
                        {tab.label}
                        </button>
                    ))}
                    </div>
                )}
                <UemFieldsFrame
                    embedded={embedded}
                    head={!createdCredentials && embedded && (
                        <div className="uem-seg" role="tablist" aria-label="Раздел формы">
                            {tabs.map((tab) => (
                                <button
                                    key={tab.id}
                                    type="button"
                                    role="tab"
                                    aria-selected={activeTab === tab.id}
                                    className={`uem-seg-btn${activeTab === tab.id ? ' is-on' : ''}`}
                                    onClick={() => setActiveTab(tab.id)}
                                >
                                    {tab.title || tab.label}
                                </button>
                            ))}
                        </div>
                    )}
                >
                {isCreateMode &&(
                <>
                {activeTab === "data" && (
                    <>
                    {renderAvatarEditor()}
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">ФИО</label>
                        <input
                        ref={nameRef}
                        type="text"
                        value={editedUser?.name || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, name: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>

                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Пол</label>
                        <CustomSelect
                        value={editedUser?.gender || ""}
                        onChange={(v) => setEditedUser({ ...editedUser, gender: v })}
                        disabled={fieldsLocked}
                        placeholder="Не указан"
                        options={[
                            { value: "", label: "Не указан" },
                            { value: "male", label: "Мужской" },
                            { value: "female", label: "Женский" },
                        ]}
                        />
                    </div>

                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Дата рождения</label>
                        <input
                        type="date"
                        value={toDateInputValue(editedUser?.birth_date)}
                        max={todayInputDate()}
                        onChange={(e) => setEditedUser({ ...editedUser, birth_date: e.target.value || null })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>

                    {/* «Прием» (ТЗ HR «iCore 4», п. 2): данные для документов вводит тот, кто заводит
                        учётку, — по ним кадровик соберёт договор, анкету и остальные документы. Сервер
                        проверит ИИН по дате рождения и полу до создания учётки; после создания эти
                        данные видит только отдел кадров (раздел «Прием»). */}
                    {hrFeatures && (
                    <div className="space-y-3 rounded-xl border border-blue-100 bg-blue-50/40 p-3" data-hr-intake>
                        <div className="flex items-center gap-1.5">
                            <span className="text-sm font-semibold text-gray-800">Документы для приема</span>
                            <InfoHint text="По этим данным кадровик соберёт договор, анкету и другие документы приема. После создания учётки их видит только отдел кадров — в разделе «Прием». Не знаете — оставьте пустым, кадровик внесёт сам." />
                        </div>
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">ИИН</label>
                            <input type="text" inputMode="numeric" maxLength={14} placeholder="12 цифр"
                                value={intake.iin || ""} onChange={(e) => setIntake('iin', e.target.value)}
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900" disabled={fieldsLocked} />
                        </div>
                        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Документ</label>
                                <CustomSelect value={intake.doc_type || "id_card"} onChange={(v) => setIntake('doc_type', v)}
                                    disabled={fieldsLocked} ariaLabel="Вид документа"
                                    options={[{ value: "id_card", label: "Удостоверение" }, { value: "passport", label: "Паспорт" }]} />
                            </div>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Номер документа</label>
                                <input type="text" value={intake.doc_number || ""} onChange={(e) => setIntake('doc_number', e.target.value)}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900" disabled={fieldsLocked} />
                            </div>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Кем выдан</label>
                                <input type="text" placeholder="МВД РК" value={intake.doc_issuer || ""}
                                    onChange={(e) => setIntake('doc_issuer', e.target.value)}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900" disabled={fieldsLocked} />
                            </div>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Дата выдачи</label>
                                <input type="date" max={todayInputDate()} value={intake.doc_issued_on || ""}
                                    onChange={(e) => setIntake('doc_issued_on', e.target.value)}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900" disabled={fieldsLocked} />
                            </div>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Гражданство</label>
                                <input type="text" placeholder="Казахстан" value={intake.citizenship || ""}
                                    onChange={(e) => setIntake('citizenship', e.target.value)}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900" disabled={fieldsLocked} />
                            </div>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Место рождения</label>
                                <input type="text" value={intake.birth_place || ""}
                                    onChange={(e) => setIntake('birth_place', e.target.value)}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900" disabled={fieldsLocked} />
                            </div>
                        </div>
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Адрес регистрации</label>
                            <input type="text" placeholder="Город, улица, дом, квартира" value={intake.registration_address || ""}
                                onChange={(e) => setIntake('registration_address', e.target.value)}
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900" disabled={fieldsLocked} />
                        </div>
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Фактический адрес</label>
                            <input type="text" placeholder="Если отличается от адреса регистрации" value={intake.actual_address || ""}
                                onChange={(e) => setIntake('actual_address', e.target.value)}
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900" disabled={fieldsLocked} />
                        </div>
                    </div>
                    )}

                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Место учебы</label>
                        <input
                        type="text"
                        value={editedUser?.study_place || ""}
                        onChange={(e) => setEditedUser({
                            ...editedUser,
                            study_place: e.target.value,
                            // Стёрли место учёбы — специальность уходит вместе с ним
                            study_specialty: e.target.value.trim() ? (editedUser?.study_specialty || "") : ""
                        })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>

                    {hasStudyPlace && (
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Наименование специальности</label>
                        <input
                        type="text"
                        value={editedUser?.study_specialty || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, study_specialty: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>
                    )}

                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Курс</label>
                        <input
                        type="text"
                        value={editedUser?.study_course || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, study_course: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>

                    <div>
                        <label className="inline-flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                        <input
                            type="checkbox"
                            checked={!!editedUser?.study_completed}
                            onChange={(e) => setEditedUser({ ...editedUser, study_completed: e.target.checked })}
                            className="rounded border-gray-300"
                            disabled={fieldsLocked}
                        />
                        <span>Завершил учебу</span>
                        </label>
                    </div>

                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Год завершения/план</label>
                        <input
                        type="number"
                        min="1900"
                        max="2100"
                        step="1"
                        value={editedUser?.study_completion_year ?? ""}
                        onChange={(e) => setEditedUser({ ...editedUser, study_completion_year: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>

                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Номер карты</label>
                        <input
                        type="text"
                        value={editedUser?.card_number || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, card_number: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>
                    </>
                )}

                {activeTab === "contacts" && (
                    <>
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Номер телефона</label>
                        <input
                        type="text"
                        value={editedUser?.phone || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, phone: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        placeholder={KZ_PHONE_PLACEHOLDER}
                        maxLength={12}
                        inputMode="tel"
                        />
                    </div>

                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Почта</label>
                        <input
                        type="email"
                        value={editedUser?.email || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, email: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>

                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Личный Email</label>
                        <input
                        type="email"
                        value={editedUser?.personal_email || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, personal_email: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>

                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Инстаграм</label>
                        <input
                        type="text"
                        value={editedUser?.instagram || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, instagram: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>

                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Ник Telegram</label>
                        <input
                        type="text"
                        value={editedUser?.telegram_nick || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, telegram_nick: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        placeholder="@username"
                        />
                    </div>

                    <details className="rounded-lg border border-slate-200 bg-slate-50 p-3" open>
                        <summary className="cursor-pointer text-sm font-medium text-slate-700">Близкий контакт 1</summary>
                        <div className="mt-3 space-y-3">
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Кем приходится</label>
                                <input
                                type="text"
                                value={editedUser?.close_contact_1_relation || ""}
                                onChange={(e) => setEditedUser({ ...editedUser, close_contact_1_relation: e.target.value })}
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                disabled={fieldsLocked}
                                />
                            </div>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">ФИО</label>
                                <input
                                type="text"
                                value={editedUser?.close_contact_1_full_name || ""}
                                onChange={(e) => setEditedUser({ ...editedUser, close_contact_1_full_name: e.target.value })}
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                disabled={fieldsLocked}
                                />
                            </div>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Номер</label>
                                <input
                                type="text"
                                value={editedUser?.close_contact_1_phone || ""}
                                onChange={(e) => setEditedUser({ ...editedUser, close_contact_1_phone: e.target.value })}
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                disabled={fieldsLocked}
                                placeholder={KZ_PHONE_PLACEHOLDER}
                                maxLength={12}
                                inputMode="tel"
                                />
                            </div>
                        </div>
                    </details>

                    <details className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                        <summary className="cursor-pointer text-sm font-medium text-slate-700">Близкий контакт 2</summary>
                        <div className="mt-3 space-y-3">
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Кем приходится</label>
                                <input
                                type="text"
                                value={editedUser?.close_contact_2_relation || ""}
                                onChange={(e) => setEditedUser({ ...editedUser, close_contact_2_relation: e.target.value })}
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                disabled={fieldsLocked}
                                />
                            </div>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">ФИО</label>
                                <input
                                type="text"
                                value={editedUser?.close_contact_2_full_name || ""}
                                onChange={(e) => setEditedUser({ ...editedUser, close_contact_2_full_name: e.target.value })}
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                disabled={fieldsLocked}
                                />
                            </div>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Номер</label>
                                <input
                                type="text"
                                value={editedUser?.close_contact_2_phone || ""}
                                onChange={(e) => setEditedUser({ ...editedUser, close_contact_2_phone: e.target.value })}
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                disabled={fieldsLocked}
                                placeholder={KZ_PHONE_PLACEHOLDER}
                                maxLength={12}
                                inputMode="tel"
                                />
                            </div>
                        </div>
                    </details>
                    </>
                )}

                {activeTab === "corporate" && (
                    <>
                    <div>
                    <label className="block text-sm font-medium text-gray-700 mb-1">Дата найма</label>
                    <input
                        type="date"
                        value={toDateInputValue(editedUser?.hire_date)}
                        onChange={(e) => setEditedUser({ ...editedUser, hire_date: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                    />
                    </div>

                    {showEmployeeJobTitle && (
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Должность</label>
                        <input
                        type="text"
                        value={editedUser?.job_title || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, job_title: e.target.value })}
                        placeholder={employeeJobTitlePlaceholder}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>
                    )}

                    {showEmployeeCity && (
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Город</label>
                        <CustomSelect
                        value={editedUser?.city || ""}
                        onChange={(v) => setEditedUser({ ...editedUser, city: v })}
                        disabled={fieldsLocked}
                        placeholder="Не указано"
                        searchable
                        searchPlaceholder="Поиск по городам…"
                        ariaLabel="Город"
                        options={cityOptions}
                        />
                    </div>
                    )}

                    {/* ТЗ «Прием», п. 2–3: вид оформления и компанию выбирает кадровик в «Приеме» — из
                        справочника компаний, а не текстом (в картах было 18 написаний ~10 фирм). Здесь —
                        только что будет по умолчанию. В уже заведённой карточке поля остаются как были. */}
                    {hrFeatures ? (
                    <div className="rounded-xl bg-gray-50 px-3 py-2.5 text-sm leading-relaxed text-gray-600" data-hr-hiring-note>
                        <div className="font-medium text-gray-800">Вид оформления и компания</div>
                        {createHiringText
                            ? <div>Выберет кадровик в разделе «Прием». По умолчанию{createHiring.for ? ` для ${createHiring.for}` : ''}: {createHiringText}.</div>
                            : <div>Выберет кадровик в разделе «Прием». Правила по умолчанию — в «Кадры» → «Настройки».</div>}
                    </div>
                    ) : (
                    <>
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Наименование ТОО/ИП</label>
                        <input
                        type="text"
                        value={editedUser?.company_name || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, company_name: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>

                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Оформлен как</label>
                        <CustomSelect
                        value={editedUser?.employment_type || ""}
                        onChange={(v) => setEditedUser({ ...editedUser, employment_type: v })}
                        disabled={fieldsLocked}
                        placeholder="Не указано"
                        options={[
                            { value: "", label: "Не указано" },
                            { value: "gph", label: "ГПХ" },
                            { value: "of", label: "ОФ" },
                            { value: "smz", label: "СМЗ" },
                        ]}
                        />
                    </div>
                    </>
                    )}

                    {showInternshipField && (
                    <div>
                        <label className="inline-flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                        <input
                            type="checkbox"
                            checked={!!editedUser?.internship_in_company}
                            onChange={(e) => setEditedUser({ ...editedUser, internship_in_company: e.target.checked })}
                            className="rounded border-gray-300"
                            disabled={fieldsLocked}
                        />
                        <span>Проходил практику в компании</span>
                        </label>
                    </div>
                    )}

                    {showFrontOfficeTraining && (
                    <>
                    <div>
                        <label className="inline-flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                        <input
                            type="checkbox"
                            checked={!!editedUser?.front_office_training}
                            onChange={(e) => setEditedUser({
                                ...editedUser,
                                front_office_training: e.target.checked,
                                front_office_training_date: e.target.checked ? (editedUser?.front_office_training_date || "") : ""
                            })}
                            className="rounded border-gray-300"
                            disabled={fieldsLocked}
                        />
                        <span>Был во фронт офисе на обучении</span>
                        </label>
                    </div>

                    {editedUser?.front_office_training && (
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Когда был на обучении</label>
                        <input
                        type="date"
                        value={toDateInputValue(editedUser?.front_office_training_date)}
                        onChange={(e) => setEditedUser({ ...editedUser, front_office_training_date: e.target.value || "" })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>
                    )}
                    </>
                    )}

                    {showTaxiproIdField && (
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">ID таксипро</label>
                        <input
                        type="text"
                        value={editedUser?.taxipro_id || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, taxipro_id: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>
                    )}
                    </>
                )}

                {activeTab === "general" && (
                    <>
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Статус</label>
                        <CustomSelect
                        value={editedUser?.status || "working"}
                        onChange={(nextStatus) => {
                            const currentStart = editedUser?.status_period_start_date || todayInputDate();
                            setEditedUser({
                                ...editedUser,
                                status: nextStatus,
                                status_period_start_date: currentStart,
                                status_period_end_date: isDismissalLikeStatus(nextStatus) ? "" : (editedUser?.status_period_end_date || currentStart),
                                status_period_is_blacklist: isDismissalLikeStatus(nextStatus) ? !!editedUser?.status_period_is_blacklist : false,
                                use_schedule_status_period: usesScheduleStatusPeriodForm(nextStatus) ? true : editedUser?.use_schedule_status_period
                            });
                        }}
                        disabled={fieldsLocked}
                        // ТЗ HR «iCore 4», п. 5: подписи и пункты — по виду оформления
                        // (ТД: трудовой отпуск, без содержания, больничный; ГПХ и СМЗ:
                        // оплачиваемый отпуск, приостановление договора). Коды прежние.
                        options={statusOptions}
                        />
                    </div>

                    {usesScheduleStatusPeriodForm(editedUser?.status) && (
                    <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 space-y-3">
                        <div className="text-xs text-slate-600">
                            Для этих статусов используется логика планировщика: статус сохраняется как период. Смены за эти дни снимаются, кроме уже отработанных — их часы остаются в учёте.
                        </div>
                        <div className={`grid grid-cols-1 ${shouldShowStatusPeriodEndDate(editedUser) ? 'sm:grid-cols-2' : ''} gap-3`}>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Дата начала</label>
                                <input
                                    type="date"
                                    value={editedUser?.status_period_start_date || ""}
                                    onChange={(e) => setEditedUser({
                                        ...editedUser,
                                        status_period_start_date: e.target.value,
                                        use_schedule_status_period: true,
                                        status_period_end_date: (!isDismissalLikeStatus(editedUser?.status) && (!editedUser?.status_period_end_date || editedUser.status_period_end_date < e.target.value))
                                            ? e.target.value
                                            : editedUser?.status_period_end_date
                                    })}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                    disabled={fieldsLocked}
                                />
                            </div>
                            {shouldShowStatusPeriodEndDate(editedUser) && (
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">
                                    {isDismissalLikeStatus(editedUser?.status) ? 'Дата окончания (необ.)' : 'Дата окончания'}
                                </label>
                                <input
                                    type="date"
                                    value={editedUser?.status_period_end_date || ""}
                                    min={editedUser?.status_period_start_date || ""}
                                    onChange={(e) => setEditedUser({ ...editedUser, status_period_end_date: e.target.value, use_schedule_status_period: true })}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                    disabled={fieldsLocked}
                                />
                            </div>
                            )}
                        </div>
                        {isDismissalLikeStatus(editedUser?.status) && (
                            <>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Причина увольнения</label>
                                <CustomSelect
                                    value={editedUser?.status_period_dismissal_reason || ""}
                                    onChange={(nextReason) => {
                                        setEditedUser((prev) => ({
                                            ...prev,
                                            status_period_dismissal_reason: nextReason,
                                            use_schedule_status_period: true,
                                            status_period_end_date: (!prev?.status_period_is_blacklist && nextReason === DISMISSAL_REASON_WITH_END_DATE)
                                                ? (prev?.status_period_end_date || '')
                                                : ''
                                        }));
                                    }}
                                    disabled={fieldsLocked}
                                    placeholder="Выберите причину"
                                    options={[
                                        { value: "", label: "Выберите причину" },
                                        ...DISMISSAL_REASON_OPTIONS.map((reason) => ({ value: reason, label: reason })),
                                    ]}
                                />
                            </div>
                            <div>
                                <label className="inline-flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                                    <input
                                        type="checkbox"
                                        checked={!!editedUser?.status_period_is_blacklist}
                                        onChange={(e) => setEditedUser((prev) => ({
                                            ...prev,
                                            status_period_is_blacklist: e.target.checked,
                                            use_schedule_status_period: true,
                                            status_period_end_date: e.target.checked ? '' : prev?.status_period_end_date
                                        }))}
                                        className="rounded border-gray-300"
                                        disabled={fieldsLocked}
                                    />
                                    <span>ЧС (без возможности восстановления)</span>
                                </label>
                            </div>
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Комментарий (обязательно)</label>
                                <textarea
                                    value={editedUser?.status_period_comment || ""}
                                    onChange={(e) => setEditedUser({ ...editedUser, status_period_comment: e.target.value, use_schedule_status_period: true })}
                                    rows={3}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                    disabled={fieldsLocked}
                                />
                            </div>
                            <div className="text-xs text-slate-500">
                                Для увольнения обязательны дата начала, причина и комментарий.
                            </div>
                            </>
                        )}
                    </div>
                    )}

                    {(isUnscopedRequester || isDeptScoped) && (
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Отдел</label>
                        <CustomSelect
                        value={editedUser?.department_id || (isDeptScoped ? requesterScopeDeptId : "")}
                        onChange={handleDepartmentChange}
                        disabled={fieldsLocked || (isDeptScoped && !canPickHeadedDepartment)}
                        // Справочник отделов СВ сервер не отдаёт, и имени своего отдела в нём нет: «СЗоВ» там вводил в заблуждение.
                        placeholder={isDeptScoped ? (user?.department_name || "Ваш отдел") : "По умолчанию (СЗоВ)"}
                        options={isDeptScoped
                            ? scopedDepartmentOptions
                            : [
                                { value: "", label: "По умолчанию (СЗоВ)" },
                                ...(departments || []).filter(d => d.is_active !== false).map((dep) => ({ value: dep.id, label: dep.name })),
                            ]
                        }
                        />
                        <p className="mt-1 text-xs text-slate-500">
                            {isDeptScoped && !canPickHeadedDepartment ? 'Сотрудник создаётся в вашем отделе.' : 'Отдел определяет доступные сотруднику разделы.'}
                        </p>
                    </div>
                    )}

                    {isOperatorDraft(editedUser) && showOperatorLineFields && (
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Группа</label>
                        <CustomSelect
                        value={editedUser?.group_id || ""}
                        onChange={handleGroupChange}
                        disabled={fieldsLocked}
                        placeholder={emptyGroupLabel}
                        options={[
                            { value: "", label: emptyGroupLabel },
                            ...groupsForSelectedDept(effectiveDeptId).map((g) => ({
                                value: g.id,
                                label: (g.supervisors || []).length
                                    ? `${g.name} — СВ: ${(g.supervisors || []).map(s => s?.name).filter(Boolean).join(', ')}`
                                    : g.name,
                            })),
                        ]}
                        />
                        <p className="mt-1 text-xs text-slate-500">
                            {editedUser?.group_id
                                ? (selectedGroupSupervisorName
                                    ? `Супервайзер назначится автоматически: ${selectedGroupSupervisorName}`
                                    : 'У группы сейчас нет супервайзера — он проставится, когда его назначат группе.')
                                : (groupMayStayEmpty
                                    ? 'Группу можно не выбирать.'
                                    : 'Оператор зачисляется в группу, супервайзер наследуется от группы.')}
                        </p>
                    </div>
                    )}

                    {(!isPureSupervisorRequester || isOperatorDraft(editedUser)) && (
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Ставка</label>
                        <CustomSelect
                        value={editedUser?.rate ?? 1.0}
                        onChange={(v) => setEditedUser({ ...editedUser, rate: Number(v) })}
                        disabled={fieldsLocked || isSupervisorRateLocked}
                        options={[
                            { value: 1.0, label: "1.00" },
                            { value: 0.75, label: "0.75" },
                            { value: 0.5, label: "0.50" },
                        ]}
                        />
                        {isSupervisorRateLocked && (
                        <p className="mt-1 text-xs text-slate-500">
                            Для супервайзеров изменение ставки доступно только 1-го числа месяца.
                        </p>
                        )}
                    </div>
                    )}

                    {isOperatorDraft(editedUser) && showDirectionField && (
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Направление</label>
                        <CustomSelect
                        value={editedUser?.direction_id || ""}
                        onChange={(v) => setEditedUser({ ...editedUser, direction_id: v, direction_picked_by_hand: true })}
                        disabled={fieldsLocked}
                        placeholder={emptyDirectionLabel}
                        options={[
                            { value: "", label: emptyDirectionLabel },
                            ...directionsForSelectedDept(effectiveDeptId).map((dir) => ({ value: dir.id, label: dir.name })),
                        ]}
                        />
                    </div>
                    )}

                    {canUseProxyCard(editedUser) && (
                    <>
                    <div>
                        <label className="inline-flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                        <input
                            type="checkbox"
                            checked={!!editedUser?.has_proxy}
                            onChange={(e) => setEditedUser({ ...editedUser, has_proxy: e.target.checked })}
                            className="rounded border-gray-300"
                            disabled={fieldsLocked}
                        />
                        <span>Наличие прокси</span>
                        </label>
                    </div>
                    {editedUser?.has_proxy && (
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Номер прокси карты</label>
                        <input
                        type="text"
                        value={editedUser?.proxy_card_number || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, proxy_card_number: e.target.value })}
                        placeholder="Можно указать не полностью"
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>
                    )}
                    </>
                    )}
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">Статус прокси</label>
                        <CustomSelect
                        value={normalizeProxyStatus(editedUser?.proxy_status)}
                        onChange={(v) => setEditedUser({ ...editedUser, proxy_status: v })}
                        disabled={fieldsLocked}
                        placeholder="Не указан"
                        options={[
                            { value: "", label: "Не указан" },
                            ...PROXY_STATUS_OPTIONS.map((option) => ({ value: option.value, label: option.label })),
                        ]}
                        />
                    </div>
                    {isOperatorDraft(editedUser) && (
                    <>
                    <div>
                        <label className="inline-flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                        <input
                            type="checkbox"
                            checked={!!editedUser?.has_driver_license}
                            onChange={(e) => setEditedUser({ ...editedUser, has_driver_license: e.target.checked })}
                            className="rounded border-gray-300"
                            disabled={fieldsLocked}
                        />
                        <span>Наличие водительских прав</span>
                        </label>
                    </div>
                    {showSipField && (
                    <div>
                        <label className="block text-sm font-medium text-gray-700 mb-1">SIP номер</label>
                        <input
                        type="text"
                        value={editedUser?.sip_number || ""}
                        onChange={(e) => setEditedUser({ ...editedUser, sip_number: e.target.value })}
                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                        disabled={fieldsLocked}
                        />
                    </div>
                    )}
                    </>
                    )}
                    </>
                )}

                {activeTab === "account" && !createdCredentials && (
                    <div className="rounded-lg border border-blue-200 bg-blue-50 p-4 text-sm text-blue-900">
                    {isTraineeSetup
                        ? `Аккаунт останется прежним: логин ${editedUser.trainee_login || 'стажёра'}, пароль тот же.`
                        : 'Логин и пароль будут сгенерированы автоматически после создания сотрудника и показаны в этой модалке.'}
                    </div>
                )}
                </>
                )}
                

                {/* --- Режим редактирования: показываем остальные поля как раньше --- */}
                {!isCreateMode && (
                    <>
                    {activeTab === "data" && (
                        <UemSection embedded={embedded} id="data" title="Данные">
                        {renderAvatarEditor()}
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">ФИО</label>
                            <input
                            ref={nameRef}
                            type="text"
                            value={editedUser?.name || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, name: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Пол</label>
                            <select
                            value={editedUser?.gender || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, gender: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            >
                            <option value="">Не указан</option>
                            <option value="male">Мужской</option>
                            <option value="female">Женский</option>
                            </select>
                        </div>

                        <div>
                            <label htmlFor="birthDate" className="block text-sm font-medium text-gray-700 mb-1">
                            Дата рождения
                            </label>
                            <div className="flex items-center gap-2">
                            <input
                                type="date"
                                id="birthDate"
                                value={toDateInputValue(editedUser?.birth_date)}
                                max={todayInputDate()}
                                onChange={(e) => setEditedUser({ ...editedUser, birth_date: e.target.value || null })}
                                className="px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                disabled={fieldsLocked}
                            />
                            {editedUser?.birth_date && (
                                <span className="text-gray-600 text-xs whitespace-nowrap">
                                Текущая: {toDateInputValue(editedUser.birth_date)}
                                </span>
                            )}
                            </div>
                        </div>

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Место учебы</label>
                            <input
                            type="text"
                            value={editedUser?.study_place || ""}
                            onChange={(e) => setEditedUser({
                                ...editedUser,
                                study_place: e.target.value,
                                // Стёрли место учёбы — специальность уходит вместе с ним
                                study_specialty: e.target.value.trim() ? (editedUser?.study_specialty || "") : ""
                            })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>

                        {hasStudyPlace && (
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Наименование специальности</label>
                            <input
                            type="text"
                            value={editedUser?.study_specialty || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, study_specialty: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>
                        )}

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Курс</label>
                            <input
                            type="text"
                            value={editedUser?.study_course || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, study_course: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>

                        <div>
                            <label className="inline-flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                            <input
                                type="checkbox"
                                checked={!!editedUser?.study_completed}
                                onChange={(e) => setEditedUser({ ...editedUser, study_completed: e.target.checked })}
                                className="rounded border-gray-300"
                                disabled={fieldsLocked}
                            />
                            <span>Завершил учебу</span>
                            </label>
                        </div>

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Год завершения/план</label>
                            <input
                            type="number"
                            min="1900"
                            max="2100"
                            step="1"
                            value={editedUser?.study_completion_year ?? ""}
                            onChange={(e) => setEditedUser({ ...editedUser, study_completion_year: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Номер карты</label>
                            <input
                            type="text"
                            value={editedUser?.card_number || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, card_number: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>
                        </UemSection>
                    )}

                    {activeTab === "contacts" && (
                        <UemSection embedded={embedded} id="contacts" title="Контакты">
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Номер телефона</label>
                            <input
                            type="text"
                            value={editedUser?.phone || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, phone: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            placeholder={KZ_PHONE_PLACEHOLDER}
                            maxLength={12}
                            inputMode="tel"
                            />
                        </div>

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Почта</label>
                            <input
                            type="email"
                            value={editedUser?.email || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, email: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Личный Email</label>
                            <input
                            type="email"
                            value={editedUser?.personal_email || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, personal_email: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Инстаграм</label>
                            <input
                            type="text"
                            value={editedUser?.instagram || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, instagram: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Ник Telegram</label>
                            <input
                            type="text"
                            value={editedUser?.telegram_nick || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, telegram_nick: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            placeholder="@username"
                            />
                        </div>

                        <details className="rounded-lg border border-slate-200 bg-slate-50 p-3" open>
                            <summary className="cursor-pointer text-sm font-medium text-slate-700">Близкий контакт 1</summary>
                            <div className="mt-3 space-y-3">
                                <div>
                                    <label className="block text-sm font-medium text-gray-700 mb-1">Кем приходится</label>
                                    <input
                                    type="text"
                                    value={editedUser?.close_contact_1_relation || ""}
                                    onChange={(e) => setEditedUser({ ...editedUser, close_contact_1_relation: e.target.value })}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                    disabled={fieldsLocked}
                                    />
                                </div>
                                <div>
                                    <label className="block text-sm font-medium text-gray-700 mb-1">ФИО</label>
                                    <input
                                    type="text"
                                    value={editedUser?.close_contact_1_full_name || ""}
                                    onChange={(e) => setEditedUser({ ...editedUser, close_contact_1_full_name: e.target.value })}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                    disabled={fieldsLocked}
                                    />
                                </div>
                                <div>
                                    <label className="block text-sm font-medium text-gray-700 mb-1">Номер</label>
                                    <input
                                    type="text"
                                    value={editedUser?.close_contact_1_phone || ""}
                                    onChange={(e) => setEditedUser({ ...editedUser, close_contact_1_phone: e.target.value })}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                    disabled={fieldsLocked}
                                    placeholder={KZ_PHONE_PLACEHOLDER}
                                    maxLength={12}
                                    inputMode="tel"
                                    />
                                </div>
                            </div>
                        </details>

                        <details className="rounded-lg border border-slate-200 bg-slate-50 p-3">
                            <summary className="cursor-pointer text-sm font-medium text-slate-700">Близкий контакт 2</summary>
                            <div className="mt-3 space-y-3">
                                <div>
                                    <label className="block text-sm font-medium text-gray-700 mb-1">Кем приходится</label>
                                    <input
                                    type="text"
                                    value={editedUser?.close_contact_2_relation || ""}
                                    onChange={(e) => setEditedUser({ ...editedUser, close_contact_2_relation: e.target.value })}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                    disabled={fieldsLocked}
                                    />
                                </div>
                                <div>
                                    <label className="block text-sm font-medium text-gray-700 mb-1">ФИО</label>
                                    <input
                                    type="text"
                                    value={editedUser?.close_contact_2_full_name || ""}
                                    onChange={(e) => setEditedUser({ ...editedUser, close_contact_2_full_name: e.target.value })}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                    disabled={fieldsLocked}
                                    />
                                </div>
                                <div>
                                    <label className="block text-sm font-medium text-gray-700 mb-1">Номер</label>
                                    <input
                                    type="text"
                                    value={editedUser?.close_contact_2_phone || ""}
                                    onChange={(e) => setEditedUser({ ...editedUser, close_contact_2_phone: e.target.value })}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                    disabled={fieldsLocked}
                                    placeholder={KZ_PHONE_PLACEHOLDER}
                                    maxLength={12}
                                    inputMode="tel"
                                    />
                                </div>
                            </div>
                        </details>
                        </UemSection>
                    )}

                    {activeTab === "corporate" && (
                        <UemSection embedded={embedded} id="corporate" title="Корпоративное">
                        <div>
                            <label htmlFor="hireDate" className="block text-sm font-medium text-gray-700 mb-1">
                            Дата найма
                            </label>
                            <div className="flex items-center gap-2">
                            <input
                                type="date"
                                id="hireDate"
                                value={toDateInputValue(editedUser?.hire_date)}
                                onChange={(e) => setEditedUser({ ...editedUser, hire_date: e.target.value || null })}
                                className="px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                disabled={fieldsLocked}
                            />
                            {editedUser?.hire_date && (
                                <span className="text-gray-600 text-xs whitespace-nowrap">
                                Текущая: {toDateInputValue(editedUser.hire_date)}
                                </span>
                            )}
                            </div>
                        </div>

                        {showEmployeeJobTitle && (
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Должность</label>
                            <input
                            type="text"
                            value={editedUser?.job_title || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, job_title: e.target.value })}
                            placeholder={employeeJobTitlePlaceholder}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>
                        )}

                        {showEmployeeCity && (
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Город</label>
                            <CustomSelect
                            value={editedUser?.city || ""}
                            onChange={(v) => setEditedUser({ ...editedUser, city: v })}
                            disabled={fieldsLocked}
                            placeholder="Не указано"
                            searchable
                            searchPlaceholder="Поиск по городам…"
                            ariaLabel="Город"
                            options={cityOptions}
                            />
                        </div>
                        )}

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Наименование ТОО/ИП</label>
                            <input
                            type="text"
                            value={editedUser?.company_name || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, company_name: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Оформлен как</label>
                            <select
                            value={editedUser?.employment_type || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, employment_type: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            >
                            <option value="">Не указано</option>
                            <option value="gph">ГПХ</option>
                            <option value="of">ОФ</option>
                            <option value="smz">СМЗ</option>
                            </select>
                        </div>

                        {showInternshipField && (
                        <div>
                            <label className="inline-flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                            <input
                                type="checkbox"
                                checked={!!editedUser?.internship_in_company}
                                onChange={(e) => setEditedUser({ ...editedUser, internship_in_company: e.target.checked })}
                                className="rounded border-gray-300"
                                disabled={fieldsLocked}
                            />
                            <span>Проходил практику в компании</span>
                            </label>
                        </div>
                        )}

                        {showFrontOfficeTraining && (
                        <>
                        <div>
                            <label className="inline-flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                            <input
                                type="checkbox"
                                checked={!!editedUser?.front_office_training}
                                onChange={(e) => setEditedUser({
                                    ...editedUser,
                                    front_office_training: e.target.checked,
                                    front_office_training_date: e.target.checked ? (editedUser?.front_office_training_date || "") : ""
                                })}
                                className="rounded border-gray-300"
                                disabled={fieldsLocked}
                            />
                            <span>Был во фронт офисе на обучении</span>
                            </label>
                        </div>

                        {editedUser?.front_office_training && (
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Когда был на обучении</label>
                            <input
                            type="date"
                            value={toDateInputValue(editedUser?.front_office_training_date)}
                            onChange={(e) => setEditedUser({ ...editedUser, front_office_training_date: e.target.value || "" })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>
                        )}
                        </>
                        )}

                        {showTaxiproIdField && (
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">ID таксипро</label>
                            <input
                            type="text"
                            value={editedUser?.taxipro_id || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, taxipro_id: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>
                        )}
                        </UemSection>
                    )}

                    {activeTab === "general" && (
                        <UemSection embedded={embedded} id="general" title="Общее">
                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Статус</label>
                            <select
                            value={editedUser?.status || "working"}
                            onChange={(e) => {
                                const nextStatus = e.target.value;
                                const currentStart = editedUser?.status_period_start_date || todayInputDate();
                                setEditedUser({
                                    ...editedUser,
                                    status: nextStatus,
                                    status_period_start_date: currentStart,
                                    status_period_end_date: isDismissalLikeStatus(nextStatus) ? "" : (editedUser?.status_period_end_date || currentStart),
                                    status_period_is_blacklist: isDismissalLikeStatus(nextStatus) ? !!editedUser?.status_period_is_blacklist : false,
                                    use_schedule_status_period: usesScheduleStatusPeriodForm(nextStatus) ? true : editedUser?.use_schedule_status_period
                                });
                            }}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            >
                            {statusOptions.map((option) => (
                                <option key={option.value} value={option.value}>{option.label}</option>
                            ))}
                            </select>
                        </div>

                        {usesScheduleStatusPeriodForm(editedUser?.status) && (
                        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 space-y-3">
                            <div className="text-xs text-slate-600">
                                Статус будет сохранен как период графика (аналогично планировщику). Смены за эти дни снимаются, кроме уже отработанных — их часы остаются в учёте.
                            </div>
                            <div className={`grid grid-cols-1 ${shouldShowStatusPeriodEndDate(editedUser) ? 'sm:grid-cols-2' : ''} gap-3`}>
                                <div>
                                    <label className="block text-sm font-medium text-gray-700 mb-1">Дата начала</label>
                                    <input
                                        type="date"
                                        value={editedUser?.status_period_start_date || ""}
                                        onChange={(e) => setEditedUser({
                                            ...editedUser,
                                            status_period_start_date: e.target.value,
                                            use_schedule_status_period: true,
                                            status_period_end_date: (!isDismissalLikeStatus(editedUser?.status) && (!editedUser?.status_period_end_date || editedUser.status_period_end_date < e.target.value))
                                                ? e.target.value
                                                : editedUser?.status_period_end_date
                                        })}
                                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                        disabled={fieldsLocked}
                                    />
                                </div>
                                {shouldShowStatusPeriodEndDate(editedUser) && (
                                <div>
                                    <label className="block text-sm font-medium text-gray-700 mb-1">
                                        {isDismissalLikeStatus(editedUser?.status) ? 'Дата окончания (необ.)' : 'Дата окончания'}
                                    </label>
                                    <input
                                        type="date"
                                        value={editedUser?.status_period_end_date || ""}
                                        min={editedUser?.status_period_start_date || ""}
                                        onChange={(e) => setEditedUser({ ...editedUser, status_period_end_date: e.target.value, use_schedule_status_period: true })}
                                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                        disabled={fieldsLocked}
                                    />
                                </div>
                                )}
                            </div>
                            {isDismissalLikeStatus(editedUser?.status) && (
                                <>
                                <div>
                                    <label className="block text-sm font-medium text-gray-700 mb-1">Причина увольнения</label>
                                    <select
                                        value={editedUser?.status_period_dismissal_reason || ""}
                                    onChange={(e) => {
                                            const nextReason = e.target.value;
                                            setEditedUser((prev) => ({
                                                ...prev,
                                                status_period_dismissal_reason: nextReason,
                                                use_schedule_status_period: true,
                                                status_period_end_date: (!prev?.status_period_is_blacklist && nextReason === DISMISSAL_REASON_WITH_END_DATE)
                                                    ? (prev?.status_period_end_date || '')
                                                    : ''
                                            }));
                                        }}
                                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                        disabled={fieldsLocked}
                                    >
                                        <option value="">Выберите причину</option>
                                        {DISMISSAL_REASON_OPTIONS.map(reason => (
                                            <option key={reason} value={reason}>{reason}</option>
                                        ))}
                                    </select>
                                </div>
                                <div>
                                    <label className="inline-flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                                        <input
                                            type="checkbox"
                                            checked={!!editedUser?.status_period_is_blacklist}
                                            onChange={(e) => setEditedUser((prev) => ({
                                                ...prev,
                                                status_period_is_blacklist: e.target.checked,
                                                use_schedule_status_period: true,
                                                status_period_end_date: e.target.checked ? '' : prev?.status_period_end_date
                                            }))}
                                            className="rounded border-gray-300"
                                            disabled={fieldsLocked}
                                        />
                                        <span>ЧС (без возможности восстановления)</span>
                                    </label>
                                </div>
                                <div>
                                    <label className="block text-sm font-medium text-gray-700 mb-1">Комментарий (обязательно)</label>
                                    <textarea
                                        value={editedUser?.status_period_comment || ""}
                                        onChange={(e) => setEditedUser({ ...editedUser, status_period_comment: e.target.value, use_schedule_status_period: true })}
                                        rows={3}
                                        className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                        disabled={fieldsLocked}
                                    />
                                </div>
                                <div className="text-xs text-slate-500">
                                    Для увольнения обязательны дата начала, причина и комментарий.
                                </div>
                                </>
                            )}
                        </div>
                        )}

                            {(isUnscopedRequester || isDeptScoped) && (
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Отдел</label>
                                <CustomSelect
                                value={editedUser?.department_id || (isDeptScoped ? requesterScopeDeptId : "")}
                                onChange={handleDepartmentChange}
                                disabled={fieldsLocked || isDeptScoped}
                                placeholder="По умолчанию (СЗоВ)"
                                options={isDeptScoped
                                    ? scopedDepartmentOptions
                                    : [
                                        { value: "", label: "По умолчанию (СЗоВ)" },
                                        ...(departments || []).filter(d => d.is_active !== false).map((dep) => ({ value: dep.id, label: dep.name })),
                                    ]
                                }
                                />
                                <p className="mt-1 text-xs text-slate-500">
                                    {isDeptScoped ? 'Отдел сотрудника закреплён за вашим отделом.' : 'Отдел определяет доступные сотруднику разделы.'}
                                </p>
                            </div>
                            )}

                            {canEditManager && (
                            <div>
                                <div className="mb-1 flex items-center gap-1.5">
                                    <span className="text-sm font-medium text-gray-700">Руководитель</span>
                                    <InfoHint text="Согласует заявки сотрудника в «Оплате счетов». Не указан — руководителем считается глава отдела." />
                                </div>
                                <CustomSelect
                                value={editedUser?.supervisor_id ? String(editedUser.supervisor_id) : ''}
                                onChange={(value) => setEditedUser({ ...editedUser, supervisor_id: value || '', manager_picked_by_hand: true })}
                                disabled={fieldsLocked}
                                searchable
                                placeholder="Не указан"
                                ariaLabel="Руководитель"
                                options={managerOptions}
                                />
                            </div>
                            )}

                            {canShowOperatorRateControls && (
                                <div className="grid grid-cols-1 gap-4">
                                {/* Группу оператора меняет и обычный СВ: у него это заменило
                                    прежнюю смену направления (задача #228). */}
                                {isOperatorDraft(editedUser) && showOperatorLineFields && (
                                <div>
                                    <label className="block text-sm font-medium text-gray-700 mb-1">Группа</label>
                                    <select
                                    value={editedUser?.group_id || ""}
                                    onChange={(e) => handleGroupChange(e.target.value)}
                                    className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                    disabled={fieldsLocked}
                                    >
                                    {/* «Без группы» — только админу и главе отдела: СВ переводит
                                        оператора между группами, но не оставляет без группы
                                        (без неё нет ни супервайзера, ни учёта часов). */}
                                    {(!isPureSupervisorRequester || !editedUser?.group_id) && (
                                        <option value="">Без группы</option>
                                    )}
                                    {(() => {
                                        const options = groupsForSelectedDept(effectiveDeptId);
                                        const currentInOptions = !editedUser?.group_id
                                            || options.some((g) => String(g.id) === String(editedUser.group_id));
                                        return (
                                            <>
                                                {!currentInOptions && (
                                                <option value={editedUser.group_id}>
                                                    {userToEdit?.group_name || `Группа #${editedUser.group_id}`}
                                                </option>
                                                )}
                                                {options.map((g) => (
                                                <option key={g.id} value={g.id}>
                                                    {(g.supervisors || []).length
                                                        ? `${g.name} — СВ: ${(g.supervisors || []).map(s => s?.name).filter(Boolean).join(', ')}`
                                                        : g.name}
                                                </option>
                                                ))}
                                            </>
                                        );
                                    })()}
                                    </select>
                                    <p className="mt-1 text-xs text-slate-500">
                                        Супервайзер меняется автоматически вместе с группой, направление тоже берётся из группы.
                                        {!isPureSupervisorRequester && ' Убрать оператора из группы совсем — в разделе «Группы».'}
                                    </p>
                                </div>
                                )}

                                <div>
                                    <label className="block text-sm font-medium text-gray-700 mb-1">Ставка</label>
                                    <select
                                    value={editedUser?.rate || 1.0}
                                    onChange={(e) => setEditedUser({ ...editedUser, rate: parseFloat(e.target.value) })}
                                    className={`w-full px-3 py-2 border rounded-lg shadow-sm focus:outline-none transition-all ${
                                        isSupervisorRateLocked
                                            ? 'border-slate-200 bg-slate-100 text-slate-400 cursor-not-allowed'
                                            : 'border-gray-300 focus:ring-2 focus:ring-blue-500 bg-white/90 text-gray-900'
                                    }`}
                                    disabled={fieldsLocked || isSupervisorRateLocked}
                                    >
                                    <option value={1.0}>1.00</option>
                                    <option value={0.75}>0.75</option>
                                    <option value={0.5}>0.50</option>
                                    </select>
                                </div>
                                {isSupervisorRateLocked && (
                                    <div className="text-xs text-slate-500">
                                        Для супервайзеров изменение ставки доступно только 1-го числа месяца.
                                    </div>
                                )}
                                </div>
                            )}

                            {/* Направление сотрудника меняют админ и глава отдела; у СВ
                                вместо него смена группы (задача #228). */}
                            {isOperatorDraft(editedUser) && !isPureSupervisorRequester && showDirectionField && (
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Направление</label>
                                <select
                                value={editedUser?.direction_id || ""}
                                onChange={(e) => setEditedUser({ ...editedUser, direction_id: e.target.value, direction_picked_by_hand: true })}
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                disabled={fieldsLocked}
                                >
                                <option value="">{emptyDirectionLabel}</option>
                                {/* Только направления отдела сотрудника — как в форме создания.
                                    Глава нескольких отделов получает их списком по всем своим
                                    отделам, а чужое направление сервер отклонит уже после
                                    перевода в группу. */}
                                {(() => {
                                    const options = directionsForSelectedDept(effectiveDeptId);
                                    /* Направление сотрудника, которого нет в справочнике,
                                       подмешиваем отдельной опцией — тем же приёмом, что у
                                       «Группы» выше и у «Города». Иначе поле показывает
                                       пустоту там, где значение есть: справочник направлений
                                       приходит по отделу смотрящего, а карточку открывают и
                                       на сотрудника чужого отдела (кадровик видит всю
                                       компанию). Имя берём из строки списка. */
                                    const currentInOptions = !editedUser?.direction_id
                                        || options.some((dir) => String(dir.id) === String(editedUser.direction_id));
                                    return (
                                        <>
                                            {!currentInOptions && (
                                            <option value={editedUser.direction_id}>
                                                {userToEdit?.direction || `Направление #${editedUser.direction_id}`}
                                            </option>
                                            )}
                                            {options.map((dir) => (
                                            <option key={dir.id} value={dir.id}>
                                            {dir.name}
                                            </option>
                                            ))}
                                        </>
                                    );
                                })()}
                                </select>
                            </div>
                            )}

                            {canUseProxyCard(editedUser) && (
                            <>
                            <div>
                                <label className="inline-flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                                <input
                                    type="checkbox"
                                    checked={!!editedUser?.has_proxy}
                                    onChange={(e) => setEditedUser({ ...editedUser, has_proxy: e.target.checked })}
                                    className="rounded border-gray-300"
                                    disabled={fieldsLocked}
                                />
                                <span>Наличие прокси</span>
                                </label>
                            </div>
                            {editedUser?.has_proxy && (
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Номер прокси карты</label>
                                <input
                                type="text"
                                value={editedUser?.proxy_card_number || ""}
                                onChange={(e) => setEditedUser({ ...editedUser, proxy_card_number: e.target.value })}
                                placeholder="Можно указать не полностью"
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                disabled={fieldsLocked}
                                />
                            </div>
                            )}
                            </>
                            )}
                            <div>
                                <label className="block text-sm font-medium text-gray-700 mb-1">Статус прокси</label>
                                <select
                                value={normalizeProxyStatus(editedUser?.proxy_status)}
                                onChange={(e) => setEditedUser({ ...editedUser, proxy_status: e.target.value })}
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                disabled={fieldsLocked}
                                >
                                <option value="">Не указан</option>
                                {PROXY_STATUS_OPTIONS.map((option) => (
                                    <option key={option.value} value={option.value}>{option.label}</option>
                                ))}
                                </select>
                            </div>
                            {isOperatorDraft(editedUser) && (
                            <>
                            <div>
                                <label className="inline-flex items-center gap-2 text-sm text-gray-700 cursor-pointer">
                                <input
                                    type="checkbox"
                                    checked={!!editedUser?.has_driver_license}
                                    onChange={(e) => setEditedUser({ ...editedUser, has_driver_license: e.target.checked })}
                                    className="rounded border-gray-300"
                                    disabled={fieldsLocked}
                                />
                                <span>Наличие водительских прав</span>
                                </label>
                            </div>
                            {showSipField && (
                            <div>
                                <div className="flex items-end justify-between gap-2 mb-1">
                                    <label className="block text-sm font-medium text-gray-700">SIP номер</label>
                                    {/* Только ссылка в раздел, без паролей и учётки кабинета:
                                        карточка сохраняется через /api/admin/update_user, куда
                                        проходит глава ЛЮБОГО отдела, — класть секреты телефонии
                                        в тот whitelist значит расширять периметр. */}
                                    {typeof onOpenSipSettings === 'function' && (
                                        <button
                                            type="button"
                                            onClick={() => onOpenSipSettings(editedUser?.department_id ?? userToEdit?.department_id)}
                                            className="inline-flex items-center gap-1.5 text-xs font-medium text-blue-600 hover:text-blue-700 hover:underline"
                                            title="Пароль, домен и остальная телефония живут в разделе «Настройки SIP»"
                                        >
                                            <FaIcon className="fas fa-headset"></FaIcon>
                                            Настройки SIP
                                        </button>
                                    )}
                                </div>
                                <input
                                type="text"
                                value={editedUser?.sip_number || ""}
                                onChange={(e) => setEditedUser({ ...editedUser, sip_number: e.target.value })}
                                className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                                disabled={fieldsLocked}
                                />
                            </div>
                            )}
                    </>
                    )}
                    </UemSection>
                )}

                    {activeTab === "account" && (
                        <UemSection embedded={embedded} id="account" title="Аккаунт">
                        <div className="rounded-lg border border-gray-200 bg-gray-50 p-3 text-xs text-gray-600">
                            Оставьте поле пустым, если менять логин или пароль не нужно.
                        </div>

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Новый логин</label>
                            <input
                            type="text"
                            value={editedUser?.new_login || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, new_login: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>

                        <div>
                            <label className="block text-sm font-medium text-gray-700 mb-1">Новый пароль</label>
                            <input
                            type="password"
                            value={editedUser?.new_password || ""}
                            onChange={(e) => setEditedUser({ ...editedUser, new_password: e.target.value })}
                            className="w-full px-3 py-2 border border-gray-300 rounded-lg shadow-sm focus:outline-none focus:ring-2 focus:ring-blue-500 transition-all bg-white/90 text-gray-900"
                            disabled={fieldsLocked}
                            />
                        </div>
                    </UemSection>
                    )}
                    </>
                )}
                </UemFieldsFrame>

                {/* Если создали — показываем креды */}
                {createdCredentials && (
                    <div className="p-4 bg-green-50 border border-green-200 rounded-lg">
                    <div className="font-medium text-sm text-green-800 mb-2">{createdCredentials.fromTrainee ? 'Аккаунт теперь операторский' : 'Данные аккаунта'}</div>
                    <div className="text-sm text-gray-800">Логин: <span className="font-semibold">{createdCredentials.login}</span></div>
                    {createdCredentials.fromTrainee
                        ? <div className="text-sm text-gray-800">Пароль прежний. Если он забыт, задайте новый в карточке сотрудника: «Изменить», раздел «Аккаунт».</div>
                        : <div className="text-sm text-gray-800">Пароль: <span className="font-semibold">{createdCredentials.password}</span></div>}

                    <div className="mt-3 flex gap-2">
                        <button
                        onClick={() => {
                            copyToClipboard(createdCredentials.fromTrainee
                                ? createdCredentials.login
                                : `Логин: ${createdCredentials.login}\nПароль: ${createdCredentials.password}`);
                        }}
                        className="px-3 py-1 bg-gray-200 rounded-md hover:bg-gray-300 text-sm"
                        >
                        Копировать
                        </button>

                        <button
                        onClick={() => {
                            // Следующий аккаунт снова начинается с окна стажёров; без него — сброс формы
                            if (onCreateAnother) onCreateAnother();
                            else resetForCreate();
                        }}
                        className="px-3 py-1 bg-blue-600 text-white rounded-md hover:bg-blue-700 text-sm"
                        >
                        Создать ещё
                        </button>

                        <button
                        onClick={() => {
                            setCreatedCredentials(null);
                            closeAvatarCropEditor();
                            onClose();
                        }}
                        className="px-3 py-1 bg-gray-100 rounded-md hover:bg-gray-200 text-sm"
                        >
                        Закрыть
                        </button>
                    </div>
                    </div>
                )}

                {/* Error message */}
                <div aria-live="polite" className="uem-error min-h-[1.25rem]">
                    {modalError && <p className="text-sm text-red-600">{modalError}</p>}
                </div>

                {/* Actions */}
                {/* Телефон: одна кнопка во всю ширину у нижнего края. «Отмена»
                    там лишняя — уход с экрана уже сделан стрелкой в шапке. */}
                {!createdCredentials && isMobileShell && (
                    <div className="uem-foot">
                    <button
                        type="button"
                        className="uem-save"
                        onClick={handleSave}
                        disabled={isLoading || isAvatarProcessing}
                    >
                        {(isLoading || isAvatarProcessing) ? "Сохранение…" : isTraineeSetup ? "Оформить" : isCreateMode ? "Создать" : "Сохранить"}
                    </button>
                    </div>
                )}
                {!createdCredentials && !isMobileShell && (placeDesktopActions(
                    <div className="uem-actions flex justify-end items-center gap-3 pt-2">
                    <button
                        onClick={() => {
                        setModalError("");
                        setCreatedCredentials(null);
                        closeAvatarCropEditor();
                        onClose();
                        }}
                        className="px-4 py-2 bg-gray-200 text-gray-800 rounded-lg hover:bg-gray-300 transition-all duration-200 font-medium"
                        disabled={isLoading}
                    >
                        Отмена
                    </button>

                    <button
                        onClick={handleSave}
                        disabled={isLoading || isAvatarProcessing}
                        className={`px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 transition-all duration-200 font-medium flex items-center gap-2 ${
                        (isLoading || isAvatarProcessing) ? "opacity-60 cursor-not-allowed" : ""
                        }`}
                    >
                        {(isLoading || isAvatarProcessing) ? (
                        <>
                            <FaIcon className="fas fa-spinner fa-spin" /> Сохранение...
                        </>
                        ) : isCreateMode ? (
                        isTraineeSetup ? "Оформить" : "Создать"
                        ) : (
                        "Сохранить"
                        )}
                    </button>
                    </div>
                ))}

                {createdCredentials && !createdCredentials.fromTrainee && (
                    <p className="mt-2 text-xs text-gray-400">
                    Учетные данные показаны выше — обязательно сохраните их, они видны только сейчас.
                    </p>
                )}

                {!createdCredentials && !isMobileShell && !embedded && <p className="mt-2 text-xs text-gray-400">Нажмите Esc, кликните вне модалки или крестик вверху, чтобы закрыть.</p>}
                </div>
            </div>
            </div>
        </div>
        {avatarCropState && (
            <div className="otp-modal-root fixed inset-0 z-[70] flex items-center justify-center p-4" data-uem-crop="">
                <div
                    className="otp-modal-dim absolute inset-0 bg-slate-900/65 backdrop-blur-[1px]"
                    onClick={handleAvatarCropCancel}
                    aria-hidden="true"
                />
                <div
                    className="relative w-full max-w-sm rounded-2xl border border-slate-200 bg-white p-4 shadow-2xl"
                    onClick={(e) => e.stopPropagation()}
                >
                    <div className="flex items-start justify-between gap-3">
                        <div>
                            <div className="text-base font-semibold text-slate-900">Обрезка аватара</div>
                            <div className="text-xs text-slate-500">
                                Перетащите фото и выберите приближение.
                            </div>
                        </div>
                        <button
                            type="button"
                            onClick={handleAvatarCropCancel}
                            className="rounded-md p-1.5 text-slate-500 hover:bg-slate-100"
                            aria-label="Закрыть обрезку"
                        >
                            <FaIcon className="fas fa-times" />
                        </button>
                    </div>

                    <div className="mt-3 flex justify-center">
                        <div
                            className="relative overflow-hidden rounded-2xl border border-slate-200 bg-slate-100 touch-none select-none"
                            style={{ width: `${AVATAR_CROP_PREVIEW_SIZE}px`, height: `${AVATAR_CROP_PREVIEW_SIZE}px`, cursor: 'grab' }}
                            onPointerDown={handleAvatarCropPointerDown}
                            onPointerMove={handleAvatarCropPointerMove}
                            onPointerUp={handleAvatarCropPointerUp}
                            onPointerCancel={handleAvatarCropPointerUp}
                            onWheel={handleAvatarCropWheel}
                        >
                            {avatarCropState?.sourceUrl && avatarCropViewStyle && (
                                <img
                                    src={avatarCropState.sourceUrl}
                                    alt="Avatar crop source"
                                    className="pointer-events-none absolute max-w-none select-none"
                                    style={avatarCropViewStyle}
                                    draggable={false}
                                />
                            )}
                            <div className="pointer-events-none absolute inset-0 shadow-[inset_0_0_0_1px_rgba(255,255,255,0.65)]" />
                            <div className="pointer-events-none absolute inset-[9%] rounded-full border border-white/80" />
                        </div>
                    </div>

                    <div className="mt-4">
                        <div className="mb-1 flex items-center justify-between text-xs text-slate-600">
                            <span>Приближение</span>
                            <span>{avatarCropState.zoom.toFixed(2)}x</span>
                        </div>
                        <input
                            type="range"
                            min={AVATAR_MIN_ZOOM}
                            max={avatarCropState.maxZoom}
                            step="0.01"
                            value={avatarCropState.zoom}
                            onChange={handleAvatarCropZoomChange}
                            className="w-full accent-sky-500"
                        />
                    </div>

                    <div className="mt-4 flex justify-end gap-2">
                        <button
                            type="button"
                            onClick={handleAvatarCropCancel}
                            className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-sm font-medium text-slate-700 hover:bg-slate-50"
                            disabled={isAvatarProcessing}
                        >
                            Отмена
                        </button>
                        <button
                            type="button"
                            onClick={handleAvatarCropApply}
                            className="rounded-lg bg-blue-600 px-3 py-1.5 text-sm font-medium text-white hover:bg-blue-700 disabled:cursor-not-allowed disabled:opacity-60"
                            disabled={isAvatarProcessing}
                        >
                            {isAvatarProcessing ? 'Обработка...' : 'Применить'}
                        </button>
                    </div>
                </div>
            </div>
        )}
        </>
    );
    };

export default UserEditModal;
