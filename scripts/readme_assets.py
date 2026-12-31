"""Generate the README's banner, workflow and screenshot-tour animations.

Run with the project's Python environment. Pillow is an existing app dependency.
The hero and static workflow are editable SVG source in docs/assets/readme.
Screenshots are generated separately with `npm run showcase` in web/.
"""

from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/assets/readme"
TEAL = "#087f73"
INK = "#173b39"
MUTED = "#59716e"
PAPER = "#f5f8f5"
LINE = "#d7e5df"
STAGES = ["Applied", "Review", "Interview", "Offer", "Hired"]
NOTES = [
    "A new application arrives",
    "A person reviews the evidence",
    "The team shares structured feedback",
    "An approved offer is signed",
    "A new starter gets a warm welcome",
]


def font(size: int, bold: bool = False):
    candidates = [
        Path("C:/Windows/Fonts") / ("segoeuib.ttf" if bold else "segoeui.ttf"),
        Path("/usr/share/fonts/truetype/dejavu")
        / ("DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"),
    ]
    for path in candidates:
        if path.exists():
            return ImageFont.truetype(str(path), size)
    raise SystemExit("Install Segoe UI or DejaVu Sans to regenerate README artwork")


def animation():
    frames = []
    durations = []
    for phase in range(5):
        for step in range(12):
            image = Image.new("RGB", (1056, 340), PAPER)
            draw = ImageDraw.Draw(image)
            draw.text(
                (40, 24), "A hiring journey. One shared record.", font=font(28, True), fill=INK
            )
            draw.text(
                (40, 64),
                "People make the decisions. openATS keeps the handoffs together.",
                font=font(17),
                fill=MUTED,
            )
            # Hold each stop, then ease into the next. No flashing or hard cuts.
            fraction = max(0, (step - 4) / 7) if phase < 4 else 0
            eased = fraction * fraction * (3 - 2 * fraction)
            position = phase + eased
            draw.line((80, 133, 976, 133), fill=LINE, width=3)
            draw.line((80, 133, int(80 + position * 224), 133), fill=TEAL, width=4)
            for index, stage in enumerate(STAGES):
                x = 80 + index * 224
                active = index <= phase
                draw.ellipse(
                    (x - 18, 115, x + 18, 151),
                    fill=TEAL if active else "white",
                    outline=TEAL if active else LINE,
                    width=2,
                )
                draw.text(
                    (x, 132),
                    str(index + 1),
                    anchor="mm",
                    font=font(16, True),
                    fill="white" if active else MUTED,
                )
                draw.text(
                    (x, 174), stage, anchor="mm", font=font(18, True), fill=INK if active else MUTED
                )
            x = max(40, min(80 + position * 224 - 122, 772))
            draw.rounded_rectangle(
                (x, 202, x + 244, 268), radius=14, fill="white", outline=LINE, width=2
            )
            draw.ellipse((x + 14, 216, x + 52, 254), fill="#e6f1e9")
            draw.text((x + 33, 234), "JL", anchor="mm", font=font(13, True), fill=TEAL)
            draw.text((x + 65, 211), "Jordan Lee", font=font(18, True), fill=INK)
            draw.text((x + 65, 238), "Product Designer", font=font(14), fill=MUTED)
            draw.text((40, 300), NOTES[phase], font=font(17, True), fill=TEAL)
            draw.text((1016, 307), "ILLUSTRATED WORKFLOW", anchor="rm", font=font(11), fill=MUTED)
            frames.append(image.quantize(colors=64))
            durations.append(110 if phase < 4 else 160)
    # A deliberate pause at the end before the journey starts over.
    durations[-1] = 1700
    frames[0].save(
        OUT / "hiring-flow.gif",
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        optimize=True,
        disposal=2,
    )
    print("Generated illustrated workflow animation in", OUT.relative_to(ROOT))


