import React, { useState } from 'react';
import {
  SLA_LEVELS,
  SLA_PAUSE_REASONS,
  SLA_UPDATE_EVERY,
  formatSlaMinutes,
  formatSlaMoment,
  parseSlaDate,
  pauseReasonLabel,
  slaCountsWorkHours,
  slaPauseReady,
  slaRelevelReady,
  slaStages,
  slaSupportsRelevel,
} from './helpdeskSla';
import useMinuteNow from './useMinuteNow';
import './helpdesk-ticket.css';

/*
 * Блок SLA в карточке заявки в IT (IC-4, ТЗ §4, §7, §8, §9; владелец 03.12.2026: «SLA нужно сделать
 * обязательно… Надо расположить все удобно и понятно»). Три срока строками — что, до скольки,
 * как сейчас; «Ожидание» — пауза с причиной («ждём пользователя» — с вопросом заявителю: он
 * приходит ему в задачу, ответ снимает паузу); «Изменить уровень» — с комментарием, который
 * получит заявитель. Кнопки — только тем, кто ведёт заявку в IT.
 */
const OPEN_STATUSES = new Set(['assigned', 'in_progress', 'returned']);
const DONE_WORD = { response: 'взята', restore: 'восстановлено', solve: 'решено' };

function stageText(stage, now) {
  if (stage.state === 'done') return `✓ ${DONE_WORD[stage.key]} ${formatSlaMoment(stage.doneAt, now)}`;
  if (stage.state === 'late') return `с опозданием · ${formatSlaMoment(stage.doneAt, now)}`;
  if (stage.state === 'overdue') return `просрочено на ${formatSlaMinutes(-stage.left)}`;
  if (stage.state === 'paused') return `пауза · осталось ${formatSlaMinutes(stage.left)}`;
  return `осталось ${formatSlaMinutes(stage.left)}`;
}

