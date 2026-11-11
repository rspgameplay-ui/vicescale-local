"""Detecta legenda já embutida no vídeo (texto "queimado" na imagem).

Heurística sem OCR (rápida, sem dependências novas): em quadros espalhados
pelo corte, procura na faixa onde legendas costumam ficar (30%-92% da altura)
uma LINHA de vários "glifos" claros com contorno escuro, alinhados na
horizontal, e confirma que esse texto MUDA entre os quadros (legenda acompanha
a fala; HUD de jogo e logotipos ficam parados). Conservadora: na dúvida,
responde que não tem legenda (e o sistema legenda normalmente).
"""
import cv2
import numpy as np

SAMPLES = 16
MIN_TEXT_FRAMES = 0.45     # texto presente em >= 45% dos quadros
MIN_CHANGE_RATIO = 0.35    # e mudando entre quadros em >= 35% das trocas


def _text_line_mask(frame: np.ndarray) -> tuple[bool, np.ndarray | None]:
    h, w = frame.shape[:2]
    y0, y1 = int(h * 0.30), int(h * 0.92)
    band = frame[y0:y1]
    hsv = cv2.cvtColor(band, cv2.COLOR_BGR2HSV)
    bright = cv2.inRange(hsv, (0, 0, 200), (180, 80, 255))            # letras brancas/claras
    colored = cv2.inRange(hsv, (0, 120, 170), (180, 255, 255))        # palavra destacada (amarelo, rosa...)
    letters = cv2.bitwise_or(bright, colored)
    dark = cv2.inRange(hsv, (0, 0, 0), (180, 255, 70))
    n, _, stats, _ = cv2.connectedComponentsWithStats(letters, 8)
    glyph_h_min, glyph_h_max = h * 0.012, h * 0.075
    bh, bw = letters.shape
    glyphs = []
    for s in stats[1:]:
        x, y, gw, gh, area = s
        if not (glyph_h_min <= gh <= glyph_h_max and 2 <= gw <= gh * 2.5 and area >= 12):
            continue
        # Letra de legenda tem CONTORNO escuro: anel em volta da caixa majoritariamente escuro.
        x0, y0, x1, y1 = max(x - 3, 0), max(y - 3, 0), min(x + gw + 3, bw), min(y + gh + 3, bh)
        ring = dark[y0:y1, x0:x1].astype(bool).copy()
        ring[max(y - y0, 0):y - y0 + gh, max(x - x0, 0):x - x0 + gw] = False
        ring_area = (y1 - y0) * (x1 - x0) - gw * gh
        if ring_area > 0 and ring.sum() / ring_area >= 0.12:
            glyphs.append(s)
    if len(glyphs) < 6:
        return False, None
    # Agrupa por linha (centro vertical parecido) e exige >= 6 glifos numa linha larga.
    rows: dict[int, list] = {}
    for g in glyphs:
        rows.setdefault(int((g[1] + g[3] / 2) // (h * 0.03)), []).append(g)
    best = max(rows.values(), key=len)
    span = (max(g[0] + g[2] for g in best) - min(g[0] for g in best)) if best else 0
    if len(best) < 6 or span < w * 0.18:
        return False, None
    return True, letters


def has_burned_subtitles(video_path: str, start_s: float, end_s: float, words: list[dict] | None = None) -> bool:
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        return False
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    # Legenda só aparece quando alguém fala: com a transcrição, amostra
    # exatamente os momentos de fala (trailer/gameplay quase sem diálogo).
    spoken = [(w["start_ms"] + w["end_ms"]) / 2000 for w in (words or []) if start_s <= w["start_ms"] / 1000 < end_s]
    if len(spoken) >= SAMPLES:
        idx = np.linspace(0, len(spoken) - 1, SAMPLES).astype(int)
        times = [spoken[i] for i in idx]
    else:
        times = np.linspace(start_s + 0.5, max(end_s - 0.5, start_s + 0.6), SAMPLES)
    found, masks = 0, []
    for t in times:
        cap.set(cv2.CAP_PROP_POS_FRAMES, int(t * fps))
        ok, frame = cap.read()
        if not ok:
            continue
        frame = cv2.resize(frame, (640, int(frame.shape[0] * 640 / frame.shape[1])))
        is_text, mask = _text_line_mask(frame)
        if is_text:
            found += 1
            masks.append(cv2.resize(mask, (160, max(mask.shape[0] // 4, 1))))
    cap.release()
    if found < SAMPLES * MIN_TEXT_FRAMES or len(masks) < 3:
        return False
    changes = 0
    for a, b in zip(masks, masks[1:]):
        if a.shape == b.shape:
            diff = cv2.absdiff(a, b)
            if np.count_nonzero(diff) > 0.30 * max(np.count_nonzero(a), np.count_nonzero(b), 1):
                changes += 1
    return changes / max(len(masks) - 1, 1) >= MIN_CHANGE_RATIO
