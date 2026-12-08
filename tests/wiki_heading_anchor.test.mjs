/* Ссылка на заголовок статьи вики (08.12.2026, «как в гугл доксах»).
 *
 * Сторожим три вещи, ломающиеся молча:
 *   * правило якорей одно на витрину, окно выбора ссылки и редактор — иначе
 *     ссылка, поставленная в окне, на витрине ведёт в начало статьи;
 *   * якорь заголовка, на который уже сослались, не меняется ни от первого
 *     сохранения статьи, ни от переименования заголовка, ни от копии выше;
 *   * адрес и цепочка статей несут заголовок только туда, куда он относится.
 */
import test from 'node:test';
import assert from 'node:assert/strict';

import { getSchema } from '@tiptap/core';
import StarterKit from '@tiptap/starter-kit';
import { Table, TableCell, TableHeader, TableRow } from '@tiptap/extension-table';
import { EditorState } from '@tiptap/pm/state';

import {
  assignHeadingIds,
  collectAnchorHeadings,
  headingIdEdits,
  headingIdFromText,
  normalizeHeadingId,
} from '../src/components/wiki/headingAnchor.js';
import { HEADING_ANCHOR_META, WikiHeadingAnchor, stampHeadingIds } from '../src/components/wiki/WikiHeadingAnchor.js';
import {
  buildRelativeHeadingLink,
  readHeadingFromHref,
  readHeadingFromSearch,
  syncArticleDeepLink,
} from '../src/components/wiki/articleLink.js';
import { openTrail, popTrail, pushTrail, trailTop } from '../src/components/wiki/articleTrail.js';
import { isLinkTarget, linkTargetRows } from '../src/components/wiki/linkTargets.js';

/* ── Правило якорей ─────────────────────────────────────────────────────── */

test('якорь из текста: короткий, латиницей, не зависит от регистра и лишних пробелов', () => {
  const id = headingIdFromText('Тарифы и комиссии');
  assert.match(id, /^h-[0-9a-z]{1,7}$/);
  assert.equal(headingIdFromText('  тарифы   И комиссии '), id);
  assert.notEqual(headingIdFromText('Штрафы'), id);
  // Годен как якорь по собственному правилу — иначе витрина его бы не приняла.
  assert.equal(normalizeHeadingId(id), id);
});

test('годный якорь — без пробелов и служебных символов адреса', () => {
  assert.equal(normalizeHeadingId('h-1x9k3'), 'h-1x9k3');
  assert.equal(normalizeHeadingId('раздел-2'), 'раздел-2');
  assert.equal(normalizeHeadingId('section.1:a_b'), 'section.1:a_b');
  for (const bad of ['', 'два слова', 'a&b', 'a#b', 'a/b', '"x"', 'x'.repeat(101)]) {
    assert.equal(normalizeHeadingId(bad), '', bad);
  }
});

test('свой якорь заголовка остаётся, пустой и негодный — выводится из текста', () => {
  const ids = assignHeadingIds([
    { id: 'h-own', text: 'Тарифы' },
    { id: '', text: 'Штрафы' },
    { id: 'два слова', text: 'Бонусы' },
  ]);
  assert.deepEqual(ids, ['h-own', headingIdFromText('Штрафы'), headingIdFromText('Бонусы')]);
});

test('одинаковые заголовки получают разные якоря по порядку', () => {
  const base = headingIdFromText('Пример');
  assert.deepEqual(
    assignHeadingIds([{ text: 'Пример' }, { text: 'Пример' }, { text: 'пример' }]),
    [base, `${base}-2`, `${base}-3`],
  );
});

test('копия выше по тексту не отнимает якорь у оригинала', () => {
  /* Оригинал сохранён с якорем, выведенным из своего текста; над ним вставили
     заголовок с тем же текстом (без якоря). Ссылки на оригинал обязаны
     вести на оригинал, а не на копию. */
  const original = headingIdFromText('Тарифы');
  const ids = assignHeadingIds([{ id: '', text: 'Тарифы' }, { id: original, text: 'Тарифы' }]);
  assert.equal(ids[1], original);
  assert.equal(ids[0], `${original}-2`);
});

test('дубль своего якоря (копия заголовка вставкой) — якорь у первого, второму новый', () => {
  const ids = assignHeadingIds([
    { id: 'h-abc', text: 'Тарифы' },
    { id: 'h-abc', text: 'Тарифы (копия)' },
  ]);
  assert.equal(ids[0], 'h-abc');
  assert.equal(ids[1], headingIdFromText('Тарифы (копия)'));
});

/* ── Витрина: DOM статьи ────────────────────────────────────────────────── */

