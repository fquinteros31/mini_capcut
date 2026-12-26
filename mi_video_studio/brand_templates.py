"""Plantillas de marca que reutilizan los estilos y el render de títulos existentes."""

import math
from dataclasses import dataclass
from typing import Callable

from .brand_profiles import BrandProfile
from .media import MediaError
from .title_templates import PRESETS
from .titles import Title


@dataclass(frozen=True)
class BrandField:
    key: str
    label: str
    default: str


@dataclass(frozen=True)
class LogoPlacement:
    scale: int = 18
    x: int = 86
    y: int = 12


@dataclass(frozen=True)
class BrandTemplateResult:
    titles: tuple[Title, ...]
    logo: LogoPlacement | None


@dataclass(frozen=True)
class BrandTemplate:
    key: str
    label: str
    description: str
    fields: tuple[BrandField, ...]
    logo: LogoPlacement
    builder: Callable[[BrandProfile, dict, float, LogoPlacement], BrandTemplateResult]


def _text(values, field):
    value = values.get(field.key, field.default) if values else field.default
    if not isinstance(value, str) or not value.strip():
        raise MediaError(f"Completa el campo «{field.label}».")
    value = value.strip()
    if len(value) > 140:
        raise MediaError(f"El campo «{field.label}» es demasiado largo.")
    return value


def _from_preset(preset, profile, texts, colors, designs, duration):
    prototype = PRESETS[preset]
    if not len(prototype) == len(texts) == len(colors) == len(designs):
        raise ValueError("La plantilla base no coincide con sus campos.")
    titles = tuple(replace_title(proto, text=text, color=getattr(profile.palette, color),
                                 design=design or profile.style)
                   for proto, text, color, design in zip(prototype, texts, colors, designs))
    factor = duration
    if not math.isfinite(factor) or factor <= 0:
        raise MediaError("La plantilla necesita un montaje con duración positiva.")
    return tuple(Title(title.text, title.start * factor, title.end * factor, title.x, title.y,
                       title.size, title.color, title.design, title.group_id) for title in titles)


def replace_title(title, *, text, color, design):
    return Title(text, title.start, title.end, title.x, title.y, title.size, color, design, title.group_id)


def _product(profile, values, duration, logo):
    fields = BRAND_TEMPLATES["producto"].fields
    product, price, action = (_text(values, field) for field in fields)
    titles = _from_preset("Oferta de producto", profile, (product, price, action),
                          ("text", "accent", "secondary"), (None, None, None), duration)
    return BrandTemplateResult(titles, logo if profile.logo else None)


def _discount(profile, values, duration, logo):
    fields = BRAND_TEMPLATES["descuento"].fields
    message, discount, action = (_text(values, field) for field in fields)
    titles = _from_preset("Oferta de producto", profile, (message, discount, action),
                          ("text", "primary", "secondary"), (None, "Etiqueta turquesa", None), duration)
    return BrandTemplateResult(titles, logo if profile.logo else None)


def _sale(profile, values, duration, logo):
    fields = BRAND_TEMPLATES["venta"].fields
    headline, detail, action = (_text(values, field) for field in fields)
    titles = _from_preset("Oferta de producto", profile, (headline, detail, action),
                          ("text", "accent", "secondary"), (None, None, None), duration)
    return BrandTemplateResult(titles, logo if profile.logo else None)


def _meme(profile, values, duration, logo):
    if not math.isfinite(duration) or duration <= 0:
        raise MediaError("La plantilla necesita un montaje con duración positiva.")
    fields = BRAND_TEMPLATES["meme"].fields
    top, bottom = (_text(values, field) for field in fields)
    titles = (
        Title(top, 0, duration * 0.78, y=17, size=10, color=profile.palette.text, design="Contorno grueso"),
        Title(bottom, duration * 0.22, duration, y=83, size=10, color=profile.palette.secondary,
              design="Contorno grueso"),
    )
    return BrandTemplateResult(titles, logo if profile.logo else None)


