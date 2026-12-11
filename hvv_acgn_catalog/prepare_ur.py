"""Prepare the blank UR renderer template using a temporary browser context."""
from __future__ import annotations

import argparse
import json
from contextlib import suppress
from pathlib import Path
from struct import unpack
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from .ur_layout import LAYERS, SIZE, parse_layout

_DEFAULT_SITE = "https://binbilibili.github.io/hvv-ACGN100b/"
_CARD_ID = "10452"
_LAYOUT = "ur-layout.json"
_SELECTORS = {
    "serial": ".portrait-meta .serial", "grade": ".name-grade", "name": "#personName",
    "score": ".card-score", "origin": ".origin", "rankTitles": ".life dt", "rankValues": ".life dd",
    "wishTitle": ".wish b", "wish": ".wish", "chartTitles": ".radar-label > span:first-child",
    "chartValues": ".radar-readout b", "tagsTitle": ".tags-heading strong",
    "tagGrades": ".tag-row .ability-tag b", "tagNames": ".tag-row .ability-tag span",
}

_NO_TEXT = "#personCard,#personCard *{-webkit-text-fill-color:transparent!important;text-shadow:none!important}"
_EMPTY_CARD = f"""{_NO_TEXT}
#personCard .card-score {{background-image:none!important}}
#personCard .portrait img,#personCard .portrait canvas,#personCard .portrait-meta,
#personCard .portrait::after,#personCard .card-inner::after,#personCard .card-inner::before,
#personCard .radar svg,#personCard .radar-readout .rarity,#personCard .ur-motes {{visibility:hidden!important}}"""
_ISOLATE = f"""{_NO_TEXT}
html,body {{background:transparent!important}}
*,*::before,*::after {{visibility:hidden!important}}
#personCard .ur-motes {{display:none!important}}"""
_LAYER_STYLES = (
    (_EMPTY_CARD, False),
    (_ISOLATE + "\n#personCard .portrait::after,#personCard .serial{visibility:visible!important}", True),
    (_ISOLATE + "\n#personCard .card-inner::before,#personCard .card-inner::after{visibility:visible!important}", True),
    (_ISOLATE + "\n#personCard .card-score{visibility:visible!important;-webkit-background-clip:border-box!important;"
     "background-clip:border-box!important;border-color:transparent!important}", True),
)

