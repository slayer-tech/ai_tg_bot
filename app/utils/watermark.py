from pathlib import Path

from PIL import Image, ImageDraw, ImageFont


def apply_watermark(
    image_path: str,
    *,
    logo_path: str | None = None,
    text: str | None = None,
    output_path: str | None = None,
) -> str:
    """Overlay logo or text watermark on image."""
    src = Path(image_path)
    out = Path(output_path) if output_path else src.with_stem(f"{src.stem}_wm")
    img = Image.open(src).convert("RGBA")
    overlay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    if logo_path and Path(logo_path).exists():
        logo = Image.open(logo_path).convert("RGBA")
        max_w = img.width // 5
        ratio = max_w / logo.width
        logo = logo.resize((max_w, int(logo.height * ratio)))
        overlay.paste(logo, (img.width - logo.width - 20, img.height - logo.height - 20), logo)
    elif text:
        font = ImageFont.load_default()
        bbox = draw.textbbox((0, 0), text, font=font)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        x, y = img.width - tw - 24, img.height - th - 24
        draw.text((x + 1, y + 1), text, fill=(0, 0, 0, 160), font=font)
        draw.text((x, y), text, fill=(255, 255, 255, 200), font=font)

    result = Image.alpha_composite(img, overlay).convert("RGB")
    result.save(out)
    return str(out)
