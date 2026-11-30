"""MCP «Видеоролики iCORE» (mcp/icore-video): сцены, раскладка, камера и кольца, вход и токены — без сети.

Сам MCP-сервер (пакет mcp) в CI не ставится: здесь проверяется всё, что под ним. Сборка mp4 целиком — только
если есть ffmpeg из пакета imageio-ffmpeg или ICORE_VIDEO_FFMPEG (у MCP он свой; в CI его нет — тест пропускается).
"""
import json
import os
import stat
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), os.pardir, 'mcp', 'icore-video'))

from icore_video_mcp import audio, portal as portal_mod, project, render, store, visuals  # noqa: E402
from icore_video_mcp.portal import Portal, PortalError  # noqa: E402


@pytest.fixture()
def home(tmp_path, monkeypatch):
    monkeypatch.setenv('ICORE_VIDEO_HOME', str(tmp_path / 'home'))
    return tmp_path


def png(tmp_path, name='shot.png', size=(1440, 900)):
    from PIL import Image
    path = tmp_path / name
    Image.new('RGB', size, (248, 250, 252)).save(path)
    return str(path)


# ── сцены ────────────────────────────────────────────────────────────────────

def test_scene_needs_a_line_or_a_pause_and_unique_ids(tmp_path):
    with pytest.raises(project.ProjectError, match='нужен text'):
        project.normalize_scenes([{'id': 'a1'}])
    with pytest.raises(project.ProjectError, match='без повторов'):
        project.normalize_scenes([{'id': 'a1', 'text': 'Раз.'}, {'id': 'a1', 'text': 'Два.'}])
    with pytest.raises(project.ProjectError, match='нет ни одной реплики'):
        project.normalize_scenes([{'id': 'p1', 'silent': 2}])
    with pytest.raises(project.ProjectError, match='длиннее 600'):
        project.normalize_scenes([{'text': 'а' * 601}])
    scenes = project.normalize_scenes([{'text': 'Раз.'}, {'silent': 1.5}, {'text': 'Два.', 'gap': 0.2, 'hold': 1}])
    assert [s['id'] for s in scenes] == ['s1', 's2', 's3']
    assert scenes[1]['silent'] == 1.5 and scenes[2]['gap'] == 0.2


def test_pictures_and_rectangles_are_checked_before_anything_is_spent(tmp_path):
    shot = png(tmp_path)
    with pytest.raises(project.ProjectError, match='нет файла'):
        project.normalize_scenes([{'text': 'Раз.', 'visual': {'type': 'image', 'path': str(tmp_path / 'nope.png')}}])
    with pytest.raises(project.ProjectError, match='не картинка'):
        txt = tmp_path / 'a.txt'
        txt.write_text('x')
        project.normalize_scenes([{'text': 'Раз.', 'visual': {'type': 'image', 'path': str(txt)}}])
    with pytest.raises(project.ProjectError, match=r'\[x, y, ширина, высота\]'):
        project.normalize_scenes([{'text': 'Раз.', 'highlight': {'rect': [1, 2, 3]}}])
    with pytest.raises(project.ProjectError, match='больше нуля'):
        project.normalize_scenes([{'text': 'Раз.', 'zoom': [0.1, 0.1, 0, 0.2]}])
    with pytest.raises(project.ProjectError, match='slide, image или pdf'):
        project.normalize_scenes([{'text': 'Раз.', 'visual': {'type': 'video'}}])
    scenes = project.normalize_scenes([{'text': 'Раз.', 'visual': {'type': 'image', 'path': shot},
                                        'highlight': {'rect': [0.1, 0.2, 0.3, 0.1], 'at': 'Раз'},
                                        'zoom': [0.1, 0.1, 0.5, 0.5]}])
    assert scenes[0]['highlight'] == [{'rect': [0.1, 0.2, 0.3, 0.1], 'at': 'Раз'}]
    assert scenes[0]['zoom'] == {'rect': [0.1, 0.1, 0.5, 0.5]}


