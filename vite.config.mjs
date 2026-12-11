import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import { resolve } from 'node:path';

const base = process.env.VITE_BASE_PATH || '/';
const rootDir = process.cwd();

export default defineConfig({
  base,
  resolve: {
    alias: {
      '@': resolve(rootDir, 'src')
    }
  },
  plugins: [react()],
  // keepNames: без него minify стирает имена функций-компонентов, и стек
  // компонентов в окне «Ошибка приложения» состоит из `oe`, `Xt` и т.п. —
  // по фото экрана от оператора такую ошибку не найти.
  esbuild: {
    keepNames: true
  },
  build: {
    chunkSizeWarningLimit: 1500,
    // Слои головы котика (cat-head-*, cat-calm-body) — отдельными файлами, не в код: накладки
    // моргания по 2 КБ ниже порога встраивания раздували чанк котика с 9 до 51 КБ, а нужны
    // они не сразу — грузятся в простое (CatMascot.jsx). Остальное — как по умолчанию.
    assetsInlineLimit: (file) => (/[\\/]assistant[\\/]cat[\\/]assets[\\/]cat-(head|calm)-/.test(file) ? false : undefined),
    rollupOptions: {
      input: {
        main: resolve(rootDir, 'index.html'),
        callEvaluation: resolve(rootDir, 'call_evaluation.html'),
        // Страница тренажёров для iCORE Phone (WebView2), см. src/trainers_embed/.
        trainers: resolve(rootDir, 'trainers.html'),
        // «Адреса офисов» для iCORE Phone (WebView2), см. src/offices_embed/.
        offices: resolve(rootDir, 'offices.html'),
        // «Карточка клиента» для iCORE Phone (WebView2), см. src/client_card_embed/.
        clientCard: resolve(rootDir, 'client_card.html'),
        // «Журнал звонков» Тез КЦ для iCORE Phone (WebView2, #469 п. 2), см. src/tez_calls_embed/.
        tezCalls: resolve(rootDir, 'tez_calls.html'),
        // Анкета кандидата по QR из ролика вакансии (IC-373): icorehub.kz/job без входа, см. src/job/.
        job: resolve(rootDir, 'job.html')
      },
      output: {
        // Сюда — только то, что нужно при КАЖДОМ запуске: группа грузится
        // целиком вместе с главным файлом. Здесь же лежали сканер QR (jsqr,
        // 131 КБ — нужен одному разделу «QR доступ») и весь lodash (82 КБ — ради
        // одной debounce); теперь jsqr едет в чанке своего раздела.
        manualChunks: {
          react: ['react', 'react-dom'],
          vendor: ['axios', 'papaparse']
        }
      }
    }
  }
});
