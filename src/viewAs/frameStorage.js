/* Встроенные окна портала (журнал оценок, карточка клиента, офисы, тренеры, звонки Тез) во вкладке
   «Посмотреть как» берут хранилище самой вкладки (viewAsTab.js): иначе они прочли бы общий localStorage
   и показали бы портал суперадмина внутри просмотра сотрудника. Первым импортом точки входа окна. */
import { VIEW_AS_FLAG_KEY } from './viewAsTab';

try {
    const top = window.top;
    if (top && top !== window && top.sessionStorage.getItem(VIEW_AS_FLAG_KEY)) {
        const shared = top.localStorage;
        Object.defineProperty(window, 'localStorage', { configurable: true, enumerable: true, get: () => shared });
        window.addEventListener('storage', (event) => event.stopImmediatePropagation(), true);
    }
} catch (error) {
    /* окно чужого сайта или хранилище закрыто — оставляем как есть */
}