def test_scene_without_a_picture_keeps_the_previous_one_and_the_first_gets_a_title_card(tmp_path):
    shot = png(tmp_path)
    p = {'title': 'Как войти', 'scenes': project.normalize_scenes([
        {'text': 'Вступление.'},
        {'text': 'Откройте портал.', 'visual': {'type': 'image', 'path': shot}},
        {'text': 'Введите логин.'},
    ])}
    first, second, third = project.resolved_visuals(p)
    assert first == {'type': 'slide', 'title': 'Как войти', 'bullets': []}
    assert second is third, 'одна картинка — без наплыва между репликами'


# ── раскладка, камера, кольца ────────────────────────────────────────────────

def _clips(scenes, seconds=2.0):
    words = [{'w': 'Откройте', 't': 0.0, 'e': 0.5}, {'w': 'портал', 't': 0.6, 'e': 1.0},
             {'w': 'и', 't': 1.05, 'e': 1.1}, {'w': 'логин', 't': 1.4, 'e': 1.9}]
    return {s['id']: {'duration': seconds, 'words': words, 'f32': None} for s in scenes if not s.get('silent')}


def test_timeline_puts_pauses_before_lines_and_marks_chapters():
    scenes = project.normalize_scenes([
        {'id': 'i1', 'chapter': 'Вступление', 'text': 'Раз.'},
        {'id': 'a1', 'chapter': 'Вход', 'text': 'Два.', 'hold': 0.5},
        {'id': 'p1', 'silent': 1.0},
        {'id': 'a2', 'text': 'Три.', 'gap': 0.2},
    ])
    tl = render.build_timeline(scenes, _clips(scenes))
    s = {item['id']: item for item in tl['items']}
    assert s['i1']['s'] == render.LEAD
    assert s['a1']['s'] == pytest.approx(s['i1']['e'] + render.CHAPTER_GAP), 'новая глава — пауза длиннее'
    assert s['p1']['s'] == pytest.approx(s['a1']['e'] + 0.5 + render.GAP)
    assert s['a2']['s'] == pytest.approx(s['p1']['e'] + 0.2)
    assert tl['total'] == pytest.approx(s['a2']['e'] + render.TAIL)
    assert [c['title'] for c in tl['chapters']] == ['Вступление', 'Вход']
    assert tl['chapters'][0]['s'] == 0.0


def test_camera_rect_keeps_the_frame_proportions_and_stays_on_the_canvas():
    x, y, w, h = render._camera_rect((1800, 1000, 100, 50), (1920, 1080))
    assert w / h == pytest.approx(1920 / 1080)
    assert x + w <= 1920 + 1e-6 and y + h <= 1080 + 1e-6 and x >= 0 and y >= 0
    assert render._camera_rect((0, 0, 5000, 5000), (1920, 1080)) == (0.0, 0.0, 1920, 1080)


def _plan(tmp_path, scenes_raw):
    shot = png(tmp_path)
    for scene in scenes_raw:
        if scene.get('visual') == 'shot':
            scene['visual'] = {'type': 'image', 'path': shot}
    scenes = project.normalize_scenes(scenes_raw)
    p = {'title': 'Проба', 'scenes': scenes}
    resolved = project.resolved_visuals(p)
    built = {}

    def visual_of(i):
        key = json.dumps(resolved[i], sort_keys=True)
        if key not in built:
            built[key] = visuals.build(resolved[i], (1920, 1080), 'Проба')
        return key, built[key]

    tl = render.build_timeline(scenes, _clips(scenes))
    return render.Plan(scenes, tl, visual_of, (1920, 1080)), tl


def test_zoom_on_a_word_shows_the_whole_screen_first(tmp_path):
    plan, tl = _plan(tmp_path, [
        {'id': 'i1', 'text': 'Вступление.'},
        {'id': 'a1', 'text': 'Откройте портал и логин.', 'visual': 'shot',
         'zoom': {'rect': [0.4, 0.4, 0.2, 0.1], 'at': 'логин'}},
    ])
    a1 = tl['items'][1]
    word = a1['s'] + 1.4
    assert plan.camera_at(a1['s'] + 0.2) == plan.full
    zoomed = plan.camera_at(word + render.CAMERA_MOVE + 0.1)
    assert zoomed[2] < 1920 / 2, 'на слове камера приблизилась'


