/* Звук уведомлений «Запросов КЦ» (владелец, 17.12.2026: «добавить звуковое уведомление, когда
 * запрос обрабатывается и поступает, так же выбор нескольких мелодий»).
 *
 * Мелодии играет сам браузер (Web Audio) — без звуковых файлов: ни загрузки, ни кэша, ни
 * хранилища. Имена мелодий — те же, что у сервера (client_cards/rules.py: SOUND_NAMES).
 *
 * Когда звучит: число «нового» по запросам выросло — пришёл запрос в отдел, ответили по своему
 * запросу, сменился статус, новое в запросе, к которому присоединился. Число приходит от
 * колокола портала (App.jsx, onCounts) и в телефоне — от состояния карточки. Первое значение
 * после загрузки звука не даёт: это не новое, а то, что уже ждало.
 */

/* Ноты: [частота Гц, начало с, длительность с]. Тихо и коротко — сигнал, а не музыка. */
export const MELODIES = {
    chime: [[880, 0, 0.18], [1318.5, 0.12, 0.42]],
    ping: [[1046.5, 0, 0.2]],
    double: [[987.8, 0, 0.13], [987.8, 0.2, 0.16]],
    rise: [[659.3, 0, 0.13], [784, 0.12, 0.13], [1046.5, 0.24, 0.3]],
    soft: [[523.3, 0, 0.45], [659.3, 0.08, 0.5]],
};
export const SOUND_DEFAULT = 'chime';

let audioContext = null;

/** Сыграть мелодию. false — браузер звук не умеет или его ещё не разрешили (до первого нажатия). */
export const playRequestSound = (name = SOUND_DEFAULT, volume = 0.16) => {
    const notes = MELODIES[name] || MELODIES[SOUND_DEFAULT];
    try {
        const AudioContextClass = typeof window !== 'undefined' && (window.AudioContext || window.webkitAudioContext);
        if (!AudioContextClass) return false;
        audioContext = audioContext || new AudioContextClass();
        if (audioContext.state === 'suspended') audioContext.resume().catch(() => {});
        const start = audioContext.currentTime + 0.02;
        notes.forEach(([frequency, offset, duration]) => {
            const oscillator = audioContext.createOscillator();
            const gain = audioContext.createGain();
            oscillator.type = 'sine';
            oscillator.frequency.value = frequency;
            gain.gain.setValueAtTime(0.0001, start + offset);
            gain.gain.exponentialRampToValueAtTime(volume, start + offset + 0.015);
            gain.gain.exponentialRampToValueAtTime(0.0001, start + offset + duration);
            oscillator.connect(gain);
            gain.connect(audioContext.destination);
            oscillator.start(start + offset);
            oscillator.stop(start + offset + duration + 0.05);
        });
        return true;
    } catch {
        return false;
    }
};

/** Звучать ли: «нового» стало больше, чем было. Первое значение (previous ещё нет) — тишина. */
export const shouldChime = (previous, next) => (
    previous !== null && previous !== undefined && Number(next) > Number(previous)
);

/* Событие окна: человек поменял звук в настройках уведомлений — слушатель берёт новое сразу,
   не дожидаясь следующей загрузки настроек. */
export const SOUND_CHANGED_EVENT = 'client-cards-sound-changed';

export const announceSoundChange = (sound) => {
    try {
        window.dispatchEvent(new CustomEvent(SOUND_CHANGED_EVENT, { detail: sound }));
    } catch {
        // Без окна (тесты) — некому сообщать.
    }
};

/** Сторож звука: update(число) играет мелодию, когда «нового» стало больше.
 *  loadSound() → Promise<{enabled, name}> — настройки человека; грузятся при первом росте и
 *  держатся, пока их не поменяют (SOUND_CHANGED_EVENT). reset() — вышел и вошёл другой. */
export const createRequestChime = ({ loadSound, play = playRequestSound } = {}) => {
    let previous = null;
    let sound = null;
    let loading = null;
    const ensure = () => {
        if (sound) return Promise.resolve(sound);
        if (!loading && loadSound) {
            loading = Promise.resolve(loadSound())
                .then((value) => { sound = value || { enabled: false }; return sound; })
                .catch(() => { loading = null; return { enabled: false }; });
        }
        return loading || Promise.resolve({ enabled: false });
    };
    const onChange = (event) => { if (event?.detail) sound = event.detail; };
    if (typeof window !== 'undefined') window.addEventListener(SOUND_CHANGED_EVENT, onChange);
    return {
        update(next) {
            const value = Math.max(0, Number(next) || 0);
            const chime = shouldChime(previous, value);
            previous = value;
            if (!chime) return Promise.resolve(false);
            return ensure().then((prefs) => (prefs?.enabled ? play(prefs.name || SOUND_DEFAULT) : false));
        },
        reset() {
            previous = null;
            sound = null;
            loading = null;
        },
        dispose() {
            if (typeof window !== 'undefined') window.removeEventListener(SOUND_CHANGED_EVENT, onChange);
        },
    };
};
