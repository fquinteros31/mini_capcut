"""Filtros FFmpeg compartidos para la pista principal y el análisis de voz."""

from pathlib import Path
from tempfile import TemporaryDirectory

from .edit_settings import DEFAULT_CANVAS_BACKGROUND
from .media import capture
from .sequence import ClipLook, montage


ROTATION_FILTERS = {0: "", 90: "transpose=clock,", 180: "hflip,vflip,", 270: "transpose=cclock,"}
RETIMED_PREROLL_SECONDS = 0.25


def _effect_filter(look):
    intensity = look.effect_intensity / 100
    if not look.effect or intensity <= 0:
        return ""
    if look.effect == "blur":
        return f"gblur=sigma={max(0.01, intensity * 12):.3f},"
    if look.effect == "vignette":
        return f"vignette=angle={0.1 + intensity * 1.2:.3f},"
    return ""


def _crop_filter(transform):
    left, top, right, bottom = transform.crop_margins
    x, y = f"floor(iw*{left}/100)", f"floor(ih*{top}/100)"
    width = f"ceil(iw*{100 - right}/100)-{x}"
    height = f"ceil(ih*{100 - bottom}/100)-{y}"
    # Retain a usable input for scaling even when a crop is narrower than two pixels.
    return (f"crop=w='min(iw,max(2,{width}))':h='min(ih,max(2,{height}))':"
            f"x='min(iw-ow,{x})':y='min(ih-oh,{y})':exact=1,")


def _fit_filters(transform, width, height):
    scaled_width = max(2, 2 * round(width * transform.scale / 200))
    scaled_height = max(2, 2 * round(height * transform.scale / 200))
    if transform.fit_mode == "fill":
        # Crop to the canvas aspect before scaling to avoid huge intermediate frames.
        return (f"crop=w='max(1,round(min(iw,ih*{width}/{height})))':"
                f"h='max(1,round(min(ih,iw*{height}/{width})))':exact=1,scale={scaled_width}:{scaled_height},")
    if any(transform.crop_margins):
        # A thin crop can round to zero with proportional downscaling to even dimensions.
        return (f"scale=w='max(2,2*floor(min({scaled_width},iw*{scaled_height}/ih)/2))':"
                f"h='max(2,2*floor(min({scaled_height},ih*{scaled_width}/iw)/2))',")
    return f"scale={scaled_width}:{scaled_height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"


def _video_segment(filters, clip, index, frames, fps, dimensions, background, pixel_format, source_offset):
    width, height = dimensions
    output = f"[main_v{index}]"
    transform = clip.transform
    # FFmpeg applies the display matrix before these filters.
    crop = _crop_filter(transform) if any(transform.crop_margins) else ""
    orientation = ROTATION_FILTERS[transform.rotation]
    if transform.flip_horizontal:
        orientation += "hflip,"
    if transform.flip_vertical:
        orientation += "vflip,"
    look = clip.look
    color = (f"eq=brightness={look.brightness / 100}:contrast={look.contrast / 100}:saturation={look.saturation / 100},"
             if ClipLook(look.brightness, look.contrast, look.saturation) != ClipLook() else "")
    color += _effect_filter(look)
    rate = f"fps={fps}:eof_action=pass" if clip.media.still else f"fps={fps}"
    timing = "setpts=PTS-STARTPTS"
    if clip.speed != 1:
        # Preserve the offset of decoded frames from the input seek when starting mid-clip.
        end = source_offset + clip.source_duration
        timing = f"trim=end={end:.9f},settb=AVTB,setpts=(PTS-{source_offset:.9f}/TB)/{clip.speed:g}"
        rate = f"fps={fps}:start_time=0:eof_action=pass"
    source = (f"[{index}:{clip.media.video_index}]{timing},{rate},{crop}{orientation}"
              f"{_fit_filters(transform, width, height)}{color}")
    extend = f"tpad=stop_mode=clone:stop={frames},trim=end_frame={frames},settb=1/{fps},setpts=N"
    if not transform.has_placement:
        filters.append(f"{source}pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color={background},"
                       f"setsar=1,format={pixel_format},{extend}{output}")
        return output

    # Resolve alpha and placement on a full-size canvas before joining clips or crossfading.
    image, canvas = f"[placed_v{index}]", f"[canvas_v{index}]"
    opacity = (f"format=yuva444p,lut=a=val*{transform.opacity / 100}," if transform.opacity != 100
               else "format=yuv444p,")
    filters.append(f"{source}setsar=1,{opacity}{extend}{image}")
    filters.append(f"color=c={background}:s={width}x{height}:r={fps},trim=end_frame={frames},"
                   f"format=yuv444p,settb=1/{fps},setpts=N{canvas}")
    x, y = round(width * transform.offset_x / 100), round(height * transform.offset_y / 100)
    filters.append(f"{canvas}{image}overlay=x=(main_w-overlay_w)/2+({x}):y=(main_h-overlay_h)/2+({y}):"
                   f"format=yuv444:shortest=1,format={pixel_format},settb=1/{fps},setpts=N{output}")
    return output


def _clip_input(args, clip, source_offset):
    if clip.media.still:
        # El filtro tpad prolonga el único fotograma ya escalado.
        args.extend(["-protocol_whitelist", "file,pipe", "-threads", "2", "-i", clip.media.path])
        return
    args.extend(["-protocol_whitelist", "file,pipe", "-threads", "2", "-ss", f"{clip.start - source_offset:.6f}",
                 "-t", f"{source_offset + clip.source_duration + 0.5:.6f}", "-i", clip.media.path])


def _audio_segment(filters, clip, index, label, frames, fps, volume, source_offset, denoise=""):
    samples = round(frames * 48000 / fps)
    if index is not None:
        # Change the sample clock by the same factor as the video clock to align transients.
        tempo = f"asetrate={round(48000 * clip.speed)},aresample=48000," if clip.speed != 1 else ""
        timing = f"atrim=duration={clip.source_duration:.6f}"
        if source_offset:
            timing = f"atrim=start={source_offset:.9f}:duration={clip.source_duration:.9f},asetpts=PTS-{source_offset:.9f}/TB"
        source = (f"[{index}:a:{clip.media.audio_index}]{timing},"
                  f"aresample=48000:async=1:first_pts=0,aformat=channel_layouts=stereo,"
                  f"{tempo}{denoise}volume={volume / 100},apad")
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


def primary_tracks(args, filters, clips, fps, *, dimensions=None, background=DEFAULT_CANVAS_BACKGROUND,
                   use_volume=True, include_audio=True, spans=None, denoise=""):
    video, audio = [], []
    has_audio = include_audio and any(clip.media.has_audio for clip in clips)
    spans = montage(clips, fps) if spans is None else spans
    background = "0x" + background[1:]
    pixel_format = "yuv444p" if any(span.overlap for span in spans) else "yuv420p"
    input_count = 0
    for position, span in enumerate(spans):
        clip, frames = span.clip, span.frames
        source_offset = min(clip.start, RETIMED_PREROLL_SECONDS * clip.speed) if clip.speed != 1 else 0
        volume = clip.volume if use_volume else 100
        audio_input = has_audio and clip.media.has_audio and volume > 0 and clip.duration > 0
        index = None
        if dimensions is not None or audio_input:
            index = input_count
            _clip_input(args, clip, source_offset)
            input_count += 1
        if dimensions is not None:
            video.append(_video_segment(filters, clip, index, frames, fps, dimensions, background, pixel_format,
                                        source_offset))
        if has_audio:
            audio.append(_audio_segment(filters, clip, index if audio_input else None, f"main_a{position}",
                                        frames, fps, volume, source_offset, denoise))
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