def test_ring_lights_up_on_its_word_and_only_over_its_own_picture(tmp_path):
    plan, tl = _plan(tmp_path, [
        {'id': 'a1', 'text': 'Откройте портал и логин.', 'visual': 'shot',
         'highlight': {'rect': [100, 100, 200, 50], 'at': 'логин'}},
        {'id': 'a2', 'text': 'Дальше.', 'visual': {'type': 'slide', 'title': 'Готово'}},
    ])
    a1 = tl['items'][0]
    maker = render.FrameMaker(plan)
    before, _cam, _prev = maker._state(a1['s'] + 1.0)
    after, _cam, _prev = maker._state(a1['s'] + 1.4 + 0.3)
    assert before[5] == () and len(after[5]) == 1
    a2 = tl['items'][1]
    later, _cam, _prev = maker._state(a2['s'] + 0.5)
    assert later[5] == (), 'на чужой картинке кольца нет'


def test_identical_frames_are_not_redrawn(tmp_path):
    plan, tl = _plan(tmp_path, [{'id': 'a1', 'text': 'Откройте портал.', 'visual': 'shot'}])
    maker = render.FrameMaker(plan)
    first = maker.frame(1.0)
    assert maker.frame(1.0 + 1 / render.FPS) is first
    assert len(first) == 1920 * 1080 * 3


def test_rectangles_in_fractions_or_source_pixels_land_in_the_same_place(tmp_path):
    vis = visuals.place_image(visuals.load_image(png(tmp_path)), (1920, 1080), frame='window')
    by_px = vis.to_canvas([144, 90, 288, 90])
    by_share = vis.to_canvas([0.1, 0.1, 0.2, 0.1])
    assert by_px == pytest.approx(by_share)
    bx, by, bw, bh = vis.box
    assert by_px[0] == pytest.approx(bx + 0.1 * bw) and by_px[2] == pytest.approx(0.2 * bw)


def test_slides_fit_long_text_into_the_frame():
    slide = visuals.slide((1080, 1920), title='Очень длинное название ролика ' * 4, bullets=['Пункт'] * 3)
    assert slide.image.size == (1080, 1920)


# ── текст реплик ─────────────────────────────────────────────────────────────

def test_lint_points_at_what_the_voice_reads_badly():
    hints = ' '.join(audio.lint('В 2026 году откройте iCORE — и нажмите.'))
    assert 'цифры' in hints and 'латиница' in hints and 'тире' in hints
    assert audio.lint('Откройте портал Ай-ко́р.') == []
    assert any('не после гласной' in h for h in audio.lint('Пр́ивет.'))


def test_word_is_found_without_case_stress_or_ending():
    words = [{'w': 'Введите', 't': 0.5, 'e': 0.9}, {'w': 'логином', 't': 1.0, 'e': 1.5}]
    assert audio.find_word(words, 'введи́те') == 0.5
    assert audio.find_word(words, '«логин»') == 1.0
    assert audio.find_word(words, 'пароль') is None
    assert audio.find_word(words, 'логин', after=1.2) is None


def test_new_take_is_a_new_cache_key_and_the_same_text_is_free():
    base = audio.cache_key('m', 'Charon', 'lesson', 'Привет.')
    assert base == audio.cache_key('m', 'Charon', 'lesson', 'Привет.', 1)
    assert base != audio.cache_key('m', 'Charon', 'lesson', 'Привет.', 2)
    assert base != audio.cache_key('m', 'Kore', 'lesson', 'Привет.')


