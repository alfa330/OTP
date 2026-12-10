import React, { Suspense, lazy, useEffect, useState } from 'react';
import { MapPin, ShieldCheck } from 'lucide-react';
import { sessionGeoSummary } from '../qr/qrGeoGate';

/*
 * Место устройства в карточке «Сессий» (владелец 10.12.2026: «в сессиях нужно сделать отслеживание данного
 * устройства, чтобы можно было видеть где он и открыт ли доступ»). Только у сессий людей, которых проверяют по месту
 * (зоны доступа, пилот), и только суперадмину — остальным сервер блок не присылает.
 *
 * Строка места (в зоне / вне зоны и сколько до границы / неточно), точность и когда пришла точка, строка доступа и
 * карта: круг зоны и точка устройства. Карточка перечитывается сама раз в 15 с, пока открыта (SessionsPanel), —
 * точка на карте двигается, вид карты при этом не прыгает.
 */

const loadMap = () => import('../qr/GeoZoneMap');
const GeoZoneMap = lazy(loadMap);
// Карта — отдельный кусок сборки: тянем его вместе с окном карточки, а не когда до карты дошла очередь.
loadMap().catch(() => {});

const TONE = {
    green: 'text-emerald-700',
    amber: 'text-amber-700',
    red: 'text-rose-700',
    slate: 'text-slate-600',
};
const DOT = {
    green: 'bg-emerald-500',
    amber: 'bg-amber-500',
    red: 'bg-rose-500',
    slate: 'bg-slate-300',
};

/* «1 мин назад» само стареет, пока карточка открыта: перерисовка раз в 20 с. */
function useNow(period = 20000) {
    const [now, setNow] = useState(() => Date.now());
    useEffect(() => {
        const timer = setInterval(() => setNow(Date.now()), period);
        return () => clearInterval(timer);
    }, [period]);
    return now;
}

export default function SessionGeo({ geo, sessionId, unlocked, apiBaseUrl }) {
    const now = useNow();
    const summary = sessionGeoSummary(geo, unlocked, now);
    if (!summary) return null;
    const { place, detail, access, zone } = summary;
    const point = geo.checked ? geo.point : null;
    return (
        <div className="space-y-2 border-t border-slate-100 px-3.5 py-3" data-session-geo={sessionId}>
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px]">
                <MapPin size={15} className="shrink-0 text-slate-400" />
                <span className="flex items-center gap-1.5">
                    <span className={`h-2 w-2 shrink-0 rounded-full ${DOT[place.tone]}`} />
                    <span className={`font-medium ${TONE[place.tone]}`}>{place.text}</span>
                </span>
                {detail && <span className="text-slate-400">· {detail}</span>}
            </div>
            <div className="flex flex-wrap items-center gap-x-2 text-[13px]">
                <ShieldCheck size={15} className="shrink-0 text-slate-400" />
                <span className="text-slate-500">Доступ:</span>
                <span className={`font-medium ${TONE[access.tone]}`}>{access.text}</span>
            </div>
            {point && zone && apiBaseUrl && (
                <Suspense fallback={<div className="h-[200px] rounded-2xl bg-slate-100" />}>
                    <GeoZoneMap
                        base={`${apiBaseUrl}/api/wiki`}
                        center={{ lat: zone.lat, lng: zone.lng }}
                        radius={zone.radius_m}
                        me={{ lat: point.lat, lng: point.lng, accuracy: point.accuracy_m || 0 }}
                        fitPoint
                        height={200}
                        focusKey={`${sessionId}:${zone.id}`}
                    />
                </Suspense>
            )}
        </div>
    );
}