# Measure the real text runs in the page, but return only their metrics, never their contents.
_SCRAPE = """(el, selectors) => {
    const r = el.getBoundingClientRect(), unit = window.devicePixelRatio;
    const box = b => [(b.left-r.left)*unit,(b.top-r.top)*unit,b.width*unit,b.height*unit];
    const point = s => el.querySelector(s);
    const bounds = s => box(point(s).getBoundingClientRect());
    const context = document.createElement('canvas').getContext('2d',{willReadFrequently:true});
    const rgba = css => {
        context.clearRect(0,0,1,1);
        context.fillStyle = css;
        context.fillRect(0,0,1,1);
        return [...context.getImageData(0,0,1,1).data];
    };
    const runs = (element, key) => {
        const nodes = [];
        if (key === 'rankValues') {
            const walker = document.createTreeWalker(element, NodeFilter.SHOW_TEXT);
            while (walker.nextNode()) nodes.push(walker.currentNode);
        } else {
            nodes.push(...[...element.childNodes].filter(node => node.nodeType === Node.TEXT_NODE));
        }
        return nodes.filter(node => node.data.trim()).map(node => {
            const parent = node.parentElement, style = getComputedStyle(parent), range = new Range();
            range.selectNodeContents(node);
            const [x,y,w,h] = box(range.getClientRects()[0] || parent.getBoundingClientRect());
            const [, , boxWidth] = box(parent.getBoundingClientRect());
            const px = parseFloat(style.fontSize);
            context.font = `${style.fontWeight} ${px}px ${style.fontFamily}`;
            const {fontBoundingBoxAscent} = context.measureText('Aa');
            return {x,baseline:y+fontBoundingBoxAscent*unit,w,h,boxWidth,size:px*unit,
                weight:Number(style.fontWeight),color:rgba(style.color),spacing:(parseFloat(style.letterSpacing)||0)*unit};
        });
    };
    const text = Object.fromEntries(Object.entries(selectors).map(([key, selector]) => [key,
        [...el.querySelectorAll(selector)].map(node=>runs(node,key))]));
    const referenceTiers = [...el.querySelectorAll('.radar-readout')].map(node=>
        node.querySelector('.rarity')?.textContent||'N');
    const svg = point('.radar svg');
    const vertices = shape => shape.getAttribute('points').split(' ').map(p=>p.split(',').map(Number));
    const css = (s,p) => getComputedStyle(point(s))[p];
    const tier = point('.radar-readout .rarity');
    const badge = tier ? {box:box(tier.getBoundingClientRect()), color:rgba(getComputedStyle(tier).color),
        bg:rgba(getComputedStyle(tier).backgroundColor), run:runs(tier,'badge')[0]} : null;
    return {format:1, text, referenceTiers,
        artBox:bounds('.portrait'), artRadius:parseFloat(css('.portrait','borderRadius'))*unit,
        svg:box(svg.getBoundingClientRect()), nameBox:bounds('#personName'), originBox:bounds('.origin'),
        wishBox:bounds('.wish'), radarLabels:[...el.querySelectorAll('.radar-label')].map(b=>box(b.getBoundingClientRect())),
        shape: {fill:rgba(css('.radar-shape','fill')),stroke:rgba(css('.radar-shape','stroke')),
            grid:rgba(css('.radar-grid','stroke')),dot:rgba(css('.radar-dot','stroke')),
            fillN:rgba(css('.radar-dot.N','fill')),fillR:rgba(css('.radar-dot.R','fill')),
            vertices:vertices(point('.radar-limit'))},
        badge,
    };
}"""


def _origin(url: str) -> tuple[str, str | None, int]:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)


