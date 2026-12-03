import React, { useState } from 'react';
import {
  SLA_PAUSE_REASONS,
  SLA_UPDATE_EVERY,
  formatSlaMinutes,
  formatSlaMoment,
  parseSlaDate,
  pauseReasonLabel,
  slaCountsWorkHours,
  slaStages,
} from './helpdeskSla';
import useMinuteNow from './useMinuteNow';
import './helpdesk-ticket.css';

/*
 * Блок SLA в карточке заявки в IT (IC-4, ТЗ §4, §7, §8; владелец 03.12.2026: «SLA нужно сделать
 * обязательно… Надо расположить все удобно и понятно»). Три срока строками — что, до скольки,
 * как сейчас; «Ожидание» — пауза с причиной; кнопки — только тем, кто ведёт заявку в IT.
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
  const [pauseOpen, setPauseOpen] = useState(false);
  const [reason, setReason] = useState('');
  const [comment, setComment] = useState('');
  const sla = task?.it_sla;
  if (!sla?.level) return null;
  const stages = slaStages(sla, now);
  const pausedAt = parseSlaDate(sla.paused_at);
  const isOpen = OPEN_STATUSES.has(task?.status);
  const restoreRunning = stages.some((stage) => stage.key === 'restore' && !stage.doneAt);
  const act = async (action, payload) => {
    const ok = await onAction?.(task, action, payload);
    if (ok !== false && action === 'pause') {
      setPauseOpen(false);
      setReason('');
      setComment('');
    }
  };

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
      <p className="tv-sla-note">Обновлять статус заявки: {SLA_UPDATE_EVERY[sla.level]}</p>

      {canAct && isOpen && !pauseOpen && (
        <div className="tv-sla-actions">
          {pausedAt ? (
            <button type="button" className="tv-btn tv-btn-emerald" disabled={busy} onClick={() => act('resume')}>
              Продолжить — снять паузу
            </button>
          ) : (
            <button type="button" className="tv-btn tv-btn-ghost" disabled={busy} onClick={() => setPauseOpen(true)}>
              Ожидание…
            </button>
          )}
          {restoreRunning && !pausedAt && (
            <button type="button" className="tv-btn tv-btn-indigo" disabled={busy} onClick={() => act('restored')}>
              Работа восстановлена
            </button>
          )}
        </div>
      )}

      {canAct && isOpen && pauseOpen && !pausedAt && (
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
            placeholder="Что именно ждём (необязательно)"
            aria-label="Что именно ждём"
            onChange={(event) => setComment(event.target.value)}
          />
          <div className="tv-sla-actions">
            <button
              type="button"
              className="tv-btn tv-btn-amber"
              disabled={busy || !reason}
              onClick={() => act('pause', { reason, comment })}
            >
              Поставить на паузу
            </button>
            <button type="button" className="tv-btn tv-btn-ghost" disabled={busy} onClick={() => setPauseOpen(false)}>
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
