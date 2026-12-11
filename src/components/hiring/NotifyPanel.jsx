import React, { useCallback, useEffect, useState } from 'react';
import { Download, QrCode, Send } from 'lucide-react';
import FullscreenSheet from '../common/FullscreenSheet';
import { IosHint, IosSegmented, IosToggle, iosCard } from '../ui/ios';
import { ANKETA_QR_LANGS, ANKETA_QR_SOURCE, botLink, errorOf, notifySourceChoices, sourceTone } from './hiringMeta';
import { Empty, Group, Loading, Notice, TOOLBAR_BTN } from './hiringUi';
import cardKk from './qr/anketa-card-kk.png';
import cardRu from './qr/anketa-card-ru.png';
import codeKk from './qr/anketa-qr-kk.png';
import codeRu from './qr/anketa-qr-ru.png';

/*
 * «Уведомления» раздела «Воронка найма» (задача IC-373, владелец 11.12.2026: «чтобы рекрутерам приходила отбивка что типо
 * новое заполнение анкеты… по каждому направлению можно было включить отбивку… упоминание если у сотрудника не подключен
 * бот в тг, сделать ссылку для перехода… кнопка для просмотра и скачивания кюар рус/кз»).
 *
 * Открывается кнопкой-самолётиком в углу шапки раздела на месте содержимого вкладки (HiringView). Тумблер у каждого источника
 * откликов: включён — о новом отклике этого источника в пуле бот портала пишет человеку (hiring/notices.new_response_html),
 * выключен — только колокол, как было. Источники — из справочника раздела, включённые. Без привязанного Telegram —
 * предупреждение и «Открыть бота» (имя бота отдаёт сервер). У QR-анкеты — «QR-код»: окно с карточкой и самим кодом,
 * русский и казахский, скачать PNG.
 */

// Картинки — те же, что у владельца в «Загрузках» («QR анкеты — iGroup карточка / фирменный», «… (каз)»), ужатые палитрой
// (на глаз неотличимы, коды читаются); имена при скачивании — его же.
const QR_IMAGES = {
    ru: { card: cardRu, code: codeRu },
    kk: { card: cardKk, code: codeKk },
};

const HINT = 'Новый отклик выбранного источника приходит от бота портала: имя, вакансия или ответы анкеты и кнопка '
    + '«Открыть карточку». Свои — заведённые вами — не приходят. Пришло больше трёх сразу — одна сводка. '
    + 'Колокол портала работает как раньше.';

const QrTile = ({ title, hint, src, file }) => (
    <figure className={`${iosCard} flex min-w-0 flex-col overflow-hidden`}>
        <div className="flex items-center justify-between gap-3 border-b border-slate-100 px-4 py-3">
            <figcaption className="min-w-0">
                <div className="text-[14px] font-semibold text-slate-900">{title}</div>
                <div className="truncate text-[12.5px] text-slate-500">{hint}</div>
            </figcaption>
            {/* Свой файл сайта: <a download> скачивает его в том же окне (startFileDownload — для ссылок сервера). */}
            <a href={src} download={file} className={TOOLBAR_BTN}><Download size={14} /> Скачать</a>
        </div>
        <div className="grid flex-1 place-items-center bg-slate-50 p-4 sm:p-6">
            <img src={src} alt={title} draggable={false}
                 className="aspect-square w-full max-w-[min(100%,62vh)] rounded-xl object-contain shadow-[0_1px_3px_rgba(15,23,42,0.10)]" />
        </div>
    </figure>
);

export const AnketaQrSheet = ({ open, onClose }) => {
    const [lang, setLang] = useState('ru');
    const meta = ANKETA_QR_LANGS[lang];
    const images = QR_IMAGES[lang];
    return (
        <FullscreenSheet open={open} onClose={onClose} icon="fa-qrcode" title="QR-анкета" subtitle={meta.subtitle}
                         actions={(
                             <IosSegmented value={lang} onChange={setLang} ariaLabel="Язык анкеты"
                                           options={Object.entries(ANKETA_QR_LANGS).map(([value, item]) => ({ value, label: item.label }))} />
                         )}>
            <div className="grid gap-4 md:grid-cols-2">
                <QrTile title="Карточка" hint="Для сторис, чатов и рассылок · PNG 2160×2160" src={images.card} file={meta.cardFile} />
                <QrTile title="Код" hint="Для печати и своих макетов · PNG 2048×2048" src={images.code} file={meta.codeFile} />
            </div>
        </FullscreenSheet>
    );
};

