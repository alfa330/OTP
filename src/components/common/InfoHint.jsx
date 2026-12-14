import React, { useCallback, useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import FaIcon from './FaIcon';
import { clickClosesHint, hoverOpensHint } from './infoHintPress';

/**
 * «i» в кружке: прячет пояснение, чтобы оно не занимало место постоянно.
 *
 * Две вещи здесь сделаны не «как проще», а по следам реальных жалоб.
 *
 * 1. ОТКРЫВАЕТСЯ ПО НАВЕДЕНИЮ. Подсказка на то и подсказка, что читается
 *    мимоходом: требовать клик — значит требовать решения «стоит ли оно того»
 *    ещё до того, как человек увидел текст. Клик тоже работает и нужен по делу:
 *    на телефоне наведения не существует вовсе, и подсказка, живущая только на
 *    hover, там недоступна.
 *
 * 2. РИСУЕТСЯ ПОРТАЛОМ В BODY с координатами от кнопки. Раньше поповер лежал
 *    внутри потока с absolute — и внутри модалки её же скроллящееся тело его
 *    обрезало, а раскрытие раздвигало границы окна. С fixed-координатами от
 *    getBoundingClientRect он не влияет на разметку вообще: ничего не двигается
 *    и ничего не обрезается.
 *
 * 3. НА ТЕЛЕФОНЕ ОТКРЫВАЕТСЯ С ПЕРВОГО КАСАНИЯ. Одно касание — это цепочка
 *    «наведение (его достраивает браузер) → фокус → клик». Пока подсказка
 *    открывалась и от наведения, и от фокуса, клик следом её закрывал: «i»
 *    срабатывал только со второго раза. Поэтому наведение слушаем у одной мыши,
 *    а клик закрывает лишь то, что было открыто ещё до нажатия (правила — в
 *    infoHintPress.js). Касание мимо подсказку закрывает само: Safari на iPhone
 *    кнопку по касанию не фокусирует, и blur там не приходит.
 *
 * Координаты живут ровно пока поповер открыт: при скролле и ресайзе они
 * устаревают, поэтому там подсказка закрывается, а не уезжает от своей кнопки.
 *
 * Props:
 *  - title: заголовок (необязательно)
 *  - text: текст подсказки строкой (альтернатива children)
 *  - children: содержимое подсказки
 *  - side: 'left' | 'right' — к какому краю кнопки прижимать
 *  - trigger: своё содержимое кнопки вместо «i» (например, «×2» у повторной
 *    номинации доски почёта) — поведение то же: наведение мышью, касание,
 *    фокус; triggerClassName — её вид, ariaLabel — подпись для читалки
 */

// Потолок ширины, а не ширина: подсказка «Ровно 12 цифр» в пузыре на 288 пикселей
// выглядит как ошибка вёрстки. Реальная ширина подгоняется под текст, а по этому
// значению считается безопасное положение до того, как пузырь измерен.
const MAX_WIDTH = 288;
const MARGIN = 8;
// Задержка перед закрытием: без неё поповер исчезает, пока курсор до него едет.
const CLOSE_DELAY_MS = 120;

const InfoHint = ({
  title = '', text = '', children, side = 'right', className = '', trigger = null, triggerClassName = '',
  ariaLabel = 'Подробнее',
}) => {
  const [pos, setPos] = useState(null);
  const btnRef = useRef(null);
  const popRef = useRef(null);
  const closeTimer = useRef(null);
  // Открыта ли была подсказка в момент нажатия указателем; null — нажатия не было.
  const openOnPress = useRef(null);
  const popId = useId();
  const open = pos !== null;

  const cancelClose = useCallback(() => {
    if (closeTimer.current) {
      clearTimeout(closeTimer.current);
      closeTimer.current = null;
    }
  }, []);

  const close = useCallback(() => {
    cancelClose();
    setPos(null);
  }, [cancelClose]);

  const closeSoon = useCallback(() => {
    cancelClose();
    closeTimer.current = setTimeout(() => setPos(null), CLOSE_DELAY_MS);
  }, [cancelClose]);

  const place = useCallback(() => {
    const el = btnRef.current;
    if (!el) return;
    const rect = el.getBoundingClientRect();
    // По горизонтали прижимаем к нужному краю кнопки и не даём вылезти за экран.
    const raw = side === 'left' ? rect.left : rect.right - MAX_WIDTH;
    const left = Math.max(MARGIN, Math.min(raw, window.innerWidth - MAX_WIDTH - MARGIN));
    // Сверху места мало — разворачиваем вниз.
    const below = window.innerHeight - rect.bottom;
    const flipUp = below < 180 && rect.top > below;
    cancelClose();
    setPos({ left, top: flipUp ? rect.top - MARGIN : rect.bottom + MARGIN, flipUp });
  }, [side, cancelClose]);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = (event) => { if (event.key === 'Escape') close(); };
    const onPressOutside = (event) => {
      if (btnRef.current?.contains(event.target) || popRef.current?.contains(event.target)) return;
      close();
    };
    // capture: подсказка должна закрыться при скролле ЛЮБОГО контейнера,
    // а не только окна — внутри модалки скроллится её тело. Кроме самого
    // пузыря: длинную подсказку, ограниченную по высоте, листают внутри.
    const onScroll = (event) => {
      if (popRef.current?.contains(event.target)) return;
      close();
    };
    window.addEventListener('scroll', onScroll, true);
    window.addEventListener('resize', close);
    document.addEventListener('keydown', onKey);
    document.addEventListener('pointerdown', onPressOutside, true);
    return () => {
      window.removeEventListener('scroll', onScroll, true);
      window.removeEventListener('resize', close);
      document.removeEventListener('keydown', onKey);
      document.removeEventListener('pointerdown', onPressOutside, true);
    };
  }, [open, close]);

  useEffect(() => cancelClose, [cancelClose]);

  /* Ширину и высоту пузырь берёт по содержимому, а знаем мы их только после
     отрисовки. Поэтому позиция уточняется один раз: прижать к правому краю
     кнопки и не дать вылезти за экран можно только по фактическому размеру.

     По высоте — то же. Прикидка в place() («снизу меньше 180 px — вверх»)
     верна для коротких подсказок, а длинная (перечень пунктов ТЗ у брифа
     продакшна) уходила за нижний край окна, и прочитать хвост было нельзя:
     прокрутка закрывает подсказку. Не влезает в выбранную сторону, а в другую
     влезает или там места больше — раскрываем туда; не влезает нигде —
     ограничиваем высотой, и пузырь листается сам. */
  useLayoutEffect(() => {
    if (!pos || pos.measured) return;
    const pop = popRef.current;
    const btn = btnRef.current;
    if (!pop || !btn) return;
    const box = pop.getBoundingClientRect();
    const rect = btn.getBoundingClientRect();
    const raw = side === 'left' ? rect.left : rect.right - box.width;
    const left = Math.max(MARGIN, Math.min(raw, window.innerWidth - box.width - MARGIN));
    const below = window.innerHeight - rect.bottom - MARGIN * 2;
    const above = rect.top - MARGIN * 2;
    const roomFor = (up) => (up ? above : below);
    let flipUp = pos.flipUp;
    if (box.height > roomFor(flipUp)
        && (box.height <= roomFor(!flipUp) || roomFor(!flipUp) > roomFor(flipUp))) {
      flipUp = !flipUp;
    }
    const room = roomFor(flipUp);
    setPos({
      ...pos,
      left: Math.abs(left - pos.left) > 1 ? left : pos.left,
      top: flipUp ? rect.top - MARGIN : rect.bottom + MARGIN,
      flipUp,
      maxHeight: box.height > room ? Math.max(120, Math.floor(room)) : undefined,
      measured: true,
    });
  }, [pos, side]);

  const body = text || children;

  return (
    <span className={`relative inline-flex ${className}`}>
      <button
        ref={btnRef}
        type="button"
        aria-label={ariaLabel}
        aria-expanded={open}
        aria-controls={popId}
        onPointerEnter={(event) => { if (hoverOpensHint(event.pointerType)) place(); }}
        onPointerLeave={(event) => { if (hoverOpensHint(event.pointerType)) closeSoon(); }}
        onPointerDown={() => { openOnPress.current = open; }}
        onFocus={place}
        onBlur={() => { openOnPress.current = null; close(); }}
        onClick={(event) => {
          // Клик — для тач-устройств и клавиатуры: там наведения нет.
          event.preventDefault();
          const closes = clickClosesHint({ openOnPress: openOnPress.current, open });
          openOnPress.current = null;
          if (closes) close(); else place();
        }}
        className={trigger ? triggerClassName : `inline-flex h-5 w-5 items-center justify-center rounded-full border text-[11px] transition ${
          open
            ? 'border-indigo-400 bg-indigo-500 text-white shadow-sm'
            : 'border-slate-300 bg-white text-slate-500 hover:border-indigo-300 hover:text-indigo-600'
        }`}
      >
        {trigger || <FaIcon className="fas fa-circle-info" aria-hidden="true" />}
      </button>
      {open && typeof document !== 'undefined' && createPortal(
        <div
          ref={popRef}
          id={popId}
          role="tooltip"
          onMouseEnter={cancelClose}
          onMouseLeave={closeSoon}
          style={{
            position: 'fixed',
            left: pos.left,
            // Раскрытый вверх пузырь прижат нижним краем, а не сдвинут через
            // translateY(-100%): анимация появления сама задаёт transform и на
            // свои 0,2 с перекрывала сдвиг — пузырь мелькал вниз от кнопки.
            top: pos.flipUp ? undefined : pos.top,
            bottom: pos.flipUp ? Math.max(MARGIN, window.innerHeight - pos.top) : undefined,
            width: 'max-content',
            maxWidth: `min(${MAX_WIDTH}px, calc(100vw - 16px))`,
            maxHeight: pos.maxHeight,
            overflowY: pos.maxHeight ? 'auto' : undefined,
            overscrollBehavior: pos.maxHeight ? 'contain' : undefined,
          }}
          className="z-[200] rounded-2xl border border-slate-200/80 bg-white/95 p-3.5 text-left text-xs leading-5 text-slate-600 shadow-xl ring-1 ring-black/5 backdrop-blur motion-safe:animate-popover-in"
        >
          {title ? <div className="mb-1 text-[13px] font-semibold text-slate-800">{title}</div> : null}
          {body}
        </div>,
        document.body,
      )}
    </span>
  );
};

/* Пояснение из нескольких строк «Название — смысл»: по строке на вариант,
   название жирным — так же читаются подсказки выбора в «Оплате счетов». */
export const InfoHintLines = ({ lines = [] }) => (
  <div className="space-y-1">
    {lines.map((line) => {
      const [name, ...rest] = String(line).split(' — ');
      return (
        <div key={line}>
          {rest.length
            ? <><span className="font-semibold text-slate-800">{name}</span> — {rest.join(' — ')}</>
            : line}
        </div>
      );
    })}
  </div>
);

export default InfoHint;