const fakeHeading = (tag, text, { id = '', inCell = false } = {}) => ({
  tagName: tag.toUpperCase(),
  textContent: text,
  getAttribute: (name) => (name === 'id' ? id : null),
  closest: (selector) => (inCell && selector === 'td, th' ? {} : null),
});

const fakeRoot = (nodes) => ({
  querySelectorAll: (selector) => {
    assert.equal(selector, 'h1, h2, h3, h4');
    return nodes;
  },
});

test('витрина: h1–h4 с текстом и не в ячейке таблицы, якоря по общему правилу', () => {
  const entries = collectAnchorHeadings(fakeRoot([
    fakeHeading('h1', 'Введение'),
    fakeHeading('h2', '   '),
    fakeHeading('h3', 'Цена в ячейке', { inCell: true }),
    fakeHeading('h4', 'Мелкий раздел', { id: 'h-keep' }),
  ]));
  assert.deepEqual(
    entries.map(({ id, text, level }) => ({ id, text, level })),
    [
      { id: headingIdFromText('Введение'), text: 'Введение', level: 1 },
      { id: 'h-keep', text: 'Мелкий раздел', level: 4 },
    ],
  );
});

/* ── Редактор: настоящая схема ProseMirror ──────────────────────────────── */

const schema = getSchema([
  StarterKit.configure({ heading: { levels: [1, 2, 3, 4] } }),
  Table, TableRow, TableCell, TableHeader,
  WikiHeadingAnchor,
]);

const heading = (level, text, id = null) => ({
  type: 'heading', attrs: { level, id }, content: text ? [{ type: 'text', text }] : [],
});
const paragraph = (text) => ({ type: 'paragraph', content: [{ type: 'text', text }] });
const tableWithHeading = (text) => ({
  type: 'table',
  content: [{ type: 'tableRow', content: [{ type: 'tableCell', content: [heading(2, text)] }] }],
});

/* Редактор в миниатюре: stampHeadingIds работает с editor.state и
   editor.view.dispatch — больше ему ничего не нужно. */
const fakeEditor = (content) => {
  const editor = {
    state: EditorState.create({ schema, doc: schema.nodeFromJSON({ type: 'doc', content }) }),
    dispatched: [],
  };
  editor.view = {
    dispatch: (tr) => {
      editor.dispatched.push(tr);
      editor.state = editor.state.apply(tr);
    },
  };
  return editor;
};

const headingIds = (state) => {
  const ids = [];
  state.doc.descendants((node) => {
    if (node.type.name === 'heading') ids.push(node.attrs.id);
  });
  return ids;
};

test('атрибут якоря в схеме: пишется в разметку и не переезжает при Enter посреди заголовка', () => {
  const [config] = WikiHeadingAnchor.config.addGlobalAttributes.call({});
  assert.deepEqual(config.types, ['heading']);
  const { id } = config.attributes;
  assert.deepEqual(id.renderHTML({ id: 'h-1x' }), { id: 'h-1x' });
  assert.deepEqual(id.renderHTML({ id: null }), {});
  assert.equal(id.keepOnSplit, false);
  assert.equal(id.parseHTML({ getAttribute: () => 'h-1x' }), 'h-1x');
  assert.equal(id.parseHTML({ getAttribute: () => 'два слова' }), null);
});

test('сохранение записывает в заголовки те же якоря, что выдала витрина', () => {
  const editor = fakeEditor([
    heading(1, 'Введение'),
    paragraph('текст'),
    heading(2, 'Тарифы'),
    tableWithHeading('В ячейке'),
    heading(3, 'Тарифы'),
    heading(4, 'Мелкий'),
  ]);
  // Что видела витрина до сохранения (тот же порядок, те же заголовки).
  const shown = assignHeadingIds([
    { text: 'Введение' }, { text: 'Тарифы' }, { text: 'Тарифы' }, { text: 'Мелкий' },
  ]);
  stampHeadingIds(editor);
  // Заголовок в ячейке якоря не получает — как и на витрине.
  assert.deepEqual(headingIds(editor.state), [shown[0], shown[1], null, shown[2], shown[3]]);
  // Мимо истории правок: ⌘Z не снимает якоря; и не правка текста — статья
  // от одних якорей несохранённой не становится.
  assert.equal(editor.dispatched.length, 1);
  assert.equal(editor.dispatched[0].getMeta('addToHistory'), false);
  assert.equal(editor.dispatched[0].getMeta(HEADING_ANCHOR_META), true);
});

