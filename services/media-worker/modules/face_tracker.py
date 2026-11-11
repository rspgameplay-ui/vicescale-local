"""Módulo 4: Auto-reframe inteligente 9:16 com visão computacional.

Usa mediapipe (Face Detection) + opencv-python para escanear os frames do
corte selecionado, calcular o centro de massa do rosto do locutor ativo ao
longo do tempo, suavizar com filtro de média móvel (evita tremor de câmera)
e gerar as coordenadas dinâmicas de crop (crop=w:h:x:y) para o FFmpeg.
"""
from dataclasses import dataclass

import cv2
import mediapipe as mp
import numpy as np

mp_face_detection = mp.solutions.face_detection


@dataclass
class CropKeyframe:
    time_s: float
    crop_x: int
    crop_y: int


@dataclass
class FaceTrackResult:
    crop_width: int
    crop_height: int
    source_width: int
    source_height: int
    keyframes: list[CropKeyframe]


def _detect_face_center(detection_result, frame_width: int, frame_height: int) -> tuple[float, float] | None:
    if not detection_result.detections:
        return None

    # Usa a detecção com maior score como "locutor ativo"
    best = max(detection_result.detections, key=lambda d: d.score[0])
    box = best.location_data.relative_bounding_box
    center_x = (box.xmin + box.width / 2) * frame_width
    center_y = (box.ymin + box.height / 2) * frame_height
    return center_x, center_y


