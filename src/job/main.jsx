/* Точка входа страницы анкеты по QR (job.html → icorehub.kz/job, задача IC-373).
 *
 * Отдельная точка сборки, а не режим App.jsx: страницу открывают с телефона по QR из ролика, ей не нужны ни вход,
 * ни меню портала, ни его код — только анкета. Стили общие с порталом. ErrorBoundary свой и маленький: общий живёт
 * внутри App.jsx и тянет весь портал. */
import { recoverFromStaleBundle } from '../staleBundleRecovery';
import React from 'react';
import ReactDOM from 'react-dom/client';
import '../styles.css';
import './job.css';
import JobPage from './JobPage';

const FALLBACK_TEXT = 'Анкета не открылась. Обнови страницу — если не помогает, попробуй позже.';

class JobErrorBoundary extends React.Component {
    state = { error: null };

    static getDerivedStateFromError(error) {
        return { error };
    }

    componentDidCatch(error, info) {
        console.error('Job page crashed:', error, info);
        recoverFromStaleBundle(error);
    }

    render() {
        if (!this.state.error) return this.props.children;
        return (
            <div className="flex min-h-screen items-center justify-center bg-slate-50 p-6">
                <div className="w-full max-w-sm rounded-2xl bg-white p-6 text-center shadow">
                    <p className="text-[15px] text-slate-700">{FALLBACK_TEXT}</p>
                    <button type="button" onClick={() => window.location.reload()}
                            className="mt-4 rounded-xl bg-slate-100 px-4 py-2 text-[14px] font-semibold text-slate-600 hover:bg-slate-200">
                        Обновить страницу
                    </button>
                </div>
            </div>
        );
    }
}

try {
    ReactDOM.createRoot(document.getElementById('root')).render(
        <JobErrorBoundary>
            <JobPage />
        </JobErrorBoundary>,
    );
} catch (error) {
    console.error('Job page failed to start:', error);
    document.getElementById('root').textContent = FALLBACK_TEXT;
}
