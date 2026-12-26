"""Composición audiovisual usada por la previsualización y la exportación."""

import logging
import math
import os
import re
from contextlib import nullcontext
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from tempfile import TemporaryDirectory

from .audio_analysis import (MAX_NOISE_REDUCTION, filter_available, measure_loudness, noise_filter)
from .audio_tracks import AudioClip, AudioDucking, audio_items
from .composition import RETIMED_PREROLL_SECONDS, graph_option, primary_tracks
from .edit_settings import (ASPECTS, DEFAULT_CANVAS_BACKGROUND, EXPORT_EDGES, EXPORT_FRAME_RATES, MAX_VIDEO_DIMENSION,
                            PREVIEW_EDGE, ExportOptions, H264Encoder, valid_custom_size)
from .media import (Cancelled, Media, MediaError, capture, error_message, log_tail, popen, progress_updates,
                    protect_sources, publish_output, validate_mp4_name, windows_command_units)
from .overlay_geometry import (MAX_TIMELINE_TIME, OverlayAnimation, OverlayLoop, cycle_frame_offset, cycle_frames,
                               cycle_phase, motion_state, overlay_box, overlay_span)
from .sequence import ClipLook, ClipSpan, ClipTransform, Transition, VideoClip, clip_at, montage
from .subtitles import MAX_CAPTION_HEIGHT, STYLES, CaptionStyle, Cue, caption_intervals, write_ass
from .titles import Title

MEME_PREVIEW_SECONDS = 3


class InvalidSource(MediaError):
    def __init__(self, path, message):
        self.path = path
        super().__init__(f"{message} Archivo: {path.name}")


def _time_in_range(value):
    return type(value) in (int, float) and 0 <= value <= MAX_TIMELINE_TIME


def _integer_in_range(value, first, last):
    return type(value) is int and first <= value <= last


class _RenderFailed(MediaError):
    pass


def _video_options(encoder, preview=False, options=None):
    if preview or options is None or options.mode == "default":
        if encoder == H264Encoder.QUICK_SYNC:
            return ["-c:v", H264Encoder.QUICK_SYNC.value, "-global_quality", "23", "-pix_fmt", "nv12"]
        return ["-c:v", H264Encoder.CPU.value, "-preset", "ultrafast" if preview else "veryfast",
                "-crf", "26" if preview else "20", "-pix_fmt", "yuv420p"]
    preset = ["-preset", "ultrafast" if preview else "veryfast"]
    if options.mode == "quality":
        if encoder == H264Encoder.QUICK_SYNC:
            return ["-c:v", H264Encoder.QUICK_SYNC.value, "-global_quality", str(options.qsv_quality), "-pix_fmt", "nv12"]
        return ["-c:v", H264Encoder.CPU.value, *preset, "-crf", str(options.crf), "-pix_fmt", "yuv420p"]
    rate = f"{options.bitrate_kbps}k"
    buffer_size = f"{options.bitrate_kbps * 2}k"
    if encoder == H264Encoder.QUICK_SYNC:
        return ["-c:v", H264Encoder.QUICK_SYNC.value, "-b:v", rate, "-maxrate", rate, "-bufsize", buffer_size,
                "-pix_fmt", "nv12"]
    return ["-c:v", H264Encoder.CPU.value, *preset, "-b:v", rate, "-maxrate", rate, "-bufsize", buffer_size,
            "-pix_fmt", "yuv420p"]


def quick_sync_available(tools, dimensions, fps, cancel):
    width, height = dimensions
    try:
        capture([tools.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-f", "lavfi",
                 "-i", f"color=s={width}x{height}:r={fps}", "-frames:v", "2",
                 *_video_options(H264Encoder.QUICK_SYNC), "-f", "null", "-"], cancel, timeout=15)
    except Cancelled:
        raise
    except MediaError:
        return False
    return True


@dataclass(frozen=True)
class ChromaSettings:
    color: str = "#00FF00"
    similarity: int = 22
    blend: int = 12

    def __post_init__(self):
        if not isinstance(self.color, str) or re.fullmatch(r"#[0-9a-fA-F]{6}", self.color) is None:
            raise ValueError("El color de chroma debe tener formato RGB hexadecimal.")
        if not _integer_in_range(self.similarity, 1, 100) or not _integer_in_range(self.blend, 0, 100):
            raise ValueError("La tolerancia de chroma debe estar entre 1 y 100 % y la suavidad entre 0 y 100 %.")
        object.__setattr__(self, "color", self.color.upper())


DEFAULT_CHROMA = ChromaSettings()


@dataclass(frozen=True)
class Overlay:
    media: Media
    start: float
    duration: float
    scale: int = 32
    x: int = 95
    y: int = 85
    volume: int = 100
    chroma: bool = False
    opacity: int = 100
    source_start: float = 0
    group_id: int = 0
    chroma_settings: ChromaSettings | None = None
    loop: OverlayLoop | None = None
    animation: OverlayAnimation | None = None