def _moving_average(values: list[float], window: int = 15) -> list[float]:
    if len(values) < window:
        return values
    arr = np.array(values, dtype=np.float64)
    kernel = np.ones(window) / window
    padded = np.pad(arr, (window // 2, window - 1 - window // 2), mode="edge")
    smoothed = np.convolve(padded, kernel, mode="valid")
    return smoothed.tolist()


def compute_dynamic_crop(
    video_path: str,
    start_time_s: float,
    end_time_s: float,
    target_aspect: tuple[int, int] = (9, 16),
    sample_fps: float = 5.0,
) -> FaceTrackResult:
    """Escaneia o corte [start_time_s, end_time_s] e retorna keyframes de crop 9:16
    que seguem o rosto do locutor ativo, suavizados para não tremer.
    """
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"Não foi possível abrir o vídeo: {video_path}")

    source_fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    source_width = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    source_height = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    # Dimensões do crop vertical 9:16 mantendo a altura total do vídeo original
    crop_height = source_height
    crop_width = int(crop_height * target_aspect[0] / target_aspect[1])
    if crop_width > source_width:
        crop_width = source_width
        crop_height = int(crop_width * target_aspect[1] / target_aspect[0])

    frame_step = max(int(source_fps / sample_fps), 1)
    start_frame = int(start_time_s * source_fps)
    end_frame = int(end_time_s * source_fps)

    cap.set(cv2.CAP_PROP_POS_FRAMES, start_frame)

    raw_centers_x: list[float] = []
    sample_times: list[float] = []
    last_known_center_x = source_width / 2.0

    with mp_face_detection.FaceDetection(model_selection=1, min_detection_confidence=0.5) as detector:
        frame_idx = start_frame
        while frame_idx < end_frame:
            ok, frame = cap.read()
            if not ok:
                break

            if (frame_idx - start_frame) % frame_step == 0:
                # Detecção em 640px: as coordenadas do MediaPipe são relativas,
                # então o recorte final é o mesmo, com bem menos processamento.
                small = cv2.resize(frame, (640, max(int(source_height * 640 / max(source_width, 1)), 1)))
                result = detector.process(cv2.cvtColor(small, cv2.COLOR_BGR2RGB))
                center = _detect_face_center(result, source_width, source_height)
                if center is not None:
                    last_known_center_x = center[0]
                raw_centers_x.append(last_known_center_x)
                sample_times.append(frame_idx / source_fps)

            frame_idx += 1

    cap.release()

    if not raw_centers_x:
        # Sem detecções em todo o corte: centraliza o crop estaticamente
        raw_centers_x = [source_width / 2.0]
        sample_times = [start_time_s]

    smoothed_centers_x = _moving_average(raw_centers_x, window=15)

    keyframes: list[CropKeyframe] = []
    for t, center_x in zip(sample_times, smoothed_centers_x):
        crop_x = int(np.clip(center_x - crop_width / 2, 0, max(source_width - crop_width, 0)))
        crop_y = int(max((source_height - crop_height) / 2, 0))
        keyframes.append(CropKeyframe(time_s=t, crop_x=crop_x, crop_y=crop_y))

    return FaceTrackResult(
        crop_width=crop_width,
        crop_height=crop_height,
        source_width=source_width,
        source_height=source_height,
        keyframes=keyframes,
    )


MAX_CROP_SEGMENTS = 40
MIN_PAN_PX = 12


def _reduce_keyframes(keyframes: list[CropKeyframe]) -> list[CropKeyframe]:
    """Mantém só os keyframes onde a câmera realmente se move (>12px) e no
    máximo ~40 pontos — a expressão vira if() aninhado, e centenas de níveis
    deixam o FFmpeg lento ou estouram o parser."""
    reduced = [keyframes[0]]
    for kf in keyframes[1:]:
        if abs(kf.crop_x - reduced[-1].crop_x) >= MIN_PAN_PX:
            reduced.append(kf)
    if reduced[-1] is not keyframes[-1]:
        reduced.append(keyframes[-1])
    if len(reduced) > MAX_CROP_SEGMENTS + 1:
        step = len(reduced) / MAX_CROP_SEGMENTS
        reduced = [reduced[int(i * step)] for i in range(MAX_CROP_SEGMENTS)] + [reduced[-1]]
    return reduced


def build_ffmpeg_crop_expression(result: FaceTrackResult) -> str:
    """Converte os keyframes em `crop=w:h:x:y` com X animado no tempo.

    Entre dois keyframes o X é interpolado linearmente (`lerp`), então a
    câmera desliza suave até o rosto em vez de pular de posição. `t` é o
    tempo relativo ao início do corte (o filtro roda depois do trim).
    """
    if not result.keyframes:
        raise RuntimeError("Nenhum keyframe de crop disponível para gerar expressão FFmpeg")

    kfs = _reduce_keyframes(result.keyframes)
    t0 = kfs[0].time_s
    expr = str(kfs[-1].crop_x)
    for a, b in reversed(list(zip(kfs, kfs[1:]))):
        ta, tb = a.time_s - t0, b.time_s - t0
        span = max(tb - ta, 1e-3)
        expr = f"if(lt(t,{tb:.3f}),lerp({a.crop_x},{b.crop_x},(t-{ta:.3f})/{span:.3f}),{expr})"
    if len(kfs) > 1:
        expr = f"if(lt(t,0),{kfs[0].crop_x},{expr})"

    return (
        f"crop=w={result.crop_width}:h={result.crop_height}:"
        f"x='{expr}':y={kfs[0].crop_y}"
    )


# ---------------------------------------------------------------------------
# Análise de cena: tela compartilhada + webcam sobreposta
# ---------------------------------------------------------------------------
# Em aulas/tutoriais/lives de código, o rosto aparece numa webcam PEQUENA e
# FIXA num canto, e o conteúdo útil está na tela. Seguir o rosto nesses
# vídeos esconde o código/software. A análise abaixo detecta esse cenário e
# devolve dois enquadramentos: a região ativa da tela (onde há mudança de
# pixels: digitação, cursor, rolagem) e o retângulo da webcam.

WEBCAM_MAX_FACE_WIDTH = 0.16     # rosto ocupa < 16% da largura => webcam sobreposta
WEBCAM_MAX_JITTER = 0.035        # e quase não se move (desvio do centro, relativo)
WEBCAM_MIN_PRESENCE = 0.35       # aparece em pelo menos 35% das amostras
SCREEN_MIN_EDGE_DENSITY = 0.045  # tela de software/código tem muitas bordas finas
ANALYSIS_WIDTH = 640             # frames reduzidos: análise ~10x mais rápida


@dataclass
class Rect:
    x: int
    y: int
    w: int
    h: int


@dataclass
class SceneAnalysis:
    kind: str                                # "screen_with_webcam" | "screen_only" | "talking_head"
    source_width: int
    source_height: int
    webcam: Rect | None
    activity_track: FaceTrackResult | None   # crop que segue a ação na tela
    face_track: FaceTrackResult | None       # crop que segue o rosto (talking_head)
    activity: list[tuple[float, float]] | None = None  # (t relativo ao corte, fração de pixels mudando)
    full_track: FaceTrackResult | None = None  # 9:16 tela cheia seguindo a ação, SEM pegar a webcam
    is_gameplay: bool = False                  # muita ação contínua (jogo) x tutorial/software
    edge_map: np.ndarray | None = None         # bordas fixas médias (HUD) em escala ANALYSIS_WIDTH
    analysis_scale: float = 1.0
    activity_y: float = 0.5                    # altura média da ação (0 = topo, 1 = base)


def _expand_webcam_rect(face_boxes: list[tuple[float, float, float, float]], src_w: int, src_h: int) -> Rect:
    """Webcam = caixa mediana do rosto expandida (cabeça e ombros), presa ao quadro."""
    arr = np.array(face_boxes)
    fx, fy, fw, fh = (float(np.median(arr[:, i])) for i in range(4))
    cx, cy = (fx + fw / 2) * src_w, (fy + fh / 2) * src_h
    w = min(fw * src_w * 3.2, src_w)
    h = min(fh * src_h * 3.0, src_h)
    x = int(np.clip(cx - w / 2, 0, src_w - w))
    y = int(np.clip(cy - h * 0.45, 0, src_h - h))
    return Rect(x, y, int(w) // 2 * 2, int(h) // 2 * 2)


def _dead_zone_follow(targets: list[float], window_w: float, src_w: float, zone: float = 0.30) -> list[float]:
    """Câmera "preguiçosa": só se move quando a ação sai dos 30% centrais da
    janela. Evita a tela balançando a cada movimento do cursor, porque o
    texto precisa ficar parado para ser lido."""
    if not targets:
        return []
    half = window_w / 2
    lo_limit, hi_limit = half, max(src_w - half, half)
    pos = float(np.clip(targets[0], lo_limit, hi_limit))
    out = []
    for t in targets:
        if abs(t - pos) > window_w * zone / 2:
            pos = float(np.clip(t - np.sign(t - pos) * window_w * zone / 2, lo_limit, hi_limit))
        out.append(pos)
    return out


def analyze_scene(
    video_path: str,
    start_time_s: float,
    end_time_s: float,
    screen_panel_aspect: float = 1080 / 1260,
    sample_fps: float = 2.0,
) -> SceneAnalysis:
    """Classifica o corte e calcula os tracks de enquadramento.

    - screen_with_webcam: tela + webcam pequena e fixa -> layout empilhado
      (região ativa da tela em cima, webcam embaixo).
    - screen_only: sem rosto e com muito conteúdo de interface -> crop 9:16
      que segue a região ativa da tela.
    - talking_head: rosto grande -> face tracking clássico.
    """
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"Não foi possível abrir o vídeo: {video_path}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    scale = ANALYSIS_WIDTH / max(src_w, 1)
    small_size = (ANALYSIS_WIDTH, max(int(src_h * scale), 1))

    step = max(int(fps / sample_fps), 1)
    start_f, end_f = int(start_time_s * fps), int(end_time_s * fps)
    cap.set(cv2.CAP_PROP_POS_FRAMES, start_f)

    face_boxes: list[tuple[float, float, float, float]] = []
    diffs: list[np.ndarray] = []
    times: list[float] = []
    edge_density: list[float] = []
    prev_gray = None
    edge_acc = None

    with mp_face_detection.FaceDetection(model_selection=1, min_detection_confidence=0.5) as detector:
        idx = start_f
        while idx < end_f:
            if (idx - start_f) % step != 0:
                if not cap.grab():
                    break
                idx += 1
                continue
            ok, frame = cap.read()
            if not ok:
                break
            small = cv2.resize(frame, small_size, interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            res = detector.process(cv2.cvtColor(small, cv2.COLOR_BGR2RGB))
            if res.detections:
                b = max(res.detections, key=lambda d: d.score[0]).location_data.relative_bounding_box
                face_boxes.append((b.xmin, b.ymin, b.width, b.height))
            edges = cv2.Canny(gray, 80, 160)
            edge_density.append(float(np.count_nonzero(edges)) / edges.size)
            edge_acc = edges.astype(np.float32) if edge_acc is None else edge_acc + edges
            if prev_gray is not None:
                diffs.append((cv2.absdiff(gray, prev_gray) > 18).astype(np.float32))
            else:
                diffs.append(np.zeros_like(gray, dtype=np.float32))
            prev_gray = gray
            times.append(idx / fps)
            idx += 1
    cap.release()

    n = max(len(times), 1)
    presence = len(face_boxes) / n
    median_face_w = float(np.median([b[2] for b in face_boxes])) if face_boxes else 0.0
    jitter = float(np.std([b[0] + b[2] / 2 for b in face_boxes])) if len(face_boxes) > 2 else 1.0
    screenish = float(np.median(edge_density)) if edge_density else 0.0

    is_webcam = presence >= WEBCAM_MIN_PRESENCE and median_face_w < WEBCAM_MAX_FACE_WIDTH and jitter < WEBCAM_MAX_JITTER
    if is_webcam:
        kind = "screen_with_webcam"
    elif presence < WEBCAM_MIN_PRESENCE:  # sem rosto: seguir a ação vence centralizar no vazio
        kind = "screen_only"
    else:
        kind = "talking_head"

    webcam = _expand_webcam_rect(face_boxes, src_w, src_h) if is_webcam else None

    activity_track = None
    activity = None
    full_track = None
    ys: list[float] = []
    if kind != "talking_head" and times:
        panel_aspect = screen_panel_aspect if kind == "screen_with_webcam" else 9 / 16
        win_h = src_h
        win_w = min(int(win_h * panel_aspect) // 2 * 2, src_w)
        inv = 1 / scale
        targets: list[float] = []
        activity: list[tuple[float, float]] = []
        last = src_w / 2
        for t_abs, d in zip(times, diffs):
            if webcam is not None:  # ignora o movimento do próprio rosto na webcam
                d = d.copy()
                d[int(webcam.y * scale):int((webcam.y + webcam.h) * scale),
                  int(webcam.x * scale):int((webcam.x + webcam.w) * scale)] = 0
            col = d.sum(axis=0)
            activity.append((t_abs - start_time_s, float(col.sum()) / d.size))
            row = d.sum(axis=1)
            if row.sum() > d.size * 0.002:
                ys.append(float(np.average(np.arange(row.size), weights=row)) / max(row.size - 1, 1))
            if col.sum() > d.size * 0.002:  # ação real, não ruído de compressão
                last = float(np.average(np.arange(col.size), weights=col)) * inv
            targets.append(last)
        followed = _dead_zone_follow(_moving_average(targets, window=5), win_w, src_w)
        keyframes = [
            CropKeyframe(time_s=t, crop_x=int(np.clip(c - win_w / 2, 0, src_w - win_w)), crop_y=0)
            for t, c in zip(times, followed)
        ]
        activity_track = FaceTrackResult(win_w, win_h, src_w, src_h, keyframes)

        # Tela cheia 9:16 seguindo a ação e desviando da webcam sobreposta.
        full_w = min(int(src_h * 9 / 16) // 2 * 2, src_w)
        full_follow = _dead_zone_follow(_moving_average(targets, window=5), full_w, src_w)
        full_kfs = []
        for t, c in zip(times, full_follow):
            x = float(np.clip(c - full_w / 2, 0, src_w - full_w))
            if webcam is not None and x < webcam.x + webcam.w and x + full_w > webcam.x:
                cam_center = webcam.x + webcam.w / 2
                x = webcam.x + webcam.w if c >= cam_center else webcam.x - full_w
                x = float(np.clip(x, 0, src_w - full_w))
            full_kfs.append(CropKeyframe(time_s=t, crop_x=int(x), crop_y=0))
        full_track = FaceTrackResult(full_w, src_h, src_w, src_h, full_kfs)

    face_track = compute_dynamic_crop(video_path, start_time_s, end_time_s) if kind == "talking_head" else None
    levels = sorted(lv for _, lv in activity) if activity else []
    is_gameplay = bool(levels) and levels[len(levels) // 2] >= 0.03
    edge_map = (edge_acc / max(len(times), 1) / 255.0) if edge_acc is not None else None
    return SceneAnalysis(
        kind, src_w, src_h, webcam, activity_track, face_track, activity,
        full_track=full_track, is_gameplay=is_gameplay, edge_map=edge_map, analysis_scale=scale,
        activity_y=float(np.median(ys)) if ys else 0.5,
    )


def pick_pip_corner(scene: "SceneAnalysis", out_w: int = 1080, out_h: int = 1920, pip_w: int = 380,
                    pip_h: int = 300, margin: int = 40) -> tuple[int, int]:
    """Zona morta para a webcam em PiP: entre topo-esquerda, topo-direita,
    meio-esquerda e meio-direita (a faixa de baixo é da legenda), escolhe o
    canto com MENOS bordas fixas no quadro 9:16 — minimapa, barra de vida,
    munição e HUD têm muitas bordas paradas."""
    candidates = [
        (margin, 360), (out_w - pip_w - margin, 360),  # abaixo do banner do gancho
        (margin, out_h // 2 - pip_h // 2 - 150), (out_w - pip_w - margin, out_h // 2 - pip_h // 2 - 150),
    ]
    if scene.edge_map is None or scene.full_track is None or not scene.full_track.keyframes:
        return candidates[1]
    kx = sorted(k.crop_x for k in scene.full_track.keyframes)[len(scene.full_track.keyframes) // 2]
    sx = scene.full_track.crop_width / out_w   # px do 9:16 -> px da fonte
    sy = scene.source_height / out_h
    s = scene.analysis_scale

    def busy(x: int, y: int) -> float:
        x0, y0 = int((kx + x * sx) * s), int(y * sy * s)
        x1, y1 = int((kx + (x + pip_w) * sx) * s), int((y + pip_h) * sy * s)
        region = scene.edge_map[max(y0, 0):max(y1, y0 + 1), max(x0, 0):max(x1, x0 + 1)]
        return float(region.mean()) if region.size else 1.0

    return min(candidates, key=lambda c: busy(*c))
