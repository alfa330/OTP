/* Задача на вычисление анкеты по QR (задача IC-373, сервер — hiring/apply.py): найти число n от 0 до maxnumber, при
 * котором SHA-256(salt + n) равен challenge. Решается в фоне, пока человек заполняет анкету.
 *
 * SHA-256 — свой: crypto.subtle.digest асинхронный, и на каждый из сотен тысяч хешей уходил бы промис; синхронный цикл
 * по одному блоку в разы быстрее. Перебор — порциями в главном потоке с уступкой браузеру между ними: без Web Worker
 * страница одинаково работает во встроенных браузерах WhatsApp и Telegram, куда её рассылают.
 * tests/job_pow.test.mjs сверяет хеш с node:crypto. */

const K = new Int32Array([
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
]);
const IV = [0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a, 0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19];
const W = new Int32Array(64);

function compress(H, m, offset) {
    for (let i = 0; i < 16; i += 1) {
        const j = offset + i * 4;
        W[i] = (m[j] << 24) | (m[j + 1] << 16) | (m[j + 2] << 8) | m[j + 3];
    }
    for (let i = 16; i < 64; i += 1) {
        const w15 = W[i - 15];
        const w2 = W[i - 2];
        const s0 = ((w15 >>> 7) | (w15 << 25)) ^ ((w15 >>> 18) | (w15 << 14)) ^ (w15 >>> 3);
        const s1 = ((w2 >>> 17) | (w2 << 15)) ^ ((w2 >>> 19) | (w2 << 13)) ^ (w2 >>> 10);
        W[i] = (W[i - 16] + s0 + W[i - 7] + s1) | 0;
    }
    let a = H[0]; let b = H[1]; let c = H[2]; let d = H[3];
    let e = H[4]; let f = H[5]; let g = H[6]; let h = H[7];
    for (let i = 0; i < 64; i += 1) {
        const S1 = ((e >>> 6) | (e << 26)) ^ ((e >>> 11) | (e << 21)) ^ ((e >>> 25) | (e << 7));
        const t1 = (h + S1 + ((e & f) ^ (~e & g)) + K[i] + W[i]) | 0;
        const S0 = ((a >>> 2) | (a << 30)) ^ ((a >>> 13) | (a << 19)) ^ ((a >>> 22) | (a << 10));
        const t2 = (S0 + ((a & b) ^ (a & c) ^ (b & c))) | 0;
        h = g; g = f; f = e; e = (d + t1) | 0;
        d = c; c = b; b = a; a = (t1 + t2) | 0;
    }
    H[0] = (H[0] + a) | 0; H[1] = (H[1] + b) | 0; H[2] = (H[2] + c) | 0; H[3] = (H[3] + d) | 0;
    H[4] = (H[4] + e) | 0; H[5] = (H[5] + f) | 0; H[6] = (H[6] + g) | 0; H[7] = (H[7] + h) | 0;
}

// Хеш ASCII-сообщения длиной length из buffer (дополнение пишется в тот же buffer) → состояние H.
function digestInto(H, buffer, length) {
    const blocks = Math.ceil((length + 9) / 64);
    const end = blocks * 64;
    buffer[length] = 0x80;
    buffer.fill(0, length + 1, end - 4);
    const bits = length * 8;
    buffer[end - 4] = (bits >>> 24) & 0xff;
    buffer[end - 3] = (bits >>> 16) & 0xff;
    buffer[end - 2] = (bits >>> 8) & 0xff;
    buffer[end - 1] = bits & 0xff;
    for (let i = 0; i < 8; i += 1) H[i] = IV[i];
    for (let block = 0; block < blocks; block += 1) compress(H, buffer, block * 64);
}

const hexOf = (H) => Array.from(H, (word) => (word >>> 0).toString(16).padStart(8, '0')).join('');

const asciiBytes = (text) => {
    const bytes = new Uint8Array(text.length);
    for (let i = 0; i < text.length; i += 1) {
        const code = text.charCodeAt(i);
        if (code > 0x7f) throw new Error('pow: ожидается ASCII');
        bytes[i] = code;
    }
    return bytes;
};

// SHA-256 ASCII-строки в hex — для сверки с сервером и в тестах.
export const sha256Hex = (text) => {
    const bytes = asciiBytes(String(text));
    const buffer = new Uint8Array(Math.ceil((bytes.length + 9) / 64) * 64);
    buffer.set(bytes);
    const H = new Int32Array(8);
    digestInto(H, buffer, bytes.length);
    return hexOf(H);
};

const targetWords = (hex) => {
    if (!/^[0-9a-f]{64}$/.test(hex)) throw new Error('pow: challenge — 64 hex-знака');
    const words = new Int32Array(8);
    for (let i = 0; i < 8; i += 1) words[i] = parseInt(hex.slice(i * 8, i * 8 + 8), 16) | 0;
    return words;
};

/* Перебор чисел from…to (включительно) → найденное число или -1. Синхронно: вызывающий режет перебор на порции. */
export const searchRange = (challenge, from, to) => {
    const salt = asciiBytes(String(challenge.salt));
    const target = targetWords(String(challenge.challenge));
    // Соль + до 10 цифр числа + дополнение: двух блоков хватает с запасом при соли до 54 знаков.
    const buffer = new Uint8Array(Math.ceil((salt.length + 10 + 9) / 64) * 64);
    buffer.set(salt);
    const H = new Int32Array(8);
    for (let n = from; n <= to; n += 1) {
        const digits = String(n);
        let length = salt.length;
        for (let i = 0; i < digits.length; i += 1) buffer[length + i] = digits.charCodeAt(i);
        length += digits.length;
        digestInto(H, buffer, length);
        if (H[0] === target[0] && H[1] === target[1] && H[2] === target[2] && H[3] === target[3]
            && H[4] === target[4] && H[5] === target[5] && H[6] === target[6] && H[7] === target[7]) {
            return n;
        }
    }
    return -1;
};

// Уступить браузеру: setTimeout(0) после пяти вложенных вызовов ждёт 4 мс, MessageChannel — нет.
const yieldToBrowser = () => new Promise((resolve) => {
    if (typeof MessageChannel === 'function') {
        const channel = new MessageChannel();
        channel.port1.onmessage = () => { channel.port1.close(); resolve(); };
        channel.port2.postMessage(0);
    } else {
        setTimeout(resolve, 0);
    }
});

const BATCH = 1000;
const SLICE_MS = 12;
const clock = () => (typeof performance !== 'undefined' ? performance.now() : Date.now());

/* Решить задачу сервера → число. Порции по ~SLICE_MS мс с уступкой браузеру между ними: на любом телефоне ввод в поля
 * не подвисает, на быстром — перебор идёт крупнее. signal — AbortSignal: страница отменяет решение, если взяла новую
 * задачу. */
export async function solveChallenge(challenge, { signal } = {}) {
    const maxnumber = Number(challenge?.maxnumber);
    if (!Number.isInteger(maxnumber) || maxnumber < 0) throw new Error('pow: неверная задача');
    let from = 0;
    while (from <= maxnumber) {
        if (signal?.aborted) throw new DOMException('Aborted', 'AbortError');
        const started = clock();
        while (from <= maxnumber && clock() - started < SLICE_MS) {
            const to = Math.min(maxnumber, from + BATCH - 1);
            const found = searchRange(challenge, from, to);
            if (found >= 0) return found;
            from = to + 1;
        }
        // eslint-disable-next-line no-await-in-loop
        await yieldToBrowser();
    }
    throw new Error('pow: решение не найдено');
}
