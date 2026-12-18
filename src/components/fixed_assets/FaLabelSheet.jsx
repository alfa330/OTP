import React, { useMemo, useState } from 'react';
import { Loader2, Printer } from 'lucide-react';
import { IosHint, IosModal, IosSegmented, iosBtnPrimary, iosBtnSecondary } from '../ui/ios';
import { countText } from './fixedAssetsMeta';
import { ErrorNote } from './fixedAssetsUi';
import {
    LABEL_SIZES, SHEET_PAPER, browserMeasure, labelLayout, labelSize, labelSvg, printLabelSheet, saveLabelSize, savedLabelSize,
    sheetCell, sheetGrid, sheetPages,
} from './barcodeLabel.js';

/*
 * «Наклейки на листе»: выбранные ОС сотрудника — наклейками на обычном листе A4 (владелец 18.12.2026: «на одном
 * листе штрихкоды с черными рамками, начинаться сверху слева, не выходить за рамки принта принтера»). Каждая
 * наклейка — в рамке, по ней режут; сетка — от левого верхнего угла, поля листа 10 мм (barcodeLabel.js,
 * labelSheetHtml). Размер наклейки — тот же выбор, что у одиночной наклейки, и запоминается так же.
 *
 * Штрихкод — тот, что в карточке: у ОС из 1С — код 1С, у новых — код портала. ОС без штрихкода на лист не
 * попадает: про них сказано отдельно.
 */
const LABEL_FORMS = ['наклейка', 'наклейки', 'наклеек'];
const SHEET_FORMS = ['лист', 'листа', 'листов'];
const PREVIEW_WIDTH = 300;

export default function FaLabelSheet({ open, assets = [], title = 'Наклейки', onClose, toast }) {
    const [size, setSizeState] = useState(savedLabelSize);
    const [busy, setBusy] = useState(false);
    const measure = useMemo(() => browserMeasure(), []);
    const { layouts, noCode, tooBig } = useMemo(() => {
        const made = [];
        const bare = [];
        const big = [];
        assets.forEach((asset) => {
            if (!asset.barcode) {
                bare.push(asset);
                return;
            }
            const layout = labelLayout({ code: asset.barcode, inventoryNumber: asset.inventory_number, name: asset.name, size: labelSize(size), measure });
            if (layout.ok) made.push(layout);
            else big.push(asset);
        });
        return { layouts: made, noCode: bare, tooBig: big };
    }, [assets, size, measure]);
    const grid = sheetGrid(labelSize(size));
    const pages = sheetPages(layouts, grid);
    const scale = PREVIEW_WIDTH / SHEET_PAPER.width;

    const setSize = (value) => {
        setSizeState(value);
        saveLabelSize(value);
    };
    const print = async () => {
        setBusy(true);
        try {
            await printLabelSheet(layouts, { title });
        } catch {
            toast?.('Окно печати не открылось — попробуйте ещё раз', 'error');
        } finally {
            setBusy(false);
        }
    };

    return (
        <IosModal
            open={open}
            onClose={onClose}
            title="Наклейки на листе"
            subtitle={layouts.length ? `${countText(layouts.length, LABEL_FORMS)} · ${countText(pages.length, SHEET_FORMS)} A4` : ''}
            maxWidth="max-w-md"
            footer={(
                <>
                    <button type="button" className={iosBtnSecondary} onClick={onClose}>Закрыть</button>
                    <button type="button" className={iosBtnPrimary} onClick={print} disabled={busy || !layouts.length}>
                        {busy ? <Loader2 size={14} className="animate-spin" /> : <Printer size={14} />} Печать
                    </button>
                </>
            )}
        >
            <div className="space-y-5">
                <div className="grid place-items-center rounded-2xl bg-slate-100 px-4 py-6">
                    {/* Первый лист как он выйдет: A4 в пропорциях, наклейки на своих местах от поля листа. */}
                    <div className="relative bg-white shadow-[0_1px_2px_rgba(15,23,42,0.08),0_8px_24px_rgba(15,23,42,0.10)] ring-1 ring-slate-900/5"
                         style={{ width: PREVIEW_WIDTH, height: SHEET_PAPER.height * scale }} aria-label="Первый лист">
                        {(pages[0] || []).map((layout, index) => {
                            const { x, y } = sheetCell(index, grid);
                            return (
                                <div key={`${layout.text}-${index}`} className="absolute [&>svg]:block [&>svg]:h-full [&>svg]:w-full"
                                     style={{ left: (grid.margin + x) * scale, top: (grid.margin + y) * scale, width: grid.width * scale, height: grid.height * scale }}
                                     // Тот же SVG, что уходит на печать (рамка, штрихи, текст) — только мельче.
                                     // eslint-disable-next-line react/no-danger
                                     dangerouslySetInnerHTML={{ __html: labelSvg(layout, { frame: true }) }} />
                            );
                        })}
                    </div>
                </div>

                <div className="space-y-1.5">
                    <div className="flex items-center gap-1.5 px-1 text-[13px] font-medium text-slate-500">
                        Размер наклейки, мм
                        <IosHint text={`На листе A4 помещается ${grid.perPage} наклеек этого размера (${grid.cols} × ${grid.rows}), поля листа — 10 мм: их не обрезает принтер.`} />
                    </div>
                    <IosSegmented stretch slide value={size} onChange={setSize} ariaLabel="Размер наклейки, мм"
                                  options={LABEL_SIZES.map((item) => ({ value: item.value, label: item.label }))} />
                </div>

                {noCode.length > 0 && (
                    <ErrorNote text={`Без штрихкода — на лист не попадут: ${noCode.map((asset) => asset.inventory_number).join(', ')}. Штрихкод создаётся в карточке ОС.`} />
                )}
                {tooBig.length > 0 && (
                    <ErrorNote text={`Код не помещается на наклейку этого размера: ${tooBig.map((asset) => asset.inventory_number).join(', ')} — выберите размер больше.`} />
                )}
            </div>
        </IosModal>
    );
}