def hero_animation():
    """Keep the headline still while a handoff moves through the mini workspace."""
    frames = []
    for step in range(40):
        image = Image.new("RGB", (1056, 360), PAPER)
        draw = ImageDraw.Draw(image)
        draw.ellipse((890, -110, 1140, 140), fill="#d6eadc")
        draw.rounded_rectangle((44, 36, 80, 72), radius=10, fill=TEAL)
        draw.rounded_rectangle((53, 49, 71, 63), radius=2, outline="white", width=2)
        draw.rectangle((58, 45, 66, 49), outline="white", width=2)
        draw.text((94, 40), "openATS", font=font(20, True), fill=INK)
        draw.text((44, 99), "Better hiring.", font=font(51, True), fill=INK)
        draw.text((44, 161), "On your terms.", font=font(51, True), fill=TEAL)
        draw.text(
            (46, 238), "From the first application to a signed offer.", font=font(19), fill=MUTED
        )
        draw.text(
            (46, 286), "OPEN SOURCE  /  SELF-HOSTED  /  PEOPLE FIRST", font=font(13, True), fill=INK
        )
        draw.rounded_rectangle((626, 75, 1001, 307), radius=18, fill="#d5e3da")
        draw.rounded_rectangle((615, 62, 990, 294), radius=18, fill="white", outline=LINE)
        for x, color in zip((637, 649, 661), ("#e6c3a9", "#ded9b0", "#b4d7c3"), strict=True):
            draw.ellipse((x - 3, 80, x + 3, 86), fill=color)
        draw.text((638, 108), "YOUR TEAM. ONE WORKSPACE.", font=font(13, True), fill=MUTED)
        draw.line((653, 163, 953, 163), fill=LINE, width=3)
        # The final frames hold the completed handoff before the loop resets.
        progress = min(step / 30, 1)
        draw.line((653, 163, int(653 + progress * 300), 163), fill=TEAL, width=3)
        for index, label in enumerate(("Apply", "Review", "Interview", "Hire")):
            x = 653 + index * 100
            active = progress * 3 >= index
            draw.ellipse((x - 7, 156, x + 7, 170), fill=TEAL if active else LINE)
            draw.text((x, 187), label, anchor="mm", font=font(12), fill=MUTED)
        cursor = int(653 + progress * 300)
        draw.ellipse((cursor - 12, 151, cursor + 12, 175), outline=TEAL, width=2)
        draw.rounded_rectangle((638, 212, 966, 270), radius=12, fill="#edf6f1")
        draw.ellipse((650, 226, 680, 256), fill=TEAL)
        draw.line((658, 241, 663, 246, 673, 235), fill="white", width=2)
        draw.text((691, 219), "A little more human.", font=font(14, True), fill=INK)
        draw.text((691, 242), "Your process. Your infrastructure.", font=font(12), fill=MUTED)
        frames.append(image.quantize(colors=64))
    frames[0].save(
        OUT / "hero.gif",
        save_all=True,
        append_images=frames[1:],
        duration=120,
        loop=0,
        optimize=True,
        disposal=2,
    )


def workspace_tour():
    """Slide between real screenshots; do not simulate product interactions.

    The caption strip is drawn fresh on every frame and never moves. Sliding it
    with the screenshot, as this once did, leaves a frame holding half of one
    title, a band of empty paper, and the page dots over nothing: the whole
    composition appears to shear apart rather than advance.

    What travels is each view's own heading, directly above the screenshot it
    belongs to, so a transition reads as one card replacing another.
    """
    width, shot_height = 1056, 733
    strip_height, heading_height = 58, 44
    height = strip_height + heading_height + shot_height
    views = (
        ("workspace", "Your day, at a glance"),
        ("pipeline", "Keep the next hiring decision visible"),
        ("candidates", "Find people. Review them in context."),
    )

    # A card is one view's heading and screenshot: the part that moves.
    cards = []
    for name, title in views:
        with Image.open(OUT / f"{name}.png") as screenshot:
            screenshot = screenshot.convert("RGB").resize(
                (width, shot_height), Image.Resampling.LANCZOS
            )
        card = Image.new("RGB", (width, heading_height + shot_height), PAPER)
        card.paste(screenshot, (0, heading_height))
        ImageDraw.Draw(card).text((24, 4), title, font=font(21, True), fill=INK)
        cards.append(card)

    def framed(card_strip: Image.Image, active: int) -> Image.Image:
        """The fixed caption strip above whatever the viewport currently shows."""
        frame = Image.new("RGB", (width, height), PAPER)
        frame.paste(card_strip, (0, strip_height))
        draw = ImageDraw.Draw(frame)
        draw.text((24, 14), "A TOUR OF THE ACTUAL APP", font=font(13, True), fill=INK)
        draw.text((218, 15), "SYNTHETIC DEMO DATA / NO REAL PEOPLE", font=font(12), fill=MUTED)
        for dot in range(len(cards)):
            x = 980 + dot * 20
            draw.ellipse((x, 25, x + 8, 33), fill=TEAL if dot == active else LINE)
        draw.line((0, strip_height - 1, width, strip_height - 1), fill=LINE)
        return frame

    # One palette for every frame avoids colour flicker during transitions.
    # 200 of the 256 a GIF allows: screenshots are mostly flat, but text is
    # anti-aliased, and 128 posterised every soft edge.
    palette_source = Image.new("RGB", (width, (heading_height + shot_height) * len(cards)))
    for index, card in enumerate(cards):
        palette_source.paste(card, (0, index * (heading_height + shot_height)))
    palette = palette_source.quantize(colors=200)

    def quantized(image: Image.Image) -> Image.Image:
        return image.quantize(palette=palette, dither=Image.Dither.NONE)

    frames, durations = [], []
    for index, card in enumerate(cards):
        frames.append(quantized(framed(card, index)))
        durations.append(3400)
        following = cards[(index + 1) % len(cards)]
        steps = 10
        for step in range(1, steps):
            fraction = step / steps
            offset = round(width * fraction * fraction * (3 - 2 * fraction))
            moving = Image.new("RGB", card.size, PAPER)
            moving.paste(card, (-offset, 0))
            moving.paste(following, (width - offset, 0))
            # The dots move to the incoming view as soon as it starts to arrive.
            frames.append(quantized(framed(moving, (index + 1) % len(cards))))
            durations.append(60)
    frames[0].save(
        OUT / "workspace-tour.gif",
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        optimize=True,
        disposal=2,
    )


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    animation()
    hero_animation()
    workspace_tour()
