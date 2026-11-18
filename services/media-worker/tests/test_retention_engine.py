"""Engenharia de Retenção (preset `retencao`): pausas <= 0,15 s, cold open do final, punch-in por
região, SFX, legenda karaokê e o split 40/60 renderizado de verdade (quando há FFmpeg)."""
import shutil
import subprocess

import pytest

from modules import dynamic_editor, retention, subtitle_engine, video_composer


def _w(text: str, start_ms: int, end_ms: int) -> dict:
    return {"word": text, "start_ms": start_ms, "end_ms": end_ms}


CFG = dynamic_editor.resolve_intensity("retencao")


# ------------------------------------------------------------- camada 2: ritmo
def test_retencao_keeps_at_most_015s_of_silence_between_speech():
    words = [_w("olha", 0, 400), _w("isso", 900, 1300)]   # pausa natural de 0,5 s
    kw = {k: CFG[k] for k in ("merge_gap", "pre_pad", "post_pad")}
    kept = retention.keep_intervals(words, 0.0, 2.0, max_pause=CFG["max_pause"], pad=CFG["pad"], **kw)
    assert kept == [(0.0, 0.48), (0.85, 1.38)]
    # sobra só a folga das bordas: 0,08 s depois da fala + 0,05 s antes da próxima = 0,13 s <= 0,15 s
    assert (kept[0][1] - 0.4) + (0.9 - kept[1][0]) <= 0.15 + 1e-9
    assert kept[0][1] - 0.4 >= 0.05   # margem de segurança no fim da palavra (não engole vogal)


def test_retencao_merges_natural_pause_up_to_015s():
    words = [_w("olha", 0, 400), _w("isso", 500, 900)]   # pausa de 0,1 s: continua contínuo
    kw = {k: CFG[k] for k in ("merge_gap", "pre_pad", "post_pad")}
    assert retention.keep_intervals(words, 0.0, 2.0, max_pause=CFG["max_pause"], pad=CFG["pad"], **kw) == [(0.0, 0.98)]


def test_default_keep_intervals_unchanged_without_overrides():
    words = [_w("a", 0, 400), _w("b", 700, 1100)]   # pausa de 0,3 s < MERGE_GAP_S: fica contínua
    assert retention.keep_intervals(words, 0.0, 2.0) == [(0.0, 1.22)]


def test_impact_times_only_on_rising_edge_and_respect_min_gap():
    act = [(0.0, 0.01), (0.5, 0.01), (1.0, 0.09), (1.2, 0.10), (1.4, 0.08), (2.0, 0.01), (3.5, 0.01), (4.0, 0.12)]
    assert retention.impact_times(act) == [1.0, 4.0]   # 1,2 e 1,4 já estavam agitados
    assert retention.impact_times(None) == []
    assert retention.impact_times([(0.0, 0.01), (0.5, 0.09), (1.6, 0.01), (1.9, 0.09)], min_gap=2.0) == [0.5]


# ------------------------------------------------------------ camada 1: gancho
def _talk(n: int, step_ms: int = 600) -> list[dict]:
    return [_w(f"p{i}", i * step_ms, i * step_ms + 400) for i in range(n)]


def test_cold_open_comes_from_the_end_with_1_5_to_2_5s():
    words = _talk(60)                       # ~36 s
    out_len = 36.0
    peaks = [30.0, 30.4, 30.9, 9.0]         # o maior pico (3 juntos) está no final
    team = dynamic_editor.plan_teaser_end(words, peaks, [], out_len, (1.5, 2.5))
    assert team is not None
    a, b = team
    assert a >= out_len * 0.55 and 1.3 <= b - a <= 2.5 and b <= out_len - 0.3
    assert 29.0 <= a <= 30.5   # abre pouco antes do pico


def test_cold_open_skipped_for_short_clip_or_no_peak_in_the_tail():
    assert dynamic_editor.plan_teaser_end(_talk(10), [3.0], [], 8.0) is None
    assert dynamic_editor.plan_teaser_end(_talk(60), [5.0], [], 36.0) is None   # pico só no começo


