import * as THREE from 'three';
import { GLTFLoader } from 'three/examples/jsm/loaders/GLTFLoader.js';
import { RoomEnvironment } from 'three/examples/jsm/environments/RoomEnvironment.js';
import {
    RING_MIN_SPIN_MS, RING_SPEED, RING_SPIN_UP_MS, planStop, ringFront, spinDistance, stopPosition,
} from './santaModel';

/* Трёхмерная сцена «Тайного Санты»: конверт с пожеланием, который прилетает,
 * открывается и улетает, и рандомайзер — хоровод разноцветных конвертов:
 * раскручивается, тормозит, конверт напротив зрителя выходит вперёд и
 * открывается, письмо в нём становится карточкой подопечного.
 *
 * Модуль императивный и без React, как сцена машины в тренажёре вики
 * (wiki/trainers/carScene.js): анимация живёт своими кадрами, а гонять дерево
 * React на каждый кадр незачем. React монтирует холст, сообщает, где на экране
 * место письма и хоровода (layout), и вызывает действия.
 *
 * Модель — из Blender (scripts/secret_santa/santa_models.py), имена узлов —
 * договор с тем скриптом: Envelope, EnvelopeBack, EnvelopePocket, Letter,
 * FlapPivot, EnvelopeFlap, Seal, Holly, Stamp; корпус — материал EnvelopeRed
 * (хоровод перекрашивает его, письмо внутри остаётся как есть).
 *
 * Кадры рисуются только пока что-то движется: в покое холст стоит и не грузит
 * слабый компьютер. Пустой холст прозрачный — под ним фон раздела.
 */

const FOV = 30;
const CAMERA_Z = 12;
// Сколько единиц мира видно по высоте в плоскости z = 0.
const VIEW_HEIGHT = 2 * CAMERA_Z * Math.tan((FOV * Math.PI) / 360);

// Ширина конверта в единицах модели (santa_models.py: ENV_W).
const ENVELOPE_WIDTH = 2.0;

// Клапан: закрыт — петля перед карманом; открыт — назад, за письмо (иначе
// поднятый клапан заслонял бы выезжающее письмо).
const FLAP_FRONT_Z = 0.036;
const FLAP_BACK_Z = -0.05;
const FLAP_OPEN = -Math.PI;
const LETTER_RISE = 0.92;

// Холст во весь раздел: плотность не выше 1.75 и не больше ~3,6 Мп на кадр,
// иначе на ретине и длинной странице кадр весил бы втрое больше ради
// неразличимой чёткости, и анимация на слабой видеокарте шла бы рывками.
const MAX_DPR = 1.75;
const MAX_PIXELS = 3.6e6;

// Хоровод: радиус в единицах модели (1,6 ширины конверта — соседи не
// наезжают друг на друга), наклон — кольцо видно чуть сверху, задние конверты
// выглядывают над передним.
const RING_RADIUS = 3.2;
const RING_TILT = 0.24;
// Пока ждёт нажатия, покачивается вокруг конверта напротив (он всегда по
// центру, без «дыры» спереди) первые секунды, потом затихает и цикл кадров
// встаёт — холст во весь раздел не должен крутиться вечно.
const RING_IDLE_SWAY = 0.16;
const IDLE_FULL_S = 9;
const IDLE_FADE_S = 3;

const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const lerp = (a, b, t) => a + (b - a) * t;
export const ease = {
    linear: (t) => t,
    outCubic: (t) => 1 - (1 - t) ** 3,
    inCubic: (t) => t ** 3,
    inOutCubic: (t) => (t < 0.5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2),
    outBack: (t) => {
        const c1 = 1.5;
        const c3 = c1 + 1;
        return 1 + c3 * (t - 1) ** 3 + c1 * (t - 1) ** 2;
    },
    smooth: (t) => t * t * (3 - 2 * t),
};

function blobTexture() {
    const size = 128;
    const canvas = document.createElement('canvas');
    canvas.width = size;
    canvas.height = size;
    const ctx = canvas.getContext('2d');
    const gradient = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2);
    gradient.addColorStop(0, 'rgba(15, 23, 42, 0.5)');
    gradient.addColorStop(0.45, 'rgba(15, 23, 42, 0.22)');
    gradient.addColorStop(1, 'rgba(15, 23, 42, 0)');
    ctx.fillStyle = gradient;
    ctx.fillRect(0, 0, size, size);
    const texture = new THREE.CanvasTexture(canvas);
    texture.colorSpace = THREE.SRGBColorSpace;
    return texture;
}

function shadowPlane(texture, width, height) {
    const material = new THREE.MeshBasicMaterial({
        map: texture, transparent: true, depthWrite: false, opacity: 0,
    });
    const mesh = new THREE.Mesh(new THREE.PlaneGeometry(width, height), material);
    mesh.renderOrder = -1;
    return mesh;
}

