import { useCallback, useLayoutEffect, useState } from 'react';

/*
 * Меню телефона оператора на табло (Тез КЦ, ОП — владелец 03.12.2026: «Надо сделать это не только в тез но и в
 * ОП»): какая строка открыла меню и под чем оно висит. Строки табло пересортировываются при каждом снимке
 * (разряд статуса, время в нём): меню осталось бы на месте, под чужой строкой, — закрываем, как только строка
 * уехала или пропала (разбор 03.12.2026). Повторный щелчок по тому же статусу меню закрывает.
 *
 * → { menu: { operatorId, name, anchor, top } | null, openMenu(operatorId, name, anchor), closeMenu() }
 */
export default function usePhoneControlMenu() {
    const [menu, setMenu] = useState(null);
    const openMenu = useCallback((operatorId, name, anchor) => {
        setMenu((current) => (current && current.operatorId === operatorId
            ? null
            : {
                operatorId,
                name,
                anchor,
                top: anchor?.getBoundingClientRect ? anchor.getBoundingClientRect().top : null,
            }));
    }, []);
    const closeMenu = useCallback(() => setMenu(null), []);
    useLayoutEffect(() => {
        if (!menu?.anchor) return;
        const gone = !menu.anchor.isConnected;
        const moved = !gone && menu.top !== null
            && Math.abs(menu.anchor.getBoundingClientRect().top - menu.top) > 4;
        if (gone || moved) setMenu(null);
    });
    return { menu, openMenu, closeMenu };
}