# ------------------------------------------------------- camada 3: punch por região
def test_region_punches_never_leave_more_than_3s_without_stimulus():
    words = _talk(80)
    out_len = 48.0
    events = [{"t": 10.0, "word": "bateu", "strength": 2}, {"t": 20.0, "word": "incrível", "strength": 2}]
    punches = dynamic_editor.plan_region_punches(words, events, [20.1], [30.0], out_len, CFG, seed=1)
    times = [0.0, *[p["t0"] for p in punches], out_len]
    assert all(b - a <= 3.0 + 1e-6 for a, b in zip(times, times[1:]))
    lo, hi = CFG["punch_range"]
    assert all(lo <= p["factor"] <= hi for p in punches)
    by_why = {p["why"]: p["region"] for p in punches}
    assert by_why["impacto"] == "game" and by_why["ação"] == "game"     # batida/impacto -> gameplay
    assert by_why["expressão"] == "face"                                  # expressão forte -> facecam
    assert all(p["t1"] - p["t0"] <= CFG["punch_hold"] + 1e-6 for p in punches)


def test_filler_punches_alternate_between_regions():
    punches = dynamic_editor.plan_region_punches(_talk(60), [], [], [], 36.0, CFG, seed=3)
    regions = [p["region"] for p in punches]
    assert len(regions) >= 8 and all(a != b for a, b in zip(regions, regions[1:]))


def test_adapt_for_layout_falls_back_to_full_frame_zoom():
    stacked = dynamic_editor.adapt_for_layout(CFG, stack=True)
    assert stacked["region_punch"] and not stacked["framing"]
    flat = dynamic_editor.adapt_for_layout(CFG, stack=False)
    assert not flat["region_punch"] and flat["framing"] and flat["zooms"][1:4:2] == (1.12, 1.18)
    other = dynamic_editor.resolve_intensity("dynamic")
    assert dynamic_editor.adapt_for_layout(other, stack=False) is other


# ------------------------------------------------------------ camada 5: som
def test_sfx_map_police_riser_impact_boom_and_subtle_pop(tmp_path, monkeypatch):
    monkeypatch.setattr(dynamic_editor, "mix_audio", lambda voice, plan, out, seed: voice)
    words = _talk(70)
    words[10]["word"] = "polícia"
    words[20]["word"] = "bateu"
    words[30]["word"] = "dinheiro"
    keywords = [{"word": "polícia", "strength": 2}, {"word": "bateu", "strength": 2}, {"word": "dinheiro", "strength": 2}]
    cfg = {**CFG, "beat_snap": False}
    plan, _, _ = dynamic_editor.build_plan(
        words, [], 42.0, cfg, "voz.wav", str(tmp_path), seed=1, keywords=keywords)
    kinds = {e["kind"] for e in plan.sfx_events}
    assert {"riser", "boom", "pop"} <= kinds
    pop = next(e for e in plan.sfx_events if e["kind"] == "pop")
    assert pop["gain_db"] <= -20.0   # "pop sutil"
    assert plan.region_punches and plan.cfg["region_punch"]
    assert not plan.flashes   # sem flash na retenção


# ----------------------------------------------------------- camada 4: legenda
def test_gta_retencao_template_is_karaoke_uppercase_on_the_divider():
    tpl = subtitle_engine.resolve_template({"template": "gta_retencao"})
    assert tpl["words_per_chunk"] == 3 and tpl["uppercase"] and tpl["intensity"] == "retencao"
    assert tpl["highlight_color"] == "#FFD60A" and tpl["emphasis_color"] == "#00E65B"
    assert tpl["position_explicit"] and tpl["retention_split"] and tpl["split_ratio"] == 0.40