const CONFETTI_COLORS = [0xdcae4a, 0xc6182f, 0xf4eee4, 0x1f6b3a, 0xe8c46a, 0x2459c2, 0xd93a78];
const CONFETTI_COUNT = 190;

/**
 * Собрать сцену на холсте. modelBase — папка с GLB (от BASE_URL портала),
 * ringColors — цвета конвертов хоровода (#rrggbb, santaModel.js LETTER_COLORS).
 * @returns объект управления; всё общение с React — через него.
 */
export function createSantaScene(canvas, { modelBase, ringColors = [], reducedMotion = false, onError } = {}) {
    const renderer = new THREE.WebGLRenderer({ canvas, antialias: true, alpha: true, powerPreference: 'low-power' });
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, MAX_DPR));
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.NeutralToneMapping ?? THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.0;
    renderer.setClearColor(0x000000, 0);

    const scene = new THREE.Scene();
    const pmrem = new THREE.PMREMGenerator(renderer);
    const environment = pmrem.fromScene(new RoomEnvironment(), 0.04).texture;
    scene.environment = environment;
    if ('environmentIntensity' in scene) scene.environmentIntensity = 0.62;

    /* Свет мягче, чем в рендере Blender: красный конверт при прежнем
       (1.7 + 0.7) уходил в пересвет, и тональная кривая белила его до розового. */
    scene.add(new THREE.HemisphereLight(0xffffff, 0xd9dce6, 0.42));
    const key = new THREE.DirectionalLight(0xfff4e6, 1.25);
    key.position.set(-4, 5, 7);
    scene.add(key);
    const fill = new THREE.DirectionalLight(0xe6eeff, 0.32);
    fill.position.set(5, 0.5, 4);
    scene.add(fill);

    const camera = new THREE.PerspectiveCamera(FOV, 1, 0.1, 100);
    camera.position.set(0, 0, CAMERA_Z);
    camera.lookAt(0, 0, 0);

    const blob = blobTexture();
    const state = {
        width: 1,
        height: 1,
        disposed: false,
        ready: false,
        slots: { envelope: null, stage: null },
        envelope: null,
        template: null,
        ring: null,
        confetti: null,
    };

    // ── Цикл кадров ─────────────────────────────────────────────────────
    const tweens = new Set();
    let raf = 0;
    let last = 0;

    const ringMoving = () => {
        const ring = state.ring;
        if (!ring || !ring.tilt.visible) return false;
        return ring.idle || ring.mode === 'spinning' || ring.mode === 'stopping';
    };
    const needsFrames = () => tweens.size > 0 || ringMoving() || Boolean(state.confetti?.alive);

    function step(now) {
        const dt = last ? Math.min(0.05, (now - last) / 1000) : 0;
        last = now;
        for (const tw of [...tweens]) {
            if (tw.start === null) tw.start = now + tw.delay;
            if (now < tw.start) continue;
            const t = tw.duration > 0 ? clamp((now - tw.start) / tw.duration, 0, 1) : 1;
            tw.update(tw.ease(t), t);
            if (t >= 1) {
                tweens.delete(tw);
                tw.resolve();
            }
        }
        animateRing(now);
        animateConfetti(dt);
    }

    function frame(now) {
        raf = 0;
        if (state.disposed) return;
        step(now);
        renderer.render(scene, camera);
        if (needsFrames()) raf = requestAnimationFrame(frame);
        else last = 0;
    }

    function kick() {
        if (!raf && !state.disposed) raf = requestAnimationFrame(frame);
    }

    // «Пропустить»: до конца текущей цепочки движения идут мгновенно.
    let fast = false;

    function tween(duration, update, { easing = ease.inOutCubic, delay = 0 } = {}) {
        const instant = reducedMotion || fast;
        return new Promise((resolve) => {
            tweens.add({
                start: null, duration: instant ? 0 : duration, delay: instant ? 0 : delay,
                update, ease: easing, resolve,
            });
            kick();
        });
    }

    const wait = (ms) => tween(ms, () => {}, { easing: ease.linear });

    /* Довести всё движущееся до конца сразу (щелчок по сцене). Цепочка, что
       ждёт этих движений, доиграет мгновенно — до вызова settle(). */
    function finishAll() {
        fast = true;
        for (const tw of [...tweens]) {
            tw.update(tw.ease(1), 1);
            tweens.delete(tw);
            tw.resolve();
        }
        kick();
    }

    const settle = () => { fast = false; };

    /* Холст целиком — тает или проявляется. Прозрачность по деталям здесь не
       годится: сквозь полупрозрачную бумагу видны печать за клапаном и марка
       на обороте («рентген»). Холст же браузер сводит в одну плоскую картинку. */
    function fadeCanvas(to, ms) {
        const instant = reducedMotion || fast || !ms;
        canvas.style.transition = instant ? 'none' : `opacity ${ms}ms ease`;
        canvas.style.opacity = String(to);
    }

    // ── Пиксели экрана ↔ мир ─────────────────────────────────────────────
    const worldPerPx = () => VIEW_HEIGHT / Math.max(1, state.height);
    const pxToWorld = (x, y) => new THREE.Vector3(
        (x - state.width / 2) * worldPerPx(),
        (state.height / 2 - y) * worldPerPx(),
        0,
    );

    function projectRect(object) {
        const box = new THREE.Box3().setFromObject(object);
        if (box.isEmpty()) return null;
        const corners = [
            [box.min.x, box.min.y, box.max.z], [box.max.x, box.min.y, box.max.z],
            [box.min.x, box.max.y, box.max.z], [box.max.x, box.max.y, box.max.z],
        ];
        let left = Infinity; let top = Infinity; let right = -Infinity; let bottom = -Infinity;
        for (const [x, y, z] of corners) {
            const p = new THREE.Vector3(x, y, z).project(camera);
            const px = ((p.x + 1) / 2) * state.width;
            const py = ((1 - p.y) / 2) * state.height;
            left = Math.min(left, px); right = Math.max(right, px);
            top = Math.min(top, py); bottom = Math.max(bottom, py);
        }
        return { left, top, width: right - left, height: bottom - top };
    }

    // ── Модель ───────────────────────────────────────────────────────────
    const loader = new GLTFLoader();
    const load = (name) => new Promise((resolve, reject) => {
        loader.load(`${modelBase}${name}`, resolve, undefined, reject);
    });

    /* Материалы — свои у каждой детали: прозрачность или цвет одного конверта
       не должны задевать другие. Прозрачными они становятся только пока тают:
       прозрачный проход дороже и сортируется по центрам деталей. */
    function prepareMaterials(root) {
        root.traverse((node) => {
            if (!node.isMesh) return;
            node.material = node.material.clone();
            node.material.userData.baseOpacity = node.material.opacity ?? 1;
            // «Бархат» (sheen) красной бумаги конверта из Blender в WebGL ложится
            // белёсой дымкой — насыщенный цвет становится розовым.
            if (node.material.sheen) node.material.sheen = 0;
        });
    }

    function setOpacity(root, value) {
        const fading = value < 0.999;
        root.traverse((node) => {
            if (!node.isMesh) return;
            const material = node.material;
            if (material.transparent !== fading) {
                material.transparent = fading;
                material.needsUpdate = true;
            }
            material.opacity = (material.userData.baseOpacity ?? 1) * value;
            material.depthWrite = !fading;
        });
    }

    function insideNamed(node, prefix, stop) {
        for (let p = node; p && p !== stop; p = p.parent) if (p.name?.startsWith(prefix)) return true;
        return false;
    }

    /* Корпус конверта: цвет (хоровод) и тон по деталям. В Blender клапан, карман
       и стенку разделяют мягкие тени; в WebGL теней нет, и одноцветный корпус
       выглядел плоской плашкой. Клапан чуть светлее, карман чуть темнее — видна
       «галочка» конверта. Письмо внутри не трогаем. */
    function paintEnvelope(model, hex = null) {
        model.traverse((node) => {
            if (!node.isMesh || node.material?.name !== 'EnvelopeRed') return;
            if (insideNamed(node, 'Letter', model)) return;
            if (hex) node.material.color.set(hex);
            if (insideNamed(node, 'EnvelopeFlap', model)) node.material.color.offsetHSL(0, -0.03, 0.06);
            else if (insideNamed(node, 'EnvelopePocket', model)) node.material.color.offsetHSL(0, 0, -0.035);
        });
    }

    function wrapEnvelope(model, parent = scene) {
        prepareMaterials(model);
        const holder = new THREE.Group();
        holder.add(model);
        const shadow = shadowPlane(blob, ENVELOPE_WIDTH * 1.35, ENVELOPE_WIDTH * 1.0);
        shadow.position.set(0.08, -0.12, -0.14);
        holder.add(shadow);
        holder.visible = false;
        parent.add(holder);
        const flap = model.getObjectByName('FlapPivot');
        const letter = model.getObjectByName('Letter');
        return {
            holder, model, shadow, flap, letter,
            letterBaseY: letter ? letter.position.y : 0,
        };
    }

    function resetEnvelope(env) {
        env.flap.rotation.x = 0;
        env.flap.position.z = FLAP_FRONT_Z;
        env.letter.position.y = env.letterBaseY;
        env.letter.visible = true;
        env.model.rotation.set(0, 0, 0);
        setOpacity(env.model, 1);
    }

    const ready = load('santa-envelope.glb')
        .then((gltf) => {
            if (state.disposed) return;
            // Нетронутая копия — из неё хоровод; сама модель — письмо с пожеланием.
            state.template = gltf.scene.clone(true);
            state.envelope = wrapEnvelope(gltf.scene);
            paintEnvelope(state.envelope.model);
            state.ready = true;
            applyLayout();
            kick();
        })
        .catch((error) => {
            if (!state.disposed) onError?.(error);
            throw error;
        });

    // ── Раскладка ────────────────────────────────────────────────────────
    const scaleFor = (width) => (width ? (width * worldPerPx()) / ENVELOPE_WIDTH : 1);
    const homeFor = (slot) => (slot ? pxToWorld(slot.cx, slot.cy) : new THREE.Vector3());

    const envelopeScale = () => scaleFor(state.slots.envelope?.width);
    const envelopeHome = () => homeFor(state.slots.envelope);
    // Где открывается выбранный конверт: посередине места хоровода.
    const openHome = () => homeFor(state.slots.stage);

    function applyLayout() {
        if (!state.ready) return;
        const env = state.envelope;
        if (env) {
            env.holder.scale.setScalar(envelopeScale());
            if (env.atHome) env.holder.position.copy(envelopeHome());
        }
        const ring = state.ring;
        if (ring) {
            const stage = state.slots.stage;
            ring.tilt.position.copy(homeFor(stage));
            ring.tilt.scale.setScalar(scaleFor(stage?.width));
            if (ring.picked?.atOpen) {
                ring.picked.holder.position.copy(openHome());
                ring.picked.holder.scale.setScalar(scaleFor(stage?.openWidth));
            }
        }
    }

    function resize(width, height) {
        const w = Math.max(1, Math.round(width));
        const h = Math.max(1, Math.round(height));
        // Тот же размер — ничего: присвоение canvas.width стирает кадр даже без перемены.
        if (w === state.width && h === state.height) return;
        state.width = w;
        state.height = h;
        const dpr = Math.min(window.devicePixelRatio || 1, MAX_DPR);
        renderer.setPixelRatio(Math.max(1, Math.min(dpr, Math.sqrt(MAX_PIXELS / (w * h)))));
        renderer.setSize(state.width, state.height, false);
        camera.aspect = state.width / state.height;
        camera.updateProjectionMatrix();
        applyLayout();
        kick();
    }

    /* Где на холсте место письма и хоровода (CSS-пиксели от угла холста):
       { envelope: {cx, cy, width}, stage: {cx, cy, height, width, openWidth} } —
       width у хоровода — ширина переднего конверта, openWidth — открытого. */
    function layout(slots) {
        state.slots = { ...state.slots, ...slots };
        applyLayout();
        kick();
    }

    // ── Письмо с пожеланием ─────────────────────────────────────────────

    function openFlap(env, ms) {
        return tween(ms, (p) => {
            env.flap.rotation.x = FLAP_OPEN * p;
            env.flap.position.z = p < 0.55 ? FLAP_FRONT_Z : lerp(FLAP_FRONT_Z, FLAP_BACK_Z, (p - 0.55) / 0.45);
        });
    }

    function riseLetter(env, ms) {
        return tween(ms, (p) => {
            env.letter.position.y = env.letterBaseY + LETTER_RISE * p;
        }, { easing: ease.outCubic });
    }

    /* Письмо прилетает: дуга с переворотом (сначала видна марка), посадка,
       клапан, письмо выезжает. Обещание — когда письмо снаружи. */
    async function playArrival() {
        await ready;
        const env = state.envelope;
        if (!env || state.disposed) return;
        fadeCanvas(1, 0);
        resetEnvelope(env);
        env.atHome = false;
        const scale = envelopeScale();
        const home = envelopeHome();
        const start = pxToWorld(state.width * 1.25, -state.height * 0.35).setZ(-3);
        const control = pxToWorld(state.width * 0.12, state.height * 0.08).setZ(-1.2);
        env.holder.visible = true;
        env.holder.scale.setScalar(scale);
        env.shadow.material.opacity = 0;

        const bezier = (t) => new THREE.Vector3(
            (1 - t) ** 2 * start.x + 2 * (1 - t) * t * control.x + t * t * home.x,
            (1 - t) ** 2 * start.y + 2 * (1 - t) * t * control.y + t * t * home.y,
            (1 - t) ** 2 * start.z + 2 * (1 - t) * t * control.z + t * t * home.z,
        );
        await tween(1450, (p, raw) => {
            env.holder.position.copy(bezier(p));
            const flip = ease.smooth(clamp((raw - 0.18) / 0.6, 0, 1));
            env.model.rotation.y = Math.PI * (1 - flip);
            env.model.rotation.z = lerp(-0.55, 0, p) + Math.sin(raw * Math.PI * 3) * 0.12 * (1 - p);
            env.model.rotation.x = lerp(0.45, 0, p);
            env.shadow.material.opacity = clamp((raw - 0.55) / 0.45, 0, 1) * 0.9;
        }, { easing: ease.outCubic });
        env.atHome = true;
        await tween(380, (_p, raw) => {
            const damp = (1 - raw) ** 2;
            env.holder.scale.setScalar(scale * (1 + Math.sin(raw * Math.PI) * 0.035 * damp));
            env.model.rotation.x = Math.sin(raw * Math.PI * 2) * 0.05 * damp;
        }, { easing: ease.linear });
        env.holder.scale.setScalar(scale);
        env.model.rotation.x = 0;
        await wait(120);
        await openFlap(env, 700);
        await riseLetter(env, 650);
        settle();
    }

    /* Где сейчас письмо на холсте — карточка вырастает из него. */
    function rectOfLetter(env) {
        if (!env?.letter) return null;
        env.holder.updateMatrixWorld(true);
        return projectRect(env.letter);
    }

    const letterRect = () => rectOfLetter(state.envelope);

    /* Где будет письмо, когда конверт открыт и стоит на месте, — туда
       сворачивается карточка перед отправкой. Считается без кадра: детали
       ставятся в это положение, меряются и возвращаются. */
    function homeLetterRect() {
        const env = state.envelope;
        if (!env?.letter) return null;
        const saved = {
            visible: env.holder.visible,
            position: env.holder.position.clone(),
            scale: env.holder.scale.x,
            flapX: env.flap.rotation.x,
            flapZ: env.flap.position.z,
            letterY: env.letter.position.y,
            rotation: env.model.rotation.clone(),
        };
        env.holder.position.copy(envelopeHome());
        env.holder.scale.setScalar(envelopeScale());
        env.model.rotation.set(0, 0, 0);
        env.flap.rotation.x = FLAP_OPEN;
        env.flap.position.z = FLAP_BACK_Z;
        env.letter.position.y = env.letterBaseY + LETTER_RISE;
        env.holder.updateMatrixWorld(true);
        const rect = projectRect(env.letter);
        env.holder.visible = saved.visible;
        env.holder.position.copy(saved.position);
        env.holder.scale.setScalar(saved.scale);
        env.model.rotation.copy(saved.rotation);
        env.flap.rotation.x = saved.flapX;
        env.flap.position.z = saved.flapZ;
        env.letter.position.y = saved.letterY;
        env.holder.updateMatrixWorld(true);
        return rect;
    }

    /* Письмо стало карточкой: 3D-письмо прячем, конверт уходит вниз за лист и
       тает вместе с холстом. */
    async function handOffLetter() {
        await ready;
        const env = state.envelope;
        if (!env) return;
        env.letter.visible = false;
        env.atHome = false;
        const from = env.holder.position.clone();
        fadeCanvas(0, 460);
        await tween(520, (p) => {
            env.holder.position.set(from.x, from.y - p * 0.8, from.z);
        }, { easing: ease.inCubic });
        env.holder.visible = false;
    }

    /* Пожелание отправлено: конверт возвращается, письмо (карточку React уже
       свернул в его место) уходит внутрь, клапан закрывается, конверт улетает. */
    async function playSend({ onLetterBack } = {}) {
        await ready;
        const env = state.envelope;
        if (!env) return;
        resetEnvelope(env);
        env.flap.rotation.x = FLAP_OPEN;
        env.flap.position.z = FLAP_BACK_Z;
        env.letter.position.y = env.letterBaseY + LETTER_RISE;
        env.letter.visible = false;
        const home = envelopeHome();
        env.atHome = false;
        env.holder.visible = true;
        env.holder.scale.setScalar(envelopeScale());
        env.holder.position.set(home.x, home.y - 0.8, home.z);
        env.shadow.material.opacity = 0.9;
        fadeCanvas(1, 320);
        await tween(420, (p) => {
            env.holder.position.set(home.x, home.y - (1 - p) * 0.8, home.z);
        }, { easing: ease.outCubic });
        env.atHome = true;
        env.letter.visible = true;
        onLetterBack?.();
        await tween(520, (p) => {
            env.letter.position.y = env.letterBaseY + LETTER_RISE * (1 - p);
        }, { easing: ease.inOutCubic });
        await tween(560, (p) => {
            env.flap.rotation.x = FLAP_OPEN * (1 - p);
            env.flap.position.z = p < 0.45 ? lerp(FLAP_BACK_Z, FLAP_FRONT_Z, p / 0.45) : FLAP_FRONT_Z;
        });
        env.atHome = false;
        const from = env.holder.position.clone();
        const scale = env.holder.scale.x;
        const to = pxToWorld(-state.width * 0.25, -state.height * 0.3).setZ(-4);
        await tween(900, (p, raw) => {
            env.holder.position.lerpVectors(from, to, p);
            env.holder.position.y += Math.sin(raw * Math.PI) * 0.6;
            env.model.rotation.z = 0.5 * p;
            env.model.rotation.x = -0.3 * p;
            env.holder.scale.setScalar(scale * (1 - 0.45 * p));
            env.shadow.material.opacity = 0.9 * (1 - Math.min(1, raw * 2));
        }, { easing: ease.inCubic });
        env.holder.visible = false;
        settle();
    }

    // ── Хоровод конвертов ───────────────────────────────────────────────
    /* Кольцо из конвертов печатью наружу: внешняя группа наклоняет кольцо,
       внутренняя крутит его вокруг своей оси. Место pos — какой конверт
       напротив зрителя (целое — стоит ровно). */

    function ensureRing() {
        if (state.ring || !state.template) return state.ring;
        const tilt = new THREE.Group();
        tilt.rotation.x = RING_TILT;
        const spin = new THREE.Group();
        tilt.add(spin);
        tilt.visible = false;
        scene.add(tilt);
        const stepAngle = (Math.PI * 2) / Math.max(1, ringColors.length);
        const items = ringColors.map((hex, index) => {
            const env = wrapEnvelope(state.template.clone(true), spin);
            paintEnvelope(env.model, hex);
            return { ...env, index, angle: index * stepAngle, atOpen: false };
        });
        state.ring = {
            tilt, spin, items, stepAngle,
            pos: 0, rest: 0, mode: 'hidden', idle: false, bornAt: 0,
            from: 0, startedAt: 0, plan: null, planStart: 0, pending: false, resolve: null,
            picked: null,
        };
        return state.ring;
    }

    function seatOnRing(ring, item) {
        ring.spin.add(item.holder);
        resetEnvelope(item);
        item.atOpen = false;
        item.holder.position.set(Math.sin(item.angle) * RING_RADIUS, 0, Math.cos(item.angle) * RING_RADIUS);
        item.holder.rotation.set(0, item.angle, 0);
        item.holder.scale.setScalar(1);
        // Тени у конвертов кольца не рисуем: у задних плашка тени легла бы перед ними.
        item.shadow.material.opacity = 0;
        item.holder.visible = true;
    }

    function animateRing(now) {
        const ring = state.ring;
        if (!ring || !ring.tilt.visible) return;
        if (ring.mode === 'idle' && ring.idle) {
            const t = (now - ring.bornAt) / 1000;
            const calm = t > IDLE_FULL_S ? Math.max(0, 1 - (t - IDLE_FULL_S) / IDLE_FADE_S) : 1;
            ring.pos = ring.rest + Math.sin(t * 1.15) * RING_IDLE_SWAY * Math.min(1, t * 1.5) * calm;
            if (calm === 0) {
                ring.idle = false;
                ring.pos = ring.rest;
            }
        } else if (ring.mode === 'spinning') {
            const elapsed = now - ring.startedAt;
            ring.pos = ring.from + spinDistance(elapsed);
            if (ring.pending && elapsed >= RING_MIN_SPIN_MS) {
                const speed = RING_SPEED * Math.min(1, elapsed / RING_SPIN_UP_MS);
                ring.plan = planStop({ position: ring.pos, speed });
                ring.pending = false;
                ring.mode = 'stopping';
                ring.planStart = now;
            }
        } else if (ring.mode === 'stopping') {
            const elapsed = now - ring.planStart;
            ring.pos = stopPosition(ring.plan, elapsed);
            if (elapsed >= ring.plan.durationMs) {
                ring.pos = ring.plan.index;
                ring.mode = 'stopped';
                const done = ring.resolve;
                ring.resolve = null;
                done?.();
            }
        }
        ring.spin.rotation.y = -ring.pos * ring.stepAngle;
    }

    /* Хоровод на место: конверты вырастают по кругу, потом он медленно кружится. */
    async function showRing({ appear = true } = {}) {
        await ready;
        const ring = ensureRing();
        if (!ring || state.disposed) return;
        fadeCanvas(1, 0);
        ring.items.forEach((item) => seatOnRing(ring, item));
        ring.picked = null;
        ring.mode = 'idle';
        ring.pending = false;
        ring.pos = Math.round(ring.pos);
        ring.rest = ring.pos;
        ring.tilt.visible = true;
        applyLayout();
        ring.idle = !reducedMotion;
        ring.bornAt = performance.now();
        if (appear && !reducedMotion) {
            ring.items.forEach((item) => item.holder.scale.setScalar(0.0001));
            await Promise.all(ring.items.map((item, i) => tween(520, (p) => {
                item.holder.scale.setScalar(Math.max(0.0001, p));
            }, { easing: ease.outBack, delay: i * 70 })));
        }
        kick();
    }

    function hideRing() {
        const ring = state.ring;
        if (!ring) return;
        ring.tilt.visible = false;
        ring.items.forEach((item) => { item.holder.visible = false; });
        ring.mode = 'hidden';
        ring.idle = false;
        kick();
    }

    /* Нажали «Вытянуть имя» — хоровод разгоняется. */
    function spinRing() {
        const ring = state.ring;
        if (!ring || !ring.tilt.visible || reducedMotion) return;
        ring.idle = false;
        ring.mode = 'spinning';
        ring.from = ring.pos;
        ring.startedAt = performance.now();
        ring.pending = false;
        kick();
    }

    /* Сервер ответил — хоровод тормозит ровно на конверте (не раньше, чем
       покрутится минимум). Обещание — когда встал. */
    function stopRing() {
        const ring = state.ring;
        return new Promise((resolve) => {
            if (!ring || ring.mode !== 'spinning') {
                if (ring) {
                    ring.pos = Math.round(ring.pos);
                    ring.mode = 'stopped';
                    ring.spin.rotation.y = -ring.pos * ring.stepAngle;
                    kick();
                }
                resolve();
                return;
            }
            ring.pending = true;
            ring.resolve = resolve;
            kick();
        });
    }

    /* Имя не вытянулось — хоровод снова ждёт. */
    function settleRing() {
        const ring = state.ring;
        if (!ring) return;
        ring.pos = Math.round(ring.pos);
        ring.rest = ring.pos;
        ring.mode = 'idle';
        ring.idle = !reducedMotion;
        ring.bornAt = performance.now();
        kick();
    }

    /* Конверт напротив зрителя выходит вперёд и поворачивается к нам, остальные
       исчезают. Обещание — когда он на месте открытия. */
    async function pickFront() {
        await ready;
        const ring = state.ring;
        if (!ring) return;
        const item = ring.items[ringFront(ring.pos, ring.items.length)];
        ring.picked = item;
        ring.mode = 'stopped';
        ring.idle = false;
        const others = ring.items.filter((other) => other !== item);
        const away = Promise.all(others.map((other, k) => {
            const s0 = other.holder.scale.x;
            return tween(340, (p) => {
                other.holder.scale.setScalar(Math.max(0.0001, s0 * (1 - p)));
            }, { easing: ease.inCubic, delay: k * 35 }).then(() => { other.holder.visible = false; });
        }));
        // Вынимаем из кольца с тем же положением на экране и ведём к месту открытия.
        scene.attach(item.holder);
        const fromPos = item.holder.position.clone();
        const fromQuat = item.holder.quaternion.clone();
        const s0 = item.holder.scale.x;
        const toQuat = new THREE.Quaternion();
        const flight = tween(720, (p, raw) => {
            const to = openHome();
            item.holder.position.set(lerp(fromPos.x, to.x, p), lerp(fromPos.y, to.y, p),
                lerp(fromPos.z, 0, p) + Math.sin(raw * Math.PI) * 1.2);
            item.holder.quaternion.slerpQuaternions(fromQuat, toQuat, p);
            item.holder.scale.setScalar(lerp(s0, scaleFor(state.slots.stage?.openWidth), p));
            item.shadow.material.opacity = 0.9 * p;
        }, { easing: ease.inOutCubic, delay: 60 });
        await Promise.all([away, flight]);
        item.atOpen = true;
        applyLayout();
        settle();
    }

    /* Конверт открывается: клапан, конфетти, письмо выезжает. */
    async function openPicked() {
        await ready;
        const item = state.ring?.picked;
        if (!item) return;
        await openFlap(item, 620);
        burstConfetti(item);
        await riseLetter(item, 620);
        settle();
    }

    const pickedLetterRect = () => rectOfLetter(state.ring?.picked);

    /* Письмо стало карточкой подопечного: 3D-письмо прячем, конверт за картой
       сжимается и исчезает. Холст не гасим — конфетти ещё летит. */
    async function handOffPicked() {
        const ring = state.ring;
        const item = ring?.picked;
        if (!item) return;
        item.letter.visible = false;
        const s0 = item.holder.scale.x;
        await tween(420, (p) => {
            item.holder.scale.setScalar(Math.max(0.0001, s0 * (1 - p)));
            item.shadow.material.opacity = 0.9 * (1 - p);
        }, { easing: ease.inCubic });
        item.holder.visible = false;
        item.atOpen = false;
        ring.picked = null;
        ring.tilt.visible = false;
        ring.mode = 'hidden';
    }

    // ── Конфетти ────────────────────────────────────────────────────────
    function burstConfetti(item) {
        if (reducedMotion || !item) return;
        if (!state.confetti) {
            const geometry = new THREE.PlaneGeometry(0.07, 0.11);
            const material = new THREE.MeshStandardMaterial({ side: THREE.DoubleSide, roughness: 0.5, metalness: 0.2 });
            const mesh = new THREE.InstancedMesh(geometry, material, CONFETTI_COUNT);
            mesh.frustumCulled = false;
            const color = new THREE.Color();
            for (let i = 0; i < CONFETTI_COUNT; i += 1) {
                mesh.setColorAt(i, color.setHex(CONFETTI_COLORS[i % CONFETTI_COLORS.length]));
            }
            const holder = new THREE.Group();
            holder.add(mesh);
            scene.add(holder);
            state.confetti = {
                holder,
                mesh,
                alive: false,
                bits: Array.from({ length: CONFETTI_COUNT }, () => ({
                    p: new THREE.Vector3(), v: new THREE.Vector3(), r: new THREE.Euler(), w: new THREE.Vector3(),
                })),
            };
        }
        const { bits, mesh, holder } = state.confetti;
        // Хлопок — из конверта: на его месте и в его масштабе (единицы модели).
        holder.position.copy(item.holder.position);
        holder.scale.setScalar(item.holder.scale.x);
        for (const bit of bits) {
            const angle = Math.random() * Math.PI * 2;
            const spread = 0.7 + Math.random() * 1.9;
            bit.p.set((Math.random() - 0.5) * 1.2, 0.3, (Math.random() - 0.5) * 0.4);
            bit.v.set(Math.cos(angle) * spread * 1.05, 2.1 + Math.random() * 1.3, Math.sin(angle) * spread * 0.6);
            bit.r.set(Math.random() * 6, Math.random() * 6, Math.random() * 6);
            bit.w.set((Math.random() - 0.5) * 14, (Math.random() - 0.5) * 14, (Math.random() - 0.5) * 14);
        }
        mesh.visible = true;
        state.confetti.alive = true;
        state.confetti.age = 0;
        kick();
    }

    const dummy = new THREE.Object3D();
    function animateConfetti(dt) {
        const c = state.confetti;
        if (!c?.alive) return;
        c.age += dt;
        const fade = clamp(1 - (c.age - 1.4) / 0.8, 0, 1);
        for (let i = 0; i < c.bits.length; i += 1) {
            const bit = c.bits[i];
            bit.v.y -= 6.5 * dt;
            bit.v.multiplyScalar(1 - 0.9 * dt);
            bit.p.addScaledVector(bit.v, dt);
            bit.r.x += bit.w.x * dt;
            bit.r.y += bit.w.y * dt;
            bit.r.z += bit.w.z * dt;
            dummy.position.copy(bit.p);
            dummy.rotation.copy(bit.r);
            dummy.scale.setScalar(fade);
            dummy.updateMatrix();
            c.mesh.setMatrixAt(i, dummy.matrix);
        }
        c.mesh.instanceMatrix.needsUpdate = true;
        if (fade <= 0) {
            c.alive = false;
            c.mesh.visible = false;
        }
    }

    // ── Жизнь холста ─────────────────────────────────────────────────────
    function dispose() {
        state.disposed = true;
        if (raf) cancelAnimationFrame(raf);
        raf = 0;
        tweens.clear();
        const seen = new Set();
        scene.traverse((node) => {
            if (!node.isMesh) return;
            // Конверты хоровода делят геометрию с моделью-образцом: освобождаем по разу.
            if (node.geometry && !seen.has(node.geometry)) {
                seen.add(node.geometry);
                node.geometry.dispose();
            }
            const materials = Array.isArray(node.material) ? node.material : [node.material];
            materials.forEach((m) => { m?.map?.dispose?.(); m?.dispose?.(); });
        });
        blob.dispose();
        environment.dispose();
        pmrem.dispose();
        renderer.dispose();
    }

    return {
        ready,
        resize,
        layout,
        playArrival,
        letterRect,
        homeLetterRect,
        handOffLetter,
        playSend,
        showRing,
        hideRing,
        spinRing,
        stopRing,
        settleRing,
        pickFront,
        openPicked,
        pickedLetterRect,
        handOffPicked,
        finishAll,
        dispose,
    };
}

/* Есть ли у браузера WebGL — без него раздел показывает картинки. */
export function webglAvailable() {
    try {
        const canvas = document.createElement('canvas');
        return Boolean(canvas.getContext('webgl2') || canvas.getContext('webgl'));
    } catch {
        return false;
    }
}