def test_only_male_voices_get_the_low_pitch_check():
    assert audio.GENDERS['Charon'] == 'male' and audio.GENDERS['Kore'] == 'female'
    assert audio.MALE_SHARE['Charon'] == 0.15 and audio.MALE_SHARE_DEFAULT < 0.15


# ── вход и токены ────────────────────────────────────────────────────────────

class _Resp:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self._body = body if body is not None else {}
        self.headers = headers or {}

    def json(self):
        return self._body


def test_session_file_is_private_and_never_holds_a_password(home):
    p = Portal(api='http://portal.test')
    p._save({'access_token': 'a.b.c', 'refresh_token': 'r.s.t', 'user': {'id': 7}})
    path = store.path('credentials.json')
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600
    saved = json.load(open(path, encoding='utf-8'))
    assert set(saved) == {'access_token', 'refresh_token', 'user', 'api', 'saved_at'}
    assert Portal(api='http://other.test').creds() is None, 'сессия одного портала не уходит в другой'


def test_broken_access_token_leads_to_a_refresh_not_to_a_crash(home):
    p = Portal(api='http://portal.test')
    p._save({'access_token': 'испорчен', 'refresh_token': 'r.s.t', 'user': {'id': 7}})
    assert p.creds()['access_token'] == ''
    p._save({'access_token': 'a.b.c', 'refresh_token': 'плохой', 'user': {'id': 7}})
    assert p.creds() is None


def test_expired_access_is_refreshed_once_and_the_new_pair_is_kept(home, monkeypatch):
    p = Portal(api='http://portal.test')
    p._save({'access_token': 'old.access', 'refresh_token': 'old.refresh', 'user': {'id': 7}})
    calls = []

    def fake_send(method, route, json=None, token=None, extra_headers=None, timeout=60.0):
        calls.append((route, token, (extra_headers or {}).get('X-Refresh-Token')))
        if route == '/api/auth/refresh':
            return _Resp(200, {'access_token': 'new.access', 'refresh_token': 'new.refresh'})
        return _Resp(401, {'code': 'TOKEN_EXPIRED'}) if token == 'old.access' else _Resp(200, {'ok': True})

    monkeypatch.setattr(p, '_send', fake_send)
    assert p.call('GET', '/api/video-tts/config') == {'ok': True}
    assert [c[0] for c in calls] == ['/api/video-tts/config', '/api/auth/refresh', '/api/video-tts/config']
    assert calls[1][2] == 'old.refresh' and calls[2][1] == 'new.access'
    assert p.creds()['refresh_token'] == 'new.refresh'


def test_revoked_session_is_forgotten_and_asks_for_login(home, monkeypatch):
    p = Portal(api='http://portal.test')
    p._save({'access_token': 'old.access', 'refresh_token': 'old.refresh', 'user': {'id': 7}})
    monkeypatch.setattr(p, '_send', lambda method, route, **kw: _Resp(401, {'code': 'SESSION_REVOKED'}))
    with pytest.raises(PortalError) as err:
        p.call('GET', '/api/video-tts/config')
    assert err.value.code == portal_mod.SIGNED_OUT
    assert p.creds() is None


def test_busy_server_and_vertex_overload_are_waited_out_but_the_daily_limit_is_not(home, monkeypatch):
    p = Portal(api='http://portal.test')
    answers = [PortalError('busy', 'BUSY', 429, retry_after=3), PortalError('vertex', 'VERTEX_BUSY', 503, retry_after=15),
               {'audio': '', 'cost_usd': 0.002}]
    waits = []

    def fake_call(method, route, json=None, timeout=180.0):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(p, 'call', fake_call)
    monkeypatch.setattr(portal_mod.time, 'sleep', waits.append)
    assert p.synthesize(1, 'Привет.', 'Charon', 'lesson')['cost_usd'] == 0.002
    assert waits == [3, 15]
    monkeypatch.setattr(p, 'call', lambda *a, **k: (_ for _ in ()).throw(PortalError('limit', 'DAILY_LIMIT', 429)))
    with pytest.raises(PortalError) as err:
        p.synthesize(1, 'Привет.', 'Charon', 'lesson')
    assert err.value.code == 'DAILY_LIMIT'


