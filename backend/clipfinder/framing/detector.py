from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Literal

import httpx

from clipfinder.core.config import app_data_dir

LayoutType = Literal["gaming_split_cam", "podcast_dual_stack", "cinema_blur", "full_9_16"]
Box = tuple[int, int, int, int]  # (x, y, w, h)

YUNET_MODEL_FILENAME = "face_detection_yunet_2023mar.onnx"
YUNET_MODEL_URL = (
    "https://github.com/opencv/opencv_zoo/raw/main/models/"
    f"face_detection_yunet/{YUNET_MODEL_FILENAME}"
)


def ensure_yunet_model() -> Path | None:
    bundled = Path(__file__).resolve().parent / YUNET_MODEL_FILENAME
    if bundled.exists() and bundled.stat().st_size > 50_000:
        return bundled

    cached_dir = app_data_dir() / "models"
    cached = cached_dir / YUNET_MODEL_FILENAME
    if cached.exists() and cached.stat().st_size > 50_000:
        return cached

    try:
        cached_dir.mkdir(parents=True, exist_ok=True)
        with httpx.Client(follow_redirects=True, timeout=20.0) as client:
            resp = client.get(YUNET_MODEL_URL)
            resp.raise_for_status()
            if len(resp.content) > 50_000:
                tmp = cached.with_suffix(".onnx.tmp")
                tmp.write_bytes(resp.content)
                tmp.replace(cached)
                return cached
    except Exception:  # noqa: BLE001
        return None
    return None


@dataclass(frozen=True)
class FramingPlan:
    layout: LayoutType
    cam_box: Box | None
    primary_box: Box | None
    secondary_box: Box | None
    summary: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict())

    @classmethod
    def from_json(cls, raw: str, fallback_layout: LayoutType = "cinema_blur") -> FramingPlan:
        try:
            data = json.loads(raw or "{}")
            layout = data.get("layout") or fallback_layout
            return cls(
                layout=layout,
                cam_box=tuple(data["cam_box"]) if data.get("cam_box") else None,
                primary_box=tuple(data["primary_box"]) if data.get("primary_box") else None,
                secondary_box=tuple(data["secondary_box"]) if data.get("secondary_box") else None,
                summary=str(data.get("summary") or "Auto-detected framing"),
            )
        except (json.JSONDecodeError, TypeError, ValueError):
            return cls(
                layout=fallback_layout,
                cam_box=None,
                primary_box=None,
                secondary_box=None,
                summary="Default framing",
            )


def _clamp_box(x: int, y: int, w: int, h: int, frame_w: int, frame_h: int) -> Box:
    w = max(32, min(w, frame_w))
    h = max(32, min(h, frame_h))
    x = max(0, min(x, frame_w - w))
    y = max(0, min(y, frame_h - h))
    return (x, y, w, h)


def _pad_face_to_cam_box(box: Box, frame_w: int, frame_h: int) -> Box:
    x, y, w, h = box
    cx = x + w / 2.0
    cy = y + h / 2.0
    cam_w = int(w * 2.4)
    cam_h = int(cam_w * 0.64)  # Matches top 36% panel aspect (~1080x692)
    return _clamp_box(int(cx - cam_w / 2), int(cy - cam_h * 0.45), cam_w, cam_h, frame_w, frame_h)


def _pad_face_to_speaker_box(box: Box, frame_w: int, frame_h: int) -> Box:
    x, y, w, h = box
    cx = x + w / 2.0
    cy = y + h / 2.0
    crop_h = int(min(frame_h, max(h * 2.6, frame_h * 0.72)))
    crop_w = int(min(frame_w, crop_h * (1080 / 960)))
    return _clamp_box(int(cx - crop_w / 2), int(cy - crop_h * 0.42), crop_w, crop_h, frame_w, frame_h)


