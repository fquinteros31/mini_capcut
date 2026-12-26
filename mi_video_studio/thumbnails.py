"""Extrae un fotograma pequeño para identificar un clip."""

from .media import capture


def read_thumbnail(tools, media, position, cancel, *, width=128, height=72):
    return capture([tools.ffmpeg, "-hide_banner", "-v", "error", "-nostdin",
                    "-protocol_whitelist", "file,pipe", "-ss", f"{position:.6f}",
                    *media.alpha_decoder(), "-threads", "1", "-i", media.path,
                    "-map", f"0:{media.video_index}", "-an", "-vf",
                    f"scale={width}:{height}:force_original_aspect_ratio=decrease", "-frames:v", "1",
                    "-c:v", "png", "-threads", "1", "-f", "image2pipe", "pipe:1"],
                   cancel, timeout=12, binary=True)