const NotifyPanel = ({ api, toast, boot }) => {
    const [state, setState] = useState(null);
    const [error, setError] = useState('');
    const [busy, setBusy] = useState({});
    const [qrOpen, setQrOpen] = useState(false);

    const load = useCallback(() => {
        setError('');
        return api.get('/notify')
            .then(({ data }) => setState(data))
            .catch((requestError) => setError(errorOf(requestError, 'Настройки уведомлений не загрузились')));
    }, [api]);
    useEffect(() => { load(); }, [load]);

    const sources = notifySourceChoices(boot?.dictionaries?.sources);
    const chosen = new Set(state?.sources || []);

    // Тумблер переключается сразу, ответ сервера кладёт настоящее состояние; не вышло — назад и тост.
    const toggle = async (source) => {
        const enabled = !chosen.has(source.id);
        setBusy((prev) => ({ ...prev, [source.id]: true }));
        setState((prev) => ({
            ...prev,
            sources: enabled ? [...(prev?.sources || []), source.id] : (prev?.sources || []).filter((id) => id !== source.id),
        }));
        try {
            const { data } = await api.put('/notify', { source_id: source.id, enabled });
            setState(data);
        } catch (requestError) {
            toast(errorOf(requestError, 'Не удалось сохранить'), 'error');
            load();
        } finally {
            setBusy((prev) => ({ ...prev, [source.id]: false }));
        }
    };

    if (error && !state) {
        return (
            <Notice tone="red" title="Не удалось открыть уведомления"
                    action={<button type="button" className={TOOLBAR_BTN} onClick={load}>Повторить</button>}>
                {error}
            </Notice>
        );
    }
    if (!state) return <Loading text="Загружаем уведомления…" />;

    const link = botLink(state.bot_username);
    return (
        <div className="space-y-3">
            {!state.telegram_linked && (
                <Notice tone="amber" title="Telegram не привязан — отбивки не придут"
                        action={link && (
                            <a href={link} target="_blank" rel="noopener noreferrer" className={TOOLBAR_BTN}>
                                <Send size={14} /> Открыть бота
                            </a>
                        )}>
                    Откройте бота портала и войдите своим логином и паролем — после этого отбивки начнут приходить.
                </Notice>
            )}
            <Group title="Отбивка о новых откликах" right={<IosHint align="right" label="Как это работает" text={HINT} />}>
                <div className={`${iosCard} overflow-hidden`}>
                    {sources.length ? (
                        <ul className="divide-y divide-slate-100">
                            {sources.map((source) => (
                                <li key={source.id} className="flex items-center gap-3 px-4 py-2.5" data-notify-source={source.code}>
                                    <span aria-hidden="true" className={`h-3 w-3 shrink-0 rounded-full ${sourceTone(source.color).dot}`} />
                                    <span className="min-w-0 flex-1 truncate text-[13.5px] text-slate-900">{source.name}</span>
                                    {source.code === ANKETA_QR_SOURCE && (
                                        <button type="button" className={TOOLBAR_BTN} onClick={() => setQrOpen(true)}>
                                            <QrCode size={14} /> QR-код
                                        </button>
                                    )}
                                    <IosToggle checked={chosen.has(source.id)} disabled={Boolean(busy[source.id])}
                                               onChange={() => toggle(source)} ariaLabel={`Отбивка: ${source.name}`} />
                                </li>
                            ))}
                        </ul>
                    ) : <Empty>Включённых источников откликов нет</Empty>}
                </div>
            </Group>
            <AnketaQrSheet open={qrOpen} onClose={() => setQrOpen(false)} />
        </div>
    );
};

export default NotifyPanel;