def classify_face_clusters(
    frame_boxes: list[list[Box]],
    *,
    frame_width: int,
    frame_height: int,
) -> FramingPlan:
    total_frames = max(1, len(frame_boxes))
    clusters: list[list[Box]] = []
    max_dist = frame_width * 0.14

    for boxes in frame_boxes:
        for box in boxes:
            bx, by, bw, bh = box
            bcx, bcy = bx + bw / 2.0, by + bh / 2.0
            placed = False
            for cluster in clusters:
                rx, ry, rw, rh = cluster[0]
                rcx, rcy = rx + rw / 2.0, ry + rh / 2.0
                if math.hypot(bcx - rcx, bcy - rcy) <= max_dist:
                    cluster.append(box)
                    placed = True
                    break
            if not placed:
                clusters.append([box])

    # Keep only persistent faces (present in >=50% of sampled frames) so moving in-game NPCs are ignored
    persistent: list[Box] = []
    for cluster in clusters:
        if len(cluster) >= max(2, math.ceil(total_frames * 0.5)):
            avg_x = int(sum(b[0] for b in cluster) / len(cluster))
            avg_y = int(sum(b[1] for b in cluster) / len(cluster))
            avg_w = int(sum(b[2] for b in cluster) / len(cluster))
            avg_h = int(sum(b[3] for b in cluster) / len(cluster))
            persistent.append((avg_x, avg_y, avg_w, avg_h))

    if not persistent:
        return FramingPlan(
            layout="cinema_blur",
            cam_box=None,
            primary_box=None,
            secondary_box=None,
            summary="No persistent webcam detected — full 16:9 frame over ambient blur",
        )

    # Check for two horizontally separated persistent speakers (Podcast Dual-Stack)
    if len(persistent) >= 2:
        persistent.sort(key=lambda b: b[0])
        left, right = persistent[0], persistent[-1]
        left_cx = left[0] + left[2] / 2.0
        right_cx = right[0] + right[2] / 2.0
        if abs(right_cx - left_cx) >= frame_width * 0.25:
            return FramingPlan(
                layout="podcast_dual_stack",
                cam_box=None,
                primary_box=_pad_face_to_speaker_box(left, frame_width, frame_height),
                secondary_box=_pad_face_to_speaker_box(right, frame_width, frame_height),
                summary="Two persistent podcast speakers auto-detected (Dual-Stack)",
            )

    # Single persistent face: distinguish corner streamer webcam vs full-frame solo speaker
    face = persistent[0]
    fx, fy, fw, fh = face
    fcx = (fx + fw / 2.0) / max(1, frame_width)
    fcy = (fy + fh / 2.0) / max(1, frame_height)
    is_small = (fw / max(1, frame_width)) < 0.25 and (fh / max(1, frame_height)) < 0.34
    is_edge = fcx < 0.32 or fcx > 0.68 or fcy < 0.32 or fcy > 0.68

    if is_small and is_edge:
        cam_box = _pad_face_to_cam_box(face, frame_width, frame_height)
        game_w = int(frame_height * (1080 / 1228))
        game_x = max(0, (frame_width - game_w) // 2)
        return FramingPlan(
            layout="gaming_split_cam",
            cam_box=cam_box,
            primary_box=_clamp_box(game_x, 0, game_w, frame_height, frame_width, frame_height),
            secondary_box=None,
            summary="Static corner streamer webcam auto-detected (Gaming Split-Cam)",
        )

    # Dominant centered speaker -> Full 9:16 Focus
    crop_w = int(min(frame_width, frame_height * (9 / 16)))
    crop_x = int(fx + fw / 2.0 - crop_w / 2.0)
    return FramingPlan(
        layout="full_9_16",
        cam_box=None,
        primary_box=_clamp_box(crop_x, 0, crop_w, frame_height, frame_width, frame_height),
        secondary_box=None,
        summary="Single centered speaker auto-detected (Full 9:16 Focus)",
    )


def detect_framing(video_path: Path, *, sample_count: int = 10) -> FramingPlan:
    if not video_path.exists():
        return FramingPlan(
            layout="cinema_blur",
            cam_box=None,
            primary_box=None,
            secondary_box=None,
            summary="Source slice missing; defaulting to Cinema Blur",
        )

    import cv2  # type: ignore[import-untyped]

    cv2_any: Any = cv2
    cap: Any = cv2_any.VideoCapture(str(video_path))
    if not cap.isOpened():
        return FramingPlan(
            layout="cinema_blur",
            cam_box=None,
            primary_box=None,
            secondary_box=None,
            summary="Unable to decode frames; defaulting to Cinema Blur",
        )

    try:
        frame_w = int(cap.get(cv2_any.CAP_PROP_FRAME_WIDTH) or 1280)
        frame_h = int(cap.get(cv2_any.CAP_PROP_FRAME_HEIGHT) or 720)
        total_frames = int(cap.get(cv2_any.CAP_PROP_FRAME_COUNT) or 0)
        scale = min(1.0, 640.0 / max(1, frame_w))
        small_w = max(32, int(frame_w * scale))
        small_h = max(32, int(frame_h * scale))

        yunet_detector: Any = None
        haar_detector: Any = None
        if hasattr(cv2_any, "FaceDetectorYN"):
            model_path = ensure_yunet_model()
            if model_path is not None:
                try:
                    yunet_detector = cv2_any.FaceDetectorYN.create(
                        str(model_path), "", (small_w, small_h), 0.65, 0.3, 5000
                    )
                except Exception:  # noqa: BLE001
                    yunet_detector = None

        if yunet_detector is None and hasattr(cv2_any, "CascadeClassifier"):
            try:
                cascade_path = str(
                    Path(cv2_any.data.haarcascades) / "haarcascade_frontalface_default.xml"
                )
                haar_detector = cv2_any.CascadeClassifier(cascade_path)
            except Exception:  # noqa: BLE001
                haar_detector = None

        if yunet_detector is None and haar_detector is None:
            return FramingPlan(
                layout="cinema_blur",
                cam_box=None,
                primary_box=None,
                secondary_box=None,
                summary="Face detector unavailable; defaulting to Cinema Blur",
            )

        indices = (
            [int(i * (total_frames - 1) / max(1, sample_count - 1)) for i in range(sample_count)]
            if total_frames > sample_count
            else list(range(max(1, min(total_frames, sample_count))))
        )

        sampled_boxes: list[list[Box]] = []
        for idx in indices:
            cap.set(cv2_any.CAP_PROP_POS_FRAMES, idx)
            ok, frame = cap.read()
            if not ok or frame is None:
                continue
            small = cv2_any.resize(frame, (small_w, small_h)) if scale < 1.0 else frame
            boxes: list[Box] = []
            if yunet_detector is not None:
                yunet_detector.setInputSize((int(small.shape[1]), int(small.shape[0])))
                _, faces = yunet_detector.detect(small)
                if faces is not None:
                    for det in faces:
                        fx, fy, fw, fh = float(det[0]), float(det[1]), float(det[2]), float(det[3])
                        if fw < 20.0 or fh < 20.0:
                            continue
                        boxes.append(
                            (
                                max(0, int(fx / scale)),
                                max(0, int(fy / scale)),
                                max(1, int(fw / scale)),
                                max(1, int(fh / scale)),
                            )
                        )
            elif haar_detector is not None:
                gray = cv2_any.cvtColor(small, cv2_any.COLOR_BGR2GRAY)
                haar_faces: Any = haar_detector.detectMultiScale(
                    gray, scaleFactor=1.12, minNeighbors=5, minSize=(28, 28)
                )
                for x, y, w, h in haar_faces:
                    boxes.append(
                        (
                            max(0, int(int(x) / scale)),
                            max(0, int(int(y) / scale)),
                            max(1, int(int(w) / scale)),
                            max(1, int(int(h) / scale)),
                        )
                    )
            sampled_boxes.append(boxes)

        return classify_face_clusters(
            sampled_boxes, frame_width=frame_w, frame_height=frame_h
        )
    except Exception:  # noqa: BLE001
        return FramingPlan(
            layout="cinema_blur",
            cam_box=None,
            primary_box=None,
            secondary_box=None,
            summary="Framing scan fallback; defaulting to Cinema Blur",
        )
    finally:
        cap.release()
