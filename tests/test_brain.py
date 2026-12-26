"""The brain must draw on graphics cards where pow() of a negative number is not a number, as GLSL allows."""

import asyncio
import os
import shutil
import threading
from pathlib import Path

import pytest

from hive import ui

BROWSERS = ("/opt/pw-browsers/chromium", *map(shutil.which, ("msedge", "google-chrome", "chromium")))
STRICT = """
const source = WebGL2RenderingContext.prototype.shaderSource;
WebGL2RenderingContext.prototype.shaderSource = function (shader, text) {
  const strict = `float strict_pow(float a, float b) { return a < 0. || (a == 0. && b <= 0.) ? uintBitsToFloat(0x7fc00000u) : pow(a, b); }
vec3 strict_pow(vec3 a, vec3 b) { return vec3(strict_pow(a.x, b.x), strict_pow(a.y, b.y), strict_pow(a.z, b.z)); }`;
  const body = text.replace("#version 300 es", "").replaceAll("pow(", "strict_pow(");
  source.call(this, shader, "#version 300 es\\nprecision highp float;\\n" + strict + body);
};
const context = HTMLCanvasElement.prototype.getContext;
HTMLCanvasElement.prototype.getContext = function (kind, options) {
  return context.call(this, kind, { ...options, preserveDrawingBuffer: true });
};
"""
# The darkest and brightest 1/16-size tile of the picture, 0 to 255.
MEASURE = """() => {
  const small = Object.assign(document.createElement("canvas"), { width: 16, height: 16 }), pen = small.getContext("2d");
  pen.imageSmoothingQuality = "high";
  pen.drawImage(document.getElementById("brain"), 0, 0, 16, 16);
  const tiles = Array.from({ length: 256 }, (_, i) => Math.max(...pen.getImageData(i % 16, i >> 4, 1, 1).data.slice(0, 3)));
  return [Math.min(...tiles), Math.max(...tiles)];
}"""


async def draw(url, executable):
    from playwright.async_api import async_playwright

    async with async_playwright() as p:
        browser = await p.chromium.launch(executable_path=executable, args=["--use-angle=swiftshader", "--enable-unsafe-swiftshader"])
        page = await browser.new_page(viewport={"width": 640, "height": 480}, reduced_motion="reduce")
        errors = []
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        await page.add_init_script(STRICT)
        await page.goto(url)
        await page.wait_for_timeout(5000)
        measured = await page.evaluate(MEASURE)
        await browser.close()
        return measured, errors


def test_no_black_blocks(tmp_path):
    executable = next((b for b in BROWSERS if b and Path(b).exists()), os.environ.get("HIVE_BROWSER"))
    if not executable:
        pytest.skip("no browser")
    server = ui.listen(0, ui.control_handler(ui.Runs(tmp_path), "secret"))
    try:
        (darkest, brightest), errors = asyncio.run(draw(ui.origin(server), executable))
    finally:
        server.shutdown()
        server.server_close()
    assert not errors
    assert darkest > 5, "part of the picture is black"
    assert brightest > 60, "the brain is missing"
