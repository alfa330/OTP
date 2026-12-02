/*
 * Есть ли на сервере рабочий стол IT Helpdesk (IC-4, ручки /api/it_tickets/desk*).
 *
 * Фронт уходит пушем сразу, бэкенд прода — кнопкой и позже. Пока на сервере стола
 * нет, доска ITH, её обзор, карточка заявки и форма остаются прежними; новый стол
 * включается сам, когда бэкенд выложат.
 *
 * Спрашиваем простым GET без заголовков входа. У запроса с токеном браузер сначала
 * шлёт предзапрос OPTIONS, а на неизвестный путь сервер отвечает ему 404 — такой
 * предзапрос браузер считает сбоем CORS, и код ответа странице не виден вовсе
 * (net::ERR_FAILED). Без заголовков предзапроса нет: 404 — стола на сервере нет,
 * 401 — есть (ручка требует входа). Сбой сети — считаем, что есть: тогда новый
 * стол сам покажет свою ошибку загрузки, как без этой проверки.
 *
 * Ответ запоминается до перезагрузки страницы: один запрос на адрес API.
 */
const answers = new Map();

const plainGet = (url) => fetch(url, { credentials: 'omit', cache: 'no-store' });

export function helpdeskDeskAvailable(apiBaseUrl, request = plainGet) {
  const base = String(apiBaseUrl || '');
  if (!answers.has(base)) {
    answers.set(base, Promise.resolve()
      .then(() => request(`${base}/api/it_tickets/desk/form`))
      .then((res) => Number(res?.status) !== 404, () => true));
  }
  return answers.get(base);
}

/* Для тестов: забыть ответы. */
export function resetHelpdeskDeskAnswers() {
  answers.clear();
}
