/* «Посмотреть как» — до старта портала (src/viewAs/viewAsTab.js). Отдельным модулем и первым импортом
   main.jsx: хранилище вкладки подменяется раньше, чем портал прочтёт токены и человека. Отрисовку main.jsx
   начинает после обмена ссылки на сеанс. */
import { runViewAsBoot } from './viewAs/viewAsTab';

// Тот же адрес, что API_BASE_URL в App.jsx: App.jsx здесь импортировать нельзя — он прочёл бы хранилище раньше.
const API_BASE_URL = import.meta.env?.VITE_API_BASE_URL || 'https://api.icorehub.kz';

export const viewAsDone = runViewAsBoot(window, API_BASE_URL).catch(() => ({ active: false, halt: false }));