def test_device_login_waits_and_saves_the_session(home, monkeypatch):
    p = Portal(api='http://portal.test')
    replies = [_Resp(200, {'device_code': 'dc', 'user_code': 'KXQM-ZPRT', 'verification_uri_complete': 'u',
                           'expires_in': 600, 'interval': 1}),
               _Resp(400, {'error': 'authorization_pending'}),
               _Resp(200, {'access_token': 'a.b.c', 'refresh_token': 'r.s.t', 'user': {'id': 7, 'name': 'Асель'}})]
    monkeypatch.setattr(p, '_send', lambda *a, **k: replies.pop(0))
    monkeypatch.setattr(portal_mod.time, 'sleep', lambda s: None)
    assert p.start_login()['user_code'] == 'KXQM-ZPRT'
    assert p.poll_login(30) == 'ok'
    assert p.user() == {'id': 7, 'name': 'Асель'} and p.pending_login() is None


def test_project_folder_names_are_safe_latin():
    assert store.slugify('Как войти в портал iCORE!') == 'kak-voyti-v-portal-icore'
    assert store.slugify('***').startswith('rolik-')


# ── сборка целиком (нужен ffmpeg из imageio-ffmpeg) ──────────────────────────

def _ffmpeg_available():
    if os.environ.get('ICORE_VIDEO_FFMPEG') and os.path.exists(os.environ['ICORE_VIDEO_FFMPEG']):
        return True
    try:
        import imageio_ffmpeg  # noqa: F401
        return True
    except ImportError:
        return False


@pytest.mark.skipif(not _ffmpeg_available(), reason='нужен ffmpeg из imageio-ffmpeg (ICORE_VIDEO_FFMPEG)')
def test_whole_video_is_assembled_with_voice_chapters_and_cover(tmp_path):
    from icore_video_mcp import ff
    shot = png(tmp_path)
    scenes = project.normalize_scenes([
        {'id': 'i1', 'chapter': 'Вступление', 'text': 'Раз.', 'visual': {'type': 'slide', 'title': 'Проба'}},
        {'id': 'a1', 'chapter': 'Вход', 'text': 'Два.', 'visual': {'type': 'image', 'path': shot},
         'highlight': {'rect': [0.1, 0.1, 0.2, 0.1]}, 'zoom': [0.0, 0.0, 0.5, 0.5]},
    ])
    clips = {}
    for k, scene in enumerate(scenes):
        t = np.arange(int(1.2 * audio.SR)) / audio.SR
        x = 0.2 * np.sin(2 * np.pi * (180 + 60 * k) * t)
        f32 = tmp_path / f'{scene["id"]}.f32'
        x.astype('<f4').tofile(f32)
        clips[scene['id']] = {'duration': 1.2, 'words': [], 'f32': str(f32)}
    tl = render.build_timeline(scenes, clips)
    p = {'title': 'Проба', 'scenes': scenes}
    resolved = project.resolved_visuals(p)
    built = {}

    def visual_of(i):
        key = json.dumps(resolved[i], sort_keys=True)
        built.setdefault(key, visuals.build(resolved[i], (1280, 720), 'Проба'))
        return key, built[key]

    plan = render.Plan(scenes, tl, visual_of, (1280, 720))
    build = tmp_path / 'build'
    build.mkdir()
    video = str(build / 'video.mp4')
    render.render_video(plan, video)
    voice = render.master(render.mix_voice(tl), str(build))
    out = str(tmp_path / 'Проба.mp4')
    render.assemble(video, voice, tl, 'Проба', 'тест', out, str(build))
    assert ff.duration(out) == pytest.approx(tl['total'], abs=0.1)
    lufs, peak = ff.loudness(out)
    assert -17.5 < lufs < -14.5 and peak <= -1.0
    info = ff.stderr_of(['-i', out])
    assert 'Chapter #0:1' in info and 'attached pic' in info