def _capture(browser, site: str, stage: Path) -> None:
    origin = _origin(site)
    context = browser.new_context(
        viewport={"width": 800, "height": 940}, device_scale_factor=2, locale="zh-CN", reduced_motion="reduce",
        accept_downloads=False, service_workers="block",
    )
    try:
        # A template only needs the selected viewer's assets, not third-party telemetry or downloads.
        context.route("**/*", lambda route: route.continue_() if _origin(route.request.url) == origin else route.abort())
        save = json.dumps({
            "pool": "v24", "keys": [_CARD_ID], "guideSeen": True, "sound": False,
            "baseLimited": True, "packs": {"base:1": 10},
        })
        context.add_init_script(f"""(() => {{
            if (location.origin === new URL({json.dumps(site)}).origin) {{
                localStorage.setItem('anime-archive-1', {json.dumps(save)});
            }}
        }})()""")
        page = context.new_page()
        response = page.goto(site, timeout=30_000, wait_until="commit")
        if response is None:
            raise ValueError("viewer did not return an HTTP response")
        if not response.ok:
            raise ValueError(f"Site HTTP {response.status}")
        page.wait_for_function(
            "() => (!!window.ANIME && !document.documentElement.classList.contains('anime-loading')) || "
            "document.querySelector('.anime-boot')?.textContent.includes('加载失败')", timeout=40_000,
        )
        if page.locator(".anime-boot").count():
            raise ValueError("viewer could not load the card pool; check its data files or use --site with a local copy")
        page.evaluate("() => document.querySelectorAll('dialog[open]').forEach(dialog=>dialog.close())")
        page.locator("#binderButton").click()
        page.locator("#binderList button").first.click()
        card = page.locator("#personCard")
        card.wait_for(state="visible")
        page.wait_for_function(
            "id => [...document.querySelectorAll('#personCard img.card-art')].some(img => "
            "img.src.endsWith(`/${id}.webp`) && img.complete && img.naturalWidth > 0)",
            arg=_CARD_ID, timeout=18_000,
        )
        page.evaluate("() => document.fonts.ready")
        card.scroll_into_view_if_needed()
        layout = json.dumps(card.evaluate(_SCRAPE, _SELECTORS), indent=2, allow_nan=False).encode("utf-8")
        parse_layout(layout)
        (stage / _LAYOUT).write_bytes(layout)

        for name, (style, omit_background) in zip(LAYERS, _LAYER_STYLES, strict=True):
            # Measure before applying the screenshot style, which can hide the card itself.
            clip = card.evaluate("""el => {
                const r = el.getBoundingClientRect();
                return {x: Math.round(r.x + window.scrollX), y: Math.round(r.y + window.scrollY),
                    width: Math.round(r.width), height: Math.round(r.height)};
            }""")
            png = page.screenshot(clip=clip, style=style, omit_background=omit_background, animations="disabled")
            if (len(png) < 24 or not png.startswith(b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR")
                    or unpack(">II", png[16:24]) != SIZE):
                raise ValueError(f"{name}: expected a {SIZE[0]}×{SIZE[1]} PNG")
            (stage / name).write_bytes(png)
    finally:
        context.close()


def _prepare(output: Path, site: str, browser_path: Path | None) -> None:
    try:
        output.lstat()
    except FileNotFoundError:
        pass
    else:
        raise FileExistsError(f"output already exists: {output}")

    url = urlsplit(site)
    if url.scheme not in ("http", "https") or not url.hostname or url.username is not None:
        raise ValueError("--site must be an HTTP(S) viewer URL without credentials")
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise RuntimeError("Playwright is required; install 'nonebot-plugin-hvv-acgn[template]'") from exc

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent, prefix=".hvv-ur-") as temp:
        stage = Path(temp)
        try:
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(headless=True, executable_path=browser_path, chromium_sandbox=True)
                try:
                    _capture(browser, site, stage)
                finally:
                    browser.close()
        except Error as exc:
            message = str(exc).partition("\n")[0]
            if "Executable doesn't exist" in message:
                message = "browser not found; run 'playwright install chromium' or provide --browser PATH"
            elif "sandbox" in str(exc).lower() and "BrowserType.launch" in message:
                message = "sandboxed Chromium failed to start; use --browser with Chrome/Edge on a desktop system"
            elif "Timeout" in message:
                message += " (check the viewer, or use --site with a locally served copy)"
            raise RuntimeError(f"Playwright: {message}") from exc

        # Claim the destination without replacing it, even if it appeared during capture.
        # Publish the layout last so a reader cannot load a half-published template.
        output.mkdir()
        created = []
        try:
            for name in (*LAYERS, _LAYOUT):
                destination = output / name
                with destination.open("xb") as stream:
                    created.append(destination)
                    stream.write((stage / name).read_bytes())
        except BaseException:
            for path in reversed(created):
                with suppress(OSError):
                    path.unlink()
            with suppress(OSError):
                output.rmdir()
            raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Prepare blank UR template layers for local use.")
    parser.add_argument("--output", type=Path, default=Path("data/hvv_acgn/ur-template"), help="new template directory")
    parser.add_argument("--site", default=_DEFAULT_SITE, help="viewer URL (default: public mirror)")
    parser.add_argument("--browser", type=Path, help="Chromium executable (default: Playwright Chromium)")
    args = parser.parse_args(argv)
    try:
        _prepare(args.output, args.site, args.browser)
    except (OSError, ValueError, RuntimeError) as exc:
        parser.exit(1, f"UR template preparation failed: {exc}\n")
    except KeyboardInterrupt:
        parser.exit(130, "\nUR template preparation interrupted.\n")
    print(f"Prepared blank UR template: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