test('заголовок старой статьи, переименованный в первой же правке, якорь не теряет', () => {
  /* Стенд 08.12.2026: на «Частые вопросы» сослались, пока у статьи не было
     якорей; в первой правке заголовок стал «Вопросы и ответы». Якоря ставятся
     при ОТКРЫТИИ статьи в редакторе — переименование их уже не меняет. */
  const linked = headingIdFromText('Частые вопросы');
  const editor = fakeEditor([heading(2, 'Частые вопросы'), paragraph('текст')]);
  stampHeadingIds(editor);                        // открытие редактора
  const at = 1;                                   // текст заголовка — сразу за его открытием
  editor.view.dispatch(editor.state.tr.insertText('Вопросы и ответы', at, at + 'Частые вопросы'.length));
  stampHeadingIds(editor);                        // сохранение
  assert.deepEqual(headingIds(editor.state), [linked]);
  assert.equal(editor.state.doc.firstChild.textContent, 'Вопросы и ответы');
});

test('переименованный заголовок якорь сохраняет, второе сохранение ничего не трогает', () => {
  const kept = headingIdFromText('Тарифы');
  const editor = fakeEditor([heading(2, 'Тарифы на 2027 год', kept)]);
  stampHeadingIds(editor);
  assert.deepEqual(headingIds(editor.state), [kept]);
  assert.equal(editor.dispatched.length, 0);
  assert.deepEqual(headingIdEdits(editor.state.doc), []);
});

test('у опустевшего заголовка якорь снимается — дубль в разметке не остаётся', () => {
  const editor = fakeEditor([heading(2, '', 'h-old'), heading(2, 'Тарифы')]);
  stampHeadingIds(editor);
  assert.deepEqual(headingIds(editor.state), [null, headingIdFromText('Тарифы')]);
});

/* ── Адрес ──────────────────────────────────────────────────────────────── */

const replaced = [];
const useLocation = (href) => {
  const url = new URL(href);
  globalThis.window = {
    location: { href: url.toString(), origin: url.origin, pathname: url.pathname, search: url.search },
    history: { state: null, replaceState: (state, title, next) => replaced.push(next) },
  };
  replaced.length = 0;
};

test('ссылка на заголовок для текста статьи — относительная, с якорем сырым', () => {
  assert.equal(buildRelativeHeadingLink('tarify', 'h-1x9k3'), '?view=wiki&article=tarify&heading=h-1x9k3');
  // Без якоря или с негодным — обычная ссылка на статью.
  assert.equal(buildRelativeHeadingLink('tarify', ''), '?view=wiki&article=tarify');
  assert.equal(buildRelativeHeadingLink('tarify', 'a b'), '?view=wiki&article=tarify');
  assert.equal(buildRelativeHeadingLink('', 'h-1x'), '');
});

test('заголовок из ссылки — только у своей ссылки на статью', () => {
  useLocation('https://icorehub.kz/?view=wiki&article=tarify');
  assert.equal(readHeadingFromHref('?view=wiki&article=shtrafy&heading=h-1x'), 'h-1x');
  assert.equal(readHeadingFromHref('https://icorehub.kz/?view=wiki&article=shtrafy&heading=h-1x'), 'h-1x');
  assert.equal(readHeadingFromHref('?view=wiki&article=shtrafy'), '');
  assert.equal(readHeadingFromHref('https://example.com/?view=wiki&article=shtrafy&heading=h-1x'), '');
  assert.equal(readHeadingFromSearch('?view=wiki&article=shtrafy&heading=h-1x'), 'h-1x');
  // Метка без статьи ни на что не указывает.
  assert.equal(readHeadingFromSearch('?view=wiki&heading=h-1x'), '');
});

test('адресная строка: заголовок пишется со статьёй и снимается со сменой статьи', () => {
  useLocation('https://icorehub.kz/?view=wiki');
  syncArticleDeepLink('tarify', 'h-1x');
  assert.equal(replaced.at(-1), '/?view=wiki&article=tarify&heading=h-1x');

  useLocation('https://icorehub.kz/?view=wiki&article=tarify&heading=h-1x');
  syncArticleDeepLink('shtrafy');
  assert.equal(replaced.at(-1), '/?view=wiki&article=shtrafy');

  useLocation('https://icorehub.kz/?view=wiki&article=tarify&heading=h-1x');
  syncArticleDeepLink(null, 'h-1x');
  assert.equal(replaced.at(-1), '/?view=wiki');
});

/* ── Цепочка статей ─────────────────────────────────────────────────────── */

test('по ссылке на заголовок статья открывается на нём, возврат — на позицию чтения', () => {
  const start = openTrail('tarify');
  const there = pushTrail(start, 'shtrafy', { title: 'Тарифы', scrollTop: 640 }, { heading: 'h-1x' });
  assert.deepEqual(trailTop(there), { slug: 'shtrafy', heading: 'h-1x' });
  // Дальше по сети: «Штрафы» отдают заголовок — возврат в них ведёт туда,
  // где оборвали чтение, а не снова к заголовку.
  const further = pushTrail(there, 'bonusy', { title: 'Штрафы', scrollTop: 1200 });
  const back = popTrail(further);
  assert.equal(trailTop(back).heading, undefined);
  assert.equal(trailTop(back).scrollTop, 1200);
});

