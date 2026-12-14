/* «Итоги года»: картинка для «Поделиться» — последний экран историй в формате сторис 1080×1920, нарисованный
 * на canvas теми же шрифтами и цветами брендбука. На телефоне отдаётся системному «Поделиться» (файлом),
 * на компьютере скачивается. Ничего не уходит на сервер. */
import logoOnBlue from '../../job/assets/igroup-logo-on-blue.webp';

const W = 1080;
const H = 1920;
const BLUE = '#0C3BA3';
const ORANGE = '#FF8C19';
const DISPLAY = '"iGroup Display", "iGroup Text", -apple-system, BlinkMacSystemFont, sans-serif';
const TEXT = '"iGroup Text", -apple-system, BlinkMacSystemFont, sans-serif';

function loadImage(src) {
    return new Promise((resolve, reject) => {
        const image = new Image();
        image.onload = () => resolve(image);
        image.onerror = reject;
        image.src = src;
    });
}

/* Перенос по словам под ширину; неразрывные пробелы (в числах) не рвутся. */
function wrapLines(ctx, text, maxWidth) {
    const words = String(text || '').split(' ');
    const lines = [];
    let line = '';
    words.forEach((word) => {
        const candidate = line ? `${line} ${word}` : word;
        if (line && ctx.measureText(candidate).width > maxWidth) {
            lines.push(line);
            line = word;
        } else {
            line = candidate;
        }
    });
    if (line) lines.push(line);
    return lines;
}

function roundRect(ctx, x, y, width, height, radius) {
    ctx.beginPath();
    ctx.moveTo(x + radius, y);
    ctx.arcTo(x + width, y, x + width, y + height, radius);
    ctx.arcTo(x + width, y + height, x, y + height, radius);
    ctx.arcTo(x, y + height, x, y, radius);
    ctx.arcTo(x, y, x + width, y, radius);
    ctx.closePath();
}

function fitFont(ctx, text, family, weight, maxSize, maxWidth) {
    let size = maxSize;
    ctx.font = `${weight} ${size}px ${family}`;
    while (size > 40 && ctx.measureText(text).width > maxWidth) {
        size -= 4;
        ctx.font = `${weight} ${size}px ${family}`;
    }
    return size;
}

export async function renderSummaryBlob(slide) {
    if (typeof document !== 'undefined' && document.fonts?.load) {
        await Promise.all([
            document.fonts.load(`700 96px ${DISPLAY}`),
            document.fonts.load(`600 40px ${TEXT}`),
        ]).catch(() => {});
    }
    const canvas = document.createElement('canvas');
    canvas.width = W;
    canvas.height = H;
    const ctx = canvas.getContext('2d');

    ctx.fillStyle = BLUE;
    ctx.fillRect(0, 0, W, H);

    // Паттерн гайда: контурные круги в углу и ряд оранжевых, срезанный нижним краем.
    ctx.strokeStyle = 'rgba(255,255,255,0.16)';
    ctx.lineWidth = 3;
    for (let row = 0; row < 3; row += 1) {
        for (let col = 0; col < 3; col += 1) {
            ctx.beginPath();
            ctx.arc(W - 190 + col * 120, -40 + row * 120, 58, 0, Math.PI * 2);
            ctx.stroke();
        }
    }
    ctx.fillStyle = ORANGE;
    for (let index = 0; index < 5; index += 1) {
        ctx.beginPath();
        ctx.arc(-60 + index * 300, H - 10, 150, 0, Math.PI * 2);
        ctx.fill();
    }

    try {
        const logo = await loadImage(logoOnBlue);
        const logoHeight = 74;
        ctx.drawImage(logo, 90, 120, (logo.width / logo.height) * logoHeight, logoHeight);
    } catch {
        // Без знака картинка всё равно годится.
    }

    ctx.textBaseline = 'alphabetic';
    ctx.fillStyle = '#FFFFFF';
    ctx.font = `700 54px ${DISPLAY}`;
    ctx.fillText(`Итоги ${slide.year}`, 90, 300);

    ctx.fillStyle = 'rgba(255,255,255,0.8)';
    ctx.font = `600 46px ${TEXT}`;
    ctx.fillText(`В ${slide.year} году я —`, 90, 470);

    ctx.fillStyle = ORANGE;
    ctx.font = `700 108px ${DISPLAY}`;
    let y = 600;
    wrapLines(ctx, slide.archetype, W - 180).forEach((line) => {
        ctx.fillText(line, 90, y);
        y += 116;
    });

    if (slide.name) {
        ctx.fillStyle = 'rgba(255,255,255,0.75)';
        ctx.font = `600 42px ${TEXT}`;
        ctx.fillText(slide.name, 90, y + 10);
        y += 70;
    }

    const tileWidth = (W - 180 - 32) / 2;
    const tileHeight = 236;
    const top = Math.max(y + 60, 900);
    slide.tiles.slice(0, 4).forEach((tile, index) => {
        const x = 90 + (index % 2) * (tileWidth + 32);
        const tileY = top + Math.floor(index / 2) * (tileHeight + 32);
        ctx.fillStyle = 'rgba(255,255,255,0.12)';
        roundRect(ctx, x, tileY, tileWidth, tileHeight, 44);
        ctx.fill();
        ctx.fillStyle = '#FFFFFF';
        const size = fitFont(ctx, tile.value, DISPLAY, 700, 84, tileWidth - 72);
        ctx.fillText(tile.value, x + 36, tileY + 36 + size);
        ctx.fillStyle = 'rgba(255,255,255,0.78)';
        ctx.font = `600 36px ${TEXT}`;
        wrapLines(ctx, tile.text, tileWidth - 72).slice(0, 2).forEach((line, lineIndex) => {
            ctx.fillText(line, x + 36, tileY + 36 + size + 58 + lineIndex * 44);
        });
    });

    // Приглашение коллегам — над рядом кругов.
    ctx.fillStyle = 'rgba(255,255,255,0.72)';
    ctx.font = `600 40px ${TEXT}`;
    wrapLines(ctx, 'А какой был ваш год? Итоги — в iCORE, в «Моих часах»', W - 180).forEach((line, lineIndex) => {
        ctx.fillText(line, 90, H - 270 + lineIndex * 52);
    });

    return new Promise((resolve, reject) => {
        canvas.toBlob((blob) => (blob ? resolve(blob) : reject(new Error('Картинка не собралась'))), 'image/png');
    });
}

export async function saveSummaryImage(slide) {
    const blob = await renderSummaryBlob(slide);
    const fileName = `Итоги ${slide.year} — iGroup.png`;
    const coarse = typeof window !== 'undefined' && window.matchMedia?.('(pointer: coarse)').matches;
    if (coarse && typeof File === 'function' && navigator.canShare) {
        const file = new File([blob], fileName, { type: 'image/png' });
        if (navigator.canShare({ files: [file] })) {
            try {
                await navigator.share({ files: [file], title: `Итоги ${slide.year}` });
                return 'shared';
            } catch (error) {
                if (error?.name === 'AbortError') return 'cancelled';
            }
        }
    }
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = fileName;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    return 'saved';
}
