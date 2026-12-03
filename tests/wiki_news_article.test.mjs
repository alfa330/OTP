// «Новость → статья» (просьба владельца 03.12.2026): правила экрана «Сохранить в вики».
import test from 'node:test';
import assert from 'node:assert/strict';

import {
    CREATE, candidateWhere, checkSummary, chosenCandidate, closenessLabel, initialChoice,
    newsForArticle, primaryLabel, shouldOfferArticle, targetsUnavailable,
} from '../src/components/wiki/newsArticle.js';

test('статью предлагают при выпуске новости', () => {
    assert.equal(shouldOfferArticle({ canCreate: true, wasPublished: false, publish: true,
                                      state: 'published' }), true);
    // Ответ без состояния — выпуск: так же читает его тост формы.
    assert.equal(shouldOfferArticle({ canCreate: true, wasPublished: false, publish: true }),
                 true);
});

test('не предлагают: черновик, отложенный запуск, правка выпущенной, нет права', () => {
    const base = { canCreate: true, wasPublished: false, publish: true, state: 'published' };
    assert.equal(shouldOfferArticle({ ...base, publish: false }), false);
    assert.equal(shouldOfferArticle({ ...base, state: 'scheduled' }), false);
    assert.equal(shouldOfferArticle({ ...base, wasPublished: true }), false);
    assert.equal(shouldOfferArticle({ ...base, canCreate: false }), false);
});

test('новость в редактор несётся тем текстом, что ушёл на сервер', () => {
    assert.deepEqual(
        newsForArticle({ id: 7, title: 'старый', body: '<p>старый</p>' },
                       { title: ' Новый штраф ', body: '<p>500 ₸</p>' }, 2),
        { id: 7, title: 'Новый штраф', body: '<p>500 ₸</p>', photoCount: 2 });
    // Из меню черновика — карточка целиком, без формы.
    assert.deepEqual(newsForArticle({ id: 8, title: 'Тариф', body: '<p>x</p>' }, null),
                     { id: 8, title: 'Тариф', body: '<p>x</p>', photoCount: 0 });
});

const data = {
    candidates: [
        { article_id: 1, title: 'Штрафы', can_edit: false, similarity: 0.9 },
        { article_id: 2, title: 'Тарифы', can_edit: true, similarity: 0.8 },
    ],
    suggested: { action: 'update', article_id: 2 },
};

test('по умолчанию — совет сервера, если статью можно править', () => {
    assert.equal(initialChoice(data), 2);
    assert.equal(initialChoice({ ...data, suggested: { action: 'update', article_id: 1 } }),
                 CREATE);
    assert.equal(initialChoice({ ...data, suggested: { action: 'update', article_id: 5 } }),
                 CREATE);
    assert.equal(initialChoice({ candidates: [], suggested: { action: 'create' } }), CREATE);
    assert.equal(initialChoice(null), CREATE);
});

test('выбранная статья и подпись кнопки', () => {
    assert.equal(chosenCandidate(data, 2).title, 'Тарифы');
    assert.equal(chosenCandidate(data, CREATE), null);
    assert.equal(primaryLabel(2), 'Обновить статью');
    assert.equal(primaryLabel(CREATE), 'Создать статью');
});

test('где нашлось: раздел и заголовок, без повторов и пустых', () => {
    assert.equal(candidateWhere({ section: 'Регламенты', heading_path: 'Штрафы' }),
                 'Регламенты · Штрафы');
    assert.equal(candidateWhere({ section: 'Штрафы', heading_path: 'Штрафы' }), 'Штрафы');
    assert.equal(candidateWhere({ section: '', heading_path: null }), '');
});

test('близость словами и только у очень близкой: остальные в списке похожи все', () => {
    assert.equal(closenessLabel(0.91), 'очень похожа');
    assert.equal(closenessLabel(0.85), 'очень похожа');
    assert.equal(closenessLabel(0.75), '');
    assert.equal(closenessLabel(null), '');
    assert.equal(closenessLabel('abc'), '');
});

test('над списком: пусто при работающем сравнении — тоже ответ', () => {
    assert.equal(checkSummary({ candidates: [], degraded: false }),
                 'Похожих по смыслу статей нет — можно завести новую');
    assert.equal(checkSummary({ candidates: data.candidates, degraded: false }), '');
    assert.match(checkSummary({ candidates: data.candidates, degraded: true }), /по словам/);
    assert.match(checkSummary({ candidates: [], degraded: true }), /не удалось/);
});

test('сервер без дверей «новость → статья» — экрана нет, а не ошибка', () => {
    // Сайт выехал раньше сервера: preflight CORS получил 404, ответа браузер не отдал.
    assert.equal(targetsUnavailable({ message: 'Network Error' }), true);
    assert.equal(targetsUnavailable({ response: { status: 404 } }), true);
    assert.equal(targetsUnavailable({ response: { status: 405 } }), true);
    // Сервер знает двери и ответил сбоем — это ошибка с «Повторить».
    assert.equal(targetsUnavailable({ response: { status: 500 } }), false);
    assert.equal(targetsUnavailable({ response: { status: 503 } }), false);
    assert.equal(targetsUnavailable({ response: { status: 403 } }), false);
});