test('ссылка на заголовок уже пройденной статьи — к заголовку, а не на прежнюю позицию', () => {
  const trail = pushTrail(
    pushTrail(openTrail('tarify'), 'shtrafy', { title: 'Тарифы', scrollTop: 640 }),
    'tarify', { title: 'Штрафы', scrollTop: 90 }, { heading: 'h-2y' },
  );
  assert.equal(trail.length, 1);
  assert.equal(trailTop(trail).heading, 'h-2y');
  assert.equal(trailTop(trail).scrollTop, 0);
  // Без заголовка возврат по-прежнему ведёт на позицию чтения.
  const plain = pushTrail(
    pushTrail(openTrail('tarify'), 'shtrafy', { title: 'Тарифы', scrollTop: 640 }),
    'tarify', { title: 'Штрафы' },
  );
  assert.equal(trailTop(plain).scrollTop, 640);
});

test('редактор ставит якоря при открытии статьи, и это не делает её несохранённой', async () => {
  /* Само правило проверено выше на схеме; здесь — что редактор его зовёт в
     нужный момент. Без вызова при открытии переименование старого заголовка в
     первой же правке обрывало бы ссылки на него (стенд 08.12.2026). */
  const { readFile } = await import('node:fs/promises');
  const src = (await readFile(new URL('../src/components/wiki/WikiEditor.jsx', import.meta.url), 'utf8'))
    .replace(/\s+/g, ' ');
  assert.ok(src.includes('onCreate: ({ editor: ed }) => stampHeadingIds(ed),'));
  assert.ok(src.includes('if (transaction?.getMeta(HEADING_ANCHOR_META)) return; setDirty(true);'));
  assert.ok(src.includes('stampHeadingIds(editor); const payload = {'));
});

/* ── Окно «Ссылка на статью»: только опубликованные ─────────────────────── */

const ARTICLES = [
  { id: 1, slug: 'tarify', title: 'Тарифы', status: 'published' },
  { id: 2, slug: 'tarify-chernovik', title: 'Тарифы (черновик)', status: 'draft' },
  { id: 3, slug: 'tarify-soglasovanie', title: 'Тарифы на согласовании', status: 'on_approval' },
  { id: 4, slug: 'tarify-proverka', title: 'Тарифы требуют проверки', status: 'requires_verification' },
  { id: 5, slug: 'tarify-2024', title: 'Тарифы 2024', status: 'archived' },
  { id: 6, slug: 'tarify-2023', title: 'Тарифы 2023', status: 'expired' },
  { id: 7, slug: 'shtrafy', title: 'Штрафы', status: 'published' },
  { id: 8, slug: 'nabrosok', title: 'Набросок', status: 'draft' },
];

test('окно ссылки: черновики и архивные не показываются — по корзинам вики', () => {
  /* Владелец 08.12.2026: «черновики и архивные не показывать». Корзина
     «Черновики» вики — draft, on_approval, requires_verification; «Архив» —
     archived, expired (wiki/schema.py, ARTICLE_BUCKETS). */
  const { rows } = linkTargetRows(ARTICLES, null, '');
  assert.deepEqual(rows.map((row) => row.slug), ['tarify', 'shtrafy']);
  assert.deepEqual(
    linkTargetRows(ARTICLES, null, 'тариф').rows.map((row) => row.slug), ['tarify']);
  for (const status of ['draft', 'on_approval', 'requires_verification', 'archived', 'expired', undefined]) {
    assert.equal(isLinkTarget({ id: 9, slug: 'x', status }), false, String(status));
  }
});

test('окно ссылки: правимая статья себя не предлагает, поиск и по слагу', () => {
  assert.deepEqual(linkTargetRows(ARTICLES, 1, '').rows.map((row) => row.slug), ['shtrafy']);
  assert.deepEqual(linkTargetRows(ARTICLES, null, 'shtr').rows.map((row) => row.slug), ['shtrafy']);
  assert.equal(linkTargetRows(ARTICLES, null, '', 1).rows.length, 1);
});

test('окно ссылки: нашёлся только черновик — так и сказано, а не «ничего»', () => {
  assert.deepEqual(linkTargetRows(ARTICLES, null, 'набросок'), { rows: [], onlyHidden: true });
  assert.deepEqual(linkTargetRows(ARTICLES, null, 'бонусы'), { rows: [], onlyHidden: false });
  // Нашлась опубликованная — оговорки нет, даже если черновики тоже подходят.
  assert.equal(linkTargetRows(ARTICLES, null, 'тариф').onlyHidden, false);
});

