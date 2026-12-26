"""Filtros FFmpeg compartidos para la pista principal y el análisis de voz."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .media import capture
from .sequence import ClipLook, montage


def _clip_input(args, clip):
    if clip.media.still:
        # El filtro tpad prolonga el único fotograma ya escalado.
        args.extend(["-protocol_whitelist", "file,pipe", "-threads", "2", "-i", clip.media.path])
        return
    args.extend(["-protocol_whitelist", "file,pipe", "-threads", "2", "-ss", f"{clip.start:.6f}",
                 "-t", f"{clip.duration + 0.5:.6f}", "-i", clip.media.path])


def _audio_segment(filters, clip, index, label, frames, fps, volume):
    samples = round(frames * 48000 / fps)
    if index is not None:
        source = (f"[{index}:a:0]atrim=duration={clip.duration:.6f},"
                  f"aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,"
                  f"volume={volume / 100},apad")
    else:
        source = "anullsrc=r=48000:cl=stereo"
    filters.append(f"{source},atrim=end_sample={samples},asetpts=PTS-STARTPTS[{label}]")
    return f"[{label}]"


def _join(filters, streams, spans, fps, *, video):
    kind = "v" if video else "a"
    layout = "v=1:a=0" if video else "v=0:a=1"
    clock = f",settb=1/{fps},setpts=N" if video else ""
    output = "base" if video else "base_audio"
    if not any(span.overlap for span in spans):
        filters.append(f"{''.join(streams)}concat=n={len(streams)}:{layout}{clock}[{output}]")
        return
    previous = streams[0]
    for index, (outgoing, incoming) in enumerate(zip(spans, spans[1:]), 1):
        target = f"[{output}]" if index == len(streams) - 1 else f"[join_{kind}{index}]"
        if not outgoing.overlap:
            blend = f"concat=n=2:{layout}"
        elif video:
            blend = (f"xfade=transition={outgoing.clip.transition.kind}:duration={outgoing.overlap / fps:.6f}:"
                     f"offset={incoming.start / fps:.6f}")
        else:
            blend = f"acrossfade=ns={round(outgoing.overlap * 48000 / fps)}:c1=tri:c2=tri"
        filters.append(f"{previous}{streams[index]}{blend}{clock}{target}")
        previous = target


def primary_tracks(args, filters, clips, fps, *, dimensions=None, use_volume=True, include_audio=True, spans=None):
    video, audio = [], []
    has_audio = include_audio and any(clip.media.has_audio for clip in clips)
    spans = montage(clips, fps) if spans is None else spans
    if dimensions is not None:
        width, height = dimensions
    pixel_format = "yuv444p" if any(span.overlap for span in spans) else "yuv420p"
    input_count = 0
    for position, span in enumerate(spans):
        clip, frames = span.clip, span.frames
        volume = clip.volume if use_volume else 100
        audio_input = has_audio and clip.media.has_audio and volume > 0 and clip.duration > 0
        index = None
        if dimensions is not None or audio_input:
            index = input_count
            _clip_input(args, clip)
            input_count += 1
        if dimensions is not None:
            inlet = f"[{index}:{clip.media.video_index}]"
            output = f"[main_v{index}]"
            look = clip.look
            color = ""
            if look != ClipLook():
                color = f"eq=brightness={look.brightness / 100}:contrast={look.contrast / 100}:saturation={look.saturation / 100},"
            rate = f"fps={fps}:eof_action=pass" if clip.media.still else f"fps={fps}"
            filters.append(f"{inlet}setpts=PTS-STARTPTS,{rate},"
                           f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                           f"{color}pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,format={pixel_format},"
                           f"tpad=stop_mode=clone:stop={frames},trim=end_frame={frames},settb=1/{fps},setpts=N{output}")
            video.append(output)
        if has_audio:
            audio.append(_audio_segment(filters, clip, index if audio_input else None, f"main_a{position}",
                                        frames, fps, volume))
    if video:
        _join(filters, video, spans, fps, video=True)
    if audio:
        _join(filters, audio, spans, fps, video=False)
    return ("base_audio" if audio else None), input_count


def extract_primary_voice(tools, clips, fps, destination, cancel):
    args = [tools.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-filter_complex_threads", "1"]
    filters = []
    audio, _ = primary_tracks(args, filters, clips, fps, use_volume=False)
    with TemporaryDirectory(prefix="mvs-voice-filter-") as work:
        graph = Path(work) / "voice.ffgraph"
        capture([*args, *graph_option(graph, filters), "-map", f"[{audio}]",
                 "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", destination], cancel)


def graph_option(path, filters):
    path.write_text(";\n".join(filters), encoding="utf-8")
    return ["-/filter_complex", path]
