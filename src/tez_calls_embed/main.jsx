import '../viewAs/frameStorage';
/* Точка входа страницы «Журнал звонков» (tez_calls.html) — для iCORE Phone (задача Тез КЦ #469, п. 2).
 *
 * Отдельная точка сборки, как у «Офисов» (src/offices_embed/main.jsx): телефону нужен один экран без меню и входа в
 * портал. ErrorBoundary свой и маленький: без него ошибка отрисовки давала бы во вкладке телефона пустой белый экран.
 */
// Первым импортом, как у «Офисов»: восстановление после устаревшей сборки встаёт на ошибки загрузки раньше остального.
import { recoverFromStaleBundle } from '../staleBundleRecovery';
import React from 'react';
import ReactDOM from 'react-dom/client';
import '../styles.css';
import { applyDarkTheme } from '../utils/darkTheme';
import TezCallsEmbed from './TezCallsEmbed';

// Тёмная тема iCORE Phone (#469): телефон в тёмной теме открывает страницу с ?theme=dark — тот же тёмный слой, что у
// портала (src/theme-dark.css). Экран журнала просмотрен в нём глазами; остальные встроенные страницы его не берут.
if (new URLSearchParams(window.location.search).get('theme') === 'dark') {
    applyDarkTheme(true);
}

class CallsErrorBoundary extends React.Component {
    state = { error: null };

    static getDerivedStateFromError(error) {
        return { error };
    }

    componentDidCatch(error, info) {
        console.error('Calls page crashed:', error, info);
        recoverFromStaleBundle(error);
    }

    render() {
        const { error } = this.state;
        if (!error) return this.props.children;
        return (
            <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
                <div className="w-full max-w-sm rounded-2xl bg-white p-6 text-center shadow">
                    <div className="text-[15px] font-semibold text-slate-900">Журнал звонков не открылся</div>
                    <p className="mt-2 text-[13px] text-slate-500">
                        Нажмите «обновить» в iCORE Phone. Если не помогает — сообщите в техподдержку.
                    </p>
                    <p className="mt-3 break-words text-[11px] text-slate-400">{String(error?.message || error)}</p>
                    <button
                        type="button"
                        onClick={() => window.location.reload()}
                        className="mt-4 rounded-xl bg-slate-100 px-4 py-2 text-[13px] font-semibold text-slate-600 hover:bg-slate-200"
                    >
                        Обновить страницу
                    </button>
                </div>
            </div>
        );
    }
}

try {
    const root = ReactDOM.createRoot(document.getElementById('root'));
    root.render(
        <CallsErrorBoundary>
            <TezCallsEmbed />
        </CallsErrorBoundary>,
    );
} catch (err) {
    console.error('Calls page failed to start:', err);
    document.getElementById('root').innerHTML = `
      <div class="min-h-screen flex items-center justify-center bg-slate-50 p-6">
        <div class="bg-white p-6 rounded-2xl shadow w-full max-w-sm text-center">
          <div class="text-[15px] font-semibold text-slate-900">Журнал звонков не открылся</div>
          <p class="mt-2 text-[13px] text-slate-500">Нажмите «обновить» в iCORE Phone. Если не помогает — сообщите в техподдержку.</p>
        </div>
      </div>
    `;
}
