from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Literal

CaptionPreset = Literal["hormozi_pop", "submagic_neon", "clean_karaoke", "minimal_box", "off"]


@dataclass(frozen=True)
class WordTiming:
    word: str
    start: float
    end: float

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


def words_from_json(raw: str) -> list[WordTiming]:
    try:
        items = json.loads(raw or "[]")
        return [
            WordTiming(word=str(i["word"]), start=float(i["start"]), end=float(i["end"]))
            for i in items
            if i.get("word")
        ]
    except (json.JSONDecodeError, KeyError, TypeError, ValueError):
        return []


def approximate_words_from_text(text: str, duration: float) -> list[WordTiming]:
    tokens = [tok for tok in text.strip().split() if tok]
    if not tokens:
        return []
    step = max(0.18, duration / len(tokens))
    out: list[WordTiming] = []
    cursor = 0.0
    for tok in tokens:
        end = min(duration, cursor + step)
        out.append(WordTiming(word=tok, start=round(cursor, 3), end=round(max(cursor + 0.1, end), 3)))
        cursor = end
    return out


def _fmt_ass_time(seconds: float) -> str:
    s = max(0.0, seconds)
    hrs = int(s // 3600)
    mins = int((s % 3600) // 60)
    secs = int(s % 60)
    cs = round((s - int(s)) * 100)
    if cs >= 100:
        secs += 1
        cs = 0
    return f"{hrs}:{mins:02d}:{secs:02d}.{cs:02d}"


def _escape_ass(text: str) -> str:
    return text.replace("\\", r"\\").replace("{", r"\{").replace("}", r"\}")


def _safe_margin_v(layout: str) -> int:
    # Vertical margin from bottom (PlayResY=1920):
    # - Gaming Split-Cam: sit just below the top 36% facecam seam (~Y=820 -> MarginV=1060)
    # - Podcast Dual-Stack: sit right on the 50% split seam (~Y=960 -> MarginV=900)
    # - Cinema Blur / Full 9:16: keep clear of TikTok/Shorts bottom UI (>=460px from bottom)
    if layout == "gaming_split_cam":
        return 1020
    if layout == "podcast_dual_stack":
        return 900
    return 480


def build_ass_subtitles(
    words: list[WordTiming],
    *,
    preset: CaptionPreset,
    layout: str,
    chunk_size: int = 2,
) -> str:
    if preset == "off" or not words:
        return ""

    margin_l = 100
    margin_r = 160  # Clears TikTok/Shorts right action rail
    margin_v = _safe_margin_v(layout)

    # ASS colors are &HAABBGGRR
    style_specs: dict[str, tuple[str, int, str, str, str, int, int, int]] = {
        # (font, size, primary, secondary, back, border_style, outline, shadow)
        "hormozi_pop": ("Arial Black", 86, "&H00FFFFFF", "&H0047E0FD", "&H80000000", 1, 7, 3),
        "submagic_neon": ("Arial Black", 82, "&H00FFFFFF", "&H00FCD37D", "&HA0140A06", 1, 6, 3),
        "clean_karaoke": ("Segoe UI", 74, "&H0069FBCD", "&H00E8ECE2", "&H900B0E0A", 1, 5, 2),
        "minimal_box": ("Arial Black", 76, "&H00051417", "&H00051417", "&H0047E0FD", 3, 14, 0),
    }
    font, size, primary, secondary, back, border_style, outline, shadow = style_specs.get(
        preset, style_specs["hormozi_pop"]
    )

    header = "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            "PlayResX: 1080",
            "PlayResY: 1920",
            "WrapStyle: 2",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            (
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
                "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
                "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding"
            ),
            (
                f"Style: Default,{font},{size},{primary},{secondary},&H00090C08,{back},"
                f"-1,0,0,0,100,100,1,0,{border_style},{outline},{shadow},2,{margin_l},{margin_r},{margin_v},1"
            ),
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ]
    )

    step = max(1, min(6, chunk_size))
    if preset == "clean_karaoke":
        step = max(step, 4)

    dialogues: list[str] = []
    for idx in range(0, len(words), step):
        group = words[idx : idx + step]
        if not group:
            continue

        if preset == "clean_karaoke":
            g_start = _fmt_ass_time(group[0].start)
            g_end = _fmt_ass_time(max(group[-1].end, group[0].start + 0.2))
            parts: list[str] = []
            for w in group:
                dur_cs = max(8, round((w.end - w.start) * 100))
                parts.append(f"{{\\kf{dur_cs}}}{_escape_ass(w.word)}")
            dialogues.append(f"Dialogue: 0,{g_start},{g_end},Default,,0,0,0,,{' '.join(parts)}")
            continue

        # Active word pop-highlight per word inside the short 1-3 word viral chunk
        highlight_color = (
            "&H0047E0FD"
            if preset == "hormozi_pop"
            else "&H00FCD37D"
            if preset == "submagic_neon"
            else "&H00051417"
        )
        base_color = "&H00FFFFFF" if preset != "minimal_box" else "&H00051417"
        for active_i, active_w in enumerate(group):
            seg_start = _fmt_ass_time(active_w.start)
            next_start = group[active_i + 1].start if active_i + 1 < len(group) else active_w.end
            seg_end = _fmt_ass_time(max(next_start, active_w.start + 0.12))
            rendered_tokens: list[str] = []
            for j, w in enumerate(group):
                txt = _escape_ass(w.word.upper() if preset in ("hormozi_pop", "minimal_box") else w.word)
                if j == active_i:
                    pop = (
                        f"{{\\c{highlight_color}\\fscx112\\fscy112\\t(0,90,\\fscx100\\fscy100)}}"
                        if preset != "minimal_box"
                        else f"{{\\c{highlight_color}\\u1}}"
                    )
                    rendered_tokens.append(f"{pop}{txt}{{\\r}}")
                else:
                    rendered_tokens.append(f"{{\\c{base_color}}}{txt}")
            dialogues.append(
                f"Dialogue: 0,{seg_start},{seg_end},Default,,0,0,0,,{' '.join(rendered_tokens)}"
            )

    return f"{header}\n" + "\n".join(dialogues) + "\n"
