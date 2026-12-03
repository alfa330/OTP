import { useSyncExternalStore } from 'react';

/*
 * «Сейчас» с шагом 30 секунд — для таймеров SLA на карточках доски и в карточке заявки.
 * Один таймер на страницу, сколько бы карточек ни подписалось; без подписчиков он стоит.
 */
let current = Date.now();
let timer = null;
const listeners = new Set();

const tick = () => {
  current = Date.now();
  listeners.forEach((listener) => listener());
};

const subscribe = (listener) => {
  listeners.add(listener);
  if (!timer) {
    current = Date.now();
    timer = setInterval(tick, 30000);
  }
  return () => {
    listeners.delete(listener);
    if (!listeners.size && timer) {
      clearInterval(timer);
      timer = null;
    }
  };
};

const snapshot = () => current;

export default function useMinuteNow() {
  return useSyncExternalStore(subscribe, snapshot, snapshot);
}
