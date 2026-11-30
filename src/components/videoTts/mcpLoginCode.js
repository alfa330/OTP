/*
 * Код входа MCP «Видеоролики iCORE» в адресе портала: ?mcp_login=KXQM-ZPRT (video_tts/device.py).
 * 8 букв из 20 согласных; человек может набрать их строчными, без дефиса или с пробелом.
 */

export const MCP_LOGIN_QUERY_PARAM = 'mcp_login';

const ALPHABET = /^[BCDFGHJKLMNPQRSTVWXZ]{8}$/;

export const normalizeMcpLoginCode = (raw) => {
    const clean = String(raw || '').replace(/[\s\-–—_]+/g, '').toUpperCase();
    return ALPHABET.test(clean) ? `${clean.slice(0, 4)}-${clean.slice(4)}` : '';
};

export const readMcpLoginCode = (search = typeof window !== 'undefined' ? window.location.search : '') => {
    try {
        return normalizeMcpLoginCode(new URLSearchParams(search || '').get(MCP_LOGIN_QUERY_PARAM));
    } catch {
        return '';
    }
};