def test_karaoke_ass_sits_on_the_split_line(tmp_path):
    tpl = subtitle_engine.resolve_template({"template": "gta_retencao"})
    words = [_w("ele", 0, 300), _w("achou", 300, 700), _w("facil", 700, 1100), _w("fugir", 1100, 1500)]
    path = subtitle_engine.generate_ass_subtitles(words, str(tmp_path / "a.ass"), tpl, hook_text="")
    text = open(path, encoding="utf-8").read()
    # alinhado ao topo, centro do texto em y = 0,40 * 1920 = 768 px
    style = next(line for line in text.splitlines() if line.startswith("Style: Default"))
    fields = style.split(",")
    assert fields[1] == "Anton" and fields[18] == "8" and int(fields[21]) == 768 - int(88 * 0.6)
    assert int(fields[16]) == 6    # contorno preto forte
    assert "&H000AD6FF" in text    # palavra ativa em #FFD60A (formato BGR do ASS)
    assert "ELE" in text and "ACHOU" in text   # caixa alta, 3 palavras por bloco


def test_hook_headline_breaks_in_two_lines(tmp_path):
    tpl = subtitle_engine.resolve_template({"template": "gta_retencao"})
    path = subtitle_engine.generate_hook_ass("Ele achou que era fácil fugir no GTA 6", str(tmp_path / "h.ass"), tpl, 2.0,
                                             two_lines=True)
    assert r"\N" in open(path, encoding="utf-8").read()
    short = subtitle_engine.generate_hook_ass("Olha isso", str(tmp_path / "h2.ass"), tpl, 2.0, two_lines=True)
    assert r"\N" not in open(short, encoding="utf-8").read()


# ------------------------------------------------------------ camada 3: split 40/60
def test_region_zoom_filter_builds_punch_windows():
    assert video_composer._region_zoom_filter(1080, 768, [], 0.5) == "null"
    f = video_composer._region_zoom_filter(1080, 768, [(2.0, 2.55, 1.2), (5.0, 5.55, 1.12)], 0.35)
    assert "zoompan=" in f and "0.200*between" in f and "0.120*between" in f and "s=1080x768" in f


def test_retention_stack_requires_exactly_one_game_source(tmp_path):
    with pytest.raises(video_composer.RenderError):
        video_composer.render_retention_stack("a.mp4", 0, 1, "s.ass", str(tmp_path / "o.mp4"))
    with pytest.raises(video_composer.RenderError):
        video_composer.render_retention_stack(
            "a.mp4", 0, 1, "s.ass", str(tmp_path / "o.mp4"), broll_path="b.mp4", game_crop="crop=1:1:0:0",
            cam_rect=(0, 0, 10, 10))


@pytest.mark.skipif(shutil.which("ffmpeg") is None or shutil.which("ffprobe") is None, reason="precisa do FFmpeg")
def test_retention_stack_renders_1080x1920_with_punches(tmp_path):
    def synth(name: str, pattern: str, seconds: int) -> str:
        out = str(tmp_path / name)
        subprocess.run(
            ["ffmpeg", "-y", "-v", "error", "-f", "lavfi", "-i", f"{pattern}=size=1280x720:rate=30",
             "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000", "-t", str(seconds),
             "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", out], check=True)
        return out

    main, broll = synth("cam.mp4", "testsrc2", 5), synth("game.mp4", "smptebars", 5)
    tpl = subtitle_engine.resolve_template({"template": "gta_retencao"})
    ass = subtitle_engine.generate_ass_subtitles(
        [_w("teste", 200, 700), _w("de", 700, 900), _w("split", 900, 1500)], str(tmp_path / "s.ass"), tpl, "")
    out = str(tmp_path / "out.mp4")
    res = video_composer.render_retention_stack(
        main, 0.0, 4.0, ass, out, broll_path=broll,
        punch_windows=[(1.0, 1.55, "face", 1.2), (2.5, 3.05, "game", 1.15)], border_px=4,
    )
    assert res.duration_s == pytest.approx(4.0, abs=0.05)
    probe = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", out],
        capture_output=True, text=True, check=True).stdout.strip()
    assert probe == "1080,1920"
