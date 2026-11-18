"""Matemática pura do pipeline: janelas de corte, remapeamento de legenda e templates."""
import pytest

import tasks
from celery_app import QUEUE_CONTROL, QUEUE_GPU, celery_app
from modules import retention, subtitle_engine


def _word(text: str, start_ms: int, end_ms: int) -> dict:
    return {"word": text, "start_ms": start_ms, "end_ms": end_ms}


# ---------------------------------------------------------------- tasks.py
def test_clamp_expands_tiny_window_to_minimum():
    start, end = tasks._clamp_clip_window(100, 104, video_duration=600)
    assert end - start == pytest.approx(30) and start < 102 < end


def test_clamp_caps_long_window_and_stays_inside_video():
    start, end = tasks._clamp_clip_window(500, 800, video_duration=600)
    assert end == 600 and end - start == pytest.approx(90)


def test_clamp_swaps_inverted_times_and_handles_short_video():
    start, end = tasks._clamp_clip_window(50, 10, video_duration=20)
    assert (start, end) == (0.0, 20)


def test_cap_intervals_truncates_at_budget():
    capped = tasks._cap_intervals([(0, 10), (20, 30), (40, 50)], max_total=15)
    assert capped == [(0, 10), (20, 25)]
    assert tasks._cap_intervals([(0, 4)], max_total=15) == [(0, 4)]


def test_rebase_words_makes_times_relative_and_clips_the_tail():
    words = [_word("antes", 0, 900), _word("dentro", 1000, 1500), _word("borda", 1900, 2600), _word("fora", 2000, 2100)]
    assert tasks._rebase_words(words, 1.0, 2.0) == [_word("dentro", 0, 500), _word("borda", 900, 1000)]


def test_sentence_bounds_use_punctuation_and_pauses():
    words = [_word("Olha", 0, 300), _word("isso.", 300, 700), _word("Agora", 800, 1100),
             _word("sim", 1100, 1400), _word("depois", 2500, 2900)]
    starts, ends = tasks._sentence_bounds(words)
    assert starts == [0.0, 0.8, 2.5]
    assert ends == [0.7, 1.4, 2.9]


def test_snap_window_never_cuts_a_sentence_in_half():
    words = [_word("Primeira", 0, 500), _word("frase.", 500, 1000),
             _word("Segunda", 2000, 2500), _word("frase", 2500, 9000), _word("longa.", 9000, 9800),
             _word("Terceira.", 11000, 11500)]
    start, end = tasks._snap_window(words, start=2.2, end=9.7, duration=60)
    assert start == pytest.approx(2.0 - 0.15)      # recuou até o início da frase
    assert end == pytest.approx(9.8 + 0.4)         # avançou até o ponto final
    assert tasks._snap_window([], 1.0, 2.0, 60) == (1.0, 2.0)


def _speech(n_sentences: int, sentence_s: float = 4.0, gap_s: float = 1.0) -> list[dict]:
    words, t = [], 0.0
    for i in range(n_sentences):
        words.append(_word(f"frase{i}", int(t * 1000), int((t + sentence_s - 0.3) * 1000)))
        words.append(_word("fim.", int((t + sentence_s - 0.3) * 1000), int((t + sentence_s) * 1000)))
        t += sentence_s + gap_s
    return words


def test_expand_window_grows_by_whole_sentences_using_real_ratio():
    words = _speech(30)                                   # frases de 4s a cada 5s
    # janela de 33s que rendeu só 23.6s (aproveitamento ~0.72) precisa crescer
    grown = tasks._expand_window_for_min(words, 20.0, 53.0, out_len=23.6, duration=200.0)
    assert grown is not None
    start, end = grown
    assert start <= 20.0 and end >= 53.0
    assert (end - start) * (23.6 / 33.0) >= tasks.MIN_ACCEPTABLE_OUT   # projeção passa de 30s
    _, ends = tasks._sentence_bounds(words)
    assert any(abs(end - 0.4 - e) < 1e-6 for e in ends)               # termina no fim de frase


def test_expand_window_respects_video_end_and_gives_up_when_nothing_left():
    words = _speech(4)                                    # vídeo de ~20s: não há mais o que ganhar
    assert tasks._expand_window_for_min(words, 0.0, 20.0, out_len=10.0, duration=20.0) is None
    assert tasks._expand_window_for_min([], 0.0, 20.0, out_len=10.0, duration=20.0) is None


def test_overlap_ratio_is_relative_to_the_shorter_window():
    assert tasks._overlap_ratio((0, 10), (5, 30)) == pytest.approx(0.5)
    assert tasks._overlap_ratio((0, 10), (10, 20)) == 0


