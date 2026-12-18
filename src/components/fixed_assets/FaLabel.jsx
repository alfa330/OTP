import React, { useMemo, useState } from 'react';
import { Download, Loader2, Printer } from 'lucide-react';
import { IosHint, IosSegmented, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import { saveBlob } from './fixedAssetsMeta';
import { ErrorNote } from './fixedAssetsUi';
import {
    LABEL_FONT, LABEL_SIZES, browserMeasure, labelFileName, labelLayout, labelPng, labelSize, printLabel, saveLabelSize,
    savedLabelSize,
} from './barcodeLabel.js';

/*
 * Наклейка ОС в окне раздела: предпросмотр, размер рулона, «Скачать» (PNG) и «Печать». Открывается
 * вторым уровнем того же окна — формы приёма или карточки ОС (IosModal onBack), а не окном поверх окна.
 *
 * useLabel держит размер и действия, FaLabelPanel рисует тело уровня, LabelActions — его подвал.
 * onUsed(code) — наклейку напечатали или скачали: форма приёма запоминает такой код (barcodeLabel.js,
 * rememberPrinted), чтобы после закрытия без сохранения он вернулся в форму.
 */

// Предпросмотр — в пропорциях настоящего размера: 43 × 25 на экране заметно меньше 58 × 40.
const PREVIEW_PX_PER_MM = 6;

export function useLabel({ code, inventoryNumber, name, toast, onUsed }) {
    const [size, setSizeState] = useState(savedLabelSize);
    const [busy, setBusy] = useState('');
    const layout = useMemo(
        () => labelLayout({ code, inventoryNumber, name, size: labelSize(size), measure: browserMeasure() }),
        [code, inventoryNumber, name, size],
    );
    const setSize = (value) => {
        setSizeState(value);
        saveLabelSize(value);
    };
    const input = { code, inventoryNumber, name, size: labelSize(size) };
    const download = async () => {
        setBusy('download');
        try {
            const blob = await labelPng(input);
            saveBlob({ data: blob }, labelFileName(input));
            onUsed?.(layout.text);
        } catch (error) {
            toast?.(error?.message || 'Наклейка не скачалась — попробуйте ещё раз', 'error');
        } finally {
            setBusy('');
        }
    };
    const print = async () => {
        setBusy('print');
        try {
            await printLabel(layout);
            onUsed?.(layout.text);
        } catch {
            toast?.('Окно печати не открылось — скачайте наклейку и напечатайте файл', 'error');
        } finally {
            setBusy('');
        }
    };
    return { size, setSize, layout, busy, download, print };
}

/* Наклейка как она выйдет: SVG в миллиметрах, тот же, что уходит на печать. */
export function LabelPreview({ layout, className = '' }) {
    return (
        <svg viewBox={`0 0 ${layout.width} ${layout.height}`} role="img" className={`block h-auto w-full ${className}`}
             aria-label={layout.text ? `Наклейка, штрихкод ${layout.text}` : 'Наклейка'}>
            <rect width={layout.width} height={layout.height} fill="#fff" />
            <g fill="#000" shapeRendering="crispEdges">
                {layout.bars.map((bar) => <rect key={`${bar.x}`} x={bar.x} y={bar.y} width={bar.w} height={bar.h} />)}
            </g>
            <g fill="#000" fontFamily={LABEL_FONT}>
                {layout.texts.map((item) => (
                    <text key={`${item.x}-${item.y}`} x={item.x} y={item.y} fontSize={item.size} fontWeight={item.bold ? 700 : 400}
                          textAnchor={item.anchor}>
                        {item.text}
                    </text>
                ))}
            </g>
        </svg>
    );
}

export function FaLabelPanel({ label }) {
    const { layout, size, setSize } = label;
    return (
        <div className="space-y-5">
            <div className="grid place-items-center rounded-2xl bg-slate-100 px-4 py-8">
                <div className="overflow-hidden rounded-[8px] bg-white shadow-[0_1px_2px_rgba(15,23,42,0.08),0_8px_24px_rgba(15,23,42,0.10)] ring-1 ring-slate-900/5"
                     style={{ width: `min(100%, ${layout.width * PREVIEW_PX_PER_MM}px)` }}>
                    <LabelPreview layout={layout} />
                </div>
            </div>
            <div className="space-y-1.5">
                <div className="flex items-center gap-1.5 px-1 text-[13px] font-medium text-slate-500">
                    Размер наклейки, мм
                    <IosHint text="Как у рулона в принтере наклеек: наклейка печатается ровно в этот размер. Выбранный размер запомнится." />
                </div>
                <IosSegmented stretch slide value={size} onChange={setSize} ariaLabel="Размер наклейки, мм"
                              options={LABEL_SIZES.map((item) => ({ value: item.value, label: item.label }))} />
            </div>
            {!layout.ok && <ErrorNote text="Этот код на наклейку такого размера не помещается — выберите размер больше" />}
        </div>
    );
}

export function LabelActions({ label }) {
    const { busy, layout, download, print } = label;
    const blocked = !layout.ok || Boolean(busy);
    return (
        <>
            <button type="button" className={iosBtnSecondary} onClick={download} disabled={blocked}>
                {busy === 'download' ? <Loader2 size={14} className="animate-spin" /> : <Download size={14} />} Скачать
            </button>
            <button type="button" className={iosBtnPrimary} onClick={print} disabled={blocked}>
                {busy === 'print' ? <Loader2 size={14} className="animate-spin" /> : <Printer size={14} />} Печать
            </button>
        </>
    );
}