@dataclass(frozen=True)
class Edit:
    base: Media
    start: float
    end: float
    aspect: str = "Original"
    edge: int = 720
    fps: int = 30
    volume: int = 100
    overlay: Overlay | None = None
    cues: tuple[Cue, ...] = ()
    style: str | CaptionStyle = "Clásico"
    sound: AudioClip | None = None
    following_clips: tuple[VideoClip, ...] = ()
    titles: tuple[Title, ...] = ()
    extra_overlays: tuple[Overlay, ...] = ()
    look: ClipLook = ClipLook()
    transition: Transition | None = None
    caption_height: int = 0
    extra_audio: tuple[AudioClip, ...] = ()
    group_id: int = 0
    transform: ClipTransform = ClipTransform()
    canvas_background: str = DEFAULT_CANVAS_BACKGROUND
    speed: float = 1.0
    normalize_audio: bool = False
    noise_reduction: int = 0
    ducking: AudioDucking | None = None
    custom_width: int = 0
    custom_height: int = 0

    @cached_property
    def clips(self):
        return (VideoClip(self.base, self.start, self.end, self.volume, self.look, self.transition, self.group_id,
                          transform=self.transform, speed=self.speed),
                *self.following_clips)

    @property
    def overlays(self):
        return (self.overlay, *self.extra_overlays) if self.overlay is not None else self.extra_overlays

    @property
    def audio_tracks(self):
        return (self.sound, *self.extra_audio) if self.sound is not None else self.extra_audio

    @staticmethod
    def _clip_fields(clips):
        first, *rest = clips
        return dict(base=first.media, start=first.start, end=first.end, volume=first.volume,
                    look=first.look, transition=first.transition, group_id=first.group_id, transform=first.transform,
                    speed=first.speed, following_clips=tuple(rest))

    @classmethod
    def from_clips(cls, clips, **settings):
        return cls(**cls._clip_fields(clips), **settings)

    def with_clips(self, clips):
        return replace(self, **self._clip_fields(clips))

    def with_overlays(self, layers):
        return replace(self, overlay=layers[0] if layers else None, extra_overlays=tuple(layers[1:]))

    def with_audio_tracks(self, tracks):
        return replace(self, sound=tracks[0] if tracks else None, extra_audio=tuple(tracks[1:]))

    @cached_property
    def spans(self):
        return montage(self.clips, self.fps)

    @cached_property
    def duration(self):
        last = self.spans[-1]
        return (last.start + last.frames) / self.fps

    def dimensions(self):
        if self.custom_width or self.custom_height:
            return self.custom_width, self.custom_height
        size = self.clips[0].oriented_size
        w, h = ASPECTS[self.aspect] or size
        edge = self.edge or min(size)
        factor = edge / min(w, h)
        return max(2, 2 * round(w * factor / 2)), max(2, 2 * round(h * factor / 2))

    def validate(self, *, project=False, check_media=True):
        if (not isinstance(self.aspect, str) or self.aspect not in ASPECTS
                or not (isinstance(self.style, CaptionStyle) or isinstance(self.style, str) and self.style in STYLES)
                or type(self.fps) is not int or self.fps not in EXPORT_FRAME_RATES):
            raise MediaError("Revisa la proporción, el estilo y los FPS del lienzo.")
        if type(self.caption_height) is not int or not 0 <= self.caption_height <= MAX_CAPTION_HEIGHT:
            raise MediaError("Revisa la altura de los subtítulos.")
        if not isinstance(self.canvas_background, str) or re.fullmatch(r"#[0-9a-fA-F]{6}", self.canvas_background) is None:
            raise MediaError("El color de fondo del lienzo debe usar el formato #RRGGBB.")
        if type(self.normalize_audio) is not bool or not _integer_in_range(self.noise_reduction, 0, MAX_NOISE_REDUCTION):
            raise MediaError("Revisa la normalización y la reducción de ruido del audio.")
        if self.ducking is not None:
            if not isinstance(self.ducking, AudioDucking):
                raise MediaError("Revisa la atenuación automática de audio.")
            ducking = self.ducking
            if ducking.voice is not None and ducking.voice >= len(self.audio_tracks):
                raise MediaError("La fuente de voz de la atenuación no existe en el montaje.")
            if ducking.target is not None:
                if ducking.target >= len(self.audio_tracks):
                    raise MediaError("El destino de la atenuación no existe en el montaje.")
                if self.audio_tracks[ducking.target].locked:
                    raise MediaError("Desbloquea la pista de destino para aplicar la atenuación automática.")
            if check_media and ducking.voice is None and not any(clip.media.has_audio for clip in self.clips):
                raise MediaError("El video principal no tiene audio para usar como fuente de voz.")
            if check_media and ducking.target is None and not any(clip.media.has_audio for clip in self.clips):
                raise MediaError("El video principal no tiene audio para atenuar.")
            if check_media and ducking.voice is not None and not any(
                    part.media.has_audio for part in self.audio_tracks[ducking.voice].clips):
                raise MediaError("La pista de voz elegida no tiene audio.")
            if check_media and ducking.target is not None and not any(
                    part.media.has_audio for part in self.audio_tracks[ducking.target].clips):
                raise MediaError("La pista de destino elegida no tiene audio.")
        edges = (0, *EXPORT_EDGES) if project else (0, PREVIEW_EDGE, *EXPORT_EDGES)
        if type(self.edge) is not int or self.edge not in edges:
            raise MediaError("La resolución del lienzo no es válida.")
        if self.custom_width or self.custom_height:
            if not valid_custom_size(self.custom_width, self.custom_height):
                raise MediaError("El tamaño personalizado debe ser un par de dimensiones pares entre 2 y 8192 píxeles.")
        for index, clip in enumerate(self.clips, 1):
            if not isinstance(clip.transform, ClipTransform):
                raise MediaError(f"Clip {index}. Revisa los ajustes de orientación.")
            if (not all(map(_time_in_range, (clip.start, clip.end))) or not clip.start < clip.end
                    or clip.duration < 1 / self.fps - 1e-9 or not _integer_in_range(clip.volume, 0, 200)):
                raise MediaError(f"Clip {index} del video principal. Revisa el intervalo y el volumen. "
                                 "El clip debe durar al menos un fotograma.")
            if check_media and (not clip.media.has_video or not clip.media.still and clip.end > clip.media.duration):
                raise InvalidSource(clip.media.path, f"Clip {index} del video principal. "
                                    "El medio debe contener imagen y cubrir el intervalo utilizado.")
        if check_media and max(self.dimensions()) > MAX_VIDEO_DIMENSION:
            raise MediaError("La resolución del lienzo no es válida.")
        for index, layer in enumerate(self.overlays, 1):
            if (not all(map(_time_in_range, (layer.start, layer.duration, layer.source_start))) or not layer.duration
                    or not _integer_in_range(layer.scale, 5, 100)):
                raise MediaError(f"Revisa la aparición, la duración, el inicio de origen y el tamaño de la capa {index}.")
            if (not all(_integer_in_range(value, 0, 100) for value in (layer.x, layer.y, layer.opacity))
                    or not _integer_in_range(layer.volume, 0, 200) or type(layer.chroma) is not bool):
                raise MediaError(f"Revisa la posición, el volumen y la opacidad de la capa {index}.")
            if layer.chroma_settings is not None and not isinstance(layer.chroma_settings, ChromaSettings):
                raise MediaError(f"Revisa los ajustes de chroma de la capa {index}.")
            if layer.loop is not None and not isinstance(layer.loop, OverlayLoop):
                raise MediaError(f"Revisa el ciclo de la capa {index}.")
            if layer.animation is not None:
                if not isinstance(layer.animation, OverlayAnimation):
                    raise MediaError(f"Revisa la animación de la capa {index}.")
                if layer.loop is not None:
                    raise MediaError(f"La capa {index} no puede combinar animación y repetición.")
            if check_media and (not layer.media.has_video or (layer.source_start != 0 if layer.media.still
                                else layer.source_start >= layer.media.duration)):
                raise InvalidSource(layer.media.path, f"Capa {index}. El medio debe contener imagen y cubrir el inicio utilizado.")
            if check_media and layer.loop is not None and (layer.media.still
                    or layer.source_start + layer.loop.seconds > layer.media.duration + 1e-7):
                raise InvalidSource(layer.media.path, f"Capa {index}. El video debe cubrir todo el ciclo.")
        for index, track in enumerate(self.audio_tracks, 1):
            if not _integer_in_range(track.volume, 0, 200):
                raise MediaError(f"Revisa el volumen de Audio {index}.")
            for part, sound in enumerate(track.clips, 1):
                if (not all(map(_time_in_range, (sound.start, sound.source_start, sound.duration,
                                                sound.fade_in, sound.fade_out))) or not sound.duration
                        or (sound.fade_in_phase is not None and not _time_in_range(sound.fade_in_phase))
                        or (sound.fade_out_phase is not None and
                            (type(sound.fade_out_phase) not in (int, float)
                             or not -MAX_TIMELINE_TIME <= sound.fade_out_phase <= MAX_TIMELINE_TIME))):
                    raise MediaError(f"Audio {index}, clip {part}. Revisa la aparición, el recorte y los fundidos.")
                if check_media and (not sound.media.has_audio or sound.source_start >= sound.media.duration):
                    raise InvalidSource(sound.media.path, f"Audio {index}, clip {part}. "
                                        "El medio debe contener sonido y cubrir el inicio utilizado.")
            if not check_media:
                continue
            previous_end = 0
            for sound in sorted(track.clips, key=lambda clip: clip.start):
                if sound.start + 1e-8 < previous_end:
                    raise MediaError(f"Hay clips superpuestos en Audio {index}.")
                previous_end = sound.end


