/* «Новость → статья» (просьба владельца 03.12.2026): правила экрана без React,
 * чтобы их проверял node --test. Экран — NewsToArticle.jsx, сервер —
 * wiki/routes_news_article.py.
 *
 * «В вики при публикации новости должна быть подсказка, что можно опубликовать
 * данную информацию в виде статьи, но перед этим ИИ должен по статьям
 * проверить, есть ли похожая по смыслу, — и два варианта: обновить
 * существующую или опубликовать новую статью».
 */

/* Предлагать ли статью после сохранения новости.
 *
 * Только при ВЫПУСКЕ: черновик или новая новость стала опубликованной. Правка
 * уже выпущенной — не публикация, а отложенный запуск ещё ничего не выпустил:
 * ответ сервера тогда 'scheduled', и сведения пока не объявлены людям.
 * Статью предлагают тому, кто вправе её завести (can_create в этой вике). */
export const shouldOfferArticle = ({ canCreate, wasPublished, publish, state }) =>
    !!canCreate && !wasPublished && !!publish && state !== 'scheduled';

/* Новость в том виде, в каком её несут в редактор статьи. Текст — тот, что
   ушёл на сервер (HTML редактора новости), фото — числом: сами кадры сервер
   берёт по id новости, а не из браузера. */
export const newsForArticle = (post, payload, photoCount = 0) => ({
    id: post?.id || null,
    title: String(payload?.title || post?.title || '').trim(),
    body: String(payload?.body ?? post?.body ?? ''),
    photoCount: Number(photoCount) || 0,
});

export const CREATE = 'create';

/* Выбор по умолчанию — совет сервера (news_article.suggest): обновить, если
   есть уверенно похожая статья, которую человек вправе править, иначе новая.
   Совет, указывающий мимо списка или на статью без права правки, не берём. */
export const initialChoice = (data) => {
    const suggested = data?.suggested;
    if (suggested?.action === 'update') {
        const target = (data?.candidates || []).find(
            (item) => item.article_id === suggested.article_id && item.can_edit);
        if (target) return target.article_id;
    }
    return CREATE;
};

export const chosenCandidate = (data, choice) => (choice === CREATE ? null
    : (data?.candidates || []).find((item) => item.article_id === choice) || null);

/* Подпись главной кнопки — то, что произойдёт: человек нажимает действие, а
   не «Далее». */
export const primaryLabel = (choice) => (choice === CREATE ? 'Создать статью' : 'Обновить статью');

/* Где в статье нашлось совпадение: раздел вики и заголовок внутри статьи.
   Раздел нужен из-за статей-тёзок (wiki/ai/similar.py: attach_sections). */
export const candidateWhere = (item) => [item?.section, item?.heading_path]
    .map((part) => String(part || '').trim())
    .filter(Boolean)
    .filter((part, index, list) => list.indexOf(part) === index)
    .join(' · ');

/* Близость словами, а не процентом: «84 %» человек читает как оценку статьи,
   а это мера сходства с новостью. Отмечается только очень близкая: ниже
   answer.STRICT_FLOOR (0,72) статья в список не попадает вовсе, то есть
   «похожа» стояло бы у каждой строки и ничего бы не различало. */
export const CLOSE_SIMILARITY = 0.85;
export const closenessLabel = (similarity) => {
    if (similarity == null) return '';
    const value = Number(similarity);
    return Number.isFinite(value) && value >= CLOSE_SIMILARITY ? 'очень похожа' : '';
};

/* Сервер этих дверей ещё не знает. Сайт выезжает сразу с пушем, а сервер —
   только после записи тега прода, через полчаса; так же и при откате одного
   сервера. Адреса нет — предварительный запрос CORS получает 404, и браузер не
   отдаёт ответа вовсе. Тогда экрана нет, всё как до него: форма закрывается с
   тостом «Новость опубликована». Прочие сбои — ошибка с «Повторить». */
export const targetsUnavailable = (error) => !error?.response
    || [404, 405].includes(Number(error.response.status));

/* Что сказать над списком. Пустой список при работающем сравнении — тоже
   ответ («похожих нет»), а не тишина: проверку человек ждал. */
export const checkSummary = (data) => {
    const count = (data?.candidates || []).length;
    if (data?.degraded) {
        return count
            ? 'Сравнить по смыслу сейчас не удалось — статьи подобраны по словам'
            : 'Сравнить по смыслу сейчас не удалось, по словам похожих статей нет';
    }
    return count ? '' : 'Похожих по смыслу статей нет — можно завести новую';
};