# ------------------------------------------------------------ retention.py
def test_map_time_skips_removed_silences():
    keep = [(0.0, 2.0), (5.0, 8.0)]
    assert retention.map_time(1.0, keep) == pytest.approx(1.0)
    assert retention.map_time(3.5, keep) == pytest.approx(2.0)   # dentro do silêncio cortado
    assert retention.map_time(6.0, keep) == pytest.approx(3.0)
    assert retention.kept_duration(keep) == pytest.approx(5.0)


def test_remap_words_drops_words_inside_cut_regions():
    keep = [(0.0, 2.0), (5.0, 8.0)]
    words = [_word("fica", 500, 900), _word("some", 3000, 3400), _word("volta", 5500, 6000)]
    out = retention.remap_words(words, keep)
    assert [w["word"] for w in out] == ["fica", "volta"]
    assert out[1]["start_ms"] == 2500 and out[1]["end_ms"] == 3000


def test_select_expr_is_valid_ffmpeg_syntax():
    assert retention.select_expr([(0, 1.5), (2, 3)]) == "between(t,0.000,1.500)+between(t,2.000,3.000)"


@pytest.mark.parametrize("phrase,junk", [
    ("fala galera beleza", True), ("se inscreve no canal", True), ("link na descrição", True),
    ("o mapa do GTA 6 vazou", False),
])
def test_junk_speech_detection(phrase, junk):
    assert bool(retention.JUNK_SPEECH_RE.search(phrase)) is junk


# ------------------------------------------------------- subtitle_engine.py
def test_resolve_template_defaults_and_overrides():
    assert subtitle_engine.resolve_template(None) == subtitle_engine.TEMPLATES[subtitle_engine.DEFAULT_TEMPLATE_ID]
    assert subtitle_engine.resolve_template({"template": "nao_existe"})["highlight_color"] == \
        subtitle_engine.TEMPLATES[subtitle_engine.DEFAULT_TEMPLATE_ID]["highlight_color"]
    custom = subtitle_engine.resolve_template({"template": "mrbeast_yellow", "position": "top", "strip_music": True})
    assert custom["position"] == "top" and custom["position_explicit"] is True and custom["strip_music"] is True
    assert "position_explicit" not in subtitle_engine.resolve_template({"position": "em_qualquer_lugar"})


def test_resolve_template_never_mutates_the_catalog():
    subtitle_engine.resolve_template({"template": "hormozi_pink", "position": "top"})
    assert "position_explicit" not in subtitle_engine.TEMPLATES["hormozi_pink"]


def test_hex_to_ffmpeg():
    assert subtitle_engine.hex_to_ffmpeg("#ec4899") == "0xEC4899"


@pytest.mark.parametrize("template_id", list(subtitle_engine.TEMPLATES))
def test_every_template_renders_a_wellformed_ass_file(tmp_path, template_id):
    words = [_word(w, i * 400, i * 400 + 350) for i, w in enumerate("o mapa do gta seis vazou hoje".split())]
    path = subtitle_engine.generate_ass_subtitles(
        words, str(tmp_path / "sub.ass"), subtitle_engine.resolve_template({"template": template_id}), "GANCHO FORTE"
    )
    content = open(path, encoding="utf-8").read()
    assert "[Script Info]" in content and "[V4+ Styles]" in content and "[Events]" in content
    assert "PlayResX: 1080" in content and "PlayResY: 1920" in content
    dialogues = [line for line in content.splitlines() if line.startswith("Dialogue:")]
    assert len(dialogues) >= len(words)            # ao menos um evento por palavra ativa
    assert any("vazou" in line.lower() for line in dialogues)


# ------------------------------------------------------------ celery_app.py
@pytest.mark.parametrize("task,queue", [
    ("tasks.process_auto_clipper", QUEUE_GPU),
    ("tasks.process_rerender_clip", QUEUE_GPU),
    ("tasks.run_repost_rules", QUEUE_GPU),
    ("tasks.dispatch_due_posts", QUEUE_CONTROL),
    ("tasks.process_scheduled_post", QUEUE_CONTROL),
    ("tasks.cleanup_published_clips", QUEUE_CONTROL),
    ("tasks.reap_stale_jobs", QUEUE_CONTROL),
])
def test_tasks_are_routed_to_the_right_queue(task, queue):
    """Publicação e manutenção nunca podem acordar a instância GPU."""
    assert celery_app.amqp.router.route({}, task)["queue"].name == queue


def test_every_beat_entry_points_to_a_registered_task():
    celery_app.loader.import_default_modules()
    for entry in celery_app.conf.beat_schedule.values():
        assert entry["task"] in celery_app.tasks, entry["task"]
