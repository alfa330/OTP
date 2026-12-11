/* Язык анкеты: из адреса (?lang=kk), иначе выбранный раньше, иначе по настройкам телефона (i18n.langFrom); выбор
 * запоминается, <html lang> и заголовок вкладки — на выбранном языке. */
import { useEffect, useState } from 'react';
import { LANG_KEY, LANGS, TEXTS, langFrom } from './i18n';

const urlLang = () => {
    try {
        return new URLSearchParams(window.location.search).get('lang');
    } catch {
        return null;
    }
};

const preferredLangs = () => {
    if (typeof navigator === 'undefined') return [];
    return navigator.languages?.length ? [...navigator.languages] : [navigator.language];
};

export function useLang() {
    const [lang, setLangState] = useState(() => {
        let stored = null;
        try {
            stored = window.localStorage.getItem(LANG_KEY);
        } catch {
            // хранилище закрыто — язык по телефону
        }
        return langFrom(stored, preferredLangs(), urlLang());
    });
    useEffect(() => {
        document.documentElement.lang = lang;
        document.title = TEXTS[lang].documentTitle;
    }, [lang]);
    const setLang = (next) => {
        if (!LANGS.includes(next)) return;
        setLangState(next);
        try {
            window.localStorage.setItem(LANG_KEY, next);
            // Пришёл по ссылке с языком — меняем и её: после перезагрузки остаётся выбранный.
            const url = new URL(window.location.href);
            if (url.searchParams.has('lang')) {
                url.searchParams.set('lang', next);
                window.history.replaceState(window.history.state, '', url);
            }
        } catch {
            // не запомним — выбор живёт до перезагрузки
        }
    };
    return [lang, setLang];
}