const HelpdeskSlaBlock = ({ task, canAct = false, busy = false, onAction }) => {
  const now = new Date(useMinuteNow());
  const [form, setForm] = useState('');
  const [reason, setReason] = useState('');
  const [comment, setComment] = useState('');
  const [nextLevel, setNextLevel] = useState('');
  const [levelNote, setLevelNote] = useState('');
  const sla = task?.it_sla;
  if (!sla?.level) return null;
  const stages = slaStages(sla, now);
  const pausedAt = parseSlaDate(sla.paused_at);
  const levelChangedAt = parseSlaDate(sla.level_changed_at);
  const isOpen = OPEN_STATUSES.has(task?.status);
  const restoreRunning = stages.some((stage) => stage.key === 'restore' && !stage.doneAt);
  // Сервер со сменой уровня отдаёт историю уровня (level_from, пусть и пустую). Фронт выходит на сайт
  // раньше сервера — до его выкладки кнопки нет, иначе она отвечала бы «Неизвестное действие».
  const canRelevel = slaSupportsRelevel(sla);
  const closeForm = () => {
    setForm('');
    setReason('');
    setComment('');
    setNextLevel('');
    setLevelNote('');
  };
  const act = async (action, payload) => {
    const ok = await onAction?.(task, action, payload);
    if (ok !== false && (action === 'pause' || action === 'relevel')) closeForm();
  };
  const askingUser = reason === 'user';

  return (
    <div className="tv-sla-block">
      <p className="tv-block-label">
        SLA · {sla.level} · {slaCountsWorkHours(sla.level) ? 'в часы IT 9:00–21:00' : 'круглосуточно'}
      </p>
      {/* На телефоне подпись — над подложкой, содержимое — на белой подложке, как «Описание». */}
      <div className="tv-sla-card">
      <div className="tv-sla-rows">
        {stages.map((stage) => (
          <div key={stage.key} className="tv-sla-row">
            <span className="tv-sla-name">{stage.label}</span>
            <span className="tv-sla-due">до {formatSlaMoment(stage.due, now)}</span>
            <span className={`tv-sla-state is-${stage.state}`}>{stageText(stage, now)}</span>
          </div>
        ))}
      </div>
      {pausedAt && (
        <p className="tv-sla-pause">
          <b>Ожидание:</b> {pauseReasonLabel(sla.pause_reason)} · с {formatSlaMoment(pausedAt, now)} — таймер стоит
          {sla.pause_comment ? <span className="tv-sla-pause-comment">{sla.pause_comment}</span> : null}
        </p>
      )}
      {sla.level_from && (
        <p className="tv-sla-pause tv-sla-level-change">
          <b>Уровень изменён:</b> {sla.level_from} → {sla.level}
          {levelChangedAt ? ` · ${formatSlaMoment(levelChangedAt, now)}` : ''}
          {sla.level_note ? <span className="tv-sla-pause-comment">«{sla.level_note}»</span> : null}
        </p>
      )}
      <p className="tv-sla-note">Обновлять статус заявки: {SLA_UPDATE_EVERY[sla.level]}</p>

      {canAct && isOpen && !form && (
        <div className="tv-sla-actions">
          {pausedAt ? (
            <button type="button" className="tv-btn tv-btn-emerald" disabled={busy} onClick={() => act('resume')}>
              Продолжить — снять паузу
            </button>
          ) : (
            <button type="button" className="tv-btn tv-btn-ghost" disabled={busy} onClick={() => setForm('pause')}>
              Ожидание…
            </button>
          )}
          {restoreRunning && !pausedAt && (
            <button type="button" className="tv-btn tv-btn-indigo" disabled={busy} onClick={() => act('restored')}>
              Работа восстановлена
            </button>
          )}
          {canRelevel && (
            <button type="button" className="tv-btn tv-btn-ghost" disabled={busy} onClick={() => setForm('relevel')}>
              Изменить уровень…
            </button>
          )}
        </div>
      )}

      {canAct && isOpen && form === 'pause' && !pausedAt && (
        <div className="tv-sla-pause-form">
          <p className="tv-sla-form-title">Почему ждём? Таймер встанет, сроки сдвинутся на время паузы.</p>
          <div className="tv-composer-segmented" role="group" aria-label="Причина ожидания">
            {SLA_PAUSE_REASONS.map((option) => (
              <button
                key={option.value}
                type="button"
                className={reason === option.value ? 'is-active' : ''}
                aria-pressed={reason === option.value}
                onClick={() => setReason(option.value)}
              >
                {option.label}
              </button>
            ))}
          </div>
          <input
            className="tv-input"
            value={comment}
            maxLength={500}
            placeholder={askingUser ? 'Что нужно от заявителя' : 'Что именно ждём (необязательно)'}
            aria-label={askingUser ? 'Что нужно от заявителя' : 'Что именно ждём'}
            onChange={(event) => setComment(event.target.value)}
          />
          {askingUser && canRelevel && (
            <p className="tv-sla-note">Заявитель получит вопрос в задаче и в Telegram; его ответ снимет паузу сам.</p>
          )}
          <div className="tv-sla-actions">
            <button
              type="button"
              className="tv-btn tv-btn-amber"
              disabled={busy || !slaPauseReady(reason, comment)}
              onClick={() => act('pause', { reason, comment })}
            >
              Поставить на паузу
            </button>
            <button type="button" className="tv-btn tv-btn-ghost" disabled={busy} onClick={closeForm}>
              Отмена
            </button>
          </div>
        </div>
      )}

      {canAct && isOpen && canRelevel && form === 'relevel' && (
        <div className="tv-sla-pause-form">
          <p className="tv-sla-form-title">Новый уровень — невыполненные сроки пересчитаются от создания заявки.</p>
          <div className="tv-composer-segmented" role="group" aria-label="Новый уровень">
            {SLA_LEVELS.map((value) => (
              <button
                key={value}
                type="button"
                className={nextLevel === value ? 'is-active' : ''}
                aria-pressed={nextLevel === value}
                disabled={value === sla.level}
                title={value === sla.level ? 'Текущий уровень' : undefined}
                onClick={() => setNextLevel(value)}
              >
                {value}
              </button>
            ))}
          </div>
          <input
            className="tv-input"
            value={levelNote}
            maxLength={500}
            placeholder="Почему меняете — увидит заявитель"
            aria-label="Почему меняете уровень"
            onChange={(event) => setLevelNote(event.target.value)}
          />
          <div className="tv-sla-actions">
            <button
              type="button"
              className="tv-btn tv-btn-indigo"
              disabled={busy || !slaRelevelReady(sla.level, nextLevel, levelNote)}
              onClick={() => act('relevel', { level: nextLevel, comment: levelNote })}
            >
              Изменить уровень
            </button>
            <button type="button" className="tv-btn tv-btn-ghost" disabled={busy} onClick={closeForm}>
              Отмена
            </button>
          </div>
        </div>
      )}
      </div>
    </div>
  );
};

export default HelpdeskSlaBlock;