def _informative(profile, values, duration, logo):
    fields = BRAND_TEMPLATES["informativo"].fields
    headline, detail, action = (_text(values, field) for field in fields)
    titles = _from_preset("Presentación de producto", profile, (headline, detail, action),
                          ("text", "accent", "secondary"), (None, None, None), duration)
    return BrandTemplateResult(titles, logo if profile.logo else None)


def _reel(profile, values, duration, logo):
    if not math.isfinite(duration) or duration <= 0:
        raise MediaError("La plantilla necesita un montaje con duración positiva.")
    fields = BRAND_TEMPLATES["reel"].fields
    hook, body, action = (_text(values, field) for field in fields)
    titles = (
        Title(hook, 0, duration * 0.42, y=20, size=9, color=profile.palette.text, design=profile.style),
        Title(body, duration * 0.28, duration * 0.78, y=49, size=11, color=profile.palette.accent,
              design=profile.style),
        Title(action, duration * 0.62, duration, y=80, size=8, color=profile.palette.secondary,
              design=profile.style),
    )
    return BrandTemplateResult(titles, logo if profile.logo else None)


DEFAULT_LOGO = LogoPlacement()
BRAND_TEMPLATES = {
    "producto": BrandTemplate("producto", "Producto + precio + llamada + logo",
                              "Nombre del producto, precio destacado y llamada a la acción.",
                              (BrandField("product", "Producto", "Producto"),
                               BrandField("price", "Precio", "$9.990"),
                               BrandField("action", "Llamada a la acción", "Compra ahora")),
                              DEFAULT_LOGO, _product),
    "descuento": BrandTemplate("descuento", "Descuento",
                               "Mensaje breve, porcentaje o monto de descuento y acción.",
                               (BrandField("message", "Mensaje", "Solo esta semana"),
                                BrandField("discount", "Descuento", "-20 %"),
                                BrandField("action", "Llamada a la acción", "Aprovecha hoy")),
                               LogoPlacement(18, 86, 12), _discount),
    "venta": BrandTemplate("venta", "Venta",
                           "Anuncio de venta con detalle y llamada a la acción.",
                           (BrandField("headline", "Titular", "GRAN VENTA"),
                            BrandField("detail", "Detalle", "En todos los productos"),
                            BrandField("action", "Llamada a la acción", "Compra ahora")),
                           LogoPlacement(18, 86, 12), _sale),
    "meme": BrandTemplate("meme", "Meme",
                          "Texto superior e inferior con contorno grueso.",
                          (BrandField("top", "Texto superior", "Cuando por fin..."),
                           BrandField("bottom", "Texto inferior", "...funciona")),
                          LogoPlacement(15, 14, 88), _meme),
    "informativo": BrandTemplate("informativo", "Informativo",
                                 "Titular, información breve y llamado a la acción.",
                                 (BrandField("headline", "Titular", "Nuevo lanzamiento"),
                                  BrandField("detail", "Detalle", "Información clara y breve"),
                                  BrandField("action", "Llamada a la acción", "Conoce más")),
                                 LogoPlacement(18, 86, 12), _informative),
    "reel": BrandTemplate("reel", "Reel",
                          "Gancho, idea principal y llamada a la acción para formato vertical u horizontal.",
                          (BrandField("hook", "Gancho", "¿Sabías que...?"),
                           BrandField("body", "Idea principal", "Cuenta la idea principal"),
                           BrandField("action", "Llamada a la acción", "Sígueme")),
                          LogoPlacement(16, 86, 10), _reel),
}


def build_brand_template(template_key, profile, values, duration):
    if not isinstance(profile, BrandProfile):
        raise MediaError("Selecciona un perfil de marca válido.")
    if template_key not in BRAND_TEMPLATES:
        raise MediaError("Selecciona una plantilla de marca disponible.")
    if type(duration) not in (int, float) or not math.isfinite(duration) or duration <= 0:
        raise MediaError("La plantilla necesita un montaje con duración positiva.")
    template = BRAND_TEMPLATES[template_key]
    return template.builder(profile, values or {}, float(duration), template.logo)