def _ffmpeg(tools):
    return [tools.ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-filter_complex_threads", "1"]


def _cycle_key(layer, fps, dimensions):
    size = overlay_box(layer, dimensions)[2:] if dimensions is not None else None
    return layer.media, layer.source_start, cycle_frames(layer.loop, fps), size


def _cycle_video_filter(width, height, fps, frames):
    return (f"scale={width}:{height},setsar=1,format=yuva420p,fps={fps}:start_time=0:round=up,"
            f"tpad=stop_mode=clone:stop={frames}")


def _cycle_video_offset(layer, fps, offset):
    first_frame = math.ceil(layer.start * fps - 1e-7) / fps
    return cycle_frame_offset(layer.loop, fps, offset + first_frame - layer.start)


def _prepare_overlay_cycles(tools, layers, window, fps, work, cancel, dimensions=None):
    prepared = {}
    for layer, _, _ in _layer_window(layers, *window):
        if layer.loop is None:
            continue
        key = _cycle_key(layer, fps, dimensions)
        if key in prepared:
            continue
        media, seek, frames, size = key
        output = work / f"ciclo-{len(prepared)}.nut"
        args = [*_ffmpeg(tools), "-filter_threads", "1", "-protocol_whitelist", "file,pipe"]
        if size is not None:
            args.extend(media.alpha_decoder())
        args.extend(["-threads", "2", "-ss", f"{seek:.6f}", "-i", media.path])
        if size is not None:
            width, height = size
            args.extend(["-map", f"0:{media.video_index}", "-vf",
                         f"{_cycle_video_filter(width, height, fps, frames)},trim=end_frame={frames}",
                         "-c:v", "ffv1", "-threads", "2"])
        if media.has_audio:
            samples = frames * (48000 // fps)
            args.extend(["-map", f"0:a:{media.audio_index}", "-af",
                         f"aresample=48000:first_pts=0,apad=whole_len={samples},"
                         f"atrim=end_sample={samples},asetpts=N/SR/TB",
                         "-c:a", "pcm_s16le"])
        capture([*args, output], cancel, timeout=None)
        prepared[key] = output
    return prepared


def _layer_input(args, layer, *, seek, cycle=None, fps=None, offset=0, span=0, loop_still=False):
    args.extend(["-protocol_whitelist", "file,pipe"])
    if cycle is not None:
        period = cycle_frames(layer.loop, fps) / fps
        phase = max(cycle_phase(layer.loop, fps, offset), _cycle_video_offset(layer, fps, offset) / fps)
        repeats = max(0, math.ceil((phase + span) / period - 1e-9) - 1)
        args.extend(["-stream_loop", str(repeats), "-threads", "2", "-i", cycle])
        return
    args.extend([*layer.media.alpha_decoder(), "-threads", "2"])
    if loop_still:
        args.extend(["-loop", "1", "-framerate", str(fps), "-t", f"{max(span, 1 / fps):.6f}"])
    elif seek > 0:
        args.extend(["-ss", f"{seek:.6f}"])
    args.extend(["-i", layer.media.path])


def _motion_progress(duration, shift, variable):
    seconds = max(float(duration), 1e-6)
    clock = variable if abs(shift) < 1e-12 else f"({variable}{shift:+.6f})"
    return f"clip(({clock})/{seconds:.6f},0,1)"


def _interpolation(start, end, progress):
    if start == end:
        return str(start)
    return f"({start}+({end}-{start})*({progress}))"


def _box_expressions(scale_expression, dimensions, media):
    width, height = dimensions
    bound_w = f"max(2,2*round({width}*({scale_expression})/200))"
    bound_h = f"max(2,2*round({height}*({scale_expression})/200))"
    ratio = f"min(({bound_w})/{media.width},({bound_h})/{media.height})"
    w = f"min(({bound_w}),max(2,2*round({media.width}*({ratio})/2)))"
    h = f"min(({bound_h}),max(2,2*round({media.height}*({ratio})/2)))"
    return w, h


def _visual_layer(args, filters, video, index, layer, dimensions, *, start, span, seek=0,
                  cycle=None, fps=None, offset=0, cycle_frame=None, animation_time=None):
    animated = layer.animation is not None and animation_time is None
    state = motion_state(layer, animation_time) if layer.animation is not None and animation_time is not None else None
    _layer_input(args, layer, seek=seek, cycle=cycle, fps=fps, offset=offset, span=span,
                 loop_still=animated and layer.media.still and cycle is None and cycle_frame is None)
    x, y, width, height = overlay_box(layer, dimensions,
                                     elapsed=animation_time if layer.animation is not None else None)
    width_expression = height_expression = None
    progress_input = progress_main = None
    opacity_animated = animated and layer.animation.opacity != layer.opacity
    if animated:
        target = layer.animation
        progress_input = _motion_progress(layer.duration, offset, "t")
        progress_main = _motion_progress(layer.duration, offset - start, "t")
        scale_filter = _interpolation(layer.scale, target.scale, progress_input)
        scale_overlay = _interpolation(layer.scale, target.scale, progress_main)
        prefix = f"[{index}:{layer.media.video_index}]"
        if opacity_animated:
            progress_opacity = _motion_progress(layer.duration, offset, "T")
            opacity_expression = _interpolation(layer.opacity, target.opacity, progress_opacity)
            prefix += (f"format=rgba,geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':"
                       f"a='alpha(X,Y)*({opacity_expression})/100',format=yuva420p,")
        if target.scale != layer.scale:
            filter_w, filter_h = _box_expressions(scale_filter, dimensions, layer.media)
            width_expression, height_expression = _box_expressions(scale_overlay, dimensions, layer.media)
            prefix += (f"scale=w='{filter_w}':h='{filter_h}':eval=frame,"
                       "setsar=1,format=yuva420p")
        else:
            prefix += f"scale={width}:{height},setsar=1,format=yuva420p"
    else:
        prefix = f"[{index}:{layer.media.video_index}]scale={width}:{height},setsar=1,format=yuva420p"
    if cycle is not None:
        skip = _cycle_video_offset(layer, fps, offset)
        chain = f"[{index}:v:0]trim=start_frame={skip},setpts=PTS-STARTPTS,format=yuva420p"
    elif cycle_frame is not None:
        normalization = _cycle_video_filter(width, height, fps, cycle_frames(layer.loop, fps))
        chain = (f"[{index}:{layer.media.video_index}]{normalization},"
                 f"trim=start_frame={cycle_frame}:end_frame={cycle_frame + 1},setpts=PTS-STARTPTS")
    else:
        chain = prefix
    if layer.chroma:
        settings = layer.chroma_settings or DEFAULT_CHROMA
        effect = f"chromakey=0x{settings.color[1:]}:{settings.similarity / 100}:{settings.blend / 100}"
        if layer.media.alpha:
            filters.extend((
                f"{chain},split[key_in{index}][orig_in{index}]",
                f"[orig_in{index}]alphaextract[orig_alpha{index}]",
                f"[key_in{index}]{effect},split[key_color{index}][key_mask{index}]",
                f"[key_mask{index}]alphaextract[key_alpha{index}]",
                f"[orig_alpha{index}][key_alpha{index}]blend=all_mode=multiply:shortest=1[combined_alpha{index}]",
            ))
            chain = f"[key_color{index}][combined_alpha{index}]alphamerge=shortest=1,format=yuva420p"
        else:
            chain += f",{effect}"
    opacity = state.opacity if state is not None else layer.opacity
    if not opacity_animated and opacity != 100:
        chain += f",format=rgba,colorchannelmixer=aa={opacity / 100},format=yuva420p"
    filters.append(f"{chain},"
                   f"trim=duration={span:.6f},settb=AVTB,setpts=PTS-STARTPTS+{start:.6f}/TB[layer_{index}]")
    hit_x = hit_y = None
    if animated:
        x_value = _interpolation(layer.x, layer.animation.x, progress_main)
        y_value = _interpolation(layer.y, layer.animation.y, progress_main)
        if target.scale != layer.scale:
            hit_x = f"2*round(({dimensions[0]}-({width_expression}))*({x_value})/200)"
            hit_y = f"2*round(({dimensions[1]}-({height_expression}))*({y_value})/200)"
        else:
            hit_x = f"2*round(({dimensions[0]}-{width})*({x_value})/200)"
            hit_y = f"2*round(({dimensions[1]}-{height})*({y_value})/200)"
    output = f"stack_{index}"
    location = f"x='{hit_x}':y='{hit_y}'" if animated else f"x={x}:y={y}"
    filters.append(f"[{video}][layer_{index}]overlay={location}:"
                   f"enable='gte(t,{start:.6f})*lt(t,{start + span:.6f})'[{output}]")
    return output


def _layer_audio(filters, layer, index, span, *, fps, offset, denoise=""):
    if layer.loop is not None:
        period = cycle_frames(layer.loop, fps) * (48000 // fps)
        first = round(cycle_phase(layer.loop, fps, offset) * 48000) % period
        end = first + round(span * 48000)
        trim = f"atrim=start_sample={first}:end_sample={end},asetpts=N/SR/TB"
    else:
        trim = f"atrim=duration={span:.6f}"
    filters.append(f"[{index}:a:{layer.media.audio_index}]{trim},{denoise}volume={layer.volume / 100},"
                   f"{_delayed_audio(layer.start)}[overlay_a{index}]")
    return f"overlay_a{index}"


def _delayed_audio(start):
    return f"aresample=48000,adelay={round(start * 48000)}S:all=1,apad"


def _layer_window(layers, first, last):
    for layer in layers:
        offset = max(0, first - layer.start)
        span = overlay_span(layer, last) - offset
        if span > 0:
            yield replace(layer, start=max(0, layer.start - first)), offset, span


def _audio_fades(sound, span):
    fade_in, fade_out, fade_end = sound.fade_bounds(span)
    phase_in = sound.fade_in_phase or 0
    # Desplaza el reloj para que ambos fundidos puedan empezar en tiempos no negativos.
    lead = max(phase_in, fade_out - fade_end if fade_out else 0)
    filters = []
    if fade_in:
        filters.append(f",afade=t=in:st={lead - phase_in:.6f}:d={fade_in:.6f}")
    if fade_out:
        start_out = lead + (fade_end - fade_out)
        filters.append(f",afade=t=out:st={start_out:.6f}:d={fade_out:.6f}")
    return lead, "".join(filters)


def _additional_audio(args, filters, tracks, length, first_input, *, isolated=False, fragment=None, denoise="",
                      track_lanes=None):
    audio = []
    mapping = {}
    first, last = fragment or (0, length)
    input_index = first_input
    for track_index, track in enumerate(tracks):
        if not isolated and track.muted:
            continue
        lane = track_index if track_lanes is None else track_lanes[track_index]
        for sound in track.clips:
            if not (sound.start < last and sound.end > first):
                continue
            volume = 100 if isolated else track.volume
            args.extend(["-protocol_whitelist", "file,pipe"])
            offset = max(0, first - sound.start)
            source_start = sound.source_start
            if fragment:
                args.extend(["-ss", f"{source_start + offset:.6f}"])
                source_start = 0
            args.extend(["-i", sound.media.path])
            span = min(sound.duration, length - sound.start, sound.media.duration - sound.source_start)
            lead, fades = (0, "") if isolated else _audio_fades(sound, span)
            duration = min(span - offset, last - max(first, sound.start))
            # Los fundidos usan el reloj del clip completo aunque se escuche desde la mitad.
            clock_start = lead + offset
            clock = f"+{clock_start:.6f}/TB" if clock_start else ""
            reset = ",asetpts=PTS-STARTPTS" if clock_start else ""
            label = f"added_audio{input_index}"
            filters.append(f"[{input_index}:a:{sound.media.audio_index}]atrim=start={source_start:.6f}:duration={duration:.6f},"
                           f"asetpts=PTS-STARTPTS{clock},{denoise}volume={volume / 100}{fades}{reset},"
                           f"{_delayed_audio(max(0, sound.start - first))}[{label}]")
            audio.append(label)
            mapping.setdefault(lane, []).append(label)
            input_index += 1
    return audio, mapping


def _mix_audio(filters, audio, *, limit_single=False, gain_db=0.0):
    gain = f"volume={gain_db:.6f}dB," if abs(gain_db) > 1e-9 else ""
    if len(audio) > 1:
        streams = "".join(f"[{name}]" for name in audio)
        filters.append(f"{streams}amix=inputs={len(audio)}:normalize=0,{gain}alimiter=latency=1[mix]")
        return "mix"
    if audio and limit_single:
        filters.append(f"[{audio[0]}]{gain}alimiter=latency=1[mix]")
        return "mix"
    if audio and gain:
        filters.append(f"[{audio[0]}]volume={gain_db:.6f}dB[mix]")
        return "mix"
    return audio[0] if audio else None


def _prepare_ducking(tools, edit, window, cancel, directory):
    plain = replace(edit, ducking=None)
    target = Path(directory) / "control-voz.wav"
    start, end = window
    fragment = None if start <= 1e-9 and abs(end - edit.duration) <= 1e-6 else (start, end)
    extract_edit_voice(tools, plain, edit.ducking.voice, target, cancel, fragment=fragment,
                       stereo=True, processed=True)
    return target


def _add_ducking_filters(filters, labels, side_index, ducking):
    params = ducking.filter()
    if len(labels) == 1:
        filters.append(f"[{side_index}:a:0]apad[duck_side0]")
    else:
        outputs = "".join(f"[duck_side{index}]" for index in range(len(labels)))
        filters.append(f"[{side_index}:a:0]apad,asplit={len(labels)}{outputs}")
    replaced = {}
    for index, label in enumerate(labels):
        output = f"ducked_{label}"
        filters.append(f"[{label}][duck_side{index}]{params}[{output}]")
        replaced[label] = output
    return replaced


def _extract_edit_voice_impl(tools, edit, source, target, cancel, *, fragment=None, stereo=False,
                             processed=False, gain_db=0.0):
    """Extrae el audio de una pista o de la mezcla con los tiempos del montaje.

    Por defecto una pista aislada se entrega sin volumen ni fundidos para voz. Con
    ``processed=True`` se aplican los ajustes de la fuente elegida.
    """
    edit.validate()
    denoise = noise_filter(tools, edit.noise_reduction, cancel)
    length = edit.duration
    start, end = fragment if fragment is not None else (0, length)
    if not 0 <= start < end <= length:
        raise MediaError("El fragmento de audio debe quedar dentro del montaje.")
    mix = source == "mix"
    main = source is None or mix
    if not main and (type(source) is not int or not 0 <= source < len(edit.audio_tracks)):
        raise MediaError("Selecciona una pista de audio del proyecto.")
    effects = mix or processed
    clips = edit.clips
    layers = tuple(layer for layer in edit.overlays if layer.media.has_audio and layer.volume) if mix else ()
    if mix:
        track_lanes = tuple(index for index, track in enumerate(edit.audio_tracks)
                            if not track.muted and track.volume)
        tracks = tuple(edit.audio_tracks[index] for index in track_lanes)
    elif main:
        track_lanes, tracks = (), ()
    elif processed:
        track = edit.audio_tracks[source]
        tracks = (replace(track, muted=False, volume=0) if track.muted else track,)
        track_lanes = (source,)
    else:
        tracks, track_lanes = (edit.audio_tracks[source],), (source,)
    ducking = edit.ducking
    apply_ducking = (ducking is not None and ducking.intensity > 0
                     and (mix or (source is None and ducking.target is None)
                          or (type(source) is int and ducking.target == source)))
    # El limitador tiene memoria. Conserva su estado cerca de los bordes al escuchar solo un tramo.
    contributors = (any(clip.media.has_audio for clip in clips)
                    + sum(overlay_span(layer, length) > 0 for layer in layers)
                    + sum(part.start < length for track in tracks for part in track.clips)) if mix else 0
    context = 0.1 if fragment and contributors > 1 else 0
    rate = 48000 if stereo else 16000
    first_sample, last_sample = round(start * rate), round(end * rate)
    fps = edit.fps
    origin = 0
    spans = None
    bounds = None
    if fragment:
        begin = max(0, min(round(length * fps) - 1, math.floor((first_sample / rate - context) * fps + 1e-9)))
        limit = min(length, max(end, last_sample / rate) + context)
        finish = max(begin + 1, math.ceil(limit * fps - 1e-9))
        origin = begin
        if main:
            windows, origin = _span_window(clips, fps, begin, finish)
            spans = tuple(ClipSpan(_slice_source_window(span.clip, first - span.start, frames, fps),
                                   first - origin, frames, overlap) for span, first, frames, overlap in windows)
            clips = tuple(span.clip for span in spans)
        bounds = (origin / fps, limit)
    args, filters, audio = _ffmpeg(tools), [], []
    index = 0
    if main:
        primary, index = primary_tracks(args, filters, clips, fps, use_volume=effects, spans=spans,
                                        denoise=denoise)
        if primary:
            audio.append(primary)
    window = bounds or (0, length)
    working = (TemporaryDirectory(prefix="mvs-ciclo-audio-", dir=target.parent) if any(layer.loop for layer in layers)
               else nullcontext(target.parent))
    with working as directory:
        cycles = _prepare_overlay_cycles(tools, layers, window, fps, Path(directory), cancel)
        for layer, offset, span in _layer_window(layers, *window):
            cycle = cycles.get(_cycle_key(layer, fps, None)) if layer.loop is not None else None
            _layer_input(args, layer, seek=layer.source_start + offset, cycle=cycle, fps=fps, offset=offset, span=span)
            audio.append(_layer_audio(filters, layer, index, span, fps=fps, offset=offset, denoise=denoise))
            index += 1
        added_audio, track_streams = _additional_audio(
            args, filters, tracks, length, index, isolated=not effects, fragment=bounds, denoise=denoise,
            track_lanes=track_lanes)
        audio.extend(added_audio)
        duck_directory = None
        if apply_ducking:
            target_labels = (([audio[0]] if audio else []) if ducking.target is None
                             else track_streams.get(ducking.target, []))
            if target_labels:
                duck_directory = TemporaryDirectory(prefix="mvs-control-voz-")
                try:
                    side = _prepare_ducking(tools, edit, window, cancel, Path(duck_directory.name))
                except BaseException:
                    duck_directory.cleanup()
                    raise
                side_index = sum(1 for item in args if item == "-i")
                args.extend(["-protocol_whitelist", "file,pipe", "-i", str(side)])
                replaced = _add_ducking_filters(filters, target_labels, side_index, ducking)
                audio = [replaced.get(label, label) for label in audio]
        stream = _mix_audio(filters, audio, limit_single=contributors > 1, gain_db=gain_db)
        if stream is None and fragment is None:
            if duck_directory is not None:
                duck_directory.cleanup()
            raise MediaError("La fuente elegida no contiene audio dentro del montaje.")
        ratio = 48000 // rate
        origin_sample = origin * (48000 // fps)
        skip = first_sample - origin_sample // ratio
        samples = max(1, last_sample - first_sample)
        pad = origin_sample % ratio
        inlet = f"[{stream}]apad" if stream else "anullsrc=r=48000:cl=stereo"
        # La conversión a mono empieza en la misma rejilla de 16 kHz que el WAV completo.
        phase = f",adelay={pad}S:all=1" if pad else ""
        layout = "stereo" if stereo else "mono"
        filters.append(f"{inlet}{phase},aformat=sample_rates={rate}:channel_layouts={layout},"
                       f"atrim=start_sample={skip}:end_sample={skip + samples},asetpts=PTS-STARTPTS[voice]")
        try:
            capture([*args, *graph_option(target.with_suffix(".ffgraph"), filters), "-map", "[voice]",
                     "-ac", "2" if stereo else "1", "-ar", str(rate), "-c:a", "pcm_s16le", target], cancel)
        finally:
            if duck_directory is not None:
                duck_directory.cleanup()


def normalization_gain(tools, edit, cancel):
    if not edit.normalize_audio or not filter_available(tools, "loudnorm", cancel):
        return 0.0
    plain = replace(edit, normalize_audio=False)
    with TemporaryDirectory(prefix="mvs-normalizar-") as directory:
        mixed = Path(directory) / "mezcla.wav"
        try:
            _extract_edit_voice_impl(tools, plain, "mix", mixed, cancel, stereo=True)
        except MediaError as error:
            if "no contiene audio" in str(error):
                return 0.0
            raise
        return measure_loudness(tools, mixed, cancel).gain_db()


def extract_edit_voice(tools, edit, source, target, cancel, *, fragment=None, stereo=False, processed=False):
    edit.validate()
    gain_db = normalization_gain(tools, edit, cancel) if source == "mix" and edit.normalize_audio else 0.0
    return _extract_edit_voice_impl(tools, edit, source, target, cancel, fragment=fragment, stereo=stereo,
                                    processed=processed, gain_db=gain_db)


def preview_bounds(edit, start, end):
    if not (math.isfinite(start) and math.isfinite(end)):
        raise MediaError("Revisa los tiempos del tramo.")
    first, last = round(start * edit.fps), round(end * edit.fps)
    if not 0 <= first < last <= round(edit.duration * edit.fps):
        raise MediaError("El fin debe ser posterior al inicio y quedar dentro del video.")
    return first / edit.fps, last / edit.fps


def _span_window(clips, fps, begin, end):
    spans = [s for s in montage(clips, fps) if s.start < end and s.start + s.frames > begin]
    # Mantén el cruce completo si uno de los límites cae dentro de una transición.
    origin = min(begin, spans[1].start) if len(spans) > 1 else begin
    if spans[0].clip.speed != 1:
        # Decodifica un margen acotado para estabilizar la muestra de imagen y el remuestreo.
        origin = max(spans[0].start, origin - round(RETIMED_PREROLL_SECONDS * fps))
    if len(spans) > 1:
        end = max(end, spans[-2].start + spans[-2].frames + 1)
    result = []
    for i, span in enumerate(spans):
        start = max(origin, span.start)
        frames = min(end, span.start + span.frames) - start
        result.append((span, start, frames, span.overlap if i + 1 < len(spans) else 0))
    return result, origin


def _preview_spans(edit, first, last):
    fps = edit.fps
    begin, end = round(first * fps), round(last * fps)
    windows, origin = _span_window(edit.clips, fps, begin, end)
    spans = tuple(ClipSpan(_slice_clip(span.clip, start - span.start, frames, fps), start - origin, frames, overlap)
                  for span, start, frames, overlap in windows)
    return spans, begin - origin


def command(tools, edit, target, preview, encoder=H264Encoder.CPU, *, fragment=None, cycles=None,
            gain_db=0.0, cancel=None, sidechain=None, export_options=None):
    width, height = edit.dimensions()
    first, last = fragment or (0, edit.duration)
    length = last - first
    args = _ffmpeg(tools)
    filters = []
    denoise = noise_filter(tools, edit.noise_reduction, cancel)
    spans, skip = _preview_spans(edit, first, last) if fragment else (None, 0)
    clips = tuple(s.clip for s in spans) if spans else edit.clips
    primary_audio, index = primary_tracks(args, filters, clips, edit.fps, dimensions=(width, height),
                                         background=edit.canvas_background, spans=spans, denoise=denoise)
    video = "base"
    if fragment:
        filters.append(f"[base]trim=start_frame={skip}:end_frame={skip + round(length * edit.fps)},"
                       "setpts=PTS-STARTPTS[excerpt]")
        video = "excerpt"
        if primary_audio:
            filters.append(f"[base_audio]atrim=start={skip / edit.fps:.6f}:duration={length:.6f},"
                           "asetpts=PTS-STARTPTS[excerpt_audio]")
            primary_audio = "excerpt_audio"
    audio = [primary_audio] if primary_audio else []
    for layer, offset, span in _layer_window(edit.overlays, first, last):
        cycle = None
        if layer.loop is not None:
            if cycles is None:
                raise MediaError("Falta preparar el ciclo de la superposición.")
            cycle = cycles[_cycle_key(layer, edit.fps, (width, height))]
        video = _visual_layer(args, filters, video, index, layer, (width, height), start=layer.start, span=span,
                              seek=layer.source_start + (0 if layer.media.still else offset),
                              cycle=cycle, fps=edit.fps, offset=offset)
        if layer.media.has_audio:
            audio.append(_layer_audio(filters, layer, index, span, fps=edit.fps, offset=offset, denoise=denoise))
        index += 1
    added_audio, track_streams = _additional_audio(args, filters, edit.audio_tracks, edit.duration, index,
                                                   fragment=fragment, denoise=denoise)
    audio.extend(added_audio)
    if edit.ducking is not None and edit.ducking.intensity > 0:
        if sidechain is None:
            raise MediaError("Falta preparar la señal de control de la atenuación.")
        target_labels = (([primary_audio] if primary_audio else []) if edit.ducking.target is None
                         else track_streams.get(edit.ducking.target, []))
        if target_labels:
            side_index = sum(1 for item in args if item == "-i")
            args.extend(["-protocol_whitelist", "file,pipe", "-i", str(sidechain)])
            replaced = _add_ducking_filters(filters, target_labels, side_index, edit.ducking)
            audio = [replaced.get(label, label) for label in audio]
    if edit.cues or edit.titles:
        text = f"settb=AVTB,setpts=PTS+{first:.6f}/TB,ass=edit.ass,setpts=PTS-STARTPTS" if first else "ass=edit.ass"
        filters.append(f"[{video}]{text}[captioned]")
        video = "captioned"
    stream = _mix_audio(filters, audio, gain_db=gain_db)
    args.extend([*graph_option(target.with_suffix(".ffgraph"), filters), "-map", f"[{video}]"])
    if stream:
        args.extend(["-map", f"[{stream}]", "-c:a", "aac", "-b:a", "160k"])
    args.extend(["-t", f"{length:.6f}", "-map_metadata", "-1",
                 *_video_options(encoder, preview, export_options if not preview else None),
                 "-movflags", "+faststart", "-progress", "pipe:1", target])
    return args


def frame_time(edit, position):
    frame = min(round(edit.duration * edit.fps) - 1, math.floor(position * edit.fps + 1e-7))
    return max(0, frame) / edit.fps


def caption_frame_time(edit, position):
    """Elige el fotograma más cercano que contiene texto de subtítulos."""
    time = frame_time(edit, position)
    current = round(time * edit.fps)
    last_frame = round(edit.duration * edit.fps) - 1
    nearest = None
    for start, end in caption_intervals(edit.cues, edit.style, visible_only=True):
        first = math.ceil(start * edit.fps - 1e-7)
        last = min(last_frame, math.ceil(end * edit.fps - 1e-7) - 1)
        if first <= current <= last:
            return time
        if first <= last:
            candidate = max(first, min(last, current))
            if nearest is None or abs(candidate - current) < abs(nearest - current):
                nearest = candidate
    return time if nearest is None else nearest / edit.fps


def _slice_clip(clip, offset, frames, fps):
    if clip.speed != 1:
        return _slice_source_window(clip, offset, frames, fps)
    length = min(clip.duration, frames / fps)
    start = min(clip.source_time(offset / fps), clip.end - length)
    return replace(clip, start=start, end=min(clip.end, start + length))


def _slice_source_window(clip, offset, frames, fps):
    start = clip.source_time(offset / fps)
    return replace(clip, start=start, end=min(clip.end, start + (frames / fps) * clip.speed))


def _frame_inputs(edit, time):
    spans = montage(edit.clips, edit.fps)
    index, _ = clip_at(edit.clips, time, edit.fps)
    span = spans[index]
    local = round(time * edit.fps) - span.start
    previous = spans[index - 1] if index and local < spans[index - 1].overlap else None
    if span.clip.speed != 1 or (previous is not None and previous.clip.speed != 1):
        return _preview_spans(edit, time, time + 1 / edit.fps)
    if previous is not None:
        overlap = previous.overlap
        outgoing = _slice_clip(previous.clip, previous.frames - overlap, overlap, edit.fps)
        incoming = _slice_clip(span.clip, 0, overlap + 1, edit.fps)
        return (ClipSpan(outgoing, 0, overlap, overlap), ClipSpan(incoming, 0, overlap + 1, 0)), local
    return (ClipSpan(_slice_clip(span.clip, local, 1, edit.fps), 0, 1, 0),), 0


@dataclass(frozen=True)
class CaptionFrame:
    background: bytes
    captions: bytes
    titles: bytes
    title_planes: tuple[tuple[int, bytes], ...] = ()


def render_frame(tools, edit, position, cancel, *, separate_text=False, editable_titles=False):
    """Compone el fotograma y, para posicionar subtítulos, entrega el texto en capas PNG."""
    edit.validate()
    time = frame_time(edit, position)
    args = _ffmpeg(tools)
    filters = []
    dimensions = edit.dimensions()
    spans, local = _frame_inputs(edit, time)
    clips = tuple(span.clip for span in spans)
    primary_tracks(args, filters, clips, edit.fps, dimensions=dimensions, background=edit.canvas_background,
                   include_audio=False, spans=spans)
    filters.append(f"[base]trim=start_frame={local},setpts=PTS-STARTPTS[still]")
    video = "still"
    active = [layer for layer in edit.overlays if layer.start <= time < layer.start + overlay_span(layer, edit.duration)]
    for index, layer in enumerate(active, len(clips)):
        last = max(layer.source_start, layer.media.duration - 1 / max(1, layer.media.fps))
        elapsed = time - layer.start
        cycle_frame = cycle_frame_offset(layer.loop, edit.fps, elapsed) if layer.loop is not None else None
        seek = (layer.source_start if cycle_frame is not None else
                0 if layer.media.still else min(layer.source_start + elapsed, last))
        video = _visual_layer(args, filters, video, index, layer, dimensions, start=0, span=0.25, seek=seek,
                              fps=edit.fps, cycle_frame=cycle_frame,
                              animation_time=elapsed if layer.animation is not None else None)
    with TemporaryDirectory(prefix="mvs-frame-") as directory:
        work = Path(directory)
        # AVTB usa microsegundos. El margen evita truncar el primer milisegundo de un subtítulo.
        text_pts = round(time * 1_000_000) + 1
        outputs = {"frame": video}
        title_outputs = []
        if separate_text or editable_titles:
            width, height = dimensions
            text = [("captions", edit.cues, ())]
            if editable_titles:
                for index, title in enumerate(edit.titles):
                    if title.start <= time < title.end:
                        name = f"title{index}"
                        text.append((name, (), (title,)))
                        title_outputs.append((index, name))
            else:
                text.append(("titles", (), edit.titles))
            for name, cues, titles in text:
                if cues or titles:
                    write_ass(work / f"{name}.ass", cues, width, height, edit.style, titles=titles,
                              caption_height=edit.caption_height, full_rgb=bool(cues))
                    # El lienzo lee los subtítulos sobre negro transparente como alfa premultiplicado.
                    color_range = "setparams=range=full," if cues else ""
                    filters.append(f"color=c=black@0.0:s={width}x{height}:r={edit.fps},format=rgba,"
                                   f"{color_range}settb=AVTB,setpts=PTS+{text_pts},ass={name}.ass:alpha=1,"
                                   f"setpts=PTS-STARTPTS[{name}]")
                    outputs[name] = name
        elif edit.cues or edit.titles:
            write_ass(work / "edit.ass", edit.cues, *dimensions, edit.style, titles=edit.titles,
                      caption_height=edit.caption_height)
            filters.append(f"[{video}]settb=AVTB,setpts=PTS+{text_pts},ass=edit.ass,setpts=PTS-STARTPTS[captioned]")
            outputs["frame"] = "captioned"
        args.extend(graph_option(work / "frame.ffgraph", filters))
        paths = {}
        for name, stream in outputs.items():
            path = work / f"{name}.png"
            paths[name] = path
            args.extend(["-map", f"[{stream}]", "-frames:v", "1", "-threads", "1", path])
        capture(args, cancel, cwd=work)
        if not all(path.is_file() for path in paths.values()):
            raise MediaError("No se pudo obtener el fotograma para el monitor.")
        data = {name: path.read_bytes() for name, path in paths.items()}
        if separate_text or editable_titles:
            return CaptionFrame(data["frame"], data.get("captions", b""), data.get("titles", b""),
                                tuple((index, data[name]) for index, name in title_outputs))
        return data["frame"]


def _render_mp4(tools, edit, output, cancel, progress, preview, encoder, fragment=None, *, cycles=None,
                normalize_gain=0.0, sidechain=None, export_options=None):
    if cancel.is_set():
        raise Cancelled("Exportación cancelada.")
    work = output.parent
    options = {"fragment": fragment} if fragment else {}
    if cycles:
        options["cycles"] = cycles
    if abs(normalize_gain) > 1e-9:
        options["gain_db"] = normalize_gain
    if sidechain is not None:
        options["sidechain"] = sidechain
    if export_options is not None and export_options.mode != "default":
        options["export_options"] = export_options
    cmd = command(tools, edit, output, preview, encoder, **options)
    inputs = cmd.count("-i")
    units = windows_command_units(cmd)
    logging.getLogger(__name__).debug("Render MP4: %d entradas, %d unidades UTF-16 para Windows", inputs, units)
    if os.name == "nt" and units > 32_767:
        raise MediaError(f"El montaje supera el límite de Windows para iniciar FFmpeg. "
                         f"La orden ocupa {units} de 32767 unidades y contiene {inputs} entradas.")
    log = work / "error.txt"
    stats = work / "progress.txt"
    with log.open("wb") as stderr, stats.open("wb") as stdout, stats.open("rb") as updates:
        with popen(cmd, cwd=work, stdout=stdout, stderr=stderr) as process:
            last = -1
            first, last_time = fragment or (0, edit.duration)
            length = last_time - first
            while process.poll() is None:
                if cancel.wait(0.15):
                    if process.poll() is None:
                        process.kill()
                    process.wait()
                    raise Cancelled("Exportación cancelada.")
                for line in progress_updates(updates):
                    key, _, value = line.strip().partition(b"=")
                    if key == b"out_time_us" and value.isdigit():
                        percent = min(98, int(int(value) / (length * 10000)))
                        if percent > last:
                            progress(percent)
                            last = percent
            returncode = process.returncode
    if cancel.is_set():
        raise Cancelled("Exportación cancelada.")
    if returncode:
        detail = error_message(log_tail(log))
        if "No such filter" in detail and (edit.cues or edit.titles):
            raise MediaError("FFmpeg necesita el filtro ASS (libass) para incorporar textos y subtítulos.")
        raise _RenderFailed(detail)
    try:
        result = tools.probe(output, cancel)
    except Cancelled:
        raise
    except (FileNotFoundError, MediaError) as error:
        raise _RenderFailed(str(error)) from error
    if not result.has_video or (result.width, result.height) != edit.dimensions():
        raise _RenderFailed("El video generado no corresponde a la resolución solicitada.")
    clips = (s.clip for s in _preview_spans(edit, *fragment)[0]) if fragment else edit.clips
    expected_audio = (any(clip.media.has_audio for clip in clips)
                      or any(layer.media.has_audio and layer.start + overlay_span(layer, last_time) > max(first, layer.start)
                             for layer in edit.overlays)
                      or any(not track.muted and any(sound.start < last_time and sound.end > first for sound in track.clips)
                             for track in edit.audio_tracks))
    if result.has_audio != expected_audio or abs(result.duration - length) > max(0.1, 2 / edit.fps):
        raise _RenderFailed("La duración o las pistas de audio del archivo no coinciden con la edición.")


def export_mp4(tools, edit, destination, cancel, progress, *, preview=False, overwrite=False,
               encoder=H264Encoder.CPU, on_encoder=None, fragment=None, export_options=None):
    edit.validate()
    if export_options is not None and not isinstance(export_options, ExportOptions):
        raise MediaError("Los ajustes de calidad de exportación no son válidos.")
    if fragment is not None:
        if not preview:
            raise MediaError("Los tramos solo se usan en la vista previa.")
        fragment = preview_bounds(edit, *fragment)
        start, end = fragment
        edit = replace(edit, cues=tuple(c for c in edit.cues if c.start < end and c.end > start),
                       titles=tuple(t for t in edit.titles if t.start < end and t.end > start))
    validate_mp4_name(destination)
    target = Path(destination).resolve()
    validate_mp4_name(target)
    sources = [clip.media.path for clip in edit.clips]
    sources.extend(layer.media.path for layer in edit.overlays)
    sources.extend(sound.media.path for _, _, sound in audio_items(edit.audio_tracks))
    protect_sources(target, sources)
    if target.exists() and not overwrite:
        raise MediaError("El archivo de destino ya existe.")
    if cancel.is_set():
        raise Cancelled("Exportación cancelada.")
    encoder = H264Encoder.CPU if preview else H264Encoder(encoder)
    if encoder == H264Encoder.QUICK_SYNC and not quick_sync_available(tools, edit.dimensions(), edit.fps, cancel):
        encoder = H264Encoder.CPU
    normalize_gain = normalization_gain(tools, edit, cancel) if edit.normalize_audio else 0.0

    with TemporaryDirectory(prefix="mvs-render-", dir=target.parent) as temporary:
        work = Path(temporary)
        output = work / "output.mp4"
        if edit.cues or edit.titles:
            write_ass(work / "edit.ass", edit.cues, *edit.dimensions(), edit.style, titles=edit.titles,
                      caption_height=edit.caption_height)
        if on_encoder is not None:
            on_encoder(encoder)
        cycles = _prepare_overlay_cycles(tools, edit.overlays, fragment or (0, edit.duration), edit.fps,
                                         work, cancel, edit.dimensions())
        sidechain = None
        if edit.ducking is not None and edit.ducking.intensity > 0:
            sidechain = _prepare_ducking(tools, edit, fragment or (0, edit.duration), cancel, work)
        options = {"cycles": cycles} if cycles else {}
        try:
            _render_mp4(tools, edit, output, cancel, progress, preview, encoder, fragment,
                        normalize_gain=normalize_gain, sidechain=sidechain, export_options=export_options, **options)
        except _RenderFailed:
            if cancel.is_set():
                raise Cancelled("Exportación cancelada.") from None
            if encoder != H264Encoder.QUICK_SYNC:
                raise
            output.unlink(missing_ok=True)
            progress(0)
            if on_encoder is not None:
                on_encoder(H264Encoder.CPU)
            _render_mp4(tools, edit, output, cancel, progress, preview, H264Encoder.CPU, fragment,
                        normalize_gain=normalize_gain, sidechain=sidechain, export_options=export_options, **options)
        if cancel.is_set():
            raise Cancelled("Exportación cancelada.")
        publish_output(output, target, overwrite)
    progress(100)
    return target


def render_meme_preview(tools, layer, fps, target, cancel, progress):
    isolated = replace(layer, start=0, scale=100, x=50, y=50)
    length = min(MEME_PREVIEW_SECONDS, overlay_span(isolated, MEME_PREVIEW_SECONDS))
    if length <= 0:
        raise MediaError("Selecciona un tramo válido del meme.")
    duration = max(1, math.ceil(length * fps - 1e-7)) / fps
    width, height = 640, PREVIEW_EDGE
    with TemporaryDirectory(prefix="mvs-fondo-meme-", dir=target.parent) as directory:
        background = Path(directory) / "fondo.ppm"
        background.write_bytes(f"P6\n{width} {height}\n255\n".encode("ascii") + bytes((76, 80, 90)) * (width * height))
        base = Media(background, 0, width, height, 0, False, still=True)
        edit = Edit(base, 0, duration, edge=PREVIEW_EDGE, fps=fps, overlay=replace(isolated, duration=length))
        return export_mp4(tools, edit, target, cancel, progress, preview=True)
